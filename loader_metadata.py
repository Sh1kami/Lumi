"""Fabric/Quilt compatibility metadata planning only: no network, writes, launch or credentials."""
from __future__ import annotations
from dataclasses import dataclass, replace
import hashlib
import re
from urllib.parse import quote
from metadata import (MetadataError, VERSION_ID, MAX_JSON, MAX_ARTIFACT, MAX_TOTAL,
                      VersionPlan, JavaRequirement, array, obj, token, text, relative,
                      parse, maven_path, require, integer)

MAX_LOADER_LIBRARIES = 1024
HASH_LENGTHS = {"sha1":40, "sha256":64, "sha512":128, "md5":32}
FABRIC_MAVEN = "https://maven.fabricmc.net/"
QUILT_MAVEN = "https://maven.quiltmc.org/repository/release/"
MOJANG_MAVEN = "https://libraries.minecraft.net/"
PROVIDERS = {
    "fabric": ("https://meta.fabricmc.net/v2", FABRIC_MAVEN,
               "net.fabricmc:fabric-loader:", "intermediary", "net.fabricmc:intermediary:",
               frozenset({"net.fabricmc.loader.impl.launch.knot.KnotClient",
                          "net.fabricmc.loader.launch.knot.KnotClient"}),
               frozenset({FABRIC_MAVEN, MOJANG_MAVEN})),
    "quilt": ("https://meta.quiltmc.org/v3", QUILT_MAVEN,
              "org.quiltmc:quilt-loader:", "hashed", "org.quiltmc:hashed:",
              frozenset({"org.quiltmc.loader.impl.launch.knot.KnotClient",
                         "org.quiltmc.loader.launch.knot.KnotClient"}),
              frozenset({QUILT_MAVEN, FABRIC_MAVEN, MOJANG_MAVEN})),
}

@dataclass(frozen=True)
class Response:
    url: str
    body: bytes
    # Optional previously trusted pin, not supplied by official endpoints by default.
    expected_sha256: str | None = None

@dataclass(frozen=True)
class LoaderRequest:
    provider: str
    game: str
    loader: str
    pair_url: str
    profile_url: str

@dataclass(frozen=True)
class LoaderArtifact:
    coordinate: str
    url: str
    path: str
    size: int | None
    hashes: tuple[tuple[str,str], ...]
    # One explicit sidecar route for future approved fetch; no fallback on failure.
    checksum_url: str
    status: str

@dataclass(frozen=True)
class LoaderPlan:
    game: str
    loader: str
    provider: str
    profile_id: str
    main_class: str
    java: JavaRequirement
    stable: bool | None
    pair_sha256: str
    profile_sha256: str
    artifacts: tuple[LoaderArtifact, ...]
    classpath_conflicts: tuple[str, ...]
    unresolved_arguments: bool
    metadata_only: bool = True
    launch_ready: bool = False

def safe_version(value, label):
    version = token(value, VERSION_ID, label)
    relative(version)
    return version

def request(provider, game, loader):
    require(isinstance(provider,str) and provider in PROVIDERS,"unsupported loader provider")
    game=safe_version(game,"Minecraft version");loader=safe_version(loader,"loader version")
    # Segment encoding protects +build suffixes; no other arbitrary URL input.
    endpoint=PROVIDERS[provider][0]+"/versions/loader/"+quote(game,safe="")+"/"+quote(loader,safe="")
    return LoaderRequest(provider,game,loader,endpoint,endpoint+"/profile/json")

def response_bytes(response, expected_url):
    require(isinstance(response,Response) and response.url==expected_url,"response is not from exact approved endpoint")
    require(isinstance(response.body,bytes) and 0<len(response.body)<=MAX_JSON,"loader metadata size out of bounds")
    sha=hashlib.sha256(response.body).hexdigest()
    if response.expected_sha256 is not None:
        require(sha==check_hash("sha256",response.expected_sha256),"loader metadata SHA256 pin mismatch")
    return response.body,sha

def check_hash(algorithm,value):
    require(algorithm in HASH_LENGTHS and isinstance(value,str)
            and re.fullmatch(r"[0-9a-fA-F]{"+str(HASH_LENGTHS[algorithm])+"}",value),
            "invalid loader artifact checksum")
    return value.lower()

def evidence(data):
    """Merge evidence from supported official metadata forms without inventing missing fields."""
    hashes={}
    if "hashes" in data:
        nested=obj(data["hashes"],"artifact hashes")
        require(set(nested)<=set(HASH_LENGTHS),"unknown checksum algorithm")
        for algorithm,value in nested.items():
            hashes[algorithm]=check_hash(algorithm,value)
    for algorithm in HASH_LENGTHS:
        if algorithm in data:
            value=check_hash(algorithm,data[algorithm])
            require(algorithm not in hashes or hashes[algorithm]==value,"contradictory checksums")
            hashes[algorithm]=value
    sizes=[]
    for field in ("size","file_size","fileSize"):
        if field in data:
            sizes.append(integer(data[field],1,MAX_ARTIFACT,"loader artifact size"))
    require(not sizes or len(set(sizes))==1,"contradictory artifact sizes")
    return hashes, sizes[0] if sizes else None

def merge_evidence(left,right):
    h0,s0=left;h1,s1=right
    require(s0 is None or s1 is None or s0==s1,"contradictory artifact sizes")
    merged=dict(h0)
    for key,value in h1.items():
        require(key not in merged or merged[key]==value,"contradictory checksums")
        merged[key]=value
    return merged,s0 if s0 is not None else s1

def library(data, bases, default_base=None):
    require(isinstance(data,dict),"invalid loader library")
    coordinate=text(data.get("name",data.get("maven")),512,"loader Maven coordinate")
    if "name" in data and "maven" in data:
        require(data["name"]==data["maven"],"conflicting Maven coordinate")
    path=maven_path(coordinate)
    base=data.get("url",default_base)
    require(isinstance(base,str) and base in bases,"loader repository outside approved bases")
    # Mod loaders' launcherMeta v1 library records are ordinary Maven JARs.
    # Do not silently execute installer directives, download overrides or rules.
    allowed={"name","maven","url","sha1","sha256","sha512","md5","hashes","size","file_size","fileSize",
             "version","stable","build","separator","_comment","launchwrapper"}
    require(set(data)<=allowed,"unsupported loader library record")
    require("launchwrapper" not in data,"legacy launchwrapper unsupported")
    return coordinate,base,path,evidence(data)

def record(items, item, *, duplicate_allowed=True):
    coordinate,base,path,checks=item
    k=relative(path)
    if k in items:
        old=items[k]
        require(duplicate_allowed and old[0:3]==item[0:3],"duplicate or conflicting loader artifact")
        items[k]=(coordinate,base,path,merge_evidence(old[3],checks))
    else:
        items[k]=item

def mapping_optional(provider,game):
    # Fabric documents no maintained third-party mappings starting with the
    # unobfuscated 26.1 release. Only numeric release-family IDs are accepted
    # by this special case; other release forms need explicit mapping evidence.
    m=re.fullmatch(r"(\d+)\.(\d+)(?:\.\d+)?",game)
    return provider=="fabric" and m is not None and (int(m[1]),int(m[2])) >= (26,1)

def status(hashes,size):
    return "expected-digests-and-size" if size is not None and ({"sha256","sha512"} & set(hashes)) else "verification-metadata-incomplete"

def artifact(item):
    coordinate,base,path,(hashes,size)=item
    # Repository path is derived from the approved exact Maven base + validated coordinate.
    url=base+path
    return LoaderArtifact(coordinate,url,"libraries/"+path,size,tuple(sorted(hashes.items())),
                          url+".sha256",status(hashes,size))

def maven_family_from_path(path):
    # Local normalized repository path: libraries/<group>/<artifact>/<version>/<artifact>-...jar
    require(path.startswith("libraries/"),"invalid base library path")
    components=path.split("/")
    require(len(components)>=5,"invalid base Maven path")
    group="/".join(components[1:-3]);module=components[-3];version=components[-2]
    leaf=components[-1]
    stem=module+"-"+version
    require(leaf.startswith(stem) and leaf.endswith(".jar"),"invalid base Maven filename")
    trailing=leaf[len(stem):-4]
    require(not trailing or trailing.startswith("-"),"invalid base Maven classifier")
    return group+"/"+module+trailing,version

def classpath_conflicts(base, artifacts):
    # Do not auto-merge or override vanilla classpath; conflicts are reported
    # for later explicit native resolver review. Exact same SHA1 path only is
    # not a conflict, but this stage does not deduplicate or construct launch.
    base_paths={}
    base_family={}
    for item in (*base.libraries, *(n.artifact for n in base.native_jars)):
        k=relative(item.path)
        require(k not in base_paths,"duplicate base artifact")
        base_paths[k]=item
        family,version=maven_family_from_path(item.path)
        base_family.setdefault(family,set()).add(version)
    findings=set()
    loader_family={}
    for item in artifacts:
        k=relative(item.path)
        if k in base_paths:
            b=base_paths[k];h=dict(item.hashes)
            if h.get("sha1")!=b.sha1 or item.size!=b.size:
                findings.add("overlap-unverified:"+item.path)
        family,version=maven_family_from_path(item.path)
        if family in base_family and any(v!=version for v in base_family[family]):
            findings.add("version-conflict:"+family)
        if family in loader_family and loader_family[family]!=version:
            findings.add("loader-version-conflict:"+family)
        loader_family[family]=version
    return tuple(sorted(findings))

def resolve(req, pair_response, profile_response, base, *, allow_unstable=False):
    require(isinstance(req,LoaderRequest),"loader request required")
    require(req==request(req.provider,req.game,req.loader),"invalid loader endpoint request")
    require(isinstance(base,VersionPlan) and base.version==req.game and not base.launch_ready,
            "matching metadata-only Vanilla base required")
    require(isinstance(base.java,JavaRequirement),"matching Java requirement required")
    require(type(allow_unstable) is bool,"invalid unstable consent")
    origin,default_base,loader_prefix,mapping_key,mapping_prefix,main_classes,bases=PROVIDERS[req.provider]
    pair_raw,pair_sha=response_bytes(pair_response,req.pair_url)
    profile_raw,profile_sha=response_bytes(profile_response,req.profile_url)
    pair=parse(pair_raw);profile=parse(profile_raw)
    loader=obj(pair.get("loader"),"selected loader")
    expected_coord=loader_prefix+req.loader
    require(loader.get("maven")==expected_coord and loader.get("version")==req.loader,
            "loader pair identity mismatch")
    stable=loader.get("stable")
    require(stable is None or type(stable) is bool,"invalid stability flag")
    require(stable is not False or allow_unstable,"unstable loader requires explicit selection")
    expected={}
    record(expected,library(loader,bases,default_base))
    mapping_coord=None
    if mapping_key in pair and pair[mapping_key] is not None:
        mapping=obj(pair[mapping_key],"mapping metadata")
        mapping_version=safe_version(mapping.get("version"),"mapping version")
        mapping_coord=mapping_prefix+mapping_version
        require(mapping.get("maven")==mapping_coord,"mapping coordinate mismatch")
    else:
        require(mapping_optional(req.provider,req.game),"mapping metadata missing for this loader/game")
    foreign_mapping="hashed" if mapping_key=="intermediary" else "intermediary"
    require(foreign_mapping not in pair,"wrong provider mapping type")
    meta=obj(pair.get("launcherMeta"),"launcher metadata")
    require(type(meta.get("version")) is int and meta["version"]==1,"unsupported launcher metadata format")
    main=obj(meta.get("mainClass"),"main class metadata").get("client")
    require(isinstance(main,str) and main in main_classes,"unapproved client entry point")
    libs=obj(meta.get("libraries"),"launcher libraries")
    require(set(libs)<={"common","client","server"},"unsupported launcher library side")
    count=0
    for side in ("common","client"):
        rows=array(libs.get(side),MAX_LOADER_LIBRARIES,"loader "+side+" libraries")
        count+=len(rows)
        require(count<=MAX_LOADER_LIBRARIES,"loader library count exceeded")
        for row in rows:
            item=library(row,bases)
            require(item[0]!=mapping_coord and item[0]!=expected_coord,
                    "loader/mapping duplicated in launcher library metadata")
            record(expected,item)
    # Profile is authoritative for actual mapping inclusion. Unobfuscated
    # Fabric can omit an advertised dummy/legacy mapping coordinate.
    actual={}
    profile_id=f"{req.provider}-loader-{req.loader}-{req.game}"
    require(profile.get("id")==profile_id and profile.get("inheritsFrom")==req.game,
            "profile identity or parent mismatch")
    require(profile.get("mainClass")==main,"pair/profile entry-point mismatch")
    require(not ({"downloads","jar","javaVersion","minecraftArguments","inherits","processArguments"} & set(profile)),
            "unsupported profile override")
    if "arguments" in profile:
        args=obj(profile["arguments"],"profile arguments")
        require(set(args)<={"game","jvm"},"unknown argument type")
        for val in args.values():
            array(val,2048,"unvalidated argument templates")
    else:
        args={}
    for row in array(profile.get("libraries"),MAX_LOADER_LIBRARIES+2,"profile libraries"):
        item=library(row,bases)
        record(actual,item,duplicate_allowed=False)
    if mapping_coord is not None:
        mapping_item=library(mapping,bases,default_base)
        k=relative(mapping_item[2])
        if k in actual or not mapping_optional(req.provider,req.game):
            record(expected,mapping_item)
    require(set(expected)==set(actual),"pair/profile libraries differ")
    merged=[]
    for k,item in actual.items():
        old=expected[k]
        require(old[:3]==item[:3],"pair/profile library repository or coordinate mismatch")
        merged.append(artifact((*item[:3],merge_evidence(old[3],item[3]))))
    require(sum(a.size or 0 for a in merged)<=MAX_TOTAL,"declared loader artifact sizes exceed budget")
    conflicts=classpath_conflicts(base,merged)
    return LoaderPlan(req.game,req.loader,req.provider,profile_id,main,base.java,stable,
                      pair_sha,profile_sha,tuple(merged),conflicts,any(bool(v) for v in args.values()))

def accept_sha256_sidecar(item,response):
    """Pure optional verification-metadata continuation for a single checksum sidecar.

    It binds the checksum to the exact approved Maven artifact URL. It cannot
    attest to provenance of caller-supplied bytes, verify the JAR, or grant
    launch permission. No retrieval occurs here.
    """
    require(isinstance(item,LoaderArtifact) and isinstance(response,Response),"sidecar input required")
    bases={FABRIC_MAVEN,QUILT_MAVEN,MOJANG_MAVEN}
    paths=[b+maven_path(item.coordinate) for b in bases]
    require(item.url in paths and item.path=="libraries/"+maven_path(item.coordinate)
            and item.checksum_url==item.url+".sha256","invalid sidecar destination")
    require(response.url==item.checksum_url and isinstance(response.body,bytes)
            and 0<len(response.body)<=512,"wrong sidecar endpoint or size")
    if response.expected_sha256 is not None:
        require(hashlib.sha256(response.body).hexdigest()==check_hash("sha256",response.expected_sha256),
                "sidecar pin mismatch")
    try:
        value=response.body.decode("ascii")
    except UnicodeError as e:
        raise MetadataError("invalid sidecar encoding") from e
    # Accept an exact bare hex checksum or standard checksum + exact leaf only.
    leaf=maven_path(item.coordinate).rsplit("/",1)[1]
    match=re.fullmatch(r"([0-9a-fA-F]{64})(?:[ \t]+\*?"+re.escape(leaf)+r")?[\r\n]*",value)
    require(match is not None,"invalid checksum sidecar")
    hashes={}
    for algorithm,digest_value in item.hashes:
        require(algorithm not in hashes,"duplicate stored checksum")
        hashes[algorithm]=check_hash(algorithm,digest_value)
    sizes=item.size
    if sizes is not None:
        integer(sizes,1,MAX_ARTIFACT,"loader artifact size")
    hashes,sizes=merge_evidence((hashes,sizes),({"sha256":match[1].lower()},None))
    return replace(item,hashes=tuple(sorted(hashes.items())),status=status(hashes,sizes))
