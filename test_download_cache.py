import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
import zipfile

import download_cache as dc
import planner
import staging

def digest(data,algorithm):return hashlib.new(algorithm,data).hexdigest()
def url(name="fixture.jar"):return "https://cdn.modrinth.com/data/Ab12Cd34/versions/Ef56Gh78/"+name
def entry(path,data,urls=None,side="required"):
    return {"path":path,"hashes":{"sha1":digest(data,"sha1"),"sha512":digest(data,"sha512")},
            "downloads":urls if urls is not None else [url()],"fileSize":len(data),
            "env":{"client":side,"server":"required"}}
class Fake:
    def __init__(self,fn):self.fn=fn;self.calls=[]
    @contextlib.contextmanager
    def open(self,url,*,timeout):
        self.calls.append((url,timeout))
        response=self.fn(url)
        try:yield response
        finally:response.stream.close()
def response(source,data,status=200,headers=None):
    return dc.ArtifactStream(source,status,headers if headers is not None else (("Content-Length",str(len(data))),),io.BytesIO(data))

@unittest.skipUnless(os.name=="posix" and os.sys.platform.startswith("linux"),"Linux-only source prototype")
class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.cache=self.root/"blobs";self.cache.mkdir(mode=0o700)
        self.pack=self.root/"synthetic.mrpack";self.content=b"synthetic fixture (not executable)"
        self.files=[entry("mods/fixture.jar",self.content)]
        self.clock=[100.0];self.fake=Fake(lambda source:response(source,self.content))
        self.write_pack()
    def write_pack(self,extra=()):
        manifest={"formatVersion":1,"game":"minecraft","name":"Synthetic fixture","versionId":"1",
                  "dependencies":{"minecraft":"26.3","fabric-loader":"0.20.1"},"files":self.files}
        with zipfile.ZipFile(self.pack,"w") as z:
            z.writestr("modrinth.index.json",json.dumps(manifest))
            for name,value in extra:z.writestr(name,value)
        self.sha=digest(self.pack.read_bytes(),"sha256")
    def plan(self,optional=()):
        return dc.make_plan(self.pack,self.sha,optional)
    def approval(self,optional=()):
        p=self.plan(optional)
        return dc.approve_plan(p,p.fingerprint,acknowledge_untrusted_content=True,allow_public_downloads=True)
    def acquire(self,approval=None,**opts):
        return dc.acquire(self.pack,self.cache,approval or self.approval(),transport=self.fake,
                          clock=lambda:self.clock[0],**opts)
    def blob(self,data=None):
        data=self.content if data is None else data
        return self.cache/digest(data,"sha512")
    def assert_no_temp(self):
        self.assertEqual(list(self.cache.glob(".lumi-download-*")),[])
    def test_valid_exact_cache_and_reuse(self):
        r=self.acquire();self.assertEqual(r["status"],"cache-ready-only")
        self.assertEqual(r["acquired"],1);self.assertEqual(r["verified_bytes"],len(self.content))
        self.assertFalse(r["launch_ready"]);self.assertEqual(self.blob().read_bytes(),self.content)
        self.assertEqual(self.fake.calls,[(url(),dc.SOCKET_TIMEOUT)]);self.assert_no_temp()
        r=self.acquire();self.assertEqual(r["reused"],1);self.assertEqual(len(self.fake.calls),1)
    def test_unapproved_no_network(self):
        p=self.plan()
        for flags in (dict(acknowledge_untrusted_content=True),dict(allow_public_downloads=True),{}):
            with self.subTest(flags=flags),self.assertRaisesRegex(dc.DownloadError,"CONFIRMATION_REQUIRED"):
                dc.approve_plan(p,p.fingerprint,**flags)
        self.assertEqual(self.fake.calls,[])
    def test_wrong_fingerprint_rejected(self):
        p=self.plan()
        with self.assertRaisesRegex(dc.DownloadError,"PLAN_CHANGED"):
            dc.approve_plan(p,"a"*64,acknowledge_untrusted_content=True,allow_public_downloads=True)
    def test_changed_snapshot_after_confirm_rejected(self):
        a=self.approval();self.files.append(entry("mods/other.jar",b"other",urls=[url("other.jar")]))
        self.write_pack()
        with self.assertRaisesRegex(dc.DownloadError,"ARCHIVE_CHANGED"):self.acquire(a)
        self.assertEqual(self.fake.calls,[])
    def test_changed_approved_model_rejected(self):
        a=self.approval();p=replace(a.plan,total_bytes=123)
        with self.assertRaisesRegex(dc.DownloadError,"PLAN_CHANGED"):self.acquire(replace(a,plan=p))
        self.assertEqual(self.fake.calls,[])
    def test_optional_and_server_selection(self):
        self.files.extend([entry("mods/optional.jar",b"o",side="optional",urls=[url("optional.jar")]),
                           entry("mods/server.jar",b"s",side="unsupported",urls=[url("server.jar")])])
        self.write_pack()
        self.assertEqual(len(self.plan().needs),1)
        self.assertEqual(len(self.plan(["mods/optional.jar"]).needs),2)
        with self.assertRaisesRegex(dc.DownloadError,"INVALID_OPTIONAL"):self.plan(["mods/server.jar"])
    def test_duplicate_hash_dedup(self):
        self.files.append(entry("mods/copy.jar",self.content,urls=[url("copy.jar")]))
        self.write_pack();p=self.plan()
        self.assertEqual(len(p.needs),1);self.assertEqual(p.total_bytes,len(self.content))
        self.assertEqual(len(p.needs[0].paths),2)
        self.acquire();self.assertEqual(len(self.fake.calls),1)
    def test_conflicting_hash_metadata_rejected(self):
        f=entry("mods/copy.jar",self.content);f["hashes"]["sha1"]="a"*40;self.files.append(f);self.write_pack()
        with self.assertRaisesRegex(dc.DownloadError,"CONFLICTING_CONTENT_HASH"):self.plan()
    def test_actual_cdn_path_policy(self):
        self.assertTrue(dc.approved_cdn_url(url("Pack%20One.zip")))
        for u in ("https://cdn.modrinth.com.evil.example/data/Ab12Cd34/versions/Ef56Gh78/a.jar",
                  "https://cdn.modrinth.com:443/data/Ab12Cd34/versions/Ef56Gh78/a.jar",
                  "http://cdn.modrinth.com/data/Ab12Cd34/versions/Ef56Gh78/a.jar",
                  url("../evil.jar"),url("%2fetc"),url("%252fetc"),url("a.jar?token=x"),url("a.jar#x"),
                  "https://github.com/a/b/releases/download/c/d.jar","https://cdn.modrinth.com/other.jar"):
            with self.subTest(u=u):self.assertFalse(dc.approved_cdn_url(u))
    def test_blocked_source_preflight_no_partial_network(self):
        self.files.append(entry("mods/blocked.jar",b"blocked",urls=["https://github.com/a/b/releases/download/v/a.jar"]))
        self.write_pack();a=self.approval()
        with self.assertRaisesRegex(dc.DownloadError,"SOURCE_REVIEW_REQUIRED"):self.acquire(a)
        self.assertEqual(self.fake.calls,[]);self.assertEqual(list(self.cache.iterdir()),[])
    def test_blocked_source_can_reuse_already_verified_local_blob(self):
        self.files[0]["downloads"]=["https://github.com/a/b/releases/download/v/a.jar"];self.write_pack()
        self.blob().write_bytes(self.content)
        r=self.acquire();self.assertEqual(r["reused"],1);self.assertEqual(self.fake.calls,[])
    def test_redirect_denied_and_no_alternate(self):
        self.files[0]["downloads"]=[url("first.jar"),url("fallback.jar")];self.write_pack()
        self.fake.fn=lambda source:response("https://evil.example/a.jar",self.content)
        with self.assertRaisesRegex(dc.DownloadError,"REDIRECT_DENIED"):self.acquire()
        self.assertEqual(len(self.fake.calls),1);self.assert_no_temp();self.assertFalse(self.blob().exists())
    def test_http_302_redirect_denied_even_same_host(self):
        self.fake.fn=lambda source:response(source,b"",status=302,headers=(("Location",url("other.jar")),))
        with self.assertRaisesRegex(dc.DownloadError,"REDIRECT_DENIED"):self.acquire()
        self.assert_no_temp()
    def test_hash_mismatch_same_size_no_cache(self):
        self.fake.fn=lambda source:response(source,b"x"*len(self.content))
        with self.assertRaisesRegex(dc.DownloadError,"HASH_MISMATCH"):self.acquire()
        self.assertFalse(self.blob().exists());self.assert_no_temp()
    def test_sha1_mismatch_even_if_sha512_matches(self):
        self.files[0]["hashes"]["sha1"]="a"*40;self.write_pack()
        with self.assertRaisesRegex(dc.DownloadError,"HASH_MISMATCH"):self.acquire()
        self.assertFalse(self.blob().exists())
    def test_header_size_encoding_and_duplicate(self):
        for headers in ((("Content-Length","1"),),(("Content-Encoding","gzip"),),
                        (("Content-Length",str(len(self.content))),("Content-Length","0"))):
            self.fake.fn=lambda source,h=headers:response(source,self.content,headers=h)
            with self.subTest(headers=headers),self.assertRaises(dc.DownloadError):self.acquire()
            self.assert_no_temp();self.assertFalse(self.blob().exists())
    def test_short_or_long_stream_rejected(self):
        for data in (self.content[:-1],self.content+b"x"):
            self.fake.fn=lambda source,d=data:response(source,d,headers=())
            with self.subTest(data=data),self.assertRaisesRegex(dc.DownloadError,"SIZE_MISMATCH"):self.acquire()
            self.assert_no_temp()
    def test_existing_corrupt_blob_preserved(self):
        self.blob().write_bytes(b"unrelated")
        with self.assertRaisesRegex(dc.DownloadError,"CACHE_CONFLICT"):self.acquire()
        self.assertEqual(self.blob().read_bytes(),b"unrelated");self.assertEqual(self.fake.calls,[])
    def test_cache_symlink_and_hardlink_refusal(self):
        target=self.root/"outside";target.write_bytes(self.content)
        self.blob().symlink_to(target)
        with self.assertRaisesRegex(dc.DownloadError,"CACHE_CONFLICT"):self.acquire()
        self.blob().unlink();os.link(target,self.blob())
        with self.assertRaisesRegex(dc.DownloadError,"CACHE_CONFLICT"):self.acquire()
        self.assertEqual(target.read_bytes(),self.content);self.assertEqual(self.fake.calls,[])
    def test_cancel_before_and_during_stream(self):
        with self.assertRaisesRegex(dc.DownloadError,"CANCELLED"):self.acquire(cancelled=lambda:True)
        self.assertEqual(self.fake.calls,[])
        stop=[False]
        def progress(_):stop[0]=True
        with self.assertRaisesRegex(dc.DownloadError,"CANCELLED"):
            self.acquire(cancelled=lambda:stop[0],progress=progress)
        self.assertFalse(self.blob().exists());self.assert_no_temp()
    def test_request_rate_and_retry_after_no_retries(self):
        budget=dc.RateBudget(lambda:self.clock[0])
        self.fake.fn=lambda source:response(source,b"",429,(("Retry-After","12"),))
        with self.assertRaisesRegex(dc.DownloadError,"RATE_LIMITED"):self.acquire(budget=budget)
        with self.assertRaisesRegex(dc.DownloadError,"RATE_LIMITED"):self.acquire(budget=budget)
        self.assertEqual(len(self.fake.calls),1);self.clock[0]+=13
        self.fake.fn=lambda source:response(source,self.content)
        self.acquire(budget=budget);self.assertEqual(len(self.fake.calls),2)
    def test_local_request_budget(self):
        budget=dc.RateBudget(lambda:self.clock[0])
        with patch.object(dc,"REQUESTS_PER_MINUTE",1):
            budget.take()
            with self.assertRaisesRegex(dc.DownloadError,"RATE_LIMITED"):self.acquire(budget=budget)
        self.assertEqual(self.fake.calls,[])
    def test_concurrent_existing_exact_reused(self):
        old=staging.no_replace
        def race(src_fd,src,dst_fd,dst):
            self.blob().write_bytes(self.content)
            old(src_fd,src,dst_fd,dst)
        with patch.object(staging,"no_replace",side_effect=race):
            result=self.acquire()
        self.assertEqual(result["reused"],1);self.assertEqual(self.blob().read_bytes(),self.content);self.assert_no_temp()
    def test_concurrent_existing_unrelated_preserved(self):
        old=staging.no_replace
        def race(src_fd,src,dst_fd,dst):
            self.blob().write_bytes(b"keep")
            old(src_fd,src,dst_fd,dst)
        with patch.object(staging,"no_replace",side_effect=race):
            with self.assertRaisesRegex(dc.DownloadError,"CACHE_CONFLICT"):self.acquire()
        self.assertEqual(self.blob().read_bytes(),b"keep");self.assert_no_temp()
    def test_disk_space_preflight(self):
        from types import SimpleNamespace
        with patch.object(dc.os,"fstatvfs",return_value=SimpleNamespace(f_bavail=0,f_frsize=1)):
            with self.assertRaisesRegex(dc.DownloadError,"INSUFFICIENT_SPACE"):self.acquire()
        self.assertEqual(self.fake.calls,[])
    def test_unrelated_temp_name_collision_preserved(self):
        path=self.cache/(".lumi-download-"+"a"*32);path.write_bytes(b"keep")
        with patch.object(dc.secrets,"token_hex",return_value="a"*32):
            with self.assertRaises(FileExistsError):self.acquire()
        self.assertEqual(path.read_bytes(),b"keep")
    def test_archive_traversal_rejected_before_network(self):
        self.write_pack([("overrides/../escape",b"x")])
        with self.assertRaises(planner.InvalidPack):self.plan()
        self.assertEqual(self.fake.calls,[])
    def test_file_deadline(self):
        def fn(source):
            self.clock[0]+=dc.FILE_DEADLINE+1
            return response(source,self.content)
        self.fake.fn=fn
        with self.assertRaisesRegex(dc.DownloadError,"DEADLINE_EXCEEDED"):self.acquire()
        self.assert_no_temp()
if __name__=="__main__":unittest.main()
