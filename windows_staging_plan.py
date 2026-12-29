"""Windows namespace and staging order preflight. Pure read-only; no native IO claims."""
from __future__ import annotations
from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
import re
import zipfile
import planner
import staging
import download_cache as dc

MAX_OPERATIONS=3*planner.MAX_ENTRIES
MAX_DEPTH=32

class WindowsPlanError(ValueError):
    pass

def require(ok,message):
    if not ok:raise WindowsPlanError(message)

def windows_parts(path):
    # In the absence of a real NTFS volume's upcase table the first native
    # adapter accepts ASCII only. No approximation of Unicode NTFS aliases.
    staging.strict_key(path)
    parts=path.split("/")
    require(len(parts)<=MAX_DEPTH,"WINDOWS_DEPTH_LIMIT")
    for part in parts:
        require(part.isascii() and all(32<=ord(c)<127 for c in part),"WINDOWS_UNICODE_REVIEW_REQUIRED")
        require("~" not in part,"WINDOWS_SHORT_ALIAS_REVIEW_REQUIRED")
        require(not part.lower().startswith((".lumi-staging-",".lumi-download-",".lumi-part-")),"WINDOWS_INTERNAL_NAMESPACE")
        stem=part.split(".")[0].rstrip(" ").upper()
        require(stem not in {"COM0","LPT0"},"WINDOWS_DEVICE_NAME")
    return tuple(parts)

@dataclass(frozen=True)
class Write:
    path:str
    layer:str
    size:int
    sha512:str|None
    sha1:str|None
    replaced_layer:str|None

class Namespace:
    def __init__(self):
        self.dirs={}
        self.files={}
    def add(self,path,layer,size,sha512=None,sha1=None):
        parts=windows_parts(path)
        require(layer in ("cache","overrides","client-overrides"),"INVALID_LAYER")
        require(type(size) is int and 0<=size<=planner.MAX_SINGLE,"INVALID_SIZE")
        folded=tuple(p.lower() for p in parts)
        for i in range(1,len(parts)):
            prefix=folded[:i];spelling=parts[:i]
            require(prefix not in self.files,"WINDOWS_FILE_DIRECTORY_COLLISION")
            old=self.dirs.get(prefix)
            require(old is None or old==spelling,"WINDOWS_DIRECTORY_CASE_COLLISION")
            self.dirs[prefix]=spelling
        require(folded not in self.dirs,"WINDOWS_FILE_DIRECTORY_COLLISION")
        old=self.files.get(folded)
        if old is not None:
            require(old.path==path,"WINDOWS_FILENAME_CASE_COLLISION")
            priority={"cache":0,"overrides":1,"client-overrides":2}
            require(priority[old.layer]<priority[layer],"WINDOWS_LAYER_CONFLICT")
        write=Write(path,layer,size,sha512,sha1,old.layer if old else None)
        self.files[folded]=write
        return write

def plan(snapshot,expected_archive_sha256,selected_optional=()):
    """A seekable, trusted private snapshot handle; caller must establish identity.
    No file path, disk mutation, extraction, or native handle operations.
    """
    require(isinstance(expected_archive_sha256,str) and re.fullmatch(r"[0-9a-f]{64}",expected_archive_sha256),"INVALID_ARCHIVE_HASH")
    require(isinstance(selected_optional,(tuple,list)) and len(selected_optional)<=planner.MAX_ENTRIES and all(isinstance(p,str) for p in selected_optional),"INVALID_OPTIONAL")
    choices=set(selected_optional)
    require(len(choices)==len(selected_optional),"DUPLICATE_OPTIONAL")
    for path in choices:windows_parts(path)
    snapshot.seek(0,2);size=snapshot.tell()
    digest=dc.archive_digest(snapshot,size)
    require(hmac.compare_digest(digest,expected_archive_sha256),"ARCHIVE_CHANGED")
    planner.inspect(snapshot)
    snapshot.seek(0)
    ns=Namespace();operations=[];available=set();total=0
    def add(path,layer,n,h512=None,h1=None):
        nonlocal total
        total+=n
        require(total<=planner.MAX_UNPACKED and len(operations)<MAX_OPERATIONS,"WINDOWS_PLAN_LIMIT")
        operations.append(ns.add(path,layer,n,h512,h1))
    with zipfile.ZipFile(snapshot) as z:
        index=json.loads(z.read("modrinth.index.json").decode("utf-8"))
        infos=z.infolist()
        for item in infos:
            require(not item.external_attr&0x400,"ZIP_REPARSE_ATTRIBUTE")
        for f in index["files"]:
            client=f.get("env",{"client":"required"})["client"]
            if client=="optional":available.add(f["path"])
            if client=="required" or client=="optional" and f["path"] in choices:
                add(f["path"],"cache",f["fileSize"],f["hashes"]["sha512"].lower(),f["hashes"]["sha1"].lower())
        require(choices<=available,"UNKNOWN_OPTIONAL")
        for prefix in ("overrides/","client-overrides/"):
            for item in infos:
                if not item.is_dir() and item.filename.startswith(prefix):
                    add(item.filename[len(prefix):],prefix[:-1],item.file_size)
    require(dc.archive_digest(snapshot,size)==digest,"ARCHIVE_CHANGED")
    data={"schema":1,"archive_sha256":digest,"selected_optional":sorted(choices),
          "operations":[asdict(x) for x in operations],"total_bytes":total,
          "final_paths":sorted(x.path for x in ns.files.values())}
    fingerprint=hashlib.sha256(dc.canonical_json(data)).hexdigest()
    return {**data,"fingerprint":fingerprint,"platform":"windows-x86_64",
            "status":"namespace-preflight-only","native_staging_ready":False,"launch_ready":False}
