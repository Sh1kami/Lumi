import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import unittest
import zipfile

import backend
import loopback

def fixture(path):
    data=b"synthetic fixture";h=lambda a:hashlib.new(a,data).hexdigest()
    index={"formatVersion":1,"game":"minecraft","name":"Synthetic local","versionId":"1",
           "dependencies":{"minecraft":"26.3","fabric-loader":"0.20.1"},
           "files":[{"path":"mods/synthetic.jar","hashes":{"sha1":h("sha1"),"sha512":h("sha512")},
                     "fileSize":len(data),"downloads":["https://cdn.modrinth.com/data/synthetic.jar"]}]}
    with zipfile.ZipFile(path,"w") as z:
        z.writestr("modrinth.index.json",json.dumps(index))
        z.writestr("overrides/config/test.txt","synthetic override")

@unittest.skipUnless(os.name=="posix" and os.sys.platform.startswith("linux"),"Linux local preview")
class LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"app";self.root.mkdir(mode=0o700)
        self.pack=Path(self.temp.name)/"synthetic.mrpack";fixture(self.pack)
        self.time=[100.0];self.pick=[self.pack];self.calls=[]
        ready=queue.Queue()
        def picker():
            self.calls.append(1)
            item=self.pick[0]
            if isinstance(item,Exception):raise item
            if callable(item):return item()
            return item
        def serve():
            try:
                with backend.Backend(self.root) as app,loopback.LocalServer(app,picker=picker,clock=lambda:self.time[0],ttl=60) as server:
                    ready.put(server)
                    server.serve_forever(poll_interval=.05)
            except BaseException as e:ready.put(e)
        self.thread=threading.Thread(target=serve,daemon=True);self.thread.start()
        value=ready.get(timeout=10)
        if isinstance(value,BaseException):raise value
        self.server=value;self.port=self.server.server_port;self.origin=self.server.origin
        self.token=self.server.bootstrap_url.split("#session=")[1]
        self.addCleanup(self.stop)
    def stop(self):
        self.server.shutdown();self.thread.join(5)
        self.assertFalse(self.thread.is_alive())
    def get_headers(self,origin=True,auth=True,fetch=True):
        h={}
        if origin:h["Origin"]=self.origin
        if auth:h["Authorization"]="Bearer "+self.token
        if fetch:h["Sec-Fetch-Site"]="same-origin"
        return h
    def call(self,method,path,body=None,headers=None):
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=6)
        h=self.get_headers() if headers is None else dict(headers)
        payload=None
        if body is not None:
            payload=json.dumps(body).encode();h.setdefault("Content-Type","application/json")
        try:
            c.request(method,path,body=payload,headers=h)
            r=c.getresponse();out=r.read();return r.status,dict(r.getheaders()),out
        finally:c.close()
    def api(self,method,path,body=None,headers=None):
        status,h,data=self.call(method,path,body,headers)
        return status,json.loads(data)
    def test_static_assets_and_security_headers(self):
        code,h,html=self.call("GET","/",headers={})
        self.assertEqual(code,200);self.assertIn(b"Lumi",html)
        self.assertIn("frame-ancestors 'none'",h["Content-Security-Policy"])
        self.assertEqual(h["Cache-Control"],"no-store")
        self.assertEqual(h["X-Frame-Options"],"DENY")
        self.assertNotIn("Access-Control-Allow-Origin",h);self.assertNotIn(self.token.encode(),html)
        for path in ("/style.css","/backend-app.mjs"):
            self.assertEqual(self.call("GET",path,headers={})[0],200)
    def test_state_requires_bearer(self):
        code,value=self.api("GET","/api/state",headers=self.get_headers(auth=False))
        self.assertEqual((code,value["error"]),(401,"SESSION_REQUIRED"))
    def test_wrong_token(self):
        headers=self.get_headers();headers["Authorization"]="Bearer "+"x"*43
        self.assertEqual(self.api("GET","/api/state",headers=headers)[0],401)
    def test_state_real_initial_empty(self):
        code,v=self.api("GET","/api/state")
        self.assertEqual(code,200);self.assertEqual(v["instances"],[]);self.assertIsNone(v["profile"])
        self.assertFalse(v["launch_ready"])
    def test_get_fetch_metadata_origin(self):
        self.assertEqual(self.api("GET","/api/state",headers=self.get_headers(origin=False))[0],200)
        self.assertEqual(self.api("GET","/api/state",headers=self.get_headers(origin=False,fetch=False))[0],403)
    def test_draft_backend_persistence(self):
        body={"name":"Моя сборка","game_version":"26.3","loader":"fabric","loader_version":"0.20.1"}
        code,item=self.api("POST","/api/drafts",body)
        self.assertEqual(code,201);self.assertEqual(item["status"],"draft")
        self.assertFalse(item["launch_ready"]);self.assertEqual(self.api("GET","/api/state")[1]["instances"][0]["id"],item["id"])
        self.assertEqual(list((self.root/"instances").iterdir()),[])
    def test_local_profile_real(self):
        code,item=self.api("POST","/api/local-profile",{"nickname":"TestUser"})
        self.assertEqual(code,200);self.assertEqual(item["entitlement"],"unverified")
        self.assertEqual(self.api("GET","/api/state")[1]["profile"]["id"],item["id"])
        self.assertEqual(self.api("POST","/api/local-profile",{"nickname":"TestUser","entitlement":"owned"})[0],400)
    def test_import_picker_only_real_preview(self):
        code,result=self.api("POST","/api/import-preview",{})
        self.assertEqual(code,200);self.assertEqual(result["status"],"preview-only")
        self.assertNotIn("confirmation",result)
        self.assertEqual(result["summary"]["required_downloads"],1)
        self.assertEqual(result["archive_sha256"],hashlib.sha256(self.pack.read_bytes()).hexdigest())
        self.assertEqual(len(self.calls),1);self.assertEqual(list((self.root/"instances").iterdir()),[])
        self.assertEqual(len(list((self.root/"imports").glob("*.mrpack"))),1)
    def test_import_rejects_raw_http_path(self):
        code,_=self.api("POST","/api/import-preview",{"path":str(self.pack)})
        self.assertEqual(code,400);self.assertEqual(self.calls,[])
    def test_picker_cancel_and_unavailable(self):
        self.pick[0]=None
        self.assertEqual(self.api("POST","/api/import-preview",{})[1]["status"],"cancelled")
        self.pick[0]=loopback.PickerUnavailable()
        self.assertEqual(self.api("POST","/api/import-preview",{})[0],503)
        self.assertEqual(list((self.root/"imports").iterdir()),[])
    def test_no_install_or_launch_route(self):
        for path in ("/api/confirm","/api/install","/api/launch","/api/download"):
            self.assertEqual(self.api("POST",path,{})[0],404)
        self.assertEqual(list((self.root/"instances").iterdir()),[])
    def test_bad_host_and_origin(self):
        h=self.get_headers();h["Host"]="attacker.example"
        self.assertEqual(self.api("GET","/api/state",headers=h)[0],403)
        h=self.get_headers();h["Origin"]="http://evil.example"
        self.assertEqual(self.api("GET","/api/state",headers=h)[0],403)
        h=self.get_headers();h["Sec-Fetch-Site"]="cross-site"
        self.assertEqual(self.api("GET","/api/state",headers=h)[0],403)
    def test_mutation_requires_origin(self):
        h=self.get_headers(origin=False)
        self.assertEqual(self.api("POST","/api/local-profile",{"nickname":"TestUser"},h)[0],403)
    def test_duplicate_security_header(self):
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=6)
        try:
            conn.putrequest("GET","/api/state",skip_host=True)
            conn.putheader("Host",self.server.expected_host);conn.putheader("Host","evil.example")
            conn.putheader("Authorization","Bearer "+self.token);conn.putheader("Origin",self.origin)
            conn.endheaders()
            r=conn.getresponse();self.assertEqual(r.status,400);r.read()
        finally:conn.close()
    def test_malformed_json_duplicate_keys(self):
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=6)
        h=self.get_headers();h["Content-Type"]="application/json"
        try:
            conn.request("POST","/api/local-profile",body=b'{"nickname":"User1","nickname":"User2"}',headers=h)
            r=conn.getresponse();self.assertEqual(r.status,400);r.read()
        finally:conn.close()
    def test_body_and_type_bounds(self):
        h=self.get_headers();h["Content-Type"]="text/plain"
        self.assertEqual(self.api("POST","/api/local-profile",{"nickname":"TestUser"},h)[0],415)
        self.assertEqual(self.api("POST","/api/local-profile",{"nickname":"a"*9000})[0],413)
    def test_path_tricks_no_file_read(self):
        for path in ("/../backend.py","/api/state?token=x","/%2e%2e/backend.py"):
            self.assertIn(self.call("GET",path,headers={})[0],(400,404))
    def test_options_no_cors(self):
        status,h,_=self.call("OPTIONS","/api/state",headers=self.get_headers())
        self.assertEqual(status,405);self.assertNotIn("Access-Control-Allow-Origin",h)
    def test_session_expiry(self):
        self.time[0]+=61
        code,result=self.api("GET","/api/state")
        self.assertEqual((code,result["error"]),(401,"SESSION_EXPIRED"))
    def test_expiry_during_picker_no_snapshot(self):
        def delayed():
            self.time[0]+=61
            return self.pack
        self.pick[0]=delayed
        self.assertEqual(self.api("POST","/api/import-preview",{})[0],401)
        self.assertEqual(list((self.root/"imports").iterdir()),[])

if __name__=="__main__":
    unittest.main()
