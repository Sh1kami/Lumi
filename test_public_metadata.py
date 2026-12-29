import hashlib
import json
import unittest
from dataclasses import replace
from urllib.parse import urlsplit,parse_qs
from unittest.mock import patch

import public_metadata as pm
import metadata
import loader_metadata
from test_metadata import fixture as vanilla_fixture
from test_loader_metadata import fixture as loader_fixture

def raw(value):return json.dumps(value,separators=(",",":")).encode()
def reply(url,value,status=200,extra=()):
    data=raw(value)
    return pm.Response(url,status,(("Content-Type","application/json"),("Content-Length",str(len(data))),*extra),data)
def search_hit():
    return {"project_id":"Ab12Cd34","slug":"synthetic-mod","project_type":"mod","title":"Synthetic",
            "description":"Fixture","author":"Tester","downloads":123}
class Fake:
    def __init__(self,fn):self.fn=fn;self.calls=[]
    def fetch(self,url,*,timeout,max_bytes):
        self.calls.append((url,timeout,max_bytes))
        return self.fn(url)

class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.clock=[100.0]
        self.fake=Fake(lambda url:reply(url,{"hits":[search_hit()],"total_hits":1}))
        self.client=pm.PublicClient(self.fake,clock=lambda:self.clock[0])
    def test_search_real_parameters_and_sanitized_output(self):
        result=self.client.modrinth_search("sodium & shaders","mod","26.3","fabric",limit=10)
        self.assertEqual(result["items"][0]["id"],"Ab12Cd34")
        self.assertTrue(result["metadata_only"]);self.assertFalse(result["launch_ready"])
        parsed=urlsplit(self.fake.calls[0][0]);q=parse_qs(parsed.query)
        self.assertEqual(parsed.hostname,"api.modrinth.com")
        self.assertEqual(q["query"],["sodium & shaders"])
        self.assertEqual(json.loads(q["facets"][0]),[["project_type:mod"],["versions:26.3"],["categories:fabric"]])
        self.assertEqual(self.fake.calls[0][1:],(pm.TIMEOUT,pm.MAX_JSON))
    def test_bad_filters_denied_before_network(self):
        for args in ({"query":"x\n"}, {"query":"x"*101},{"project_type":"evil"},{"game_version":"../x"},
                     {"loader":"http://evil"},{"limit":100},{"offset":1001},{"sort":"bad"}):
            with self.subTest(args=args),self.assertRaises(pm.NetworkError):self.client.modrinth_search(**args)
        self.assertEqual(self.fake.calls,[])
    def test_no_unapproved_host_or_artifact(self):
        for url in ("https://evil.example/v2/search","http://api.modrinth.com/v2/search",
                    "https://api.modrinth.com.evil.example/v2/search","https://api.modrinth.com:443/v2/search",
                    "https://api.modrinth.com/v2/user/me","https://api.modrinth.com/v2/search?token=x",
                    "https://cdn.modrinth.com/data/game.jar","https://piston-data.mojang.com/v1/objects/x/client.jar",
                    "https://meta.fabricmc.net/v2/versions/loader/../0.1","https://api.modrinth.com/v2/search#fragment"):
            with self.subTest(url=url),self.assertRaises(pm.NetworkError):pm.validate_endpoint(url)
    def test_redirect_denied(self):
        self.fake.fn=lambda url:pm.Response("https://evil.example",200,(),b"{}")
        with self.assertRaisesRegex(pm.NetworkError,"REDIRECT_DENIED"):self.client.modrinth_search()
        self.fake.fn=lambda url:pm.Response(url,302,(),b"")
        with self.assertRaisesRegex(pm.NetworkError,"REDIRECT_DENIED"):self.client.modrinth_search()
    def test_content_type_encoding_and_length_bounds(self):
        for headers in ((("Content-Type","text/html"),),
                        (("Content-Type","application/json"),("Content-Encoding","gzip")),
                        (("Content-Type","application/json"),("Content-Length",str(pm.MAX_JSON+1))),
                        (("Content-Type","application/json"),("Content-Length","999")),
                        (("Content-Type","application/json"),("Content-Type","text/html"))):
            self.fake.fn=lambda url,h=headers:pm.Response(url,200,h,b"{}")
            with self.subTest(headers=headers),self.assertRaises(pm.NetworkError):self.client.modrinth_search()
    def test_duplicate_and_invalid_json_rejected_not_cached(self):
        for data in (b'{"hits":[],"hits":[]}',b'{"hits":[],"total_hits":NaN}',b'{"x":1e999}',b'broken'):
            self.fake.fn=lambda url,d=data:pm.Response(url,200,(("Content-Type","application/json"),),d)
            with self.subTest(data=data),self.assertRaises(pm.NetworkError):self.client.modrinth_search()
        self.assertEqual(len(self.client.cache),0)
    def test_cache_no_automatic_refresh(self):
        self.client.modrinth_search();self.client.modrinth_search()
        self.assertEqual(len(self.fake.calls),1)
        self.clock[0]+=61
        self.assertEqual(len(self.fake.calls),1)
        self.client.modrinth_search();self.assertEqual(len(self.fake.calls),2)
    def test_local_rate_limit(self):
        with patch.object(pm,"PER_HOST_PER_MINUTE",2):
            self.client.modrinth_search("a");self.client.modrinth_search("b")
            with self.assertRaisesRegex(pm.NetworkError,"RATE_LIMITED"):self.client.modrinth_search("c")
            self.assertEqual(len(self.fake.calls),2)
            self.clock[0]+=61;self.client.modrinth_search("c")
        self.assertEqual(len(self.fake.calls),3)
    def test_provider_429_cooldown_no_retry(self):
        self.fake.fn=lambda url:pm.Response(url,429,(("Retry-After","10"),),b"")
        with self.assertRaisesRegex(pm.NetworkError,"RATE_LIMITED"):self.client.modrinth_search()
        with self.assertRaisesRegex(pm.NetworkError,"RATE_LIMITED"):self.client.modrinth_search("other")
        self.assertEqual(len(self.fake.calls),1)
        self.clock[0]+=11;self.fake.fn=lambda url:reply(url,{"hits":[],"total_hits":0})
        self.client.modrinth_search("other");self.assertEqual(len(self.fake.calls),2)
    def test_timeout_no_cache(self):
        def fn(url):
            self.clock[0]+=pm.TIMEOUT+1
            return reply(url,{"hits":[],"total_hits":0})
        self.fake.fn=fn
        with self.assertRaisesRegex(pm.NetworkError,"REQUEST_TIMEOUT"):self.client.modrinth_search()
        self.assertEqual(len(self.client.cache),0)
    def test_cache_capacity(self):
        with patch.object(pm,"MAX_CACHE_ENTRIES",2):
            for q in ("a","b","c"):self.client.modrinth_search(q)
        self.assertEqual(len(self.client.cache),2)
    def test_response_links_not_returned_or_followed(self):
        hit=search_hit();hit["icon_url"]="https://evil.example/spy";hit["description"]="<script>not HTML</script>"
        self.fake.fn=lambda url:reply(url,{"hits":[hit],"total_hits":1})
        item=self.client.modrinth_search()["items"][0]
        self.assertNotIn("icon_url",item);self.assertEqual(len(self.fake.calls),1)
    def test_project_identity_and_license(self):
        self.fake.fn=lambda url:reply(url,{"id":"Ab12Cd34","slug":"synthetic-mod","title":"Synthetic",
           "description":"Test","project_type":"mod","license":{"id":"MIT","url":"https://evil.example"}})
        got=self.client.modrinth_project("synthetic-mod")
        self.assertEqual(got["license"],"MIT");self.assertFalse(got["launch_ready"])
        with self.assertRaises(pm.NetworkError):self.client.modrinth_project("different")
    def test_versions_filter_and_no_file_url(self):
        row={"project_id":"Ab12Cd34","id":"Ef56Gh78","name":"Synthetic","version_number":"1.0",
             "version_type":"release","game_versions":["26.3"],"loaders":["fabric"],
             "files":[{"size":17,"url":"https://evil.example/game.jar"}]}
        self.fake.fn=lambda url:reply(url,[row])
        result=self.client.modrinth_versions("Ab12Cd34",game_version="26.3",loader="fabric")
        self.assertEqual(result["versions"][0]["declared_total_bytes"],17)
        self.assertNotIn("url",result["versions"][0])
        self.assertEqual(len(self.fake.calls),1)
        with self.assertRaises(pm.NetworkError):self.client.modrinth_versions("Ab12Cd34",game_version="26.2")
    def test_minecraft_manifest_and_exact_version_sha(self):
        version=raw(vanilla_fixture());digest=hashlib.sha1(version).hexdigest()
        ref="https://piston-meta.mojang.com/v1/packages/"+digest+"/26.3.json"
        index={"versions":[{"id":"26.3","type":"release","sha1":digest,"url":ref}]}
        self.fake.fn=lambda url:reply(url,index) if url==metadata.VERSION_MANIFEST else pm.Response(url,200,(("Content-Type","application/json"),),version)
        versions=self.client.minecraft_versions()
        self.assertEqual(versions["versions"],[{"id":"26.3","type":"release"}])
        plan=self.client.minecraft_version("26.3")
        self.assertEqual(plan.java.major,25);self.assertFalse(plan.launch_ready)
        self.assertEqual(len(self.fake.calls),2)
    def test_minecraft_untrusted_version_url_refused(self):
        index={"versions":[{"id":"26.3","type":"release","sha1":"a"*40,"url":"https://evil.example/file"}]}
        self.fake.fn=lambda url:reply(url,index)
        with self.assertRaises(metadata.MetadataError):self.client.minecraft_version("26.3")
        self.assertEqual(len(self.fake.calls),1)
    def test_loader_pair_and_profile_only(self):
        req,pair,profile,_=loader_fixture()
        version=raw(vanilla_fixture());d=hashlib.sha1(version).hexdigest()
        ref="https://piston-meta.mojang.com/v1/packages/"+d+"/26.3.json"
        index={"versions":[{"id":"26.3","type":"release","sha1":d,"url":ref}]}
        responses={metadata.VERSION_MANIFEST:raw(index),ref:version,req.pair_url:raw(pair),req.profile_url:raw(profile)}
        self.fake.fn=lambda url:pm.Response(url,200,(("Content-Type","application/json"),),responses[url])
        got=self.client.loader_version("fabric","26.3","0.20.1")
        self.assertEqual(got.loader,"0.20.1");self.assertFalse(got.launch_ready)
        self.assertEqual(set(x[0] for x in self.fake.calls),set(responses))
    def test_loader_plus_is_url_encoded(self):
        req=loader_metadata.request("fabric","1.14","0.4.8+build.155")
        self.assertEqual(pm.validate_endpoint(req.pair_url),"meta.fabricmc.net")

if __name__=="__main__":unittest.main()
