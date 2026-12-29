"""Authenticated loopback-only Lumi preview server. Linux prototype; no game launch."""
from __future__ import annotations
import argparse
from dataclasses import dataclass
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import secrets
import socket
import sys
import time

import backend
import planner
import staging
import public_metadata
import about_updates
import download_cache
from download_jobs import Coordinator

MAX_BODY=8192
MAX_ASSET=512*1024
SESSION_SECONDS=15*60
STATIC={
    "/":("backend-index.html","text/html; charset=utf-8"),
    "/style.css":("style.css","text/css; charset=utf-8"),
    "/backend-style.css":("backend-style.css","text/css; charset=utf-8"),
    "/backend-app.mjs":("backend-app.mjs","text/javascript; charset=utf-8"),
}
OPTIONAL_ART_SHA256="aafed6473ef1a5520f890997322c7edebdcc419b8ea5d573459a9f967df65e6e"
OPTIONAL_ART_SIZE=210624
CSP=("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
     "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")

class ApiError(ValueError):
    def __init__(self,status,code):
        self.status=status;self.code=code

class PickerUnavailable(RuntimeError):
    pass

def native_picker():
    """Only a local OS dialog selects the source path. HTTP never supplies it."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root=tk.Tk()
    except Exception as error:
        raise PickerUnavailable("native picker unavailable") from error
    try:
        root.withdraw()
        root.attributes("-topmost",True)
        selected=filedialog.askopenfilename(parent=root,title="Lumi — выбрать .mrpack",
                    filetypes=[("Modrinth modpack","*.mrpack")])
        if not selected:return None
        return Path(selected)
    except Exception as error:
        raise PickerUnavailable("native picker unavailable") from error
    finally:
        root.destroy()

def load_assets():
    """Preapproved local app files only, separate from HTTP paths."""
    directory=Path(__file__).resolve().parent/"preview"
    fd=staging.directory(directory)
    try:
        assets={}
        for route,(name,mime) in STATIC.items():
            stream,size=staging.regular_read(fd,name)
            with stream:
                if size>MAX_ASSET:raise ValueError("static asset exceeds bound")
                payload=stream.read(MAX_ASSET+1)
                if len(payload)!=size:raise ValueError("static asset size mismatch")
            assets[route]=(mime,payload)
        # Fixed, source-owned optional artwork only. No arbitrary path or network.
        try:stream,size=staging.regular_read(fd,"hero.webp")
        except FileNotFoundError:pass
        else:
            with stream:
                if size==OPTIONAL_ART_SIZE and size<=MAX_ASSET:
                    payload=stream.read(MAX_ASSET+1)
                    if len(payload)==size and hmac.compare_digest(hashlib.sha256(payload).hexdigest(),OPTIONAL_ART_SHA256):
                        assets["/hero.webp"]=("image/webp",payload)
        return assets
    finally:
        import os
        os.close(fd)

def strict_pairs(pairs):
    value={}
    for name,item in pairs:
        if name in value:raise ApiError(400,"DUPLICATE_FIELD")
        value[name]=item
    return value

def parse_body(raw):
    try:
        value=json.loads(raw.decode("utf-8"),object_pairs_hook=strict_pairs,
                         parse_constant=lambda _:(_ for _ in ()).throw(ApiError(400,"INVALID_JSON")))
    except (UnicodeError,ValueError,RecursionError) as error:
        if isinstance(error,ApiError):raise
        raise ApiError(400,"INVALID_JSON") from error
    if not isinstance(value,dict):raise ApiError(400,"INVALID_JSON")
    return value

@dataclass(frozen=True)
class Session:
    digest: str
    deadline: float
    @classmethod
    def create(cls,clock=time.monotonic,ttl=SESSION_SECONDS):
        if type(ttl) is not int or not 1<=ttl<=SESSION_SECONDS:raise ValueError("invalid session TTL")
        token=secrets.token_urlsafe(32)
        return cls(hashlib.sha256(token.encode("ascii")).hexdigest(),clock()+ttl),token
    def validate(self,authorization,clock):
        if clock()>=self.deadline:raise ApiError(401,"SESSION_EXPIRED")
        if not isinstance(authorization,str) or not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}",authorization):
            raise ApiError(401,"SESSION_REQUIRED")
        digest=hashlib.sha256(authorization[7:].encode("ascii")).hexdigest()
        if not hmac.compare_digest(self.digest,digest):raise ApiError(401,"SESSION_REQUIRED")

class LocalServer(HTTPServer):
    # No wildcard bind or network interface choice. Single request at a time;
    # SQLite backend stays in the creating thread.
    allow_reuse_address=False
    def __init__(self,app,*,picker=native_picker,assets=None,clock=time.monotonic,ttl=SESSION_SECONDS,public_client=None,download_transport=None):
        self.app=app;self.picker=picker;self.clock=clock;self.public_client=public_client
        self.coordinator=Coordinator(app,download_transport) if download_transport is not None else None
        self.session,token=Session.create(clock,ttl)
        self.assets=load_assets() if assets is None else assets
        super().__init__(("127.0.0.1",0),Handler)
        self.expected_host=f"127.0.0.1:{self.server_port}"
        self.origin="http://"+self.expected_host
        # Do not log. One local stdout URL is returned by CLI to the owner.
        self.bootstrap_url=self.origin+"/#session="+token
    def server_close(self):
        try:
            if self.coordinator is not None:self.coordinator.close()
        finally:super().server_close()
    def get_request(self):
        connection,address=super().get_request()
        connection.settimeout(4)
        return connection,address

class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"
    server_version="Lumi"
    sys_version=""
    def log_message(self,*_):
        return
    def setup(self):
        super().setup()
        self.close_connection=True
    def _single(self,name,required=False):
        values=self.headers.get_all(name,[])
        if len(values)>1 or required and len(values)!=1:raise ApiError(400,"AMBIGUOUS_HEADER")
        return values[0] if values else None
    def _boundary(self):
        if self.client_address[0]!="127.0.0.1":raise ApiError(403,"LOOPBACK_ONLY")
        if self._single("Host",True)!=self.server.expected_host:raise ApiError(403,"HOST_DENIED")
        origin=self._single("Origin")
        if origin is not None and origin!=self.server.origin:raise ApiError(403,"ORIGIN_DENIED")
        fetch_site=self._single("Sec-Fetch-Site")
        if fetch_site is not None and fetch_site not in ("same-origin","none"):raise ApiError(403,"ORIGIN_DENIED")
        if self.command not in ("GET","POST"):raise ApiError(405,"METHOD_DENIED")
        if self._single("Transfer-Encoding") is not None:raise ApiError(400,"TRANSFER_ENCODING_DENIED")
        if self.command=="GET" and self._single("Content-Length") not in (None,"0"):
            raise ApiError(400,"UNEXPECTED_BODY")
        if not self.path.startswith("/") or self.path.startswith("//") or "?" in self.path or "#" in self.path or "%" in self.path:
            raise ApiError(400,"INVALID_TARGET")
    def _authorize(self):
        # A local API call must be from same origin, not merely a DNS rebinding
        # origin. GET may omit Origin in browser but then Fetch Metadata must
        # confirm same-origin. No cookies or CORS responses are used.
        origin=self._single("Origin")
        fetch_site=self._single("Sec-Fetch-Site")
        if self.command=="POST":
            if origin!=self.server.origin:raise ApiError(403,"ORIGIN_REQUIRED")
        elif origin!=self.server.origin and fetch_site!="same-origin":
            raise ApiError(403,"ORIGIN_REQUIRED")
        self.server.session.validate(self._single("Authorization"),self.server.clock)
    def _json_request(self):
        content_type=self._single("Content-Type",True)
        if content_type not in ("application/json","application/json; charset=utf-8"):
            raise ApiError(415,"CONTENT_TYPE_DENIED")
        length=self._single("Content-Length",True)
        if not re.fullmatch(r"[0-9]{1,5}",length):raise ApiError(400,"INVALID_LENGTH")
        size=int(length)
        if not 0<size<=MAX_BODY:raise ApiError(413,"BODY_TOO_LARGE")
        try:payload=self.rfile.read(size)
        except (socket.timeout,OSError) as error:raise ApiError(400,"INCOMPLETE_BODY") from error
        if len(payload)!=size:raise ApiError(400,"INCOMPLETE_BODY")
        return parse_body(payload)
    def _send(self,status,content_type,payload):
        self.close_connection=True
        self.send_response(status)
        self.send_header("Content-Type",content_type)
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy",CSP)
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cross-Origin-Resource-Policy","same-origin")
        self.send_header("Permissions-Policy","camera=(), microphone=(), geolocation=()")
        self.send_header("Connection","close")
        self.end_headers()
        try:self.wfile.write(payload)
        except (BrokenPipeError,ConnectionResetError):pass
    def _json(self,status,value):
        self._send(status,"application/json; charset=utf-8",json.dumps(value,ensure_ascii=False,separators=(",",":")).encode("utf-8"))
    def _dispatch(self):
        try:
            self._boundary()
            if self.command=="GET" and self.path in self.server.assets:
                mime,payload=self.server.assets[self.path]
                self._send(200,mime,payload);return
            if not self.path.startswith("/api/"):raise ApiError(404,"NOT_FOUND")
            self._authorize()
            app=self.server.app
            if self.command=="GET" and self.path=="/api/state":
                active=self.server.coordinator.drain() if self.server.coordinator is not None else None
                self._json(200,{"profile":app.profile(),"instances":app.list_instances(),
                                "jobs":app.list_jobs(),"launch_ready":False,"platform":"linux-preview",
                                "public_metadata_enabled":self.server.public_client is not None,"about":about_updates.about(app),
                                "cache_jobs_enabled":self.server.coordinator is not None,"active_cache_job":active});return
            if self.command!="POST":raise ApiError(404,"NOT_FOUND")
            body=self._json_request()
            if self.path in ("/api/star-dismiss","/api/update-check"):
                if body:raise ApiError(400,"INVALID_ABOUT_REQUEST")
                value=about_updates.dismiss(app) if self.path=="/api/star-dismiss" else about_updates.current_update_status()
                self._json(200,value);return
            if self.path in ("/api/cache-plan","/api/cache-start","/api/cache-cancel","/api/cache-plan-cancel"):
                coordinator=self.server.coordinator
                if self.path=="/api/cache-plan":
                    if set(body)!={"preview_id","selected_optional"} or not isinstance(body["preview_id"],str) or not isinstance(body["selected_optional"],list) or not all(isinstance(x,str) for x in body["selected_optional"]):raise ApiError(400,"INVALID_CACHE_REQUEST")
                    value=app.prepare_download_plan(**body)
                    self._json(200,value);return
                if self.path=="/api/cache-plan-cancel":
                    if set(body)!={"plan_id","confirmation"} or not all(isinstance(x,str) for x in body.values()):raise ApiError(400,"INVALID_CACHE_REQUEST")
                    self._json(200,app.cancel_download_plan(**body));return
                if coordinator is None:raise ApiError(503,"CACHE_JOBS_DISABLED")
                if self.path=="/api/cache-start":
                    if set(body)!={"plan_id","confirmation","fingerprint","acknowledge_untrusted_content","allow_public_downloads"} or not all(isinstance(body[k],str) for k in ("plan_id","confirmation","fingerprint")) or body["acknowledge_untrusted_content"] is not True or body["allow_public_downloads"] is not True:raise ApiError(400,"INVALID_CACHE_REQUEST")
                    self._json(202,coordinator.start(**body));return
                if set(body)!={"job_id"} or not isinstance(body["job_id"],str):raise ApiError(400,"INVALID_CACHE_REQUEST")
                self._json(200,coordinator.cancel(body["job_id"]));return
            if self.path in ("/api/catalog-search","/api/catalog-project","/api/catalog-versions","/api/minecraft-versions"):
                client=self.server.public_client
                if client is None:raise ApiError(503,"PUBLIC_METADATA_DISABLED")
                if self.path=="/api/catalog-search":
                    if set(body)!={"query","project_type","game_version","loader"} or not isinstance(body["query"],str) or not isinstance(body["project_type"],str) or any(body[k] is not None and not isinstance(body[k],str) for k in ("game_version","loader")):
                        raise ApiError(400,"INVALID_CATALOG_REQUEST")
                    value=client.modrinth_search(**body)
                elif self.path=="/api/catalog-project":
                    if set(body)!={"project"} or not isinstance(body["project"],str):raise ApiError(400,"INVALID_CATALOG_REQUEST")
                    value=client.modrinth_project(body["project"])
                elif self.path=="/api/catalog-versions":
                    if set(body)!={"project","game_version","loader"} or not isinstance(body["project"],str) or any(body[k] is not None and not isinstance(body[k],str) for k in ("game_version","loader")):
                        raise ApiError(400,"INVALID_CATALOG_REQUEST")
                    value=client.modrinth_versions(**body)
                else:
                    if body:raise ApiError(400,"INVALID_METADATA_REQUEST")
                    value=client.minecraft_versions()
                self.server.session.validate(self._single("Authorization"),self.server.clock)
                self._json(200,value);return
            if self.path=="/api/drafts":
                if set(body)!={"name","game_version","loader","loader_version"} or not all(isinstance(x,str) for x in body.values()):
                    raise ApiError(400,"INVALID_DRAFT")
                item=app.create_draft(**body);self._json(201,item);return
            if self.path=="/api/local-profile":
                if set(body)!={"nickname"} or not isinstance(body["nickname"],str):
                    raise ApiError(400,"INVALID_PROFILE")
                self._json(200,app.save_local_profile(body["nickname"]));return
            if self.path=="/api/import-preview":
                if body:raise ApiError(400,"PICKER_ONLY")
                try:selected=self.server.picker()
                except PickerUnavailable as error:raise ApiError(503,"NATIVE_PICKER_UNAVAILABLE") from error
                # Do not read the selected file after expiry while the user was interacting with the dialog.
                self.server.session.validate(self._single("Authorization"),self.server.clock)
                if selected is None:
                    self._json(200,{"status":"cancelled"});return
                result=app.preview_import(selected)
                # Original local CLI confirmation remains private. New cache plan
                # has a separate one-use token bound to exact selected content.
                preview={k:result[k] for k in ("preview_id","archive_sha256","expires_at","summary","optional_paths","status","launch_ready")}
                self._json(200,preview);return
            raise ApiError(404,"NOT_FOUND")
        except ApiError as error:
            self._json(error.status,{"error":error.code})
        except download_cache.DownloadError as error:
            self._json(400,{"error":error.code})
        except public_metadata.NetworkError as error:
            if error.code=="RATE_LIMITED":status=429
            elif error.code in ("NETWORK_UNAVAILABLE","PROVIDER_UNAVAILABLE","REQUEST_TIMEOUT"):status=503
            elif error.code=="NOT_FOUND":status=404
            elif error.code.startswith("INVALID_") and error.code not in ("INVALID_METADATA","INVALID_HTTP_RESPONSE","INVALID_CONTENT_TYPE"):status=400
            else:status=502
            self._json(status,{"error":error.code})
        except (backend.BackendError,planner.InvalidPack,staging.InstallError,ValueError,TypeError):
            self._json(400,{"error":"REQUEST_REJECTED"})
        except Exception:
            # No exception details or local paths in HTTP responses.
            self._json(500,{"error":"LOCAL_OPERATION_FAILED"})
    def do_GET(self):self._dispatch()
    def do_POST(self):self._dispatch()
    def do_OPTIONS(self):self._dispatch()
    def do_HEAD(self):
        # No body and no data on HEAD; keep defensive headers.
        try:self._boundary()
        except ApiError as error:self._send(error.status,"application/json; charset=utf-8",b"");return
        self._send(405,"application/json; charset=utf-8",b"")
    def do_PUT(self):self._dispatch()
    def do_DELETE(self):self._dispatch()

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,required=True)
    p.add_argument("--enable-public-metadata",action="store_true",help="allow explicit read-only official public catalog requests")
    p.add_argument("--enable-public-pack-downloads",action="store_true",
        help="allow explicitly confirmed verified public Modrinth pack content; no launch or background download")
    args=p.parse_args(argv)
    try:
        client=public_metadata.PublicClient() if args.enable_public_metadata else None
        transport=download_cache.HttpsArtifactTransport() if args.enable_public_pack_downloads else None
        with backend.Backend(args.root) as app,LocalServer(app,public_client=client,download_transport=transport) as server:
            print("Open this private local URL once: "+server.bootstrap_url,flush=True)
            server.serve_forever()
    except KeyboardInterrupt:return 0
    except (ValueError,OSError):print("Lumi local preview cannot start",file=sys.stderr);return 2
    return 0

if __name__=="__main__":
    raise SystemExit(main())
