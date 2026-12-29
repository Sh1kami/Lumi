"""Durable one-use cache/staging jobs, with worker isolated from SQLite ownership."""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import threading
import time
import zipfile
import os

import download_cache as dc
import planner
import staging

MAX_PLANS=400
PLAN_TTL=10*60
DOWNLOAD_SCHEMA="""
CREATE TABLE download_plans(
 id TEXT PRIMARY KEY,
 preview_id TEXT NOT NULL REFERENCES previews(id),
 fingerprint TEXT NOT NULL,
 selected_optional_json TEXT NOT NULL,
 confirmation_sha256 TEXT NOT NULL,
 created_at INTEGER NOT NULL,
 expires_at INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','superseded','claimed','committed','failed','cancelled','recovery-required')),
 phase TEXT NOT NULL CHECK(phase IN ('pending','acquiring','staging','done')),
 job_id TEXT UNIQUE REFERENCES jobs(id),
 reason TEXT
);
CREATE UNIQUE INDEX download_plan_pending ON download_plans(preview_id) WHERE status='pending';
"""

@dataclass(frozen=True)
class Work:
    plan_id:str
    preview_id:str
    job_id:str
    instance_id:str
    snapshot:Path
    cache:Path
    instances:Path
    approval:dc.Approval

@dataclass(frozen=True)
class Outcome:
    state:str
    reason:str|None

class DownloadBackendMixin:
    """Methods run only in the owning backend/SQLite thread."""
    def _preview_row(self,preview_id):
        import backend as b
        b.canonical_id(preview_id)
        row=self.conn.execute("SELECT * FROM previews WHERE id=?",(preview_id,)).fetchone()
        b.require(row is not None and row["status"]=="pending","preview unavailable or already used")
        b.require(row["expires_at"]>=self._now(),"preview expired")
        b.require(row["archive_name"]==preview_id+".mrpack","invalid stored snapshot identity")
        return row
    def prepare_download_plan(self,preview_id,selected_optional):
        import backend as b
        row=self._preview_row(preview_id)
        b.require(isinstance(selected_optional,(tuple,list)) and len(selected_optional)<=planner.MAX_ENTRIES
                  and all(isinstance(x,str) for x in selected_optional),"invalid optional selection")
        plan=dc.make_plan(self.root/"imports"/row["archive_name"],row["archive_sha256"],selected_optional)
        secret=secrets.token_urlsafe(32);plan_id=b.new_id();now=self._now();expiry=min(row["expires_at"],now+PLAN_TTL)
        with self._transaction():
            self._preview_row(preview_id)
            count=self.conn.execute("SELECT count(*) FROM download_plans").fetchone()[0]
            b.require(count<MAX_PLANS,"download plan quota reached")
            self.conn.execute("UPDATE download_plans SET status='superseded',phase='done',reason='REPLANNED' WHERE preview_id=? AND status='pending'",(preview_id,))
            self.conn.execute("INSERT INTO download_plans VALUES(?,?,?,?,?,?,?,'pending','pending',NULL,NULL)",
                              (plan_id,preview_id,plan.fingerprint,b.json_value(list(plan.selected_optional)),b.secret_digest(secret),now,expiry))
        return {"plan_id":plan_id,"preview_id":preview_id,"fingerprint":plan.fingerprint,
                "confirmation":secret,"expires_at":expiry,"selected_optional":list(plan.selected_optional),
                "unique_files":len(plan.needs),"declared_total_bytes":plan.total_bytes,
                "source_review_count":sum(not n.urls for n in plan.needs),"launch_ready":False,"status":"pending"}
    def _pending_plan(self,plan_id,token,fingerprint=None):
        import backend as b
        b.canonical_id(plan_id);digest=b.secret_digest(token)
        row=self.conn.execute("SELECT * FROM download_plans WHERE id=?",(plan_id,)).fetchone()
        b.require(row is not None and row["status"]=="pending","download plan unavailable or already used")
        b.require(hmac.compare_digest(row["confirmation_sha256"],digest),"invalid confirmation")
        b.require(row["expires_at"]>=self._now(),"download plan expired")
        if fingerprint is not None:
            b.require(isinstance(fingerprint,str) and hmac.compare_digest(row["fingerprint"],fingerprint),"download plan changed")
        return row
    def cancel_download_plan(self,plan_id,confirmation):
        with self._transaction():
            self._pending_plan(plan_id,confirmation)
            self.conn.execute("UPDATE download_plans SET status='cancelled',phase='done',reason='USER_CANCELLED' WHERE id=? AND status='pending'",(plan_id,))
        return {"plan_id":plan_id,"status":"cancelled","launch_ready":False}
    def claim_download_plan(self,plan_id,confirmation,fingerprint,*,acknowledge_untrusted_content,allow_public_downloads):
        import backend as b
        saved=self._pending_plan(plan_id,confirmation,fingerprint)
        preview=self._preview_row(saved["preview_id"])
        selected=tuple(json.loads(saved["selected_optional_json"]))
        snapshot=self.root/"imports"/preview["archive_name"]
        actual=dc.make_plan(snapshot,preview["archive_sha256"],selected)
        approval=dc.approve_plan(actual,fingerprint,acknowledge_untrusted_content=acknowledge_untrusted_content,
                                 allow_public_downloads=allow_public_downloads)
        instance_id=b.new_id();job_id=b.new_id();now=self._now()
        with self._transaction():
            checked=self._pending_plan(plan_id,confirmation,fingerprint)
            preview=self._preview_row(checked["preview_id"])
            b.require(checked["selected_optional_json"]==saved["selected_optional_json"]
                      and preview["archive_sha256"]==actual.archive_sha256,"download plan changed")
            summary=json.loads(preview["summary_json"]);deps=summary["dependencies"]
            name=b.display_name(summary["name"],256);game=b.version(deps["minecraft"])
            loader="vanilla";loader_version=""
            for key,value in deps.items():
                if key in b.LOADER_KEYS:loader=b.LOADER_KEYS[key];loader_version=b.version(value)
            self._room("instances",b.MAX_INSTANCES);self._room("jobs",b.MAX_JOBS)
            self.conn.execute("INSERT INTO instances VALUES(?,?,?,?,?,'mrpack','staging',?)",
                              (instance_id,name,game,loader,loader_version,now))
            changed=self.conn.execute("UPDATE previews SET status='claimed' WHERE id=? AND status='pending'",(preview["id"],)).rowcount
            b.require(changed==1,"preview already used")
            self.conn.execute("INSERT INTO jobs VALUES(?,?,?,'staging',NULL,?,?,?)",
                              (job_id,preview["id"],instance_id,b.json_value(list(selected)),now,now))
            changed=self.conn.execute("UPDATE download_plans SET status='claimed',phase='acquiring',job_id=? WHERE id=? AND status='pending'",(job_id,plan_id)).rowcount
            b.require(changed==1,"download plan already used")
        return Work(plan_id,preview["id"],job_id,instance_id,snapshot,self.root/"blobs",self.root/"instances",approval)
    def persist_download_phase(self,work,phase):
        import backend as b
        b.require(isinstance(work,Work) and phase=="staging","invalid job phase")
        with self._transaction():
            self.conn.execute("UPDATE download_plans SET phase='staging' WHERE id=? AND job_id=? AND status='claimed' AND phase='acquiring'",(work.plan_id,work.job_id))
    def finish_download_job(self,work,outcome):
        import backend as b
        b.require(isinstance(work,Work) and isinstance(outcome,Outcome)
                  and outcome.state in ("committed","failed","cancelled","recovery-required"),"invalid job result")
        underlying="failed" if outcome.state=="cancelled" else outcome.state
        instance_state="content-staged-only" if underlying=="committed" else underlying
        with self._transaction():
            row=self.conn.execute("SELECT preview_id,job_id,status FROM download_plans WHERE id=?",(work.plan_id,)).fetchone()
            b.require(row is not None and row["preview_id"]==work.preview_id and row["job_id"]==work.job_id and row["status"]=="claimed","job state changed")
            changed=self.conn.execute("UPDATE jobs SET status=?,reason=?,updated_at=? WHERE id=? AND preview_id=? AND instance_id=? AND status='staging'",
                (underlying,outcome.reason,self._now(),work.job_id,work.preview_id,work.instance_id)).rowcount
            b.require(changed==1,"job state changed")
            changed=self.conn.execute("UPDATE previews SET status=? WHERE id=? AND status='claimed'",(underlying,work.preview_id)).rowcount
            b.require(changed==1,"preview state changed")
            changed=self.conn.execute("UPDATE instances SET status=? WHERE id=? AND status='staging'",(instance_state,work.instance_id)).rowcount
            b.require(changed==1,"instance state changed")
            changed=self.conn.execute("UPDATE download_plans SET status=?,phase='done',reason=? WHERE id=? AND status='claimed'",(outcome.state,outcome.reason,work.plan_id)).rowcount
            b.require(changed==1,"plan state changed")
        return {"job_id":work.job_id,"instance_id":work.instance_id,"status":outcome.state,"reason":outcome.reason,"launch_ready":False}

def target_exists(work):
    try:
        fd=staging.directory(work.instances)
        try:
            try:os.stat(work.instance_id,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:return False
            return True
        finally:os.close(fd)
    except (OSError,staging.InstallError):return True

class Coordinator:
    """One bounded worker at a time. Only owning thread writes SQLite.

    Transport is explicitly injected. Normal app CLI does not construct it.
    Worker can be cancelled during acquisition, not during atomic staging.
    """
    def __init__(self,app,transport):
        self.app=app;self.transport=transport;self.budget=dc.RateBudget()
        self.lock=threading.Lock();self.active=None;self.thread=None
    def start(self,plan_id,confirmation,fingerprint,*,acknowledge_untrusted_content,allow_public_downloads):
        import backend as b
        self.drain()
        b.require(self.active is None,"another cache job is running")
        work=self.app.claim_download_plan(plan_id,confirmation,fingerprint,
            acknowledge_untrusted_content=acknowledge_untrusted_content,allow_public_downloads=allow_public_downloads)
        active={"work":work,"phase":"acquiring","cancel":threading.Event(),"progress":None,"outcome":None}
        self.active=active
        worker=threading.Thread(target=self._run,args=(active,),name="lumi-cache-job",daemon=False)
        self.thread=worker
        try:worker.start()
        except RuntimeError:
            self.app.finish_download_job(work,Outcome("failed","WORKER_UNAVAILABLE"))
            self.active=None;self.thread=None
            raise
        return {"job_id":work.job_id,"instance_id":work.instance_id,"status":"staging","phase":"acquiring","launch_ready":False}
    def _run(self,active):
        work=active["work"];event=active["cancel"]
        def progress(value):
            with self.lock:active["progress"]={k:value[k] for k in ("phase","path","completed_bytes","total_bytes")}
        try:
            result=dc.acquire(work.snapshot,work.cache,work.approval,transport=self.transport,budget=self.budget,
                              cancelled=event.is_set,progress=progress)
            if result["status"]!="cache-ready-only" or result["fingerprint"]!=work.approval.fingerprint:
                raise dc.DownloadError("CACHE_RESULT_INVALID")
            # The cancellation/staging handoff is atomic with cancel() lock.
            with self.lock:
                if event.is_set():raise dc.DownloadError("CANCELLED")
                active["phase"]="staging"
            installed=staging.install(work.snapshot,work.cache,work.instances,work.instance_id,
                work.approval.plan.archive_sha256,selected_optional=work.approval.plan.selected_optional,
                acknowledge_untrusted_content=True)
            outcome=Outcome("committed",None) if installed["commit"]=="committed" else Outcome("recovery-required","DURABILITY_UNCONFIRMED")
        except dc.DownloadError as e:
            if target_exists(work):outcome=Outcome("recovery-required","CACHE_OR_STAGE_UNCERTAIN")
            elif e.code=="CANCELLED":outcome=Outcome("cancelled","USER_CANCELLED")
            else:outcome=Outcome("failed",e.code)
        except (Exception,KeyboardInterrupt):
            outcome=Outcome("recovery-required","STAGING_UNCERTAIN") if target_exists(work) else Outcome("failed","LOCAL_OPERATION_FAILED")
        with self.lock:active["outcome"]=outcome
    def drain(self):
        # Called by owning HTTP thread or close. The worker never sees the DB.
        active=self.active
        if active is None:return None
        with self.lock:phase=active["phase"];outcome=active["outcome"];progress=active["progress"]
        work=active["work"]
        if phase=="staging":self.app.persist_download_phase(work,"staging")
        if outcome is not None:
            self.thread.join()
            result=self.app.finish_download_job(work,outcome)
            self.active=None;self.thread=None
            return None
        return {"job_id":work.job_id,"instance_id":work.instance_id,"phase":phase,
                "cancel_requested":active["cancel"].is_set(),"progress":progress,"launch_ready":False}
    def cancel(self,job_id):
        import backend as b
        b.canonical_id(job_id)
        self.drain()
        active=self.active
        b.require(active is not None and active["work"].job_id==job_id,"job not active")
        with self.lock:
            b.require(active["phase"]=="acquiring" and active["outcome"] is None,"job cannot be cancelled during final staging")
            active["cancel"].set()
        return {"job_id":job_id,"status":"cancel-requested","launch_ready":False}
    def close(self):
        active=self.active
        if active is None:return
        with self.lock:
            if active["phase"]=="acquiring":active["cancel"].set()
        # Never release backend process lock while worker still writes private cache.
        self.thread.join()
        self.drain()
