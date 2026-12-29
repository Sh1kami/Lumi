"""Source-only Windows preflight. Never opens a native backend or launches a game."""
import argparse
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

SOURCE_COMMIT="76b51bc9533ad821cc65c645fc21ce54cf3062a0"
SOURCE_TREE="95899ac3676587109d4183de33d11c7ce8ecc8e9"
MODULES=("test_planner","test_metadata","test_loader_metadata","test_public_metadata","test_windows_staging_plan")
COUNT=101
ART_SHA="aafed6473ef1a5520f890997322c7edebdcc419b8ea5d573459a9f967df65e6e"
NODE_VERSION="24.24.0"
STAGE="startup"

class QAError(RuntimeError):
    pass

def require(ok,label):
    if not ok:raise QAError(label)

def mark(stage):
    global STAGE
    STAGE=stage
    print("STAGE "+stage,flush=True)

def cached_node(cache):
    """Use the exact preinstalled x64 runtime, never PATH or a download fallback."""
    require(cache.is_absolute() and cache.is_dir(),"hosted tool cache unavailable")
    base=cache.resolve(strict=True)
    version_dir=base/"node"/NODE_VERSION
    marker=version_dir/"x64.complete"
    target=version_dir/"x64"/"node.exe"
    require(marker.is_file() and target.is_file(),"required cached Node 24.24.0 x64 missing")
    require(target.resolve(strict=True)==target and marker.resolve(strict=True)==marker,"cached Node path identity mismatch")
    return target

def node_result_ok(result):
    if result.returncode!=0:return False
    expected={b"tests":6,b"pass":6,b"fail":0,b"cancelled":0,b"skipped":0,b"todo":0}
    for label,value in expected.items():
        counts=re.findall(rb"(?m)^# "+label+rb" ([0-9]+)\r?$",result.stdout)
        if counts!=[str(value).encode("ascii")]:return False
    return True

def git(source,*args):
    return subprocess.check_output(["git","-C",str(source),*args],timeout=20)

def extract(source,root):
    require(git(source,"rev-parse","HEAD").decode().strip()==SOURCE_COMMIT,"source commit mismatch")
    require(git(source,"rev-parse","HEAD^{tree}").decode().strip()==SOURCE_TREE,"source tree mismatch")
    raw=git(source,"archive","--format=zip","HEAD")
    require(len(raw)<1_000_000,"archive exceeds source bound")
    dest=root/"Lumi QA source";dest.mkdir()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries=z.infolist();require(len(entries)<100,"archive count bound")
        names=set();total=0
        for item in entries:
            name=item.filename;q=PurePosixPath(name);canonical=name.rstrip("/").casefold()
            require(not q.is_absolute() and ":" not in name and "\\" not in name and
                    all(x not in ("",".","..") for x in q.parts),"invalid archive path")
            require(canonical not in names,"duplicate path");names.add(canonical)
            require(stat.S_IFMT(item.external_attr>>16) in (0,stat.S_IFREG,stat.S_IFDIR),"nonregular member")
            total+=item.file_size;require(total<1_500_000 and item.file_size<300_000,"archive size bound")
        require(z.testzip() is None,"archive CRC failure")
        for item in entries:
            target=dest.joinpath(*PurePosixPath(item.filename).parts)
            if item.is_dir():target.mkdir(parents=True,exist_ok=True)
            else:
                target.parent.mkdir(parents=True,exist_ok=True)
                with target.open("xb") as f:f.write(z.read(item))
    art=(dest/"preview"/"hero.webp").read_bytes()
    require(len(art)==210624 and hashlib.sha256(art).hexdigest()==ART_SHA,"exact local source image mismatch")
    return dest

def deny_network(*args,**kwargs):
    raise RuntimeError("Network access forbidden in this pure fixture suite")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--hosted-windows",required=True,action="store_true")
    arg=parser.parse_args()
    require(os.name=="nt" and os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_OS")=="Windows" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted",
            "GitHub-hosted Windows required")
    require(sys.version_info>=(3,11),"preinstalled Python 3.11+ required")
    rootdir=Path(os.environ["RUNNER_TEMP"])
    require(rootdir.is_absolute() and rootdir.is_dir(),"runner temp missing")
    with tempfile.TemporaryDirectory(prefix="lumi-pure-qa-",dir=rootdir) as tmp:
        root=Path(tmp);mark("source-identity-and-extraction");dest=extract(arg.source.resolve(),root)
        # Test imports use only the exact extracted public source.
        sys.path.insert(0,str(dest))
        for key,sub in {"LOCALAPPDATA":"local","APPDATA":"roaming","USERPROFILE":"profile","HOME":"profile","TEMP":"temp","TMP":"temp","TMPDIR":"temp"}.items():
            d=root/sub;d.mkdir(exist_ok=True);os.environ[key]=str(d)
        os.environ["NO_PROXY"]="127.0.0.1,localhost"
        mark("python-pure-suite-and-windows-refusal")
        with patch("socket.create_connection",side_effect=deny_network),patch("socket.socket.connect",side_effect=deny_network),patch("socket.socket.connect_ex",side_effect=deny_network),patch("socket.getaddrinfo",side_effect=deny_network):
            suite=unittest.defaultTestLoader.loadTestsFromNames(MODULES)
            require(suite.countTestCases()==COUNT,"exact source test count mismatch")
            # Buffer output; no test source, paths, fixtures or external details printed.
            out=io.StringIO();result=unittest.TextTestRunner(stream=out,verbosity=0).run(suite)
            require(result.testsRun==COUNT and result.wasSuccessful() and not result.skipped,"pure Windows source tests failed")
            import backend
            private=root/"must-not-exist"
            try:backend.Backend(private)
            except backend.BackendError as e:
                require(str(e)=="Linux prototype only; Windows native backend not available","Windows refusal mismatch")
            else:raise RuntimeError("Windows backend unexpectedly accepted")
            require(not private.exists(),"Windows refusal touched filesystem")
        print("PASS 101 pure Python source tests, blocked network and clean Windows native refusal",flush=True)
        names={"PATH","SYSTEMROOT","WINDIR","COMSPEC","PATHEXT","PROCESSOR_ARCHITECTURE","NUMBER_OF_PROCESSORS","LOCALAPPDATA","APPDATA","USERPROFILE","HOME","TEMP","TMP","TMPDIR"}
        env={k:v for k,v in os.environ.items() if k.upper() in names}
        mark("cached-node-runtime")
        node=cached_node(Path(os.environ.get("RUNNER_TOOL_CACHE","")))
        runtime=subprocess.check_output([str(node),"-p","process.platform+'/'+process.arch+'/'+process.version"],env=env,timeout=10).decode("ascii").strip()
        require(runtime=="win32/x64/v"+NODE_VERSION,"cached Node platform, architecture or version mismatch")
        print("PASS exact preinstalled Node 24.24.0 x64 for Windows",flush=True)
        mark("node-pure-preview-suite")
        result=subprocess.run([str(node),"--test","--test-reporter=tap","preview/instance.test.mjs"],cwd=dest,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45)
        require(node_result_ok(result),"Node source regression failed (exit or exact TAP counts)")
        print("PASS 6 pure preview state tests; no game, account, native UI or install",flush=True)
    print("NOT VERIFIED: native Windows backend/staging, real provider, actual downloads, Java/Fabric/game launch, installer or updater",flush=True)

if __name__=="__main__":
    try:main()
    except QAError as e:sys.exit("FAIL "+STAGE+": "+str(e))
    except (Exception,KeyboardInterrupt):sys.exit("FAIL "+STAGE+": unexpected error; no user data or secrets logged.")
