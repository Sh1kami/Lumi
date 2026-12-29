"""Lumi local backend checkpoint: Linux-only, no network/account/game execution."""
from __future__ import annotations

from contextlib import contextmanager
import argparse
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import time
import uuid
import zipfile

try:
    import fcntl
except ImportError:
    fcntl = None

import planner
import staging
from download_jobs import DownloadBackendMixin, DOWNLOAD_SCHEMA
from metadata import VERSION_ID
from about_updates import PREF_SCHEMA

SCHEMA_VERSION = 3
APPLICATION_ID = 0x4C554D49
MAX_INSTANCES = 1000
MAX_PREVIEWS = 100
MAX_IMPORT_TOTAL = 8 * 1024**3
MAX_JOBS = 1000
PREVIEW_TTL = 15 * 60
LOADER_KEYS = {"fabric-loader":"fabric","quilt-loader":"quilt","forge":"forge","neoforge":"neoforge"}
LOADERS = set(LOADER_KEYS.values()) | {"vanilla"}

class BackendError(ValueError):
    pass

def require(ok, message):
    if not ok:
        raise BackendError(message)

def new_id():
    return str(uuid.uuid4())

def canonical_id(value):
    require(isinstance(value,str),"invalid object ID")
    try:
        require(str(uuid.UUID(value))==value,"invalid object ID")
    except ValueError as e:
        raise BackendError("invalid object ID") from e
    return value

def display_name(value,maximum=80):
    require(isinstance(value,str),"invalid display name")
    name=value.strip()
    require(0<len(name)<=maximum and not any(ord(c)<32 or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF for c in name),
            "invalid display name")
    return name

def version(value):
    require(isinstance(value,str) and VERSION_ID.fullmatch(value),"invalid version identifier")
    return value

def secret_digest(value):
    require(isinstance(value,str) and re.fullmatch(r"[A-Za-z0-9_-]{20,128}",value),"invalid confirmation")
    return hashlib.sha256(value.encode("ascii")).hexdigest()

def json_value(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))

SCHEMA = """
CREATE TABLE profiles(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    id TEXT UNIQUE NOT NULL, nickname TEXT NOT NULL,
    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE instances(
    id TEXT PRIMARY KEY, name TEXT NOT NULL,
    game_version TEXT NOT NULL, loader TEXT NOT NULL, loader_version TEXT NOT NULL,
    origin TEXT NOT NULL CHECK(origin IN ('draft','mrpack')),
    status TEXT NOT NULL CHECK(status IN ('draft','staging','content-staged-only','failed','recovery-required')),
    created_at INTEGER NOT NULL
);
CREATE TABLE previews(
    id TEXT PRIMARY KEY, archive_name TEXT UNIQUE NOT NULL, archive_sha256 TEXT NOT NULL,
    archive_size INTEGER NOT NULL CHECK(archive_size>=0),
    summary_json TEXT NOT NULL, optional_json TEXT NOT NULL,
    confirmation_sha256 TEXT NOT NULL,
    created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','claimed','committed','failed','recovery-required'))
);
CREATE TABLE jobs(
    id TEXT PRIMARY KEY,
    preview_id TEXT UNIQUE NOT NULL REFERENCES previews(id),
    instance_id TEXT UNIQUE NOT NULL REFERENCES instances(id),
    status TEXT NOT NULL CHECK(status IN ('staging','committed','failed','recovery-required')),
    reason TEXT, selected_optional_json TEXT NOT NULL,
    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
"""

class Backend(DownloadBackendMixin):
    """One process per app-owned root. Native picker/IPC is not wired yet."""
    def __init__(self,root,*,clock=time.time):
        require(sys.platform.startswith("linux") and fcntl is not None,
                "Linux prototype only; Windows native backend not available")
        self.root=Path(os.path.abspath(root))
        self.clock=clock
        self.root_fd=None;self.lock_fd=None;self.imports_fd=None;self.conn=None
        try:
            self.root_fd=staging.directory(self.root)
            self._private(self.root_fd)
            # Persistent lock file, never remove while holding lock.
            self.lock_fd=os.open("backend.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,
                                 mode=0o600,dir_fd=self.root_fd)
            self._regular_private(os.fstat(self.lock_fd))
            try:
                fcntl.flock(self.lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise BackendError("app backend already running") from e
            for name in ("instances","blobs","imports"):
                child=self._child(name)
                if name=="imports":
                    self.imports_fd=child
                else:
                    os.close(child)
            db_exists=False
            for name in ("state.sqlite3","state.sqlite3-wal","state.sqlite3-shm","state.sqlite3-journal"):
                try: details=os.stat(name,dir_fd=self.root_fd,follow_symlinks=False)
                except FileNotFoundError:continue
                self._regular_private(details)
                if name=="state.sqlite3":db_exists=True
            # Descriptor anchor under app-owned private root. SQLite handles DB/locks;
            # same-UID adversarial processes are outside this prototype's boundary.
            require(os.path.isdir("/proc/self/fd"),"descriptor anchor unavailable")
            self.conn=sqlite3.connect(f"/proc/self/fd/{self.root_fd}/state.sqlite3",timeout=4,isolation_level=None)
            self.conn.row_factory=sqlite3.Row
            db_fd=os.open("state.sqlite3",os.O_RDONLY|os.O_NOFOLLOW,dir_fd=self.root_fd)
            try:
                details=os.fstat(db_fd)
                require(stat.S_ISREG(details.st_mode) and details.st_uid==os.geteuid() and details.st_nlink==1,
                        "unsafe state database")
                if not db_exists:os.fchmod(db_fd,0o600)
            finally:
                os.close(db_fd)
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA busy_timeout=4000")
            self._migrate()
            self.conn.execute("PRAGMA journal_mode=DELETE")
            self.conn.execute("PRAGMA synchronous=FULL")
            self._recover_interrupted()
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.conn is not None:
            self.conn.close();self.conn=None
        for attribute in ("imports_fd","lock_fd","root_fd"):
            fd=getattr(self,attribute,None)
            if fd is not None:
                os.close(fd);setattr(self,attribute,None)
    def __enter__(self):
        return self
    def __exit__(self,*_):
        self.close()

    @staticmethod
    def _private(fd):
        staging.private_directory(fd)
        require(not os.fstat(fd).st_mode & 0o077,"application directory must be private (0700)")
    @staticmethod
    def _regular_private(details):
        require(stat.S_ISREG(details.st_mode) and details.st_uid==os.geteuid()
                and details.st_nlink==1 and not details.st_mode&0o077,
                "unsafe application state file")
    def _child(self,name):
        try:
            os.mkdir(name,mode=0o700,dir_fd=self.root_fd)
            os.fsync(self.root_fd)
        except FileExistsError:
            pass
        fd=os.open(name,staging.DIR_FLAGS,dir_fd=self.root_fd)
        try:
            self._private(fd)
            return fd
        except BaseException:
            os.close(fd)
            raise
    def _now(self):
        value=self.clock()
        require(isinstance(value,(float,int)) and not isinstance(value,bool) and math.isfinite(value) and value>=0,
                "invalid time source")
        return int(value)

    @contextmanager
    def _transaction(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def _migrate(self):
        version_number=self.conn.execute("PRAGMA user_version").fetchone()[0]
        app_id=self.conn.execute("PRAGMA application_id").fetchone()[0]
        if version_number==0 and app_id==0:
            objects=self.conn.execute("SELECT count(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()[0]
            require(objects==0,"unrecognized existing database; not modified")
            with self._transaction():
                for statement in (SCHEMA+DOWNLOAD_SCHEMA+PREF_SCHEMA).strip().split(";"):
                    if statement.strip():self.conn.execute(statement)
                self.conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
                self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        elif version_number in (1,2) and app_id==APPLICATION_ID:
            with self._transaction():
                for statement in ((DOWNLOAD_SCHEMA if version_number==1 else "")+PREF_SCHEMA).strip().split(";"):
                    if statement.strip():self.conn.execute(statement)
                self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        else:
            require(version_number==SCHEMA_VERSION and app_id==APPLICATION_ID,"unsupported existing database schema")

    def _recover_interrupted(self):
        # No auto-delete or claim that an interrupted install succeeded. The
        # process lock ensures this is only performed after a previous writer ended.
        with self._transaction():
            rows=self.conn.execute("SELECT id,preview_id,instance_id FROM jobs WHERE status='staging'").fetchall()
            for row in rows:
                self.conn.execute("UPDATE jobs SET status='recovery-required',reason='INTERRUPTED',updated_at=? WHERE id=?",(self._now(),row["id"]))
                self.conn.execute("UPDATE previews SET status='recovery-required' WHERE id=?",(row["preview_id"],))
                self.conn.execute("UPDATE instances SET status='recovery-required' WHERE id=?",(row["instance_id"],))
                self.conn.execute("UPDATE download_plans SET status='recovery-required',phase='done',reason='INTERRUPTED' WHERE job_id=? AND status='claimed'",(row["id"],))

    def profile(self):
        row=self.conn.execute("SELECT id,nickname,created_at,updated_at FROM profiles WHERE singleton=1").fetchone()
        if row is None:return None
        return {**dict(row),"kind":"local","entitlement":"unverified","capabilities":["manage-library"]}

    def save_local_profile(self,nickname):
        require(isinstance(nickname,str) and re.fullmatch(r"[A-Za-z0-9_]{3,16}",nickname),"invalid local nickname")
        now=self._now()
        with self._transaction():
            self.conn.execute("INSERT INTO profiles VALUES(1,?,?,?,?) "
                "ON CONFLICT(singleton) DO UPDATE SET nickname=excluded.nickname,updated_at=excluded.updated_at",
                (new_id(),nickname,now,now))
        return self.profile()

    def list_instances(self):
        rows=self.conn.execute("SELECT * FROM instances ORDER BY created_at,id LIMIT ?",(MAX_INSTANCES,)).fetchall()
        return [{**dict(row),"launch_ready":False} for row in rows]

    def list_jobs(self):
        rows=self.conn.execute("SELECT jobs.id,jobs.preview_id,jobs.instance_id,jobs.status,jobs.reason,jobs.created_at,jobs.updated_at, "
                               "download_plans.status AS download_status,download_plans.phase AS download_phase "
                               "FROM jobs LEFT JOIN download_plans ON download_plans.job_id=jobs.id ORDER BY jobs.created_at,jobs.id LIMIT ?",(MAX_JOBS,)).fetchall()
        return [dict(row) for row in rows]

    def _room(self,table,limit):
        # Only static table names ever accepted; identifiers are not user input.
        require(table in ("instances","previews","jobs"),"invalid quota")
        count=self.conn.execute("SELECT count(*) FROM "+table).fetchone()[0]
        require(count<limit,"application quota reached")

    def create_draft(self,name,game_version,loader,loader_version=""):
        name=display_name(name);game_version=version(game_version)
        require(isinstance(loader,str) and loader in LOADERS,"invalid loader")
        if loader=="vanilla":require(loader_version=="","Vanilla has no loader version")
        else:loader_version=version(loader_version)
        instance_id=new_id()
        with self._transaction():
            self._room("instances",MAX_INSTANCES)
            self.conn.execute("INSERT INTO instances VALUES(?,?,?,?,?,'draft','draft',?)",
                              (instance_id,name,game_version,loader,loader_version,self._now()))
        return next(row for row in self.list_instances() if row["id"]==instance_id)

    def preview_import(self,selected_archive):
        """Internal trusted file-picker/CLI entry, never a raw WebView path API."""
        archive=Path(selected_archive)
        preview_id=new_id();final=preview_id+".mrpack";temporary=".part-"+preview_id
        created_temp=False;created_final=False;database_attempted=False
        src_fd=staging.directory(archive.parent)
        try:
            original,size=staging.regular_read(src_fd,archive.name)
            with original:
                self._room("previews",MAX_PREVIEWS)
                sum_size=self.conn.execute("SELECT coalesce(sum(archive_size),0) FROM previews").fetchone()[0]
                require(sum_size+size<=MAX_IMPORT_TOTAL,"import snapshot quota reached")
                require(0<size<=planner.MAX_UNPACKED,"archive size outside bounds")
                out=staging.exclusive_file(self.imports_fd,temporary);created_temp=True
                with out:
                    digest=staging.copy_verified(original,out,size,planner.MAX_UNPACKED)
            copied,_=staging.regular_read(self.imports_fd,temporary)
            with copied:
                summary=planner.inspect(copied)
                copied.seek(0)
                with zipfile.ZipFile(copied) as z:
                    manifest=json.loads(z.read("modrinth.index.json").decode("utf-8"))
                optional=sorted(f["path"] for f in manifest["files"]
                                if f.get("env",{}).get("client")=="optional")
            # The later commit can never substitute a different archive/path.
            staging.no_replace(self.imports_fd,temporary,self.imports_fd,final)
            created_final=True;created_temp=False;os.fsync(self.imports_fd)
            secret=secrets.token_urlsafe(32)
            now=self._now()
            database_attempted=True
            with self._transaction():
                self._room("previews",MAX_PREVIEWS)
                self.conn.execute("INSERT INTO previews VALUES(?,?,?,?,?,?,?,?,?,'pending')",
                    (preview_id,final,digest["sha256"],size,json_value(summary),json_value(optional),
                     secret_digest(secret),now,now+PREVIEW_TTL))
            # Confirmation is returned to the trusted local caller only. Never log it or expose via job lists.
            return {"preview_id":preview_id,"confirmation":secret,"archive_sha256":digest["sha256"],
                    "expires_at":now+PREVIEW_TTL,"summary":summary,"optional_paths":optional,
                    "status":"preview-only","launch_ready":False}
        finally:
            os.close(src_fd)
            if created_temp:
                os.unlink(temporary,dir_fd=self.imports_fd)
            if created_final and not database_attempted:
                # If DB commit was attempted, preserve snapshot on uncertainty for recovery.
                # Otherwise delete only the snapshot created by this call.
                os.unlink(final,dir_fd=self.imports_fd)

    def _finish(self,job_id,preview_id,instance_id,state,reason=None):
        instance_status="content-staged-only" if state=="committed" else state
        with self._transaction():
            updated=self.conn.execute("UPDATE jobs SET status=?,reason=?,updated_at=? WHERE id=? AND status='staging'",
                                      (state,reason,self._now(),job_id)).rowcount
            require(updated==1,"job state changed unexpectedly")
            updated=self.conn.execute("UPDATE previews SET status=? WHERE id=? AND status='claimed'",(state,preview_id)).rowcount
            require(updated==1,"preview state changed unexpectedly")
            updated=self.conn.execute("UPDATE instances SET status=? WHERE id=? AND status='staging'",
                                      (instance_status,instance_id)).rowcount
            require(updated==1,"instance state changed unexpectedly")

    def _instance_exists(self,instance_id):
        fd=staging.directory(self.root/"instances")
        try:
            try:os.stat(instance_id,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:return False
            return True
        finally:
            os.close(fd)

    def confirm_import(self,preview_id,confirmation,*,selected_optional=(),acknowledge_untrusted_content=False):
        canonical_id(preview_id);provided=secret_digest(confirmation)
        require(acknowledge_untrusted_content is True,"explicit executable-content authorization required")
        require(isinstance(selected_optional,(tuple,list)) and len(selected_optional)<=planner.MAX_ENTRIES
                and all(isinstance(x,str) for x in selected_optional),"invalid optional selection")
        choices=set(selected_optional);require(len(choices)==len(selected_optional),"duplicate optional selection")
        for name in choices:staging.strict_key(name)
        instance_id=new_id();job_id=new_id();now=self._now()
        with self._transaction():
            row=self.conn.execute("SELECT * FROM previews WHERE id=?",(preview_id,)).fetchone()
            require(row is not None and row["status"]=="pending","preview unavailable or already used")
            require(hmac.compare_digest(row["confirmation_sha256"],provided),"invalid confirmation")
            require(row["expires_at"]>=now,"preview expired")
            optional=set(json.loads(row["optional_json"]))
            require(choices<=optional,"unknown optional selection")
            summary=json.loads(row["summary_json"]);deps=summary["dependencies"]
            name=display_name(summary["name"],256)
            game=version(deps["minecraft"])
            loader="vanilla";loader_version=""
            for key,value in deps.items():
                if key in LOADER_KEYS:
                    loader=LOADER_KEYS[key];loader_version=version(value)
            self._room("instances",MAX_INSTANCES);self._room("jobs",MAX_JOBS)
            self.conn.execute("INSERT INTO instances VALUES(?,?,?,?,?,'mrpack','staging',?)",
                              (instance_id,name,game,loader,loader_version,now))
            changed=self.conn.execute("UPDATE previews SET status='claimed' WHERE id=? AND status='pending'",(preview_id,)).rowcount
            require(changed==1,"preview already used")
            self.conn.execute("INSERT INTO jobs VALUES(?,?,?,'staging',NULL,?,?,?)",
                              (job_id,preview_id,instance_id,json_value(sorted(choices)),now,now))
            archive_name=row["archive_name"];archive_sha256=row["archive_sha256"]
        try:
            require(archive_name==preview_id+".mrpack","invalid stored snapshot identity")
            result=staging.install(self.root/"imports"/archive_name,self.root/"blobs",
                                   self.root/"instances",instance_id,archive_sha256,
                                   selected_optional=tuple(sorted(choices)),acknowledge_untrusted_content=True)
        except (BackendError,planner.InvalidPack,staging.InstallError,OSError,zipfile.BadZipFile,TypeError):
            # Never delete a committed/unknown directory; record generic reason, no path or secret in DB.
            try:exists=self._instance_exists(instance_id)
            except (OSError,staging.InstallError):exists=True
            state="recovery-required" if exists else "failed"
            self._finish(job_id,preview_id,instance_id,state,"STAGING_FAILED")
            return {"job_id":job_id,"instance_id":instance_id,"status":state,"reason":"STAGING_FAILED","launch_ready":False}
        # If the DB update fails after filesystem commit, startup marks staging job
        # recovery-required. The on-disk instance and evidence are preserved.
        state="committed" if result["commit"]=="committed" else "recovery-required"
        self._finish(job_id,preview_id,instance_id,state,None if state=="committed" else "DURABILITY_UNCONFIRMED")
        return {"job_id":job_id,"instance_id":instance_id,"status":state,"launch_ready":False}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True,help="existing private app-owned root")
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("list")
    sub.add_parser("jobs")
    profile=sub.add_parser("local-profile");profile.add_argument("nickname")
    draft=sub.add_parser("draft");draft.add_argument("name");draft.add_argument("game");draft.add_argument("loader");draft.add_argument("--loader-version",default="")
    preview=sub.add_parser("preview");preview.add_argument("archive",type=Path)
    # Confirmation read from stdin: not exposed in argv, persistent logs or job list.
    confirm=sub.add_parser("confirm");confirm.add_argument("preview_id");confirm.add_argument("--optional",action="append",default=[])
    confirm.add_argument("--acknowledge-untrusted-content",action="store_true")
    args=p.parse_args(argv)
    try:
        with Backend(args.root) as app:
            if args.command=="list":value=app.list_instances()
            elif args.command=="jobs":value=app.list_jobs()
            elif args.command=="local-profile":value=app.save_local_profile(args.nickname)
            elif args.command=="draft":value=app.create_draft(args.name,args.game,args.loader,args.loader_version)
            elif args.command=="preview":value=app.preview_import(args.archive)
            else:
                challenge=sys.stdin.readline(130).strip()
                value=app.confirm_import(args.preview_id,challenge,selected_optional=args.optional,
                                         acknowledge_untrusted_content=args.acknowledge_untrusted_content)
        print(json_value(value))
        return 3 if isinstance(value,dict) and "job_id" in value and value["status"]!="committed" else 0
    except (BackendError,planner.InvalidPack,staging.InstallError,sqlite3.Error,OSError,zipfile.BadZipFile,TypeError) as error:
        # CLI diagnostics for prototype, no secret values. No raw exception with system paths.
        print(json_value({"status":"rejected","error":type(error).__name__}),file=sys.stderr)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
