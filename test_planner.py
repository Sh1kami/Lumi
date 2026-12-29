import io,json,zipfile,unittest
from copy import deepcopy
from planner import inspect,InvalidPack
def manifest():
 return {"formatVersion":1,"game":"minecraft","name":"Test","versionId":"1","dependencies":{"minecraft":"26.3","fabric-loader":"0.20.1"},"files":[{"path":"mods/test.jar","hashes":{"sha1":"a"*40,"sha512":"b"*128},"downloads":["https://cdn.modrinth.com/data/a.jar"],"fileSize":2}]}
def archive(m=None,extra=(),raw=None):
 stream=io.BytesIO()
 with zipfile.ZipFile(stream,"w") as z:
  z.writestr("modrinth.index.json",raw if raw is not None else json.dumps(m or manifest()))
  for p,b in extra:z.writestr(p,b)
 stream.seek(0);return stream
class PreviewTests(unittest.TestCase):
 def test_cl_proper_order(self):
  result=inspect(archive(extra=[("overrides/config/a","first"),("client-overrides/config/a","second"),("server-overrides/config/a","server")]))
  self.assertEqual((result["planned_paths"],result["overrides"],result["client_overrides"]),(2,1,1))
 def test_optional_and_server(self):
  m=manifest();f=m["files"][0];f["env"]={"client":"optional","server":"required"};g=deepcopy(f);g["path"]="mods/server.jar";g["env"]["client"]="unsupported";m["files"].append(g)
  r=inspect(archive(m));self.assertEqual((r["required_downloads"],r["optional_downloads"],r["unsupported_client"]),(0,1,1))
 def test_unsafe_paths(self):
  for p in ["../escape","a/../b","/absolute","C:/Windows/a","mods\\bad.jar","mods/CON.jar","mods/bad. ","mods/file:alternate","mods//bad","a/../b","mods/NUL"]:
   with self.subTest(p=p):
    m=manifest();m["files"][0]["path"]=p
    with self.assertRaises(InvalidPack):inspect(archive(m))
 def test_bad_sources(self):
  for u in ["http://cdn.modrinth.com/a","https://cdn.modrinth.com.evil.example/a","https://cdn.modrinth.com@evil.example/a","https://localhost/a","https://cdn.modrinth.com:8080/a","https://cdn.modrinth.com/a b","https://cdn.modrinth.com/a#x"]:
   with self.subTest(u=u):
    m=manifest();m["files"][0]["downloads"]=[u]
    with self.assertRaises(InvalidPack):inspect(archive(m))
 def test_case_conflicts(self):
  m=manifest();f=deepcopy(m["files"][0]);f["path"]="MODS/Test.JAR";m["files"].append(f)
  with self.assertRaises(InvalidPack):inspect(archive(m))
 def test_layer_case_conflict(self):
  with self.assertRaises(InvalidPack):inspect(archive(extra=[("overrides/Mods/test.jar","x")]))
 def test_zip_escape(self):
  with self.assertRaises(InvalidPack):inspect(archive(extra=[("../outside","x")]))
 def test_zip_link(self):
  import stat
  i=zipfile.ZipInfo("overrides/link");i.create_system=3;i.external_attr=(stat.S_IFLNK|0o777)<<16
  with self.assertRaises(InvalidPack):inspect(archive(extra=[(i,"/outside")]))
 def test_file_directory_conflict(self):
  with self.assertRaises(InvalidPack):inspect(archive(extra=[("overrides/config","x"),("overrides/config/a","y")]))
 def test_duplicate_json(self):
  with self.assertRaises(InvalidPack):inspect(archive(raw='{"game":"minecraft","game":"other"}'))
 def test_unknown_dependency(self):
  m=manifest();m["dependencies"]["unknown"]="1"
  with self.assertRaises(InvalidPack):inspect(archive(m))
 def test_invalid_hash(self):
  m=manifest();m["files"][0]["hashes"]["sha512"]="b"
  with self.assertRaises(InvalidPack):inspect(archive(m))
 def test_negative_size(self):
  m=manifest();m["files"][0]["fileSize"]=-1
  with self.assertRaises(InvalidPack):inspect(archive(m))
 def test_false_version(self):
  m=manifest();m["formatVersion"]=True
  with self.assertRaises(InvalidPack):inspect(archive(m))
if __name__=="__main__":unittest.main()
