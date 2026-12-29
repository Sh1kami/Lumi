"""Explicit read-only official metadata boundary. No binary downloads, credentials or game launch."""
from __future__ import annotations
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass
import hashlib
import http.client
import json
import math
import re
import ssl
import time
from urllib import error, parse, request

import metadata
import loader_metadata

USER_AGENT="LumiLauncher/0.1.0-dev-preview.1"
HOSTS={"piston-meta.mojang.com","launchermeta.mojang.com","meta.fabricmc.net",
       "meta.quiltmc.org","api.modrinth.com"}
MODRINTH="https://api.modrinth.com/v2"
MAX_JSON=8*1024*1024
MAX_CACHE_BYTES=16*1024*1024
MAX_CACHE_ENTRIES=64
TIMEOUT=6
PER_HOST_PER_MINUTE=20
PROJECT_TYPES={"mod","modpack","resourcepack","shader"}
LOADERS={"fabric","quilt","forge","neoforge","minecraft","iris","optifine"}
SORTS={"relevance","downloads","follows","newest","updated"}
SEGMENT=r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
VERSION_SEGMENT=r"(?:[A-Za-z0-9._-]|%2B){1,80}"
PROJECT_ID=re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")

class NetworkError(ValueError):
    def __init__(self,code):
        self.code=code
        super().__init__(code)

def need(ok,code):
    if not ok:raise NetworkError(code)

def compact(v):
    return json.dumps(v,ensure_ascii=False,separators=(",",":"))

def version_id(value):
    need(isinstance(value,str) and metadata.VERSION_ID.fullmatch(value) is not None,"INVALID_VERSION")
    return value

def slug(value):
    need(isinstance(value,str) and PROJECT_ID.fullmatch(value) is not None,"INVALID_PROJECT")
    return value

def label(value,limit,*,optional=False):
    if optional and value is None:return None
    need(isinstance(value,str) and len(value)<=limit,"INVALID_METADATA")
    # Plain text only; remove controls and invalid Unicode rather than exposing
    # unsafe display characters. Never interpret provider markup or URLs.
    return "".join(c for c in value if (ord(c)>=32 or c in "\n\t") and ord(c)!=127 and not 0xD800<=ord(c)<=0xDFFF)

def bounded_int(v,lo,hi):
    need(type(v) is int and lo<=v<=hi,"INVALID_METADATA");return v

def strict_pairs(rows):
    out={}
    for k,v in rows:
        need(k not in out,"INVALID_METADATA");out[k]=v
    return out

def decode_json(raw):
    need(isinstance(raw,bytes) and 0<len(raw)<=MAX_JSON,"RESPONSE_TOO_LARGE")
    try:
        value=json.loads(raw.decode("utf-8"),object_pairs_hook=strict_pairs,
                          parse_constant=lambda _:(_ for _ in ()).throw(NetworkError("INVALID_METADATA")))
    except (UnicodeError,ValueError,RecursionError) as e:
        if isinstance(e,NetworkError):raise
        raise NetworkError("INVALID_METADATA") from e
    stack=[(value,0)];seen=0
    while stack:
        item,depth=stack.pop();seen+=1
        need(depth<=48 and seen<=1_000_000,"INVALID_METADATA")
        if isinstance(item,dict):stack.extend((v,depth+1) for v in item.values())
        elif isinstance(item,list):stack.extend((v,depth+1) for v in item)
        elif isinstance(item,float):need(math.isfinite(item),"INVALID_METADATA")
    return value

def validate_endpoint(url):
    """Defence in depth: never fetch a caller/provider URL directly."""
    need(isinstance(url,str) and len(url)<=4096 and not any(c.isspace() for c in url)
         and "\\" not in url and "#" not in url,"UNAPPROVED_ENDPOINT")
    try:p=parse.urlsplit(url)
    except ValueError as e:raise NetworkError("UNAPPROVED_ENDPOINT") from e
    need(p.scheme=="https" and p.hostname in HOSTS and p.netloc==p.hostname and not p.fragment,"UNAPPROVED_ENDPOINT")
    if p.hostname in {"piston-meta.mojang.com","launchermeta.mojang.com"}:
        valid=url==metadata.VERSION_MANIFEST or (
            not p.query and re.fullmatch(r"/v1/packages/[0-9a-f]{40}/[A-Za-z0-9][A-Za-z0-9._+-]{0,79}\.json",p.path))
    elif p.hostname in {"meta.fabricmc.net","meta.quiltmc.org"}:
        v="v2" if p.hostname=="meta.fabricmc.net" else "v3"
        valid=not p.query and re.fullmatch(r"/"+v+r"/versions/loader/"+VERSION_SEGMENT+"/"+VERSION_SEGMENT+r"(?:/profile/json)?",p.path)
        if valid:
            segments=p.path.split("/")[4:6]
            valid=all(metadata.VERSION_ID.fullmatch(parse.unquote(s)) and parse.quote(parse.unquote(s),safe="")==s for s in segments)
    else:
        if p.path=="/v2/search":
            allowed={"query","facets","index","limit","offset"}
            valid=True
        elif re.fullmatch(r"/v2/project/"+SEGMENT+r"/version",p.path):
            allowed={"loaders","game_versions","include_changelog"}
            valid=True
        elif re.fullmatch(r"/v2/project/"+SEGMENT,p.path):
            allowed=set();valid=not p.query
        else:
            allowed=set();valid=False
        if valid:
            try:pairs=parse.parse_qsl(p.query,keep_blank_values=True,strict_parsing=True,max_num_fields=8)
            except ValueError:valid=False;pairs=[]
            valid=valid and len({k for k,_ in pairs})==len(pairs) and set(k for k,_ in pairs)<=allowed
    need(bool(valid),"UNAPPROVED_ENDPOINT")
    return p.hostname

@dataclass(frozen=True)
class Response:
    url:str
    status:int
    headers:tuple[tuple[str,str],...]
    body:bytes

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

class HttpsTransport:
    """Approved public GET only. Default network configuration; no tokens."""
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.opener=request.build_opener(NoRedirect(),request.HTTPSHandler(context=ssl.create_default_context()))
    def fetch(self,url,*,timeout,max_bytes):
        validate_endpoint(url)
        deadline=self.clock()+timeout
        req=request.Request(url,headers={"User-Agent":USER_AGENT,"Accept":"application/json",
                                         "Accept-Encoding":"identity"},method="GET")
        try:
            handle=self.opener.open(req,timeout=timeout)
        except error.HTTPError as e:
            try:return Response(e.geturl(),e.code,tuple(e.headers.items()),b"")
            finally:e.close()
        except (error.URLError,OSError,TimeoutError,http.client.HTTPException) as e:
            raise NetworkError("NETWORK_UNAVAILABLE") from e
        with handle:
            headers=tuple(handle.headers.items())
            # Reject unsafe framing before reading; streaming cap independent
            # of server-reported size. No automatic redirect or decompression.
            verify_headers(headers,max_bytes)
            data=bytearray()
            while True:
                need(self.clock()<deadline,"REQUEST_TIMEOUT")
                try:chunk=handle.read(min(65536,max_bytes+1-len(data)))
                except (OSError,TimeoutError,http.client.HTTPException) as e:raise NetworkError("NETWORK_UNAVAILABLE") from e
                if not chunk:break
                data.extend(chunk);need(len(data)<=max_bytes,"RESPONSE_TOO_LARGE")
            need(self.clock()<=deadline,"REQUEST_TIMEOUT")
            return Response(handle.geturl(),handle.status,headers,bytes(data))

def one_header(headers,name):
    need(isinstance(headers,(tuple,list)) and all(isinstance(row,(tuple,list)) and len(row)==2 and isinstance(row[0],str) and isinstance(row[1],str) for row in headers),"INVALID_HTTP_RESPONSE")
    values=[v for k,v in headers if k.lower()==name]
    need(len(values)<=1 and all(isinstance(v,str) for v in values),"INVALID_HTTP_RESPONSE")
    return values[0] if values else None

def verify_headers(headers,max_bytes):
    ct=one_header(headers,"content-type")
    need(ct is not None and ct.split(";",1)[0].strip().lower() in ("application/json","application/vnd.api+json"),"INVALID_CONTENT_TYPE")
    encoding=one_header(headers,"content-encoding")
    need(encoding is None or encoding.lower()=="identity","UNSUPPORTED_CONTENT_ENCODING")
    length=one_header(headers,"content-length")
    if length is not None:
        need(re.fullmatch(r"[0-9]{1,10}",length) is not None,"INVALID_HTTP_RESPONSE")
        need(int(length)<=max_bytes,"RESPONSE_TOO_LARGE")
        return int(length)
    return None

class PublicClient:
    """One explicit call per user action; no background, retries or auto-follow."""
    def __init__(self,transport=None,*,clock=time.monotonic):
        self.clock=clock;self.transport=transport or HttpsTransport(clock)
        self.cache=OrderedDict();self.cache_bytes=0
        self.times=defaultdict(deque);self.cooldown={}
    def _get(self,url,ttl):
        host=validate_endpoint(url);now=self.clock()
        cached=self.cache.get(url)
        if cached and cached[0]>now:
            self.cache.move_to_end(url);return cached[1]
        if cached:
            self.cache_bytes-=len(cached[1]);del self.cache[url]
        need(now>=self.cooldown.get(host,0),"RATE_LIMITED")
        attempts=self.times[host]
        while attempts and attempts[0]<=now-60:attempts.popleft()
        need(len(attempts)<PER_HOST_PER_MINUTE,"RATE_LIMITED")
        attempts.append(now)
        response=self.transport.fetch(url,timeout=TIMEOUT,max_bytes=MAX_JSON)
        need(self.clock()-now<=TIMEOUT,"REQUEST_TIMEOUT")
        need(isinstance(response,Response) and response.url==url,"REDIRECT_DENIED")
        need(type(response.status) is int and 100<=response.status<=599,"INVALID_HTTP_RESPONSE")
        if response.status==429:
            raw=one_header(response.headers,"retry-after")
            delay=min(300,max(1,int(raw))) if isinstance(raw,str) and re.fullmatch(r"[0-9]{1,8}",raw) else 60
            self.cooldown[host]=self.clock()+delay
            raise NetworkError("RATE_LIMITED")
        if 300<=response.status<400:raise NetworkError("REDIRECT_DENIED")
        if response.status==404:raise NetworkError("NOT_FOUND")
        need(response.status==200,"PROVIDER_UNAVAILABLE")
        length=verify_headers(response.headers,MAX_JSON)
        need(isinstance(response.body,bytes) and 0<len(response.body)<=MAX_JSON,"RESPONSE_TOO_LARGE")
        need(length is None or length==len(response.body),"INVALID_HTTP_RESPONSE")
        decode_json(response.body) # only valid JSON enters bounded in-memory cache
        self.cache[url]=(self.clock()+ttl,response.body)
        self.cache_bytes+=len(response.body)
        while len(self.cache)>MAX_CACHE_ENTRIES or self.cache_bytes>MAX_CACHE_BYTES:
            _,old=self.cache.popitem(last=False);self.cache_bytes-=len(old[1])
        return response.body

    def minecraft_versions(self):
        raw=self._get(metadata.VERSION_MANIFEST,300)
        value=decode_json(raw)
        need(isinstance(value,dict) and isinstance(value.get("versions"),list)
             and len(value["versions"])<=metadata.MAX_VERSIONS,"INVALID_METADATA")
        seen=set();out=[]
        for item in value["versions"]:
            need(isinstance(item,dict),"INVALID_METADATA")
            ident=item.get("id");kind=item.get("type")
            need(isinstance(ident,str) and 0<len(ident)<=160 and ident not in seen,"INVALID_METADATA")
            seen.add(ident)
            if kind not in ("release","snapshot") or not metadata.VERSION_ID.fullmatch(ident):continue
            # Expose supported-looking catalog IDs only, no URL from response.
            if len(out)<300:out.append({"id":ident,"type":kind})
        return {"source":"Mojang public version manifest","count":len(seen),"versions":out,"metadata_only":True,"launch_ready":False}

    def minecraft_version(self,game):
        game=version_id(game)
        index=self._get(metadata.VERSION_MANIFEST,300)
        ref=metadata.select_version(index,game)
        raw=self._get(ref.url,900)
        return metadata.resolve_version(ref,raw)

    def loader_version(self,provider,game,loader,*,allow_unstable=False):
        # Calling this operation explicitly includes the base game, then exact
        # selected official loader pair and profile. No artifacts downloaded.
        req=loader_metadata.request(provider,game,loader)
        base=self.minecraft_version(game)
        pair=self._get(req.pair_url,300);profile=self._get(req.profile_url,300)
        return loader_metadata.resolve(req,loader_metadata.Response(req.pair_url,pair),
             loader_metadata.Response(req.profile_url,profile),base,allow_unstable=allow_unstable)

    def modrinth_search(self,query="",project_type="mod",game_version=None,loader=None,
                        *,limit=20,offset=0,sort="relevance"):
        need(isinstance(query,str) and len(query)<=100 and not any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in query),
             "INVALID_QUERY")
        need(isinstance(project_type,str) and project_type in PROJECT_TYPES,"INVALID_FILTER")
        need(isinstance(sort,str) and sort in SORTS,"INVALID_FILTER")
        need(type(limit) is int and 1<=limit<=20 and type(offset) is int and 0<=offset<=1000,"INVALID_FILTER")
        facets=[["project_type:"+project_type]]
        if game_version is not None:facets.append(["versions:"+version_id(game_version)])
        if loader is not None:
            need(isinstance(loader,str) and loader in LOADERS,"INVALID_FILTER")
            facets.append(["categories:"+loader])
        url=MODRINTH+"/search?"+parse.urlencode({"query":query,"facets":compact(facets),"index":sort,"limit":limit,"offset":offset})
        value=decode_json(self._get(url,60))
        need(isinstance(value,dict) and isinstance(value.get("hits"),list) and len(value["hits"])<=limit,"INVALID_METADATA")
        total=bounded_int(value.get("total_hits"),0,10**9);items=[];seen=set()
        for hit in value["hits"]:
            need(isinstance(hit,dict),"INVALID_METADATA")
            project_id=slug(hit.get("project_id"))
            need(project_id not in seen and hit.get("project_type")==project_type,"INVALID_METADATA")
            seen.add(project_id)
            items.append({"id":project_id,"slug":slug(hit.get("slug")),"title":label(hit.get("title"),200),
                          "description":label(hit.get("description"),2000),"author":label(hit.get("author"),120),
                          "downloads":bounded_int(hit.get("downloads"),0,10**12),"type":project_type})
        return {"source":"Modrinth public API","items":items,"total":total,"offset":offset,"limit":limit,
                "metadata_only":True,"launch_ready":False}

    def modrinth_project(self,project):
        project=slug(project)
        value=decode_json(self._get(MODRINTH+"/project/"+project,300))
        need(isinstance(value,dict),"INVALID_METADATA")
        ident=slug(value.get("id"));project_slug=slug(value.get("slug"))
        need(project in (ident,project_slug),"INVALID_METADATA")
        kind=value.get("project_type");need(isinstance(kind,str) and kind in PROJECT_TYPES,"INVALID_METADATA")
        license=value.get("license") or {};need(isinstance(license,dict),"INVALID_METADATA")
        return {"id":ident,"slug":project_slug,"title":label(value.get("title"),200),
             "description":label(value.get("description"),2000),"type":kind,
             "license":label(license.get("id"),120,optional=True),"metadata_only":True,"launch_ready":False}

    def modrinth_versions(self,project,*,game_version=None,loader=None):
        # Require a known canonical project ID returned by project view to tie
        # versions to it; do not accept a slug as if it were a verified ID.
        ident=slug(project);need(re.fullmatch(r"[A-Za-z0-9]{8}",ident) is not None,"INVALID_PROJECT_ID")
        q={"include_changelog":"false"}
        if game_version is not None:q["game_versions"]=compact([version_id(game_version)])
        if loader is not None:
            need(isinstance(loader,str) and loader in LOADERS,"INVALID_FILTER");q["loaders"]=compact([loader])
        value=decode_json(self._get(MODRINTH+"/project/"+ident+"/version?"+parse.urlencode(q),120))
        need(isinstance(value,list) and len(value)<=4096,"INVALID_METADATA")
        out=[];seen=set()
        for version in value:
            need(isinstance(version,dict) and version.get("project_id")==ident,"INVALID_METADATA")
            vid=slug(version.get("id"));need(vid not in seen,"INVALID_METADATA");seen.add(vid)
            if len(out)>=100:continue
            gv=version.get("game_versions");ld=version.get("loaders")
            need(isinstance(gv,list) and len(gv)<=4096 and all(isinstance(x,str) and len(x)<=160 for x in gv)
                 and isinstance(ld,list) and len(ld)<=100 and all(isinstance(x,str) and len(x)<=80 for x in ld),"INVALID_METADATA")
            need(game_version is None or game_version in gv,"INVALID_METADATA")
            need(loader is None or loader in ld,"INVALID_METADATA")
            channel=version.get("version_type");need(isinstance(channel,str) and channel in ("release","beta","alpha"),"INVALID_METADATA")
            files=version.get("files");need(isinstance(files,list) and len(files)<=100,"INVALID_METADATA")
            sizes=[]
            for f in files:
                need(isinstance(f,dict),"INVALID_METADATA")
                # Metadata-only count/size, never output or fetch the provider file URL.
                sizes.append(bounded_int(f.get("size"),0,2*1024**3))
            out.append({"id":vid,"name":label(version.get("name"),200),"number":label(version.get("version_number"),160),
                        "channel":channel,"file_count":len(files),"declared_total_bytes":sum(sizes)})
        return {"source":"Modrinth public API","versions":out,"truncated":len(value)>100,
                "metadata_only":True,"launch_ready":False}
