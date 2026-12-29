"""About and signed release metadata gate. No network or installer execution."""
from __future__ import annotations
import json
import re
import time
from dataclasses import dataclass

VERSION = "0.1.0-dev-preview.1"
REPO = "https://github.com/Sh1kami/Lumi"
LINKS = {"repository": REPO, "releases": REPO+"/releases", "issues": REPO+"/issues/new",
         "bug": REPO+"/issues/new?title=%5BBug%5D%20", "idea": REPO+"/issues/new?title=%5BIdea%5D%20",
         "site_source": REPO+"/tree/gh-pages", "official_site": "https://sh1kami.github.io/Lumi/",
         "preview_release": REPO+"/releases/tag/v"+VERSION,
         "source_zip": REPO+"/archive/refs/tags/v"+VERSION+".zip"}
PINNED_PUBLIC_KEY = None
MAX_MANIFEST = 8192
MAX_AGE = 7*24*3600
PREF_SCHEMA = """
CREATE TABLE app_preferences(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    star_dismissed INTEGER NOT NULL CHECK(star_dismissed IN (0,1))
);
INSERT INTO app_preferences VALUES(1,0);
"""

class UpdateError(ValueError):
    pass

def require(ok,message):
    if not ok:raise UpdateError(message)

def version_key(value):
    require(isinstance(value,str),"invalid version")
    m=re.fullmatch(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})(?:-dev-preview\.(0|[1-9][0-9]{0,3}))?",value)
    require(m is not None,"unsupported version")
    return (*map(int,m.groups()[:3]), 1 if m[4] is None else 0, int(m[4] or 0))

def unique(pairs):
    result={}
    for k,v in pairs:
        require(k not in result,"duplicate manifest field")
        result[k]=v
    return result

@dataclass(frozen=True)
class SignedMetadata:
    payload: bytes
    signature: bytes

def check_signed(metadata,*,key=PINNED_PUBLIC_KEY,current=VERSION,clock=time.time):
    """Verify exact signed bytes under a shipped trust anchor, only describe package."""
    require(isinstance(key,bytes) and len(key)==32,"no approved signing key")
    require(isinstance(metadata,SignedMetadata),"invalid metadata container")
    payload,signature=metadata.payload,metadata.signature
    require(isinstance(payload,bytes) and 0<len(payload)<=MAX_MANIFEST and isinstance(signature,bytes) and len(signature)==64,"invalid signed metadata size")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(key).verify(signature,payload)
    except Exception as error:
        raise UpdateError("signature verification unavailable or invalid") from error
    try:
        obj=json.loads(payload.decode("utf-8"),object_pairs_hook=unique,
                       parse_constant=lambda _:(_ for _ in ()).throw(UpdateError("invalid constant")))
    except (ValueError,UnicodeError,RecursionError) as error:
        raise UpdateError("invalid signed JSON") from error
    require(isinstance(obj,dict) and set(obj)=={"schema","repository","version","platform","channel","issued","expires","filename","size","sha256"},"invalid manifest fields")
    require(type(obj["schema"]) is int and obj["schema"]==1 and obj["repository"]=="Sh1kami/Lumi","wrong schema or repository")
    require(obj["platform"]=="windows-x86_64" and obj["channel"]=="preview","wrong target or channel")
    vk=version_key(obj["version"]);ck=version_key(current)
    require("-dev-preview." in obj["version"],"not a preview release")
    now=clock()
    require(type(obj["issued"]) is int and type(obj["expires"]) is int and obj["issued"]<=now<obj["expires"] and 0<obj["expires"]-obj["issued"]<=MAX_AGE,"expired or future manifest")
    filename="Lumi-"+obj["version"]+"-windows-x86_64.msi"
    require(obj["filename"]==filename and type(obj["size"]) is int and 0<obj["size"]<=2*1024**3 and isinstance(obj["sha256"],str) and re.fullmatch(r"[0-9a-f]{64}",obj["sha256"]),"invalid artifact claim")
    if vk<=ck:return {"status":"no-newer-signed-version","version":current}
    return {"status":"signed-metadata-only","version":obj["version"],"filename":filename,"size":obj["size"],"sha256":obj["sha256"],"download_url":REPO+"/releases/download/v"+obj["version"]+"/"+filename,"installable":False}

def about(app):
    dismissed=bool(app.conn.execute("SELECT star_dismissed FROM app_preferences WHERE singleton=1").fetchone()[0])
    return {"version":VERSION,"build":"source-preview","links":dict(LINKS),"star_reminder_dismissed":dismissed,
            "update_status":"unavailable-no-approved-signing-key","auto_update_enabled":False}

def dismiss(app):
    with app._transaction():
        app.conn.execute("UPDATE app_preferences SET star_dismissed=1 WHERE singleton=1")
    return about(app)

def current_update_status():
    # Source-only releases are not signed installers. No network.
    return {"status":"unavailable-no-approved-signing-key","installable":False}
