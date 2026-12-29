import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
import uuid
import zipfile
from unittest.mock import patch

from planner import InvalidPack
import staging

def sha(data, algorithm):
    return hashlib.new(algorithm, data).hexdigest()

def entry(path, data, env=None):
    out={"path":path,"hashes":{"sha1":sha(data,"sha1"),"sha512":sha(data,"sha512")},
         "downloads":["https://cdn.modrinth.com/data/synthetic.jar"],"fileSize":len(data)}
    if env is not None:
        out["env"] = env
    return out

@unittest.skipUnless(os.name=="posix" and os.sys.platform.startswith("linux"),"Linux offline staging prototype")
class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.cache=self.base/"cache";self.cache.mkdir()
        self.instances=self.base/"instances";self.instances.mkdir()
        self.archive=self.base/"synthetic.mrpack"
        self.id=str(uuid.uuid4())
        self.data=b"synthetic mod fixture (not executable)"
        self.pack={"formatVersion":1,"game":"minecraft","name":"Synthetic offline",
                  "versionId":"fixture-1","dependencies":{"minecraft":"26.3","fabric-loader":"0.20.1"},
                  "files":[entry("mods/Test.jar",self.data)]}
        self.put_blob(self.data)
        self.create()
    def put_blob(self,data):
        file=self.cache/sha(data,"sha512");file.write_bytes(data);return file
    def create(self,extra=()):
        with zipfile.ZipFile(self.archive,"w",compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("modrinth.index.json",json.dumps(self.pack))
            for name,data in extra:
                z.writestr(name,data)
        self.digest=sha(self.archive.read_bytes(),"sha256")
    def install(self,**kw):
        flags={"acknowledge_untrusted_content":True};flags.update(kw)
        return staging.install(self.archive,self.cache,self.instances,self.id,self.digest,**flags)
    def assert_empty(self):
        self.assertEqual(list(self.instances.iterdir()),[])
    def rejected(self,*args,**kwargs):
        with self.assertRaises((staging.InstallError,InvalidPack,OSError,zipfile.BadZipFile)):
            self.install(*args,**kwargs)
        self.assert_empty()

    def test_valid_cache_and_layers_manifest(self):
        self.create([("overrides/config/Тест с пробелом.txt",b"base"),("client-overrides/config/Тест с пробелом.txt",b"client"),
                     ("server-overrides/config/secret.txt",b"server"),("overrides/mods/Test.jar",b"override")])
        result=self.install()
        root=self.instances/self.id
        self.assertEqual(result["commit"],"committed")
        self.assertFalse(result["launch_ready"])
        self.assertEqual((root/"game/config/Тест с пробелом.txt").read_bytes(),b"client")
        self.assertEqual((root/"game/mods/Test.jar").read_bytes(),b"override")
        self.assertFalse((root/"game/config/secret.txt").exists())
        self.assertFalse((root/"snapshot.mrpack").exists())
        journal=json.loads((root/"installation.json").read_text("utf-8"))
        self.assertEqual(journal["archive_sha256"],self.digest)
        self.assertEqual({f["path"]:f["layer"] for f in journal["files"]},{"config/Тест с пробелом.txt":"client-overrides","mods/Test.jar":"overrides"})
        self.assertEqual(next(x for x in journal["files"] if x["path"]=="mods/Test.jar")["sha512"],sha(b"override","sha512"))
        self.assertEqual(list(self.instances.iterdir()),[root])
    def test_cache_blob_committed(self):
        result=self.install()
        self.assertEqual((self.instances/self.id/"game/mods/Test.jar").read_bytes(),self.data)
        self.assertEqual(result["files"][0]["sha512"],sha(self.data,"sha512"))
        self.assertEqual(result["files"][0]["layer"],"cache")
    def test_wrong_hash_same_size_is_rejected(self):
        (self.cache/sha(self.data,"sha512")).write_bytes(b"x"*len(self.data))
        self.rejected()
    def test_wrong_size_is_rejected(self):
        (self.cache/sha(self.data,"sha512")).write_bytes(b"small")
        self.rejected()
    def test_missing_blob_fails_closed(self):
        (self.cache/sha(self.data,"sha512")).unlink()
        self.rejected()
    def test_overwritten_source_still_verified(self):
        self.create([("overrides/mods/Test.jar",b"replacement")])
        (self.cache/sha(self.data,"sha512")).write_bytes(b"x"*len(self.data))
        self.rejected()
    def test_wrong_archive_digest_rejected(self):
        self.digest="0"*64
        self.rejected()
    def test_no_authorization_no_side_effect(self):
        self.rejected(acknowledge_untrusted_content=False)
    def test_optional_validated_and_server_skipped(self):
        extra=b"optional";server=b"server"
        self.put_blob(extra)
        self.pack["files"].extend([entry("mods/optional.jar",extra,{"client":"optional","server":"required"}),
                                   entry("mods/server.jar",server,{"client":"unsupported","server":"required"})])
        self.create()
        self.rejected(selected_optional=["mods/server.jar"])
        self.install(selected_optional=["mods/optional.jar"])
        self.assertEqual((self.instances/self.id/"game/mods/optional.jar").read_bytes(),extra)
        self.assertFalse((self.instances/self.id/"game/mods/server.jar").exists())
    def test_optional_default_not_copied(self):
        self.pack["files"].append(entry("mods/optional.jar",b"not cached",{"client":"optional","server":"required"}))
        self.create();self.install()
        self.assertFalse((self.instances/self.id/"game/mods/optional.jar").exists())
    def test_zip_traversal_rejected(self):
        self.create([("overrides/../outside",b"no")]);self.rejected()
        self.assertFalse((self.base/"outside").exists())
    def test_windows_reserved_device_rejected(self):
        self.create([("overrides/config/CON .txt",b"no")]);self.rejected()
    def test_zip_case_collision_rejected(self):
        self.create([("overrides/Mods/Test.jar",b"no")]);self.rejected()
    def test_zip_symlink_rejected(self):
        link=zipfile.ZipInfo("overrides/link");link.create_system=3;link.external_attr=(stat.S_IFLNK|0o777)<<16
        self.create([(link,b"/tmp/outside")]);self.rejected()
    def test_zip_reparse_rejected(self):
        info=zipfile.ZipInfo("overrides/reparse");info.external_attr=0x400
        self.create([(info,b"nothing")]);self.rejected()
    def test_existing_instance_never_modified(self):
        root=self.instances/self.id;root.mkdir();sentinel=root/"world";sentinel.write_bytes(b"keep")
        with self.assertRaises(staging.InstallError):self.install()
        self.assertEqual(sentinel.read_bytes(),b"keep")
        self.assertEqual(list(self.instances.iterdir()),[root])
    def test_existing_unrelated_sibling_preserved(self):
        other=self.instances/"other";other.mkdir();sentinel=other/"world";sentinel.write_bytes(b"keep")
        self.install()
        self.assertEqual(sentinel.read_bytes(),b"keep")
    def test_final_race_no_replace(self):
        original=staging.no_replace
        def race(src_fd,src,dst_fd,dst):
            if dst==self.id:
                target=self.instances/self.id;target.mkdir();(target/"world").write_bytes(b"keep")
            original(src_fd,src,dst_fd,dst)
        with patch.object(staging,"no_replace",side_effect=race):
            with self.assertRaises(staging.InstallError):self.install()
        self.assertEqual((self.instances/self.id/"world").read_bytes(),b"keep")
        self.assertEqual(list(self.instances.iterdir()),[self.instances/self.id])
    def test_cache_symlink_not_followed(self):
        blob=self.cache/sha(self.data,"sha512");blob.unlink()
        outside=self.base/"outside";outside.write_bytes(self.data);blob.symlink_to(outside)
        self.rejected();self.assertEqual(outside.read_bytes(),self.data)
    def test_cache_hardlink_not_accepted(self):
        blob=self.cache/sha(self.data,"sha512");blob.unlink()
        outside=self.base/"outside";outside.write_bytes(self.data);os.link(outside,blob)
        self.rejected();self.assertEqual(outside.read_bytes(),self.data)
    def test_symlink_root_not_followed(self):
        real=self.instances
        link=self.base/"linked-instances";link.symlink_to(real,target_is_directory=True);self.instances=link
        self.rejected()
    def test_symlink_archive_not_followed(self):
        real=self.archive;link=self.base/"linked-pack";link.symlink_to(real);self.archive=link
        self.rejected()
    def test_unsafe_shared_directory_denied(self):
        self.instances.chmod(0o777)
        self.rejected()
    def test_copy_short_or_long_members_rejected(self):
        import io
        with open(self.base/"verify","wb") as out:
            for data,size in ((b"x",2),(b"xy",1)):
                with self.assertRaises(staging.InstallError):
                    staging.copy_verified(io.BytesIO(data),out,size,100)
    def test_cleanup_after_interrupted_write(self):
        original=staging.write_payload
        def fail(*args,**kwargs):
            original(*args,**kwargs)
            raise OSError("synthetic interruption")
        with patch.object(staging,"write_payload",side_effect=fail):self.rejected()
    def test_temp_collision_does_not_delete_unrelated_file(self):
        import io
        temp_name=".lumi-part-"+"a"*32
        p=self.base/temp_name;p.write_bytes(b"keep")
        fd=staging.directory(self.base)
        try:
            with patch.object(staging.secrets,"token_hex",return_value="a"*32):
                with self.assertRaises(FileExistsError):
                    staging.write_payload(fd,"target",io.BytesIO(b"new"),3,"fixture",None,{})
            self.assertEqual(p.read_bytes(),b"keep")
            self.assertFalse((self.base/"target").exists())
        finally:
            os.close(fd)
    def test_post_commit_durability_failure_not_reported_as_reject(self):
        original=staging.no_replace
        sync=os.fsync
        committed=False
        def mark(src_fd,src,dst_fd,dst):
            nonlocal committed
            original(src_fd,src,dst_fd,dst)
            if dst==self.id:committed=True
        def sync_after(fd):
            if committed:raise OSError("synthetic post-commit fsync")
            return sync(fd)
        with patch.object(staging,"no_replace",side_effect=mark),patch.object(staging.os,"fsync",side_effect=sync_after):
            result=self.install()
        self.assertEqual(result["commit"],"committed-durability-unconfirmed")
        self.assertTrue((self.instances/self.id/"installation.json").is_file())

if __name__=="__main__":
    unittest.main()
