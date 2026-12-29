"""Pure modern Vanilla metadata planner. Synthetic/local bytes only; no downloads or launch."""
from __future__ import annotations
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import re
from urllib.parse import urlsplit
from planner import InvalidPack, key

VERSION_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
MAX_JSON = 8 * 1024 * 1024
MAX_ASSET_JSON = 32 * 1024 * 1024
MAX_ARTIFACT = 2 * 1024**3
MAX_TOTAL = 16 * 1024**3
MAX_VERSIONS = 20_000
MAX_LIBRARIES = 4096
MAX_ASSETS = 250_000
MAX_RULES = 128
META_HOSTS = {"piston-meta.mojang.com", "launchermeta.mojang.com"}
DATA_HOSTS = {"piston-data.mojang.com", "launcher.mojang.com"}
LIB_HOSTS = {"libraries.minecraft.net"}
ASSET_HOST = "resources.download.minecraft.net"
JAVA_COMPONENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}\Z")
VERSION_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,79}\Z")
TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,119}\Z")
GROUP = re.compile(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*\Z")
SHA1 = re.compile(r"[0-9a-f]{40}\Z")
MAIN_CLASS = re.compile(r"(?:[A-Za-z_$][A-Za-z0-9_$]*\.)+[A-Za-z_$][A-Za-z0-9_$]*\Z")
FEATURES = {"is_demo_user", "has_custom_resolution", "has_quick_plays_support",
            "is_quick_play_singleplayer", "is_quick_play_multiplayer", "is_quick_play_realms"}

class MetadataError(ValueError): pass

def require(ok, message):
    if not ok:
        raise MetadataError(message)

def obj(value, label):
    require(isinstance(value, dict), f"invalid {label}")
    return value

def array(value, maximum, label):
    require(isinstance(value, list) and len(value) <= maximum, f"invalid {label}")
    return value

def integer(value, minimum, maximum, label):
    require(type(value) is int and minimum <= value <= maximum, f"invalid {label}")
    return value

def text(value, maximum, label):
    require(isinstance(value, str) and 0 < len(value) <= maximum
            and not any(ord(c) < 32 or ord(c) == 127 for c in value), f"invalid {label}")
    return value

def token(value, pattern, label):
    t = text(value, 240, label)
    require(pattern.fullmatch(t) is not None, f"invalid {label}")
    return t

def digest(value):
    return token(value, SHA1, "SHA1")

def relative(value):
    try:
        normalized = key(value)
    except InvalidPack as error:
        raise MetadataError("unsafe file path") from error
    # Avoid ambiguous legacy device aliases on Windows.
    for part in value.split("/"):
        require(part.split(".")[0].rstrip(" ").upper() not in
                {"CON", "PRN", "AUX", "NUL", "CLOCK$", "CONIN$", "CONOUT$",
                 *(f"COM{i}" for i in "123456789¹²³"), *(f"LPT{i}" for i in "123456789¹²³")},
                "unsafe file path")
    return normalized

def members(pairs):
    out = {}
    for k, v in pairs:
        require(k not in out, "duplicate JSON key")
        out[k] = v
    return out

def parse(raw, maximum=MAX_JSON):
    require(isinstance(raw, bytes) and 0 < len(raw) <= maximum, "JSON size out of bounds")
    # JSON decoder nesting errors are rejected; a second pass bounds structured values.
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=members,
                           parse_constant=lambda _: (_ for _ in ()).throw(MetadataError("nonfinite JSON")))
    except (UnicodeError, ValueError, RecursionError) as e:
        raise MetadataError("invalid JSON metadata") from e
    stack = [(value, 0)]
    visited = 0
    while stack:
        node, depth = stack.pop()
        visited += 1
        require(depth <= 48 and visited <= 2_000_000, "JSON structure exceeds limit")
        if isinstance(node, dict):
            stack.extend((v, depth + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)
        elif isinstance(node,float):
            require(math.isfinite(node),"nonfinite JSON")
    return obj(value, "JSON root")

def source(value, allowed_hosts, exact_path):
    url = text(value, 2048, "source URL")
    require(url.isascii() and not any(c.isspace() for c in url) and "%" not in url and "\\" not in url,
            "unsafe source URL")
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError as e:
        raise MetadataError("invalid source URL") from e
    require(p.scheme == "https" and p.hostname in allowed_hosts and p.netloc == p.hostname
            and port is None and not p.username and not p.password and not p.query
            and not p.fragment and p.path == exact_path, "source outside approved origin/path")
    return url

@dataclass(frozen=True)
class VersionReference:
    id: str
    type: str
    sha1: str
    url: str

@dataclass(frozen=True)
class Artifact:
    path: str
    sha1: str
    size: int
    url: str
    kind: str

@dataclass(frozen=True)
class NativeJar:
    artifact: Artifact
    excluded_prefixes: tuple[str, ...]

@dataclass(frozen=True)
class JavaRequirement:
    component: str
    major: int

@dataclass(frozen=True)
class Platform:
    os_name: str = "windows"
    arch: str = "x86_64"
    os_version: str = "10.0"
    # Prototype plans Windows x64 only. No JVM/system probing or execution.
    def __post_init__(self):
        require(self.os_name == "windows" and self.arch == "x86_64", "unsupported target platform")
        require(re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){0,3}", self.os_version),
                "invalid target OS version")

@dataclass(frozen=True)
class VersionPlan:
    version: str
    java: JavaRequirement
    main_class: str
    client: Artifact
    asset_index: Artifact
    libraries: tuple[Artifact, ...]
    native_jars: tuple[NativeJar, ...]
    logging: Artifact | None
    total_bytes: int
    # Manifest planning is never a valid entitlement or launch permission.
    launch_ready: bool = False

def select_version(raw, version):
    selected = token(version, VERSION_ID, "version ID")
    relative(selected)
    data = parse(raw)
    entries = array(data.get("versions"), MAX_VERSIONS, "version list")
    seen = set()
    result = None
    for entry in entries:
        d = obj(entry, "version entry")
        # Legacy IDs can contain spaces; don't form any path from unselected records.
        name = text(d.get("id"), 160, "version ID")
        require(name not in seen, "duplicate version ID")
        seen.add(name)
        if name == selected:
            kind = d.get("type")
            require(kind in ("release", "snapshot"), "unsupported legacy version type")
            sha = digest(d.get("sha1"))
            url = source(d.get("url"), META_HOSTS, f"/v1/packages/{sha}/{selected}.json")
            result = VersionReference(selected, kind, sha, url)
    require(result is not None, "requested version not found")
    return result

def maven_path(coordinate):
    name = text(coordinate, 512, "Maven coordinate")
    parts = name.split(":")
    require(len(parts) in (3,4), "unsupported Maven coordinate")
    group = token(parts[0], GROUP, "Maven group")
    artifact = token(parts[1], TOKEN, "Maven artifact")
    version = token(parts[2], TOKEN, "Maven version")
    if len(parts) == 4:
        classifier = token(parts[3], TOKEN, "Maven classifier")
    else:
        classifier = None
    leaf = f"{artifact}-{version}" + (f"-{classifier}" if classifier else "") + ".jar"
    path = group.replace(".", "/") + f"/{artifact}/{version}/{leaf}"
    relative(path)
    return path

def rule_os_version(pattern, actual):
    """Only safe numeric-prefix regex subset; no execution of arbitrary patterns."""
    regex = text(pattern, 80, "OS rule version")
    # Common official prefix expressions such as ^10\\.0 or ^10\\.; reject other syntax.
    match = re.fullmatch(r"\^([0-9]{1,5}(?:\\\.[0-9]{1,5})*)(\\\.)?\$?", regex)
    require(match is not None, "unsupported OS version regex")
    # Match the original supported semantics as literal prefix or exact anchor.
    literal = regex[1:].rstrip("$").replace("\\.", ".")
    return actual == literal if regex.endswith("$") else actual.startswith(literal)

def rules_allow(rules, platform=Platform(), features=None):
    f = {} if features is None else obj(features, "feature flags")
    require(set(f) <= FEATURES and all(type(v) is bool for v in f.values()), "unsupported feature flag")
    if rules is None:
        return True
    entries = array(rules, MAX_RULES, "rules")
    allowed = False
    for rule in entries:
        r = obj(rule, "rule")
        require(set(r) <= {"action","os","features"} and r.get("action") in ("allow","disallow"),
                "unsupported rule")
        matches = True
        if "os" in r:
            os_rule = obj(r["os"], "OS rule")
            require(set(os_rule) <= {"name","arch","version"}, "unsupported OS rule")
            if "name" in os_rule:
                name = os_rule["name"]
                require(isinstance(name,str) and name in ("windows","linux","osx"), "unknown OS rule")
                matches &= name == platform.os_name
            if "arch" in os_rule:
                arch = os_rule["arch"]
                require(isinstance(arch,str) and arch in ("x86","i386","x86_64","amd64","aarch64","arm64"),
                        "unsupported architecture rule")
                matches &= arch in ("x86_64","amd64")
            if "version" in os_rule:
                matches &= rule_os_version(os_rule["version"], platform.os_version)
        if "features" in r:
            expected = obj(r["features"], "rule features")
            require(set(expected) <= FEATURES and all(type(v) is bool for v in expected.values()),
                    "unsupported rule feature")
            matches &= all(f.get(k, False) == v for k,v in expected.items())
        if matches:
            allowed = r["action"] == "allow"
    return allowed

def download(raw, path, kind, hosts, url_path):
    d = obj(raw, "artifact download")
    relative(path)
    if "path" in d:
        require(d["path"] == url_path.lstrip("/"), "download path does not match approved path")
    sha = digest(d.get("sha1"))
    size = integer(d.get("size"), 0, MAX_ARTIFACT, "artifact size")
    url = source(d.get("url"), hosts, url_path)
    return Artifact(path, sha, size, url, kind)

def indexed_download(raw, local_path, name, kind, hosts=DATA_HOSTS, prefix="/v1/objects"):
    d = obj(raw, "indexed download")
    sha = digest(d.get("sha1"))
    return download(d, local_path, kind, hosts, f"{prefix}/{sha}/{name}")

def library_artifact(raw, coordinate, kind):
    path = maven_path(coordinate)
    d = obj(raw, "library artifact")
    require(d.get("path") == path, "Maven path mismatch")
    return download(d, "libraries/" + path, kind, LIB_HOSTS, "/" + path)

def native_exclusions(library):
    extraction = obj(library.get("extract", {}), "native extraction")
    require(set(extraction) <= {"exclude"}, "unsupported native extraction option")
    output = []
    for item in array(extraction.get("exclude", []), 128, "native exclusion prefixes"):
        t = text(item, 200, "native exclusion prefix")
        require(t.endswith("/"), "unsupported native exclusion")
        relative(t[:-1])
        output.append(t)
    return tuple(output)

def resolve_version(reference, raw, platform=Platform()):
    require(isinstance(reference, VersionReference), "verified reference required")
    # Reference is revalidated rather than trusting a UI-provided class instance.
    token(reference.id, VERSION_ID, "reference version")
    relative(reference.id)
    sha = digest(reference.sha1)
    source(reference.url, META_HOSTS, f"/v1/packages/{sha}/{reference.id}.json")
    require(reference.type in ("release","snapshot"), "unsupported reference type")
    require(isinstance(raw,bytes) and 0 < len(raw) <= MAX_JSON, "version metadata size out of bounds")
    require(hashlib.sha1(raw).hexdigest() == sha, "version metadata SHA1 mismatch")
    meta = parse(raw)
    require(meta.get("id") == reference.id and meta.get("type") == reference.type, "version metadata identity mismatch")
    require("inheritsFrom" not in meta and "minecraftArguments" not in meta, "legacy/inherited metadata unsupported")
    java = obj(meta.get("javaVersion"), "Java requirement")
    component = token(java.get("component"), JAVA_COMPONENT, "Java component")
    major = integer(java.get("majorVersion"), 8, 100, "Java major")
    require(relative(component) is not None, "invalid Java component")
    main_class = token(meta.get("mainClass"), MAIN_CLASS, "main class")
    downloads = obj(meta.get("downloads"), "version downloads")
    client = indexed_download(downloads.get("client"), f"versions/{reference.id}/{reference.id}.jar", "client.jar", "client")
    index = obj(meta.get("assetIndex"), "asset index")
    name = token(index.get("id"), TOKEN, "asset index ID")
    index_sha = digest(index.get("sha1"))
    asset_index = download(index, f"assets/indexes/{name}.json", "asset-index", META_HOSTS,
                           f"/v1/packages/{index_sha}/{name}.json")
    require(asset_index.size <= MAX_ASSET_JSON, "asset index too large")
    if "totalSize" in index:
        integer(index["totalSize"], 0, MAX_TOTAL, "asset totalSize")
    libraries = []
    native_jars = []
    paths = {}
    for lib in array(meta.get("libraries"), MAX_LIBRARIES, "library list"):
        lib = obj(lib, "library")
        coordinate = text(lib.get("name"), 512, "library coordinate")
        maven_path(coordinate)
        if "rules" in lib:
            require(isinstance(lib["rules"],list),"invalid rules value")
        if not rules_allow(lib.get("rules"), platform):
            continue
        d = obj(lib.get("downloads"), "library downloads")
        if "artifact" in d:
            libraries.append(library_artifact(d["artifact"], coordinate, "library"))
        selected_native = False
        if "natives" in lib:
            natives = obj(lib["natives"], "native selectors")
            require(set(natives) <= {"windows","linux","osx"}, "unsupported native selector")
            if "windows" in natives:
                require(len(coordinate.split(":")) == 3, "native classifier conflicts with coordinate")
                pattern = text(natives["windows"], 120, "native classifier pattern")
                classifier = pattern.replace("${arch}", "64")
                token(classifier, TOKEN, "native classifier")
                variants = obj(d.get("classifiers"), "native downloads")
                require(classifier in variants, "native classifier unavailable")
                artifact = library_artifact(variants[classifier], coordinate+":"+classifier, "native")
                native_jars.append(NativeJar(artifact, native_exclusions(lib)))
                selected_native = True
        require("artifact" in d or selected_native, "no client library artifact")
    log = None
    if "logging" in meta:
        logging = obj(meta["logging"], "logging configuration")
        if "client" in logging:
            cf = obj(logging["client"], "client logging file")
            fd = obj(cf.get("file"), "logging file")
            leaf = token(fd.get("id"), TOKEN, "logging file ID")
            log = indexed_download(fd, "assets/log_configs/"+leaf, leaf, "logging")
    items = [client,asset_index,*libraries,*(n.artifact for n in native_jars)] + ([log] if log else [])
    for item in items:
        k = relative(item.path)
        # Duplicate exact entries are not silently deduplicated in classpath order.
        require(k not in paths, "duplicate or ambiguous artifact path")
        paths[k] = item
    total = sum(item.size for item in items)
    require(total <= MAX_TOTAL, "version artifact plan too large")
    return VersionPlan(reference.id, JavaRequirement(component,major), main_class,client,asset_index,
                       tuple(libraries),tuple(native_jars),log,total)

def resolve_assets(reference, raw):
    require(isinstance(reference,Artifact) and reference.kind=="asset-index","asset-index reference required")
    require(reference.path.startswith("assets/indexes/") and reference.path.endswith(".json"),
            "invalid asset-index destination")
    name=reference.path[len("assets/indexes/"):-5]
    token(name,TOKEN,"asset index ID");relative(reference.path)
    sha=digest(reference.sha1)
    source(reference.url,META_HOSTS,f"/v1/packages/{sha}/{name}.json")
    integer(reference.size,0,MAX_ASSET_JSON,"asset-index size")
    require(isinstance(raw,bytes) and len(raw)==reference.size and len(raw)<=MAX_ASSET_JSON,
            "asset-index size mismatch")
    require(hashlib.sha1(raw).hexdigest()==sha,"asset-index SHA1 mismatch")
    data=parse(raw,MAX_ASSET_JSON)
    require(not data.get("virtual") and not data.get("map_to_resources"), "legacy asset mapping unsupported")
    objects=obj(data.get("objects"),"asset objects")
    require(len(objects)<=MAX_ASSETS,"too many assets")
    unique={}
    logical=set()
    for path,value in objects.items():
        k=relative(path)
        require(k not in logical,"duplicate case-folded asset path")
        logical.add(k)
        d=obj(value,"asset object")
        digest_value=digest(d.get("hash"))
        size=integer(d.get("size"),0,MAX_ARTIFACT,"asset size")
        if digest_value in unique:
            require(unique[digest_value].size==size,"asset hash size mismatch")
        else:
            suffix=f"{digest_value[:2]}/{digest_value}"
            unique[digest_value]=Artifact("assets/objects/"+suffix,digest_value,size,
                "https://"+ASSET_HOST+"/"+suffix,"asset")
    require(sum(a.size for a in unique.values())<=MAX_TOTAL,"asset plan too large")
    return tuple(unique.values())

def java_matches(requirement, *, major, architecture):
    """Information only: exact major/architecture; not native runtime validation."""
    require(isinstance(requirement,JavaRequirement),"Java requirement required")
    integer(requirement.major,8,100,"required Java major")
    token(requirement.component,JAVA_COMPONENT,"Java component")
    return (type(major) is int and major==requirement.major
            and isinstance(architecture,str) and architecture in ("amd64","x86_64"))
