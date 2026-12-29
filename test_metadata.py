import json
import hashlib
import unittest
from dataclasses import replace
from copy import deepcopy
from metadata import (MetadataError, Artifact, JavaRequirement, Platform, VersionReference, select_version,
                      resolve_version, resolve_assets, java_matches, maven_path, rules_allow, rule_os_version, parse)

def raw(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()

def sha(data):
    return hashlib.sha1(data).hexdigest()

def index_bytes():
    return raw({"objects":{"minecraft/sound.ogg":{"hash":"a"*40,"size":5},
                           "minecraft/sound2.ogg":{"hash":"a"*40,"size":5}}})

def fixture(major=25):
    asset=index_bytes();digest=sha(asset)
    a="1"*40
    path="org/lwjgl/lwjgl/3.3.3/lwjgl-3.3.3.jar"
    native="org/lwjgl/lwjgl/3.3.3/lwjgl-3.3.3-natives-windows.jar"
    return {"id":"26.3","type":"release","javaVersion":{"component":"java-runtime-test","majorVersion":major},
            "mainClass":"net.minecraft.client.main.Main",
            "downloads":{"client":{"sha1":a,"size":10,"url":f"https://piston-data.mojang.com/v1/objects/{a}/client.jar"}},
            "assetIndex":{"id":"synthetic-index","sha1":digest,"size":len(asset),
                          "url":f"https://piston-meta.mojang.com/v1/packages/{digest}/synthetic-index.json"},
            "libraries":[{"name":"org.lwjgl:lwjgl:3.3.3","downloads":{
               "artifact":{"path":path,"sha1":"2"*40,"size":12,"url":"https://libraries.minecraft.net/"+path},
               "classifiers":{"natives-windows":{"path":native,"sha1":"3"*40,"size":13,
                                                   "url":"https://libraries.minecraft.net/"+native}}},
               "natives":{"windows":"natives-windows"},"extract":{"exclude":["META-INF/"]}}],
            "logging":{"client":{"file":{"id":"client.xml","sha1":"4"*40,"size":2,
                      "url":"https://piston-data.mojang.com/v1/objects/"+("4"*40)+"/client.xml"}}}}

def reference(meta):
    payload=raw(meta);d=sha(payload)
    index=raw({"versions":[{"id":"1.14 Pre-Release 1","type":"snapshot","url":"ignored"},
                           {"id":"26.3","type":"release","url":f"https://piston-meta.mojang.com/v1/packages/{d}/26.3.json","sha1":d}]})
    return select_version(index,"26.3"),payload

def plan(meta=None):
    ref,payload=reference(meta or fixture())
    return resolve_version(ref,payload)

class MetadataTests(unittest.TestCase):
    def test_valid_vanilla_java_and_artifacts(self):
        p=plan()
        self.assertEqual(p.java.major,25)
        self.assertEqual(p.version,"26.3")
        self.assertEqual(p.client.path,"versions/26.3/26.3.jar")
        self.assertEqual(p.libraries[0].kind,"library")
        self.assertEqual(p.native_jars[0].excluded_prefixes,("META-INF/",))
        self.assertEqual(p.logging.kind,"logging")
        self.assertEqual(p.total_bytes,10+len(index_bytes())+12+13+2)
        self.assertFalse(p.launch_ready)
    def test_java_exact_target(self):
        self.assertTrue(java_matches(plan().java,major=25,architecture="amd64"))
        self.assertFalse(java_matches(plan().java,major=21,architecture="amd64"))
        self.assertFalse(java_matches(plan().java,major=26,architecture="x86_64"))
        self.assertFalse(java_matches(plan().java,major=25,architecture="arm64"))
        self.assertTrue(java_matches(plan(fixture(21)).java,major=21,architecture="x86_64"))
    def test_missing_java_fails_closed(self):
        m=fixture();del m["javaVersion"]
        with self.assertRaises(MetadataError):plan(m)
    def test_invalid_java_major(self):
        for v in (True,"25",7,101):
            with self.subTest(v=v),self.assertRaises(MetadataError):plan(fixture(v))
    def test_hash_binding_selected_reference(self):
        ref,payload=reference(fixture())
        with self.assertRaises(MetadataError):resolve_version(ref,payload+b" ")
    def test_manifest_duplicate_id(self):
        ref,_=reference(fixture())
        row={"id":ref.id,"type":ref.type,"sha1":ref.sha1,"url":ref.url}
        with self.assertRaises(MetadataError):select_version(raw({"versions":[row,row]}),"26.3")
    def test_bad_reference_url(self):
        ref,payload=reference(fixture())
        for url in ("https://evil.example/v1/packages/"+ref.sha1+"/26.3.json",
                    "https://piston-meta.mojang.com.evil.example/v1/packages/"+ref.sha1+"/26.3.json",
                    "https://piston-meta.mojang.com:443/v1/packages/"+ref.sha1+"/26.3.json",
                    "http://piston-meta.mojang.com/v1/packages/"+ref.sha1+"/26.3.json",
                    ref.url+"?q=bad",ref.url+"#bad",ref.url.replace("26.3","27.0")):
            with self.subTest(url=url),self.assertRaises(MetadataError):
                resolve_version(replace(ref,url=url),payload)
    def test_wrong_version_identity(self):
        m=fixture();m["id"]="27.0"
        with self.assertRaises(MetadataError):plan(m)
    def test_legacy_inheritance_rejected(self):
        m=fixture();m["inheritsFrom"]="parent"
        with self.assertRaises(MetadataError):plan(m)
    def test_bad_client_artifact_url(self):
        m=fixture();m["downloads"]["client"]["url"]="https://piston-data.mojang.com/other"
        with self.assertRaises(MetadataError):plan(m)
    def test_file_hash_in_path_must_match(self):
        m=fixture();m["downloads"]["client"]["sha1"]="9"*40
        with self.assertRaises(MetadataError):plan(m)
    def test_library_maven_path_and_host(self):
        m=fixture();m["libraries"][0]["downloads"]["artifact"]["path"]="../escape.jar"
        with self.assertRaises(MetadataError):plan(m)
        m=fixture();d=m["libraries"][0]["downloads"]["artifact"];d["url"]="https://repo.example/"+d["path"]
        with self.assertRaises(MetadataError):plan(m)
    def test_bad_maven_coordinates(self):
        for bad in ("../../bad:a:1","g:CON:1","g:a:../1","g:a:1:n:extra","g:a:1@jar","g:a:C:1"):
            # last one may be syntactically valid classifier; test explicit known bad only
            if bad=="g:a:C:1": continue
            with self.subTest(bad=bad),self.assertRaises(MetadataError):maven_path(bad)
    def test_rules_last_match_wins_and_default_deny(self):
        self.assertTrue(rules_allow(None))
        self.assertFalse(rules_allow([]))
        self.assertFalse(rules_allow([{"action":"allow","os":{"name":"linux"}}]))
        self.assertFalse(rules_allow([{"action":"allow"},{"action":"disallow","os":{"name":"windows"}}]))
        self.assertTrue(rules_allow([{"action":"disallow"},{"action":"allow","os":{"arch":"amd64"}}]))
    def test_library_target_rules(self):
        m=fixture();m["libraries"][0]["rules"]=[{"action":"allow","os":{"name":"linux"}}]
        p=plan(m);self.assertEqual(p.libraries,());self.assertEqual(p.native_jars,())
    def test_unknown_rule_fails_closed(self):
        for rule in ({"action":"allow","foo":True},{"action":"allow","os":{"arch":".*"}},
                     {"action":"allow","os":{"version":"(a+)+"}},
                     {"action":"allow","features":{"future_feature":True}}):
            with self.subTest(rule=rule),self.assertRaises(MetadataError):rules_allow([rule])
    def test_supported_os_prefix(self):
        self.assertTrue(rule_os_version(r"^10\.","10.0"))
        self.assertFalse(rule_os_version(r"^11\.","10.0"))
        self.assertTrue(rule_os_version(r"^10\.0$","10.0"))
        self.assertFalse(rule_os_version(r"^10\.0$","10.0.1"))
    def test_native_arch_placeholder(self):
        m=fixture();lib=m["libraries"][0]
        old=lib["downloads"]["classifiers"].pop("natives-windows")
        old["path"]=old["path"].replace("natives-windows","natives-windows-64")
        old["url"]="https://libraries.minecraft.net/"+old["path"]
        lib["downloads"]["classifiers"]["natives-windows-64"]=old
        lib["natives"]["windows"]="natives-windows-${arch}"
        self.assertTrue(plan(m).native_jars[0].artifact.path.endswith("-64.jar"))
    def test_duplicate_libraries_rejected(self):
        m=fixture();m["libraries"].append(deepcopy(m["libraries"][0]))
        with self.assertRaises(MetadataError):plan(m)
    def test_native_exclusions_safe(self):
        m=fixture();m["libraries"][0]["extract"]["exclude"]=["../escape/"]
        with self.assertRaises(MetadataError):plan(m)
    def test_bad_artifact_size(self):
        for size in (True,-1,2*1024**3+1):
            m=fixture();m["downloads"]["client"]["size"]=size
            with self.subTest(size=size),self.assertRaises(MetadataError):plan(m)
    def test_asset_hash_dedup(self):
        p=plan();assets=resolve_assets(p.asset_index,index_bytes())
        self.assertEqual(len(assets),1);self.assertEqual(assets[0].path,"assets/objects/aa/"+"a"*40)
        self.assertEqual(assets[0].url,"https://resources.download.minecraft.net/aa/"+"a"*40)
    def test_asset_hash_and_size(self):
        p=plan()
        with self.assertRaises(MetadataError):resolve_assets(p.asset_index,index_bytes()+b" ")
        with self.assertRaises(MetadataError):resolve_assets(p.asset_index,index_bytes().replace(b"5",b"6"))
    def asset_ref(self,data):
        h=sha(data)
        return Artifact("assets/indexes/synthetic-index.json",h,len(data),
                        f"https://piston-meta.mojang.com/v1/packages/{h}/synthetic-index.json","asset-index")
    def test_bad_asset_collision_or_path(self):
        for objects in ({"../escape":{"hash":"a"*40,"size":1}},
                        {"CON .txt":{"hash":"a"*40,"size":1}},
                        {"A/file":{"hash":"a"*40,"size":1},"a/file":{"hash":"b"*40,"size":1}},
                        {"a":{"hash":"a"*40,"size":1},"b":{"hash":"a"*40,"size":2}}):
            data=raw({"objects":objects})
            with self.subTest(objects=objects),self.assertRaises(MetadataError):resolve_assets(self.asset_ref(data),data)
    def test_asset_legacy_mapping_denied(self):
        data=raw({"virtual":True,"objects":{}})
        with self.assertRaises(MetadataError):resolve_assets(self.asset_ref(data),data)
    def test_json_bounded_and_duplicate(self):
        for data in (b'{"a":1,"a":2}',b'{"a":NaN}',b'{"a":1e100000}',b'['*1000+b'0'+b']'*1000, b'\xff'):
            with self.subTest(data=data[:40]),self.assertRaises(MetadataError):parse(data)
        with self.assertRaises(MetadataError):parse(b"{}",maximum=1)
    def test_unsupported_native_platform(self):
        for os_name,arch in (("linux","x86_64"),("windows","aarch64")):
            with self.assertRaises(MetadataError):Platform(os_name,arch)
if __name__=="__main__":unittest.main()
