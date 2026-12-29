import hashlib
import io
import json
import unittest
import zipfile

import planner
import staging
import windows_staging_plan as w

def entry(path,selected="required"):
    data=b"synthetic"
    return {"path":path,"fileSize":len(data),"hashes":{"sha512":hashlib.sha512(data).hexdigest(),"sha1":hashlib.sha1(data).hexdigest()},
            "downloads":["https://cdn.modrinth.com/data/AbCd1234/versions/V1234abc/test.jar"],
            "env":{"client":selected,"server":"unsupported"}}

def pack(files=(),overrides=()):
    source=io.BytesIO()
    with zipfile.ZipFile(source,"w") as z:
        z.writestr("modrinth.index.json",json.dumps({"formatVersion":1,"game":"minecraft","name":"Synthetic","versionId":"1","dependencies":{"minecraft":"26.3"},"files":list(files)}))
        for path,data in overrides:z.writestr(path,data)
    return source,hashlib.sha256(source.getvalue()).hexdigest()

class WindowsPlanTests(unittest.TestCase):
    def test_preflight_exact_overlay_order(self):
        p,d=pack([entry("config/a.txt")],[("overrides/config/a.txt",b"old"),("client-overrides/config/a.txt",b"new")])
        result=w.plan(p,d)
        self.assertEqual([x["layer"] for x in result["operations"]],["cache","overrides","client-overrides"])
        self.assertEqual([x["replaced_layer"] for x in result["operations"]],[None,"cache","overrides"])
        self.assertEqual(result["final_paths"],["config/a.txt"])
        self.assertFalse(result["native_staging_ready"]);self.assertFalse(result["launch_ready"])
        self.assertEqual(w.plan(p,d)["fingerprint"],result["fingerprint"])
    def test_optional_only_if_selected(self):
        p,d=pack([entry("mods/a.jar"),entry("mods/b.jar","optional"),entry("mods/server.jar","unsupported")])
        self.assertEqual(w.plan(p,d)["final_paths"],["mods/a.jar"])
        self.assertEqual(w.plan(p,d,["mods/b.jar"])["final_paths"],["mods/a.jar","mods/b.jar"])
        with self.assertRaises(w.WindowsPlanError):w.plan(p,d,["mods/server.jar"])
    def test_nested_dir_case_conflict(self):
        p,d=pack([entry("Mods/a.jar"),entry("mods/b.jar")])
        planner.inspect(p)
        with self.assertRaisesRegex(w.WindowsPlanError,"DIRECTORY_CASE_COLLISION"):w.plan(p,d)
    def test_cross_layer_dir_case_conflict(self):
        p,d=pack([entry("config/a.txt")],[("overrides/Config/b.txt",b"x")])
        with self.assertRaisesRegex(w.WindowsPlanError,"DIRECTORY_CASE_COLLISION"):w.plan(p,d)
    def test_namespace_conflicts(self):
        for p,q in (("a","a/b"),("a/b","a"),("A","a")):
            ns=w.Namespace();ns.add(p,"cache",1)
            with self.assertRaises(w.WindowsPlanError):ns.add(q,"overrides",1)
    def test_same_layer_duplicate(self):
        ns=w.Namespace();ns.add("a","cache",1)
        with self.assertRaises(w.WindowsPlanError):ns.add("a","cache",1)
    def test_device_aliases(self):
        for path in ("mods/CON.txt","mods/COM0","mods/LPT0","mods/COM¹.txt","mods/CONOUT$"):
            with self.subTest(path=path),self.assertRaises((w.WindowsPlanError,planner.InvalidPack,staging.InstallError)):w.windows_parts(path)
    def test_ads_and_traversal(self):
        for path in ("../x","/root","mods/../x","C:/x","mods/a:stream","mods/a\\b","mods/a."):
            with self.subTest(path=path),self.assertRaises((w.WindowsPlanError,planner.InvalidPack,staging.InstallError)):w.windows_parts(path)
    def test_shortalias_unicode_control_and_internal(self):
        for path in ("mods/FOO~1.jar","mods/мод.jar","mods/a\x7f.jar","mods/.lumi-download-x"):
            with self.subTest(path=path),self.assertRaises((w.WindowsPlanError,planner.InvalidPack,staging.InstallError)):w.windows_parts(path)
    def test_depth_bound(self):
        with self.assertRaisesRegex(w.WindowsPlanError,"DEPTH"):w.windows_parts("/".join(["a"]*33))
    def test_archive_digest_mismatch(self):
        p,d=pack([entry("a")])
        with self.assertRaisesRegex(w.WindowsPlanError,"ARCHIVE_CHANGED"):w.plan(p,"0"*64)
    def test_reparse_attribute(self):
        info=zipfile.ZipInfo("overrides/mods/a.jar");info.create_system=0;info.external_attr=0x400
        p,d=pack([],[(info,b"x")])
        with self.assertRaisesRegex(w.WindowsPlanError,"REPARSE"):w.plan(p,d)
    def test_hashes_and_overlay_evidence(self):
        p,d=pack([entry("a")],[("overrides/b",b"x")])
        a,b=w.plan(p,d)["operations"]
        self.assertEqual(a["sha512"],entry("a")["hashes"]["sha512"])
        self.assertIsNone(b["sha512"])
    def test_all_manifest_paths_are_distinct_from_native_readiness(self):
        p,d=pack()
        self.assertEqual(w.plan(p,d)["status"],"namespace-preflight-only")
        self.assertFalse(w.plan(p,d)["native_staging_ready"])

if __name__=="__main__":unittest.main()
