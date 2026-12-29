import http.client
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
import unittest
import zipfile

import backend
import loopback
from test_download_cache import Fake,response,entry,url

@unittest.skipUnless(os.name=="posix" and os.sys.platform.startswith("linux"),"Linux prototype")
class CacheLoopbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"private";self.root.mkdir(mode=0o700)
        self.pack=Path(self.tmp.name)/"synthetic.mrpack";self.data=b"synthetic fixture"
        manifest={"formatVersion":1,"game":"minecraft","name":"Synthetic","versionId":"1","dependencies":{"minecraft":"26.3"},
                  "files":[entry("mods/a.jar",self.data,urls=[url("a.jar")])]}
        with zipfile.ZipFile(self.pack,"w") as z:z.writestr("modrinth.index.json",json.dumps(manifest))
        self.fake=Fake(lambda source:response(source,self.data))
        ready=queue.Queue()
        def serve():
            try:
                with backend.Backend(self.root) as app,loopback.LocalServer(app,picker=lambda:self.pack,download_transport=self.fake) as server:
                    ready.put(server);server.serve_forever(poll_interval=.03)
            except BaseException as e:ready.put(e)
        self.thread=threading.Thread(target=serve,daemon=True);self.thread.start();value=ready.get(timeout=10)
        if isinstance(value,BaseException):raise value
        self.server=value;self.port=value.server_port
        self.headers={"Origin":value.origin,"Sec-Fetch-Site":"same-origin","Authorization":"Bearer "+value.bootstrap_url.split("#session=")[1],"Content-Type":"application/json"}
        self.addCleanup(self.stop)
    def stop(self):
        self.server.shutdown();self.thread.join(5);self.assertFalse(self.thread.is_alive())
    def call(self,path,body=None,method="POST",headers=None):
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=10)
        try:
            c.request(method,path,body=json.dumps(body).encode() if body is not None else None,headers=self.headers if headers is None else headers)
            r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()
    def plan(self):
        status,p=self.call("/api/import-preview",{});self.assertEqual(status,200);self.assertNotIn("confirmation",p)
        status,a=self.call("/api/cache-plan",{"preview_id":p["preview_id"],"selected_optional":[]});self.assertEqual(status,200)
        return a
    def start(self,p,**changes):
        body={"plan_id":p["plan_id"],"confirmation":p["confirmation"],"fingerprint":p["fingerprint"],
              "acknowledge_untrusted_content":True,"allow_public_downloads":True};body.update(changes)
        return self.call("/api/cache-start",body)
    def test_explicit_real_plan_start_and_poll(self):
        self.assertTrue(self.call("/api/state",method="GET")[1]["cache_jobs_enabled"])
        p=self.plan();self.assertEqual(self.fake.calls,[])
        status,r=self.start(p);self.assertEqual(status,202);self.assertFalse(r["launch_ready"])
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            _,state=self.call("/api/state",method="GET")
            if state["active_cache_job"] is None:break
            time.sleep(.02)
        self.assertEqual(state["jobs"][0]["download_status"],"committed")
        self.assertEqual((self.root/"instances"/r["instance_id"]/"game/mods/a.jar").read_bytes(),self.data)
        self.assertEqual(len(self.fake.calls),1)
        self.assertNotIn(p["confirmation"],json.dumps(state))
        self.assertEqual(self.start(p)[0],400)
    def test_disallowed_http_input_and_missing_consent(self):
        p=self.plan()
        self.assertEqual(self.call("/api/cache-plan",{"preview_id":p["preview_id"],"selected_optional":[],"path":"../evil"})[0],400)
        self.assertEqual(self.start(p,allow_public_downloads=False)[0],400);self.assertEqual(self.fake.calls,[])
    def test_auth_and_origin_required(self):
        p=self.plan();headers=dict(self.headers);headers.pop("Authorization")
        self.assertEqual(self.call("/api/cache-plan-cancel",{"plan_id":p["plan_id"],"confirmation":p["confirmation"]},headers=headers)[0],401)
        headers=dict(self.headers);headers["Origin"]="https://evil.example"
        self.assertEqual(self.call("/api/cache-plan-cancel",{"plan_id":p["plan_id"],"confirmation":p["confirmation"]},headers=headers)[0],403)
    def test_cancel_plan_no_worker(self):
        p=self.plan();status,value=self.call("/api/cache-plan-cancel",{"plan_id":p["plan_id"],"confirmation":p["confirmation"]})
        self.assertEqual((status,value["status"]),(200,"cancelled"));self.assertEqual(self.start(p)[0],400);self.assertEqual(self.fake.calls,[])
    def test_default_disabled_coordinator(self):
        self.server.coordinator=None
        p=self.plan();self.assertFalse(self.call("/api/state",method="GET")[1]["cache_jobs_enabled"])
        self.assertEqual(self.start(p)[0],503);self.assertEqual(self.fake.calls,[])
if __name__=="__main__":unittest.main()
