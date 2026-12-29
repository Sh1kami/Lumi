"""Verified Modrinth CDN cache acquisition; explicit immutable plan, no install or launch."""
from __future__ import annotations
import contextlib
from collections import deque
from dataclasses import asdict, dataclass
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import stat
import time
from urllib import error,parse,request
import zipfile

import planner
import staging

CHUNK=64*1024
SOCKET_TIMEOUT=10
FILE_DEADLINE=180
JOB_DEADLINE=1200
REQUESTS_PER_MINUTE=20
DISK_RESERVE=8*1024**2
UA="LumiLauncher/0.1.0-dev-preview.1"

class DownloadError(ValueError):
    def __init__(self,code):
        self.code=code
        super().__init__(code)
def need(ok,code):
    if not ok:raise DownloadError(code)
def hex_digest(value,n):
    need(isinstance(value,str) and re.fullmatch(r"[0-9a-fA-F]{"+str(n)+"}",value),"INVALID_DIGEST")
    return value.lower()

def canonical_json(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode("utf-8")

def approved_cdn_url(url):
    """Only documented public Modrinth version-file namespace; no redirect/fallback."""
    if not isinstance(url,str) or len(url)>2048 or not url.isascii() or any(ord(c)<33 or ord(c)==127 for c in url):
        return False
    if "\\" in url or "#" in url or "?" in url:return False
    try:
        p=parse.urlsplit(url)
        if p.scheme!="https" or p.netloc!="cdn.modrinth.com" or p.hostname!="cdn.modrinth.com":return False
        segments=p.path.split("/")
        if len(segments)!=6 or segments[:2]!=["","data"] or segments[3]!="versions":return False
        if not re.fullmatch(r"[A-Za-z0-9]{8}",segments[2]):return False
        for segment in (segments[4],segments[5]):
            if not segment or re.search(r"%(?![0-9a-fA-F]{2})",segment):return False
            decoded=parse.unquote_to_bytes(segment).decode("utf-8")
            if "/" in decoded or "\\" in decoded or "%" in decoded or any(ord(c)<32 or ord(c)==127 for c in decoded):return False
            staging.strict_key(decoded)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,119}",parse.unquote(segments[4])):return False
    except (UnicodeError,ValueError,planner.InvalidPack,staging.InstallError):
        return False
    return True

@dataclass(frozen=True)
class Need:
    sha512:str
    sha1:str
    size:int
    paths:tuple[str,...]
    urls:tuple[str,...]

@dataclass(frozen=True)
class Plan:
    archive_sha256:str
    selected_optional:tuple[str,...]
    needs:tuple[Need,...]
    total_bytes:int
    fingerprint:str
    launch_ready:bool=False

@dataclass(frozen=True)
class Approval:
    """Internal local confirmation guard; not valid as a WebView caller credential."""
    plan:Plan
    fingerprint:str
    authorized:bool

def plan_fingerprint(sha,optional,needs,total):
    return hashlib.sha256(canonical_json({"schema":1,"archive_sha256":sha,
           "selected_optional":optional,"needs":[asdict(n) for n in needs],"total_bytes":total})).hexdigest()

def archive_digest(source,size):
    need(type(size) is int and 0<size<=planner.MAX_UNPACKED,"ARCHIVE_SIZE")
    h=hashlib.sha256();left=size;source.seek(0)
    while left:
        data=source.read(min(CHUNK,left));need(bool(data) and len(data)<=left,"ARCHIVE_CHANGED")
        h.update(data);left-=len(data)
    need(not source.read(1),"ARCHIVE_CHANGED")
    source.seek(0);return h.hexdigest()

def make_plan(snapshot,expected_archive_sha256,selected_optional=()):
    """The saved private preview snapshot must match the exact approved archive hash."""
    expected=hex_digest(expected_archive_sha256,64)
    need(isinstance(selected_optional,(list,tuple)) and len(selected_optional)<=planner.MAX_ENTRIES
         and all(isinstance(v,str) for v in selected_optional),"INVALID_OPTIONAL")
    choices=set(selected_optional);need(len(choices)==len(selected_optional),"INVALID_OPTIONAL")
    for path in choices:staging.strict_key(path)
    snapshot=Path(snapshot);fd=staging.directory(snapshot.parent)
    try:
        source,size=staging.regular_read(fd,snapshot.name)
        with source:
            need(archive_digest(source,size)==expected,"ARCHIVE_CHANGED")
            planner.inspect(source)
            source.seek(0)
            with zipfile.ZipFile(source) as archive:
                manifest=json.loads(archive.read("modrinth.index.json").decode("utf-8"))
            need(archive_digest(source,size)==expected,"ARCHIVE_CHANGED")
    finally:os.close(fd)
    by_hash={};available=set()
    for f in manifest["files"]:
        side=f.get("env",{"client":"required"})["client"]
        path=f["path"];staging.strict_key(path)
        if side=="optional":available.add(path)
        if side=="unsupported" or (side=="optional" and path not in choices):continue
        sha512=hex_digest(f["hashes"]["sha512"],128);sha1=hex_digest(f["hashes"]["sha1"],40)
        urls=tuple(dict.fromkeys(url for url in f["downloads"] if approved_cdn_url(url)))
        n=Need(sha512,sha1,f["fileSize"],(path,),urls)
        old=by_hash.get(sha512)
        if old is not None:
            need((old.sha1,old.size)==(sha1,n.size),"CONFLICTING_CONTENT_HASH")
            n=Need(sha512,sha1,n.size,old.paths+n.paths,tuple(dict.fromkeys(old.urls+urls)))
        by_hash[sha512]=n
    need(choices<=available,"INVALID_OPTIONAL")
    needs=tuple(sorted(by_hash.values(),key=lambda n:n.sha512));total=sum(n.size for n in needs)
    need(total<=planner.MAX_UNPACKED,"JOB_TOO_LARGE")
    optional=tuple(sorted(choices))
    return Plan(expected,optional,needs,total,plan_fingerprint(expected,optional,needs,total))

def approve_plan(plan,expected_fingerprint,*,acknowledge_untrusted_content=False,allow_public_downloads=False):
    need(isinstance(plan,Plan) and plan.launch_ready is False,"INVALID_PLAN")
    expected=hex_digest(expected_fingerprint,64)
    need(hmac.compare_digest(plan.fingerprint,expected) and
         hmac.compare_digest(plan_fingerprint(plan.archive_sha256,plan.selected_optional,plan.needs,plan.total_bytes),expected),
         "PLAN_CHANGED")
    need(acknowledge_untrusted_content is True and allow_public_downloads is True,"CONFIRMATION_REQUIRED")
    return Approval(plan,expected,True)

@dataclass
class ArtifactStream:
    url:str
    status:int
    headers:tuple[tuple[str,str],...]
    stream:object

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class BoundedReadStream:
    """Read one available network chunk, not an accumulated 64 KiB buffer."""
    def __init__(self,response):
        self.response=response
    def read(self,count):
        need(type(count) is int and 0<count<=CHUNK,"INVALID_READ_SIZE")
        return self.response.read1(count)

class HttpsArtifactTransport:
    """Normal system TLS, fixed public GET, no credentials or redirects."""
    def __init__(self):
        self.opener=request.build_opener(request.ProxyHandler({}),NoRedirect(),
            request.HTTPSHandler(context=ssl.create_default_context()))
    @contextlib.contextmanager
    def open(self,url,*,timeout):
        need(approved_cdn_url(url),"UNAPPROVED_SOURCE")
        need(type(timeout) in (int,float) and 0<timeout<=SOCKET_TIMEOUT,"INVALID_TIMEOUT")
        req=request.Request(url,method="GET",headers={"User-Agent":UA,"Accept":"application/octet-stream",
                                                     "Accept-Encoding":"identity"})
        try:
            handle=self.opener.open(req,timeout=timeout)
        except error.HTTPError as e:
            try:yield ArtifactStream(e.geturl(),e.code,tuple(e.headers.items()),e)
            finally:e.close()
            return
        except (error.URLError,OSError,TimeoutError,http.client.HTTPException) as e:
            raise DownloadError("NETWORK_UNAVAILABLE") from e
        with handle:yield ArtifactStream(handle.geturl(),handle.status,tuple(handle.headers.items()),BoundedReadStream(handle))

class RateBudget:
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.attempts=deque();self.cooldown=0
    def take(self):
        now=self.clock()
        while self.attempts and self.attempts[0]<=now-60:self.attempts.popleft()
        need(now>=self.cooldown and len(self.attempts)<REQUESTS_PER_MINUTE,"RATE_LIMITED")
        self.attempts.append(now)
    def backoff(self,retry):
        delay=min(300,max(1,int(retry))) if isinstance(retry,str) and re.fullmatch(r"[0-9]{1,8}",retry) else 60
        self.cooldown=max(self.cooldown,self.clock()+delay)

def header(headers,name):
    need(isinstance(headers,(list,tuple)) and all(isinstance(row,(list,tuple)) and len(row)==2
         and all(isinstance(x,str) for x in row) for row in headers),"INVALID_HTTP_RESPONSE")
    values=[v for k,v in headers if k.lower()==name]
    need(len(values)<=1,"INVALID_HTTP_RESPONSE")
    return values[0] if values else None

def check_response(response,url,size,budget):
    need(isinstance(response,ArtifactStream) and response.url==url,"REDIRECT_DENIED")
    need(type(response.status) is int and 100<=response.status<=599,"INVALID_HTTP_RESPONSE")
    if response.status==429:
        budget.backoff(header(response.headers,"retry-after"))
        raise DownloadError("RATE_LIMITED")
    if 300<=response.status<400:raise DownloadError("REDIRECT_DENIED")
    need(response.status==200,"SOURCE_UNAVAILABLE")
    encoding=header(response.headers,"content-encoding")
    need(encoding is None or encoding.lower()=="identity","ENCODING_DENIED")
    length=header(response.headers,"content-length")
    need(length is None or (re.fullmatch(r"[0-9]{1,10}",length) and int(length)==size),"SIZE_MISMATCH")

def boundary(cancelled,clock,deadline):
    need(not cancelled(),"CANCELLED")
    need(clock()<deadline,"DEADLINE_EXCEEDED")

def verify_stream(source,n,*,dest=None,cancelled=lambda:False,clock=time.monotonic,deadline=float("inf"),progress=None):
    """Bound size before each write; verify both official declared hashes."""
    h512=hashlib.sha512();h1=hashlib.sha1();left=n.size
    while left:
        boundary(cancelled,clock,deadline)
        try:data=source.read(min(CHUNK,left))
        except (OSError,TimeoutError,http.client.HTTPException) as e:raise DownloadError("READ_FAILED") from e
        need(isinstance(data,bytes) and 0<len(data)<=min(CHUNK,left),"SIZE_MISMATCH")
        boundary(cancelled,clock,deadline)
        if dest is not None:need(dest.write(data)==len(data),"WRITE_FAILED")
        h512.update(data);h1.update(data);left-=len(data)
        if progress is not None:progress(n.size-left,n.size)
    boundary(cancelled,clock,deadline)
    try:tail=source.read(1)
    except (OSError,TimeoutError,http.client.HTTPException) as e:raise DownloadError("READ_FAILED") from e
    need(tail==b"","SIZE_MISMATCH")
    need(hmac.compare_digest(h512.hexdigest(),n.sha512) and hmac.compare_digest(h1.hexdigest(),n.sha1),"HASH_MISMATCH")
    boundary(cancelled,clock,deadline)
    if dest is not None:dest.flush();os.fsync(dest.fileno())

def cached(cache_fd,n,cancelled,clock,deadline):
    try:source,size=staging.regular_read(cache_fd,n.sha512)
    except FileNotFoundError:return False
    except (OSError,staging.InstallError) as e:raise DownloadError("CACHE_CONFLICT") from e
    with source:
        details=os.fstat(source.fileno())
        need(details.st_uid==os.geteuid() and not details.st_mode&0o022 and size==n.size,"CACHE_CONFLICT")
        try:verify_stream(source,n,cancelled=cancelled,clock=clock,deadline=deadline)
        except DownloadError as e:
            if e.code in ("CANCELLED","DEADLINE_EXCEEDED"):raise
            raise DownloadError("CACHE_CONFLICT") from e
    return True

def _download(cache_fd,n,transport,budget,*,clock,deadline,cancelled,progress):
    need(bool(n.urls),"SOURCE_REVIEW_REQUIRED")
    url=n.urls[0]
    need(approved_cdn_url(url),"UNAPPROVED_SOURCE")
    deadline=min(deadline,clock()+FILE_DEADLINE)
    boundary(cancelled,clock,deadline)
    budget.take()
    temporary=".lumi-download-"+secrets.token_hex(16);created=False
    try:
        # Exclusive temporary belongs only to this transaction.
        dest=staging.exclusive_file(cache_fd,temporary);created=True
        with dest:
            with transport.open(url,timeout=SOCKET_TIMEOUT) as response:
                boundary(cancelled,clock,deadline)
                check_response(response,url,n.size,budget)
                verify_stream(response.stream,n,dest=dest,cancelled=cancelled,clock=clock,deadline=deadline,progress=progress)
        # Re-read the actual private on-disk temporary, not only the network stream.
        persisted,actual_size=staging.regular_read(cache_fd,temporary)
        with persisted:
            need(actual_size==n.size,"SIZE_MISMATCH")
            verify_stream(persisted,n,cancelled=cancelled,clock=clock,deadline=deadline)
        boundary(cancelled,clock,deadline)
        try:staging.no_replace(cache_fd,temporary,cache_fd,n.sha512)
        except staging.InstallError:
            # Concurrent exact content may be reused only after full validation.
            # An unrelated/corrupt existing file is never replaced.
            if cached(cache_fd,n,cancelled,clock,deadline):return "reused"
            raise
        created=False
        try:os.fsync(cache_fd)
        except OSError as e:raise DownloadError("CACHE_DURABILITY_UNCONFIRMED") from e
        return "acquired"
    finally:
        if created:
            try:os.unlink(temporary,dir_fd=cache_fd)
            except FileNotFoundError:pass

def acquire(snapshot,cache,approval,*,transport,budget=None,cancelled=lambda:False,
            clock=time.monotonic,progress=None):
    """Synthetic-testable content cache job. Caller must provide an explicit transport.

    Rebuild from the exact saved archive and compare the confirmed plan fingerprint
    before network or cache mutation. No instance or executable is launched.
    """
    need(isinstance(approval,Approval) and approval.authorized is True,"CONFIRMATION_REQUIRED")
    approved=approval.plan
    need(isinstance(approved,Plan),"INVALID_PLAN")
    actual=make_plan(snapshot,approved.archive_sha256,approved.selected_optional)
    need(hmac.compare_digest(actual.fingerprint,approval.fingerprint) and actual==approved,"PLAN_CHANGED")
    need(callable(cancelled) and callable(clock),"INVALID_JOB")
    budget=budget if budget is not None else RateBudget(clock)
    need(isinstance(budget,RateBudget),"INVALID_JOB")
    deadline=clock()+JOB_DEADLINE
    cache_fd=staging.directory(cache)
    done=0;reused=0;downloaded=0
    try:
        staging.private_directory(cache_fd)
        need(not os.fstat(cache_fd).st_mode&0o077,"PRIVATE_CACHE_REQUIRED")
        # Full preflight: a blocked/malformed/corrupt cache entry cannot trigger
        # partial network downloads before it is surfaced.
        missing=[]
        for n in actual.needs:
            boundary(cancelled,clock,deadline)
            if cached(cache_fd,n,cancelled,clock,deadline):reused+=1;done+=n.size
            else:
                need(bool(n.urls),"SOURCE_REVIEW_REQUIRED")
                missing.append(n)
        if missing:
            space=os.fstatvfs(cache_fd)
            need(space.f_bavail*space.f_frsize>=sum(n.size for n in missing)+DISK_RESERVE,"INSUFFICIENT_SPACE")
        for n in missing:
            boundary(cancelled,clock,deadline)
            # Progress reports only relative pack path and counts, no raw URL.
            cb=(lambda count,total,item=n:progress({"phase":"acquiring","path":item.paths[0],
                 "completed_bytes":done+count,"total_bytes":actual.total_bytes})) if progress is not None else None
            result=_download(cache_fd,n,transport,budget,clock=clock,deadline=deadline,cancelled=cancelled,progress=cb)
            if result=="acquired":downloaded+=1
            else:reused+=1
            done+=n.size
        return {"status":"cache-ready-only","fingerprint":actual.fingerprint,
                "acquired":downloaded,"reused":reused,"verified_bytes":done,"launch_ready":False}
    finally:os.close(cache_fd)
