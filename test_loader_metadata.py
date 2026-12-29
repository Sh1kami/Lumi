import hashlib
import json
import unittest
from dataclasses import replace
from copy import deepcopy
from metadata import MetadataError
from test_metadata import plan as vanilla_plan
from loader_metadata import (request, resolve, Response, accept_sha256_sidecar, FABRIC_MAVEN, QUILT_MAVEN,
                             MOJANG_MAVEN, mapping_optional)

def raw(value):
    return json.dumps(value,separators=(",",":")).encode()

def fixture(provider="fabric",game="26.3",loader="0.20.1",mapping=False):
    req=request(provider,game,loader)
    if provider=="fabric":
        prefix="net.fabricmc:fabric-loader:";repo=FABRIC_MAVEN;clazz="net.fabricmc.loader.impl.launch.knot.KnotClient"
        mapping_type="intermediary";mapping_coordinate="net.fabricmc:intermediary:"+game
    else:
        prefix="org.quiltmc:quilt-loader:";repo=QUILT_MAVEN;clazz="org.quiltmc.loader.impl.launch.knot.KnotClient"
        mapping_type="hashed";mapping_coordinate="org.quiltmc:hashed:"+game
    common={"name":"org.ow2.asm:asm:9.9","url":repo,"sha256":"a"*64,"size":12}
    client={"name":"org.example:client-only:1.0","url":repo,"sha512":"b"*128,"size":3}
    server={"name":"org.example:server-only:1.0","url":repo}
    core={"version":loader,"maven":prefix+loader,"stable":True,"sha1":"c"*40}
    if provider=="quilt":
        del core["stable"]
    pair={"loader":core,"launcherMeta":{"version":1,"mainClass":{"client":clazz,"server":"unused"},
          "libraries":{"common":[common],"client":[client],"server":[server]}}}
    profile={"id":provider+"-loader-"+loader+"-"+game,"inheritsFrom":game,"mainClass":clazz,
             "arguments":{"jvm":["-Dsynthetic.only=true"],"game":[]},
             "libraries":[deepcopy(common),deepcopy(client),{"name":prefix+loader,"url":repo,
                           "sha1":"c"*40,"sha256":"d"*64,"size":100}]}
    if mapping:
        pair[mapping_type]={"maven":mapping_coordinate,"version":game}
        profile["libraries"].append({"name":mapping_coordinate,"url":repo,
                                    "sha256":"e"*64,"size":10})
    return req,pair,profile,replace(vanilla_plan(),version=game)

def run(req,pair,profile,base,**options):
    return resolve(req,Response(req.pair_url,raw(pair)),Response(req.profile_url,raw(profile)),base,**options)

class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.req,self.pair,self.profile,self.base=fixture()
    def get(self,**options):
        return run(self.req,self.pair,self.profile,self.base,**options)
    def test_fabric_26_3_no_mapping(self):
        p=self.get()
        self.assertEqual(p.provider,"fabric")
        self.assertEqual(p.game,"26.3")
        self.assertEqual(p.loader,"0.20.1")
        self.assertEqual(p.java.major,25)
        self.assertEqual(len(p.artifacts),3)
        self.assertTrue(all(a.status=="expected-digests-and-size" for a in p.artifacts))
        self.assertTrue(p.unresolved_arguments)
        self.assertFalse(p.launch_ready)
        self.assertNotIn("server-only"," ".join(a.coordinate for a in p.artifacts))
    def test_old_fabric_mapping_included(self):
        p=run(*fixture(game="1.20.1",loader="0.16.10",mapping=True))
        self.assertEqual(len(p.artifacts),4)
        self.assertTrue(any(a.coordinate=="net.fabricmc:intermediary:1.20.1" for a in p.artifacts))
    def test_old_fabric_mapping_missing(self):
        with self.assertRaises(MetadataError):run(*fixture(game="1.20.1",loader="0.16.10",mapping=False))
    def test_modern_dummy_mapping_not_fabricated(self):
        self.pair["intermediary"]={"version":"0.0.0","maven":"net.fabricmc:intermediary:0.0.0"}
        p=self.get()
        self.assertEqual(len(p.artifacts),3)
        self.assertFalse(any("intermediary" in a.coordinate for a in p.artifacts))
    def test_quilt_hashed_and_stability_unknown(self):
        p=run(*fixture("quilt","1.20.1","0.28.1",True))
        self.assertEqual(p.stable,None)
        self.assertEqual(p.provider,"quilt")
        self.assertTrue(any(a.coordinate=="org.quiltmc:hashed:1.20.1" for a in p.artifacts))
    def test_quilt_missing_mapping_not_invented(self):
        with self.assertRaises(MetadataError):run(*fixture("quilt","1.20.1","0.28.1",False))
    def test_wrong_pair_source(self):
        with self.assertRaises(MetadataError):
            resolve(self.req,Response("https://evil.example",raw(self.pair)),
                    Response(self.req.profile_url,raw(self.profile)),self.base)
    def test_wrong_response_pin(self):
        with self.assertRaises(MetadataError):
            resolve(self.req,Response(self.req.pair_url,raw(self.pair),"0"*64),
                    Response(self.req.profile_url,raw(self.profile)),self.base)
    def test_endpoint_encoding_and_input(self):
        req=request("fabric","1.14","0.4.8+build.155")
        self.assertTrue(req.profile_url.endswith("0.4.8%2Bbuild.155/profile/json"))
        for args in (("forge","1.20","1"),("fabric","../outside","1"),
                     ("fabric","26.3","https://evil.example"),("fabric","26.3","..")):
            with self.subTest(args=args),self.assertRaises(MetadataError):request(*args)
    def test_wrong_loader_version(self):
        self.pair["loader"]["version"]="0.1.0"
        with self.assertRaises(MetadataError):self.get()
    def test_wrong_mapping_provider(self):
        self.pair["hashed"]={"version":"26.3","maven":"org.quiltmc:hashed:26.3"}
        with self.assertRaises(MetadataError):self.get()
    def test_unstable_requires_explicit_selection(self):
        self.pair["loader"]["stable"]=False
        with self.assertRaises(MetadataError):self.get()
        self.assertFalse(self.get(allow_unstable=True).stable)
    def test_wrong_profile_identity_or_parent(self):
        for key,value in (("inheritsFrom","26.2"),("id","unrelated")):
            p=deepcopy(self.profile);p[key]=value
            with self.subTest(key=key),self.assertRaises(MetadataError):run(self.req,self.pair,p,self.base)
    def test_malicious_or_server_main_class(self):
        for classname in ("java.lang.Runtime","net.fabricmc.loader.impl.launch.knot.KnotServer"):
            self.pair["launcherMeta"]["mainClass"]["client"]=classname
            self.profile["mainClass"]=classname
            with self.subTest(classname=classname),self.assertRaises(MetadataError):self.get()
    def test_profile_cannot_override_java_or_downloads(self):
        for key,val in (("javaVersion",{"majorVersion":1}),("downloads",{}),("minecraftArguments","x"),("jar","other")):
            p=deepcopy(self.profile);p[key]=val
            with self.subTest(key=key),self.assertRaises(MetadataError):run(self.req,self.pair,p,self.base)
    def test_repository_not_approved(self):
        for repository in ("https://maven.fabricmc.net.evil.example/","http://maven.fabricmc.net/",
                           "https://maven.fabricmc.net/elsewhere/","https://maven.fabricmc.net/?api=x"):
            self.profile["libraries"][0]["url"]=repository
            with self.subTest(repository=repository),self.assertRaises(MetadataError):self.get()
    def test_repository_pair_profile_mismatch(self):
        self.profile["libraries"][0]["url"]=MOJANG_MAVEN
        with self.assertRaises(MetadataError):self.get()
    def test_profile_added_or_missing_library(self):
        p=deepcopy(self.profile);p["libraries"].pop(0)
        with self.assertRaises(MetadataError):run(self.req,self.pair,p,self.base)
        p=deepcopy(self.profile);p["libraries"].append({"name":"org.inject:evil:1","url":FABRIC_MAVEN})
        with self.assertRaises(MetadataError):run(self.req,self.pair,p,self.base)
    def test_duplicate_profile_library(self):
        self.profile["libraries"].append(deepcopy(self.profile["libraries"][0]))
        with self.assertRaises(MetadataError):self.get()
    def test_hash_or_size_conflict(self):
        for key,value in (("sha256","0"*64),("size",99)):
            p=deepcopy(self.profile);p["libraries"][0][key]=value
            with self.subTest(key=key),self.assertRaises(MetadataError):run(self.req,self.pair,p,self.base)
    def test_missing_evidence_never_claimed_complete(self):
        for listing in (self.pair["launcherMeta"]["libraries"]["common"],self.profile["libraries"]):
            listing[0].pop("sha256",None);listing[0].pop("size",None)
        p=self.get()
        a=p.artifacts[0]
        self.assertIsNone(a.size)
        self.assertEqual(a.hashes,())
        self.assertEqual(a.status,"verification-metadata-incomplete")
        self.assertEqual(a.checksum_url,a.url+".sha256")
    def test_sidecar_binds_exact_url_and_hash_hex(self):
        for listing in (self.pair["launcherMeta"]["libraries"]["common"],self.profile["libraries"]):
            listing[0].pop("sha256",None)
        a=self.get().artifacts[0]
        self.assertEqual(a.status,"verification-metadata-incomplete")
        got=accept_sha256_sidecar(a,Response(a.checksum_url,("f"*64+"\n").encode()))
        self.assertEqual(dict(got.hashes)["sha256"],"f"*64)
        self.assertEqual(got.status,"expected-digests-and-size")
        self.assertEqual(a.hashes,())
    def test_bad_sidecar_or_conflict(self):
        a=self.get().artifacts[0]
        for response in (Response("https://evil.example/hash",b"a"*64),
                         Response(a.checksum_url,b"x"*64),
                         Response(a.checksum_url,b"f"*64),
                         Response(a.checksum_url,b"a"*64+b" wrong.jar"),
                         Response(a.checksum_url,b"a"*513)):
            with self.subTest(response=response),self.assertRaises(MetadataError):accept_sha256_sidecar(a,response)
    def test_sidecar_hash_does_not_invent_size(self):
        for listing in (self.pair["launcherMeta"]["libraries"]["common"],self.profile["libraries"]):
            listing[0].pop("size",None);listing[0].pop("sha256",None)
        a=self.get().artifacts[0]
        got=accept_sha256_sidecar(a,Response(a.checksum_url,b"f"*64))
        self.assertIsNone(got.size);self.assertEqual(got.status,"verification-metadata-incomplete")
    def test_classpath_conflict_reported_not_merged(self):
        row={"name":"org.lwjgl:lwjgl:3.3.4","url":FABRIC_MAVEN,"size":2,"sha256":"a"*64}
        self.pair["launcherMeta"]["libraries"]["common"].append(row)
        self.profile["libraries"].append(deepcopy(row))
        p=self.get()
        self.assertTrue(any("version-conflict:org/lwjgl/lwjgl"==x for x in p.classpath_conflicts))
        self.assertFalse(p.launch_ready)
    def test_wrong_vanilla_base(self):
        with self.assertRaises(MetadataError):
            run(self.req,self.pair,self.profile,replace(self.base,version="26.2"))
    def test_malformed_libraries_or_launcher_meta(self):
        for change in ("bad_version","bad_side","bad_coordinate","exe_directive"):
            req,pair,profile,base=fixture()
            if change=="bad_version":pair["launcherMeta"]["version"]=True
            elif change=="bad_side":pair["launcherMeta"]["libraries"]["both"]=[]
            elif change=="bad_coordinate":
                pair["launcherMeta"]["libraries"]["common"][0]["name"]="../evil:a:1"
            else:profile["libraries"][0]["downloads"]={"url":"https://evil.example"}
            with self.subTest(change=change),self.assertRaises(MetadataError):run(req,pair,profile,base)
    def test_json_duplicate_keys_rejected(self):
        with self.assertRaises(MetadataError):
            resolve(self.req,Response(self.req.pair_url,b'{"loader":{},"loader":{}}'),
                    Response(self.req.profile_url,raw(self.profile)),self.base)

if __name__=="__main__":
    unittest.main()
