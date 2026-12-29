"""Read-only import planner. Never extracts or downloads files."""
from __future__ import annotations
import argparse, json, re, stat, sys, unicodedata, zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

MAX_ENTRIES = 20_000
MAX_INDEX = 8 * 1024 * 1024
MAX_UNPACKED = 4 * 1024**3
MAX_SINGLE = 512 * 1024**2
STATE = {"required", "optional", "unsupported"}
LOADERS = {"fabric-loader", "quilt-loader", "forge", "neoforge"}
HOSTS = {"cdn.modrinth.com", "github.com", "raw.githubusercontent.com", "gitlab.com"}
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10)), "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"}

class InvalidPack(ValueError): pass
def require(condition, reason):
    if not condition: raise InvalidPack(reason)
def key(path):
    require(isinstance(path,str) and 0<len(path)<=240, "invalid path")
    require(not path.startswith("/") and "\\" not in path, "absolute/windows path")
    parts=path.split("/")
    for part in parts:
        require(part not in {"",".",".."} and not part.endswith((" ", ".")), "unsafe path segment")
        require(not any(ord(c)<32 or c in '<>:"|?*' for c in part), "unsafe Windows characters")
        require(part.split(".")[0].upper() not in RESERVED, "reserved Windows device")
    return "/".join(unicodedata.normalize("NFC", p).casefold() for p in parts)

def insert(table,path,value):
    k=key(path)
    require(k not in table, "duplicate/case-folded filename")
    table[k]=(path,value)

def no_file_parents(table):
    for k in table:
        parts=k.split("/")
        require(not any("/".join(parts[:i]) in table for i in range(1,len(parts))),"file/directory conflict")

def check_url(value):
    require(isinstance(value,str) and len(value)<=4096 and not any(ord(c)<33 for c in value),"invalid download URL")
    try: u=urlsplit(value); port=u.port
    except ValueError as e: raise InvalidPack("invalid download URL") from e
    require(u.scheme=="https" and u.hostname in HOSTS and port in (None,443)
            and u.username is None and u.password is None and not u.fragment and bool(u.path)
            and "\\" not in value,"download source requires approval")
    return value

def unique_object(pairs):
    out={}
    for k,v in pairs:
        require(k not in out,"duplicate JSON property")
        out[k]=v
    return out

def inspect(path):
    with zipfile.ZipFile(path) as z:
        infos=z.infolist()
        require(len(infos)<=MAX_ENTRIES,"too many ZIP members")
        require(sum(i.file_size for i in infos)<=MAX_UNPACKED,"archive declared size exceeds limit")
        entries={}; dirs=set(); files={}; overlay={}; client={}
        root_index=None
        for i in infos:
            n=i.filename.rstrip("/")
            k=key(n)
            require(k not in entries,"duplicate archive path")
            entries[k]=n
            require(i.file_size<=MAX_SINGLE, "entry too large")
            mode=stat.S_IFMT(i.external_attr>>16)
            require(mode in (0,stat.S_IFREG,stat.S_IFDIR),"unsupported ZIP member type")
            require(not i.flag_bits&1,"encrypted ZIP entry")
            if i.is_dir(): dirs.add(k); continue
            insert(files,n,i)
            if n=="modrinth.index.json":
                require(i.file_size<=MAX_INDEX,"index too large")
                root_index=i
            elif n.startswith("overrides/"):
                insert(overlay,n[len("overrides/"):],i)
            elif n.startswith("client-overrides/"):
                insert(client,n[len("client-overrides/"):],i)
        no_file_parents(files)
        require(not (set(files)&dirs),"file/directory conflict")
        for directory in dirs:
            pieces=directory.split("/")
            require(not any("/".join(pieces[:j]) in files for j in range(1,len(pieces))),"file/directory conflict")
        require(root_index is not None,"missing root Modrinth index")
        raw=z.read(root_index)
        require(len(raw)<=MAX_INDEX,"index too large")
        try: manifest=json.loads(raw.decode("utf-8"),object_pairs_hook=unique_object,
                 parse_constant=lambda _ : (_ for _ in ()).throw(InvalidPack("nonfinite JSON")))
        except (UnicodeError,ValueError) as e: raise InvalidPack("invalid manifest JSON") from e
        require(isinstance(manifest,dict) and type(manifest.get("formatVersion")) is int
                and manifest["formatVersion"]==1 and manifest.get("game")=="minecraft","unsupported format or game")
        for field in ("name","versionId"):
            value=manifest.get(field);require(isinstance(value,str) and 0<len(value.strip())<=256,"invalid identity")
        deps=manifest.get("dependencies")
        require(isinstance(deps,dict) and "minecraft" in deps and len(set(deps)&LOADERS)<=1,"invalid dependencies")
        require(all(isinstance(k,str) and isinstance(v,str) and 0<len(v)<=128 for k,v in deps.items()),"invalid dependency version")
        require(set(deps)<=LOADERS|{"minecraft"},"unknown dependency; explicit adapter needed")
        listed=manifest.get("files");require(isinstance(listed,list) and len(listed)<=MAX_ENTRIES,"invalid file list")
        indexed={}; included={}; optional={}; skipped=0; planned_total=0
        for f in listed:
            require(isinstance(f,dict),"invalid file record")
            p=f.get("path");insert(indexed,p,f)
            size=f.get("fileSize")
            require(type(size) is int and 0<=size<=MAX_SINGLE,"invalid file size")
            hashes=f.get("hashes")
            require(isinstance(hashes,dict) and all(isinstance(hashes.get(a),str) and re.fullmatch(r"[0-9a-fA-F]{"+str(n)+"}",hashes[a]) for a,n in (("sha1",40),("sha512",128))),"missing/invalid hash")
            downloads=f.get("downloads")
            require(isinstance(downloads,list) and 1<=len(downloads)<=16,"invalid downloads")
            for u in downloads: check_url(u)
            env=f.get("env",{"client":"required","server":"required"})
            require(isinstance(env,dict) and set(env)=={"client","server"} and all(v in STATE for v in env.values()),"invalid file environment")
            if env["client"]=="unsupported": skipped+=1
            elif env["client"]=="optional": optional[key(p)]=(p,f)
            else: included[key(p)]=(p,f)
            planned_total+=size
            require(planned_total<=MAX_UNPACKED,"declared download size exceeds limit")
        no_file_parents(indexed)
        # Preview exact layer precedence: downloads, overrides, client-overrides.
        # Any collision on case-insensitive names must have exactly the same original spelling.
        planned=dict(included)
        for k,val in optional.items(): planned[k]=val
        for layer in (overlay,client):
            for k,val in layer.items():
                require(k not in planned or planned[k][0]==val[0],"case-only collision between layers")
                planned[k]=val
        no_file_parents(planned)
        return {"name":manifest["name"],"versionId":manifest["versionId"],"dependencies":deps,
            "required_downloads":len(included),"optional_downloads":len(optional),"unsupported_client":skipped,
            "overrides":len(overlay),"client_overrides":len(client),"planned_paths":len(planned),
            "max_declared_download_bytes":planned_total,"contains_executable_mods":sum(n.lower().endswith(".jar") for n,_ in planned.values()),
            "status":"preview_only","note":"No files extracted or downloaded; installation requires separate verification and consent."}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("archive",type=Path);args=parser.parse_args(argv)
    try: print(json.dumps(inspect(args.archive),ensure_ascii=False,indent=2))
    except (InvalidPack,zipfile.BadZipFile,OSError,TypeError) as e:
        print(json.dumps({"status":"rejected","reason":str(e)},ensure_ascii=False),file=sys.stderr);return 2
    return 0

if __name__=="__main__": raise SystemExit(main())
