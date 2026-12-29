import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
import zipfile
from unittest.mock import patch

import backend
import staging

def sha(data,algorithm="sha512"):
    return hashlib.new(algorithm,data).hexdigest()

def entry(path,data,optional=False):
    f={"path":path,"hashes":{"sha1":sha(data,"sha1"),"sha512":sha(data)},"fileSize":len(data),
       "downloads":["https://cdn.modrinth.com/data/synthetic.jar"]}
    if optional:f["env"]={"client":"optional","server":"required"}
    return f

@unittest.skipUnless(os.name=="posix" and os.sys.platform.startswith("linux"),"Linux-only prototype")
class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.root=self.base/"app";self.root.mkdir(mode=0o700)
        self.pack=self.base/"synthetic.mrpack"
        self.data=b"synthetic fixture only";self.opt=b"optional synthetic"
        self.now=1000
        self.create()
        self.app=backend.Backend(self.root,clock=lambda:self.now)
        self.addCleanup(lambda:self.app.close())
    def create(self,extra=(),optional=False):
        files=[entry("mods/a.jar",self.data)]
        if optional:files.append(entry("mods/b.jar",self.opt,True))
        m={"formatVersion":1,"game":"minecraft","name":"Моя тестовая сборка","versionId":"fixture",
           "dependencies":{"minecraft":"26.3","fabric-loader":"0.20.1"},"files":files}
        with zipfile.ZipFile(self.pack,"w") as z:
            z.writestr("modrinth.index.json",json.dumps(m,ensure_ascii=False))
            z.writestr("overrides/config/test.txt",b"base")
            z.writestr("client-overrides/config/test.txt",b"client")
            z.writestr("server-overrides/config/secret.txt",b"server")
            for name,value in extra:z.writestr(name,value)
    def blob(self,data):
        f=self.root/"blobs"/sha(data);f.write_bytes(data);return f
    def preview(self):
        return self.app.preview_import(self.pack)
    def confirm(self,p,**kw):
        flags={"acknowledge_untrusted_content":True};flags.update(kw)
        return self.app.confirm_import(p["preview_id"],p["confirmation"],**flags)
    def reopen(self):
        self.app.close();self.app=backend.Backend(self.root,clock=lambda:self.now)
    def test_initial_empty_and_local_profile(self):
        self.assertIsNone(self.app.profile());self.assertEqual(self.app.list_instances(),[])
        p=self.app.save_local_profile("TestUser")
        self.assertEqual(p["entitlement"],"unverified")
        self.assertEqual(p["capabilities"],["manage-library"])
        self.reopen();self.assertEqual(self.app.profile()["id"],p["id"])
        updated=self.app.save_local_profile("Another_1")
        self.assertEqual(updated["id"],p["id"]);self.assertEqual(updated["nickname"],"Another_1")
    def test_draft_persisted_immutable_identity(self):
        row=self.app.create_draft("Сборка","26.3","fabric","0.20.1")
        self.assertEqual(row["status"],"draft");self.assertFalse(row["launch_ready"])
        self.reopen();self.assertEqual(self.app.list_instances()[0]["id"],row["id"])
        self.assertEqual(list((self.root/"instances").iterdir()),[])
    def test_invalid_draft_or_profile(self):
        for args in (("", "26.3","vanilla",""),("bad","../x","vanilla",""),
                     ("bad","26.3","fabric",""),("bad","26.3","vanilla","4"),("bad","26.3","unknown","4")):
            with self.subTest(args=args),self.assertRaises(backend.BackendError):self.app.create_draft(*args)
        with self.assertRaises(backend.BackendError):self.app.save_local_profile("x")
    def test_preview_snapshot_and_no_install(self):
        p=self.preview();snap=self.root/"imports"/(p["preview_id"]+".mrpack")
        self.assertEqual(p["archive_sha256"],sha(self.pack.read_bytes(),"sha256"))
        self.assertEqual(snap.read_bytes(),self.pack.read_bytes());self.assertEqual(list((self.root/"instances").iterdir()),[])
        self.assertEqual(self.app.list_instances(),[]);self.assertFalse(p["launch_ready"])
        self.assertNotIn(p["confirmation"],(self.root/"state.sqlite3").read_bytes().decode("latin1"))
    def test_valid_preview_confirm_to_staging(self):
        self.blob(self.data);p=self.preview()
        result=self.confirm(p);self.assertEqual(result["status"],"committed");self.assertFalse(result["launch_ready"])
        path=self.root/"instances"/result["instance_id"]
        self.assertEqual((path/"game/mods/a.jar").read_bytes(),self.data)
        self.assertEqual((path/"game/config/test.txt").read_bytes(),b"client")
        self.assertFalse((path/"game/config/secret.txt").exists())
        self.assertEqual(self.app.list_instances()[0]["status"],"content-staged-only")
        self.assertEqual(self.app.list_jobs()[0]["status"],"committed")
        self.reopen();self.assertEqual(self.app.list_instances()[0]["id"],result["instance_id"])
    def test_preview_confirmation_survives_restart(self):
        self.blob(self.data);p=self.preview();self.reopen()
        self.assertEqual(self.confirm(p)["status"],"committed")
    def test_original_replaced_after_preview_is_not_used(self):
        self.blob(self.data);p=self.preview();self.pack.write_bytes(b"changed")
        self.assertEqual(self.confirm(p)["status"],"committed")
    def test_snapshot_tamper_rejected(self):
        self.blob(self.data);p=self.preview()
        (self.root/"imports"/(p["preview_id"]+".mrpack")).write_bytes(b"tampered")
        self.assertEqual(self.confirm(p)["status"],"failed")
        self.assertEqual(list((self.root/"instances").iterdir()),[])
    def test_wrong_confirmation_no_claim(self):
        self.blob(self.data);p=self.preview()
        with self.assertRaises(backend.BackendError):self.app.confirm_import(p["preview_id"],"x"*43,acknowledge_untrusted_content=True)
        self.assertEqual(self.app.list_jobs(),[]);self.assertEqual(self.confirm(p)["status"],"committed")
    def test_missing_acknowledgment_no_claim(self):
        p=self.preview()
        with self.assertRaises(backend.BackendError):self.confirm(p,acknowledge_untrusted_content=False)
        self.assertEqual(self.app.list_jobs(),[])
    def test_one_time_confirmation(self):
        self.blob(self.data);p=self.preview();self.confirm(p)
        with self.assertRaises(backend.BackendError):self.confirm(p)
        self.assertEqual(len(self.app.list_jobs()),1)
    def test_expired_confirmation(self):
        p=self.preview();self.now+=backend.PREVIEW_TTL+1
        with self.assertRaises(backend.BackendError):self.confirm(p)
        self.assertEqual(self.app.list_jobs(),[])
    def test_optional_selection_and_unknown_refused(self):
        self.create(optional=True);self.blob(self.data);self.blob(self.opt);p=self.preview()
        self.assertEqual(p["optional_paths"],["mods/b.jar"])
        with self.assertRaises(backend.BackendError):self.confirm(p,selected_optional=["mods/other.jar"])
        result=self.confirm(p,selected_optional=["mods/b.jar"])
        self.assertEqual((self.root/"instances"/result["instance_id"]/"game/mods/b.jar").read_bytes(),self.opt)
    def test_optional_default_skipped(self):
        self.create(optional=True);self.blob(self.data);p=self.preview()
        result=self.confirm(p)
        self.assertFalse((self.root/"instances"/result["instance_id"]/"game/mods/b.jar").exists())
    def test_missing_cache_records_failure_preserves_draft(self):
        draft=self.app.create_draft("Keep","26.3","vanilla")
        p=self.preview();r=self.confirm(p)
        self.assertEqual(r["status"],"failed")
        self.assertEqual(list((self.root/"instances").iterdir()),[])
        states={x["id"]:x["status"] for x in self.app.list_instances()}
        self.assertEqual(states[draft["id"]],"draft");self.assertEqual(states[r["instance_id"]],"failed")
    def test_safe_archive_refusal_no_snapshot(self):
        self.create([("overrides/../escape",b"no")])
        with self.assertRaises(backend.planner.InvalidPack):self.preview()
        self.assertEqual(list((self.root/"imports").iterdir()),[])
        self.assertFalse((self.base/"escape").exists())
    def test_symlink_source_refusal(self):
        path=self.base/"symlink.mrpack";path.symlink_to(self.pack)
        with self.assertRaises(OSError):self.app.preview_import(path)
        self.assertEqual(list((self.root/"imports").iterdir()),[])
    def test_private_root_and_second_process_lock(self):
        with self.assertRaises(backend.BackendError):backend.Backend(self.root)
        public=self.base/"public";public.mkdir(mode=0o755)
        with self.assertRaises(backend.BackendError):backend.Backend(public)
    def test_unrelated_instance_directory_preserved(self):
        outside=self.root/"instances"/"unrelated";outside.mkdir()
        (outside/"world").write_bytes(b"keep")
        self.blob(self.data);self.confirm(self.preview())
        self.assertEqual((outside/"world").read_bytes(),b"keep")
    def test_database_failure_after_commit_recovery(self):
        self.blob(self.data);p=self.preview()
        with patch.object(self.app,"_finish",side_effect=sqlite3.OperationalError("synthetic")):
            with self.assertRaises(sqlite3.Error):self.confirm(p)
        self.assertEqual(self.app.list_jobs()[0]["status"],"staging")
        instance=self.app.list_instances()[0]["id"]
        self.assertTrue((self.root/"instances"/instance/"installation.json").exists())
        self.reopen()
        self.assertEqual(self.app.list_jobs()[0]["status"],"recovery-required")
        self.assertEqual(self.app.list_instances()[0]["status"],"recovery-required")
        self.assertTrue((self.root/"instances"/instance/"game/mods/a.jar").exists())
    def test_interrupted_during_staging_recovery(self):
        self.blob(self.data);p=self.preview()
        with patch.object(staging,"install",side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):self.confirm(p)
        self.reopen()
        self.assertEqual(self.app.list_jobs()[0]["status"],"recovery-required")
        self.assertEqual(list((self.root/"instances").iterdir()),[])
        with self.assertRaises(backend.BackendError):self.confirm(p)
    def test_uncertain_durability_retains_status(self):
        p=self.preview()
        with patch.object(staging,"install",return_value={"commit":"committed-durability-unconfirmed"}):
            self.assertEqual(self.confirm(p)["status"],"recovery-required")
        self.assertEqual(self.app.list_jobs()[0]["reason"],"DURABILITY_UNCONFIRMED")
    def test_snapshot_quota(self):
        with patch.object(backend,"MAX_IMPORT_TOTAL",1):
            with self.assertRaises(backend.BackendError):self.preview()
        self.assertEqual(list((self.root/"imports").iterdir()),[])
    def test_database_symlink_refused_no_modification(self):
        other=self.base/"other";other.mkdir(mode=0o700)
        target=self.base/"target";target.write_bytes(b"keep");target.chmod(0o600)
        (other/"state.sqlite3").symlink_to(target)
        with self.assertRaises(backend.BackendError):backend.Backend(other)
        self.assertEqual(target.read_bytes(),b"keep")
    def test_foreign_database_not_modified(self):
        other=self.base/"foreign";other.mkdir(mode=0o700)
        file=other/"state.sqlite3"
        db=sqlite3.connect(file);db.execute("CREATE TABLE alien(value)");db.execute("INSERT INTO alien VALUES(42)");db.commit();db.close()
        file.chmod(0o600);before=file.read_bytes()
        with self.assertRaises(backend.BackendError):backend.Backend(other)
        self.assertEqual(file.read_bytes(),before)
    def test_unknown_schema_version_refused(self):
        self.app.conn.execute("PRAGMA user_version=99");self.app.close()
        with self.assertRaises(backend.BackendError):backend.Backend(self.root)

if __name__=="__main__":
    unittest.main()
