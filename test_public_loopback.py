import http.client
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import unittest

import backend
import loopback
import public_metadata as pm
from test_public_metadata import Fake,reply,search_hit

@unittest.skipUnless(os.name=="posix" and os.sys.platform.startswith("linux"),"Linux loopback prototype")
class PublicLoopbackTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"private";self.root.mkdir(mode=0o700)
        self.fake=Fake(lambda url:reply(url,{"hits":[search_hit()],"total_hits":1}))
        self.public=pm.PublicClient(self.fake)
        ready=queue.Queue()
        def serve():
            try:
                with backend.Backend(self.root) as app,loopback.LocalServer(app,picker=lambda:None,public_client=self.public) as server:
                    ready.put(server);server.serve_forever(poll_interval=.05)
            except BaseException as e:ready.put(e)
        self.thread=threading.Thread(target=serve,daemon=True);self.thread.start()
        value=ready.get(timeout=10)
        if isinstance(value,BaseException):raise value
        self.server=value;self.port=value.server_port
        self.headers={"Origin":value.origin,"Sec-Fetch-Site":"same-origin","Authorization":"Bearer "+value.bootstrap_url.split("#session=")[1],
                      "Content-Type":"application/json"}
        self.addCleanup(self.stop)
    def stop(self):
        self.server.shutdown();self.thread.join(5);self.assertFalse(self.thread.is_alive())
    def call(self,path,body=None,method="POST",headers=None):
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=10)
        try:
            c.request(method,path,body=json.dumps(body).encode() if body is not None else None,
                      headers=self.headers if headers is None else headers)
            r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()
    def test_no_background_network_and_explicit_search(self):
        self.assertEqual(self.call("/api/state",method="GET")[1]["public_metadata_enabled"],True)
        self.assertEqual(self.fake.calls,[])
        filters={"query":"test","project_type":"mod","game_version":"26.3","loader":"fabric"}
        status,value=self.call("/api/catalog-search",filters)
        self.assertEqual(status,200);self.assertEqual(value["items"][0]["title"],"Synthetic")
        self.assertFalse(value["launch_ready"]);self.assertEqual(len(self.fake.calls),1)
    def test_disabled_public_metadata_no_request(self):
        self.server.public_client=None
        status,value=self.call("/api/catalog-search",{"query":"","project_type":"mod","game_version":None,"loader":None})
        self.assertEqual((status,value["error"]),(503,"PUBLIC_METADATA_DISABLED"))
        self.assertEqual(self.fake.calls,[])
    def test_catalog_requires_same_origin_and_token(self):
        filters={"query":"test","project_type":"mod","game_version":None,"loader":None}
        headers=dict(self.headers);headers.pop("Authorization")
        self.assertEqual(self.call("/api/catalog-search",filters,headers=headers)[0],401)
        headers=dict(self.headers);headers["Origin"]="https://evil.example"
        self.assertEqual(self.call("/api/catalog-search",filters,headers=headers)[0],403)
        self.assertEqual(self.fake.calls,[])
    def test_reject_url_field_and_missing_filters(self):
        for values in ({"url":"https://evil.example"}, {"query":"x"}, {"query":"x","project_type":"mod","game_version":None,"loader":None,"url":"https://evil.example"}):
            self.assertEqual(self.call("/api/catalog-search",values)[0],400)
        self.assertEqual(self.fake.calls,[])
    def test_official_version_list_explicit(self):
        self.fake.fn=lambda url:reply(url,{"versions":[{"id":"26.3","type":"release"}]})
        status,value=self.call("/api/minecraft-versions",{})
        self.assertEqual(status,200);self.assertEqual(value["versions"],[{"id":"26.3","type":"release"}])
        self.assertEqual(len(self.fake.calls),1)
    def test_provider_rate_limit_typed(self):
        self.fake.fn=lambda url:pm.Response(url,429,(("Retry-After","60"),),b"")
        status,value=self.call("/api/catalog-search",{"query":"test","project_type":"mod","game_version":None,"loader":None})
        self.assertEqual((status,value["error"]),(429,"RATE_LIMITED"))
    def test_no_launch_download_route(self):
        for route in ("/api/download","/api/install","/api/launch"):
            self.assertEqual(self.call(route,{})[0],404)
        self.assertEqual(self.fake.calls,[])
if __name__=="__main__":unittest.main()
