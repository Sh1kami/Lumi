import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

import backend
import download_cache as dc
import download_jobs as dj
import staging
from test_download_cache import Fake,response,entry,url,digest

@unittest.skipUnless(os.name=="posix" and os.sys.platform.startswith("linux"),"Linux prototype")
class JobTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"app";self.root.mkdir(mode=0o700);self.pack=Path(self.temp.name)/"synthetic.mrpack"
        self.data=b"synthetic fixture";self.opt=b"optional";self.now=1000
        self.write_pack()
        self.app=backend.Backend(self.root,clock=lambda:self.now)
        self.addCleanup(lambda:self.app.close())
        self.fake=Fake(lambda source:response(source,self.opt if source.endswith("optional.jar") else self.data))
        self.worker=dj.Coordinator(self.app,self.fake)
        self.addCleanup(lambda:self.worker.close())
    def write_pack(self,optional=False):
        files=[entry("mods/a.jar",self.data,urls=[url("a.jar")])]
        if optional:files.append(entry("mods/optional.jar",self.opt,urls=[url("optional.jar")],side="optional"))
        manifest={"formatVersion":1,"game":"minecraft","name":"Synthetic local","versionId":"1",
                  "dependencies":{"minecraft":"26.3","fabric-loader":"0.20.1"},"files":files}
        with zipfile.ZipFile(self.pack,"w") as z:
            z.writestr("modrinth.index.json",json.dumps(manifest));z.writestr("overrides/config/a.txt","base")
    def preview(self):return self.app.preview_import(self.pack)
    def prepare(self,p=None,optional=()):
        return self.app.prepare_download_plan((p or self.preview())["preview_id"],list(optional))
    def start(self,p,**changes):
        args={"plan_id":p["plan_id"],"confirmation":p["confirmation"],"fingerprint":p["fingerprint"],
              "acknowledge_untrusted_content":True,"allow_public_downloads":True};args.update(changes)
        return self.worker.start(**args)
    def wait(self):
        deadline=time.monotonic()+6
        while self.worker.active is not None and time.monotonic()<deadline:
            self.worker.drain();time.sleep(.005)
        self.assertIsNone(self.worker.active)
        return self.app.list_jobs()[-1]
    def test_prepare_no_network_and_digest_only(self):
        p=self.prepare();self.assertEqual(p["unique_files"],1);self.assertFalse(p["launch_ready"])
        self.assertEqual(self.fake.calls,[])
        raw=(self.root/"state.sqlite3").read_bytes()
        self.assertNotIn(p["confirmation"].encode(),raw)
        self.assertEqual(len(self.app.list_jobs()),0)
    def test_success_cache_then_stage(self):
        p=self.prepare();r=self.start(p);self.assertFalse(r["launch_ready"])
        job=self.wait();self.assertEqual(job["status"],"committed");self.assertEqual(job["download_status"],"committed")
        target=self.root/"instances"/r["instance_id"]
        self.assertEqual((target/"game/mods/a.jar").read_bytes(),self.data)
        self.assertEqual((target/"game/config/a.txt").read_text(),"base")
        self.assertEqual(len(self.fake.calls),1);self.assertTrue((self.root/"blobs"/digest(self.data,"sha512")).exists())
        self.assertEqual(self.app.list_instances()[0]["status"],"content-staged-only")
    def test_wrong_token_or_fingerprint_and_consent(self):
        p=self.prepare()
        for change in ({"confirmation":"x"*43},{"fingerprint":"a"*64},{"acknowledge_untrusted_content":False},{"allow_public_downloads":False}):
            with self.subTest(change=change),self.assertRaises((backend.BackendError,dc.DownloadError)):self.start(p,**change)
        self.assertEqual(self.fake.calls,[]);self.assertEqual(self.app.list_jobs(),[])
    def test_replan_supersedes_old_selection(self):
        self.write_pack(optional=True);preview=self.preview()
        a=self.prepare(preview);b=self.prepare(preview,["mods/optional.jar"])
        self.assertNotEqual(a["fingerprint"],b["fingerprint"])
        with self.assertRaises(backend.BackendError):self.start(a)
        r=self.start(b);self.wait()
        self.assertEqual((self.root/"instances"/r["instance_id"]/"game/mods/optional.jar").read_bytes(),self.opt)
    def test_expiry(self):
        p=self.prepare();self.now+=dj.PLAN_TTL+1
        with self.assertRaises(backend.BackendError):self.start(p)
        self.assertEqual(self.fake.calls,[])
    def test_pending_cancel(self):
        p=self.prepare();r=self.app.cancel_download_plan(p["plan_id"],p["confirmation"])
        self.assertEqual(r["status"],"cancelled")
        with self.assertRaises(backend.BackendError):self.start(p)
    def test_one_use_again_after_success(self):
        p=self.prepare();self.start(p);self.wait()
        with self.assertRaises(backend.BackendError):self.start(p)
        self.assertEqual(len(self.app.list_jobs()),1)
    def test_snapshot_tamper_no_network(self):
        p=self.prepare();(self.root/"imports"/(p["preview_id"]+".mrpack")).write_bytes(b"changed")
        with self.assertRaises(dc.DownloadError):self.start(p)
        self.assertEqual(self.fake.calls,[]);self.assertEqual(self.app.list_jobs(),[])
    def test_hash_failure_preserves_unrelated(self):
        other=self.root/"instances"/"other";other.mkdir();(other/"world").write_bytes(b"keep")
        self.fake.fn=lambda source:response(source,b"x"*len(self.data))
        self.start(self.prepare());job=self.wait()
        self.assertEqual(job["status"],"failed");self.assertEqual(job["reason"],"HASH_MISMATCH")
        self.assertEqual((other/"world").read_bytes(),b"keep")
        self.assertEqual(list(self.root.joinpath("instances").iterdir()),[other])
    def test_active_cancel_before_stage(self):
        entered=threading.Event();release=threading.Event()
        import io
        class Slow(io.BytesIO):
            def read(self,n=-1):
                entered.set();release.wait(3);return super().read(n)
        self.fake.fn=lambda source:dc.ArtifactStream(source,200,(("Content-Length",str(len(self.data))),),Slow(self.data))
        r=self.start(self.prepare())
        try:
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.worker.cancel(r["job_id"])["status"],"cancel-requested")
        finally:release.set()
        job=self.wait();self.assertEqual(job["download_status"],"cancelled")
        self.assertEqual(job["reason"],"USER_CANCELLED");self.assertFalse((self.root/"instances"/r["instance_id"]).exists())
    def test_final_staging_not_cancelled(self):
        entered=threading.Event();release=threading.Event();old=staging.install
        def delay(*a,**k):
            entered.set();release.wait(3);return old(*a,**k)
        with patch.object(staging,"install",side_effect=delay):
            r=self.start(self.prepare())
            try:
                self.assertTrue(entered.wait(3))
                with self.assertRaises(backend.BackendError):self.worker.cancel(r["job_id"])
            finally:release.set()
            job=self.wait()
        self.assertEqual(job["status"],"committed")
    def test_second_worker_rejected(self):
        entered=threading.Event();release=threading.Event();old=self.fake.fn
        def delay(source):
            entered.set();release.wait(3);return old(source)
        self.fake.fn=delay
        first=self.prepare();second=self.prepare()
        r=self.start(first)
        try:
            self.assertTrue(entered.wait(3))
            with self.assertRaises(backend.BackendError):self.start(second)
            self.worker.cancel(r["job_id"])
        finally:release.set()
        self.wait();self.assertEqual(len(self.app.list_jobs()),1)
    def test_restart_claimed_job_recovery_required(self):
        p=self.prepare()
        work=self.app.claim_download_plan(p["plan_id"],p["confirmation"],p["fingerprint"],
                       acknowledge_untrusted_content=True,allow_public_downloads=True)
        self.app.close();self.app=backend.Backend(self.root,clock=lambda:self.now)
        self.worker=dj.Coordinator(self.app,self.fake)
        job=self.app.list_jobs()[0];self.assertEqual(job["download_status"],"recovery-required")
        self.assertEqual(job["status"],"recovery-required")
        self.assertEqual(self.app.list_instances()[0]["id"],work.instance_id)
    def test_migrate_v1_existing_rows_preserved(self):
        old=self.app.create_draft("Keep","26.3","vanilla");profile=self.app.save_local_profile("TestUser")
        self.app.conn.execute("DROP TABLE download_plans");self.app.conn.execute("DROP TABLE app_preferences");self.app.conn.execute("PRAGMA user_version=1")
        self.app.close();self.app=backend.Backend(self.root,clock=lambda:self.now)
        self.worker=dj.Coordinator(self.app,self.fake)
        self.assertEqual(self.app.conn.execute("PRAGMA user_version").fetchone()[0],3)
        self.assertEqual(self.app.conn.execute("SELECT star_dismissed FROM app_preferences").fetchone()[0],0)
        self.assertEqual(self.app.list_instances()[0]["id"],old["id"]);self.assertEqual(self.app.profile()["id"],profile["id"])
        self.prepare()
    def test_plan_does_not_consume_preview_until_claim(self):
        p=self.preview();a=self.prepare(p);self.app.cancel_download_plan(a["plan_id"],a["confirmation"])
        b=self.prepare(p);self.start(b);self.wait()
        self.assertEqual(len(self.fake.calls),1)
    def test_source_review_fails_before_staging(self):
        manifest={"formatVersion":1,"game":"minecraft","name":"Synthetic","versionId":"1","dependencies":{"minecraft":"26.3"},"files":[entry("mods/a.jar",self.data,urls=["https://github.com/a/b/releases/download/v/a.jar"])]}
        with zipfile.ZipFile(self.pack,"w") as z:z.writestr("modrinth.index.json",json.dumps(manifest))
        p=self.prepare();self.assertEqual(p["source_review_count"],1)
        self.start(p);job=self.wait();self.assertEqual(job["reason"],"SOURCE_REVIEW_REQUIRED")
        self.assertEqual(self.fake.calls,[])
if __name__=="__main__":unittest.main()
