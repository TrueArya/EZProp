"""Fail-open startup updater for signed, app-only EZProp GitHub release bundles."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import stat
import subprocess
import sys
from contextlib import contextmanager
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler
from zipfile import BadZipFile, ZipFile

import launch_ezprop as launcher

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://github.com/TrueArya/EZProp/releases/"
MAX_ZIP = 48 * 1024 * 1024
MAX_EXPANDED = 96 * 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}\Z")
TAG = re.compile(r"v[0-9]+(?:\.[0-9]+){1,3}(?:-[A-Za-z0-9.-]+)?\Z")
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10))}
BUNDLE = "ezprop-app-update.zip"
MANIFEST = "ezprop-update.json"
SIGNATURE = "ezprop-update.sig"
KEY = "ezprop-release-public.xml"
LOCK = "requirements/windows-lock.txt"

VERIFY = r"""
$ErrorActionPreference='Stop'
$rsa=[System.Security.Cryptography.RSACryptoServiceProvider]::new()
$rsa.PersistKeyInCsp=$false
try {
    $rsa.FromXmlString([IO.File]::ReadAllText('trusted.xml'))
    if (!$rsa.PublicOnly -or $rsa.KeySize -lt 2048) {exit 2}
    $oid=[System.Security.Cryptography.CryptoConfig]::MapNameToOID('SHA256')
    if (!$rsa.VerifyData([IO.File]::ReadAllBytes('manifest.json'),$oid,[IO.File]::ReadAllBytes('manifest.sig'))) {exit 3}
} finally {$rsa.Dispose()}
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def allowed_url(url):
    p=urlsplit(url)
    return (p.scheme=="https" and (p.netloc=="release-assets.githubusercontent.com"
            or p.netloc=="github.com" and p.path.startswith("/TrueArya/EZProp/releases/")))


class ReleaseHops(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl):
            raise ValueError("unexpected release download location")
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def download(url,path,size):
    if not allowed_url(url):
        raise ValueError("unexpected release address")
    written=0
    import time
    deadline=time.monotonic()+45
    with build_opener(ReleaseHops()).open(url,timeout=5) as stream, path.open("wb") as file:
        while block:=stream.read1(65536):
            written+=len(block)
            if written>size or time.monotonic()>deadline:
                raise ValueError("release download exceeded its limit")
            file.write(block)


def verify_signature(folder):
    system=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32/WindowsPowerShell/v1.0/powershell.exe"
    result=subprocess.run([str(system),"-NoProfile","-NonInteractive","-Command",VERIFY],
                          cwd=folder,capture_output=True,timeout=12,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if result.returncode:
        raise ValueError("release signature failed verification")


def managed(name):
    if not isinstance(name,str) or len(name)>200:
        return False
    parts=name.split("/")
    if any(not re.fullmatch(r"[A-Za-z0-9_. -]{1,90}",p) or p.startswith(".") or p.endswith((" ","."))
           or p.split(".")[0].upper() in RESERVED for p in parts):
        return False
    # Do not update the verifier, trust key, launcher, dependency setup, or user files.
    if parts==["README.md"]:
        return True
    if parts[0]=="src":
        return (len(parts)==2 and parts[-1].endswith(".py")
                and parts[-1].casefold() not in {"startup_updater.py","setup_toolkits.py","setup_first_run.py",
                                      "setup_narration.py","setup_nvidia.py","launch_ezprop.py"})
    return (len(parts)>1 and parts[0] in {"assets","docs"}
            and PurePosixPath(name).suffix.lower() in
            {".svg",".md",".txt",".png",".jpg",".jpeg",".webp",".ico",".webmanifest",".html",".css",".js",".mp4"})


def decode_manifest(raw):
    value=json.loads(raw)
    if not isinstance(value,dict) or set(value)!={"sequence","tag","size","sha256","runtime_sha256"}:
        raise ValueError("invalid release manifest")
    if (type(value["sequence"]) is not int or not 1<=value["sequence"]<=2**31-1
            or not isinstance(value["tag"],str) or not TAG.fullmatch(value["tag"])
            or type(value["size"]) is not int or not 0<value["size"]<=MAX_ZIP
            or any(not isinstance(value[key],str) or not HEX.fullmatch(value[key])
                   for key in ("sha256","runtime_sha256"))):
        raise ValueError("invalid release metadata")
    return value


def destination(root,name):
    if not managed(name):
        raise ValueError("file is outside the updater's managed scope")
    p=root
    for part in name.split("/"):
        p=p/part
        if p.is_symlink() or p.is_junction():
            raise ValueError("managed path contains a filesystem link")
    if p.exists() and not p.is_file():
        raise ValueError("managed path conflicts with a directory")
    return p


def extract(bundle,target):
    inventory={}
    seen=set()
    with ZipFile(bundle) as zip_file:
        infos=zip_file.infolist()
        if not 1<=len(infos)<=500 or sum(info.file_size for info in infos)>MAX_EXPANDED:
            raise ValueError("unexpected bundle size")
        for info in infos:
            name=info.filename
            if (not managed(name) or name.casefold() in seen or info.is_dir()
                    or stat.S_ISLNK(info.external_attr>>16) or info.flag_bits&1):
                raise ValueError("unsafe or unexpected file in release bundle")
            file=target/name
            file.parent.mkdir(parents=True,exist_ok=True)
            with zip_file.open(info) as incoming,file.open("xb") as output:
                shutil.copyfileobj(incoming,output)
            if file.suffix==".py":
                compile(file.read_bytes(),name,"exec")
            inventory[name]=digest(file)
            seen.add(name.casefold())
    if not {"src/app.py","src/server.py","README.md"}.issubset(inventory):
        raise ValueError("release bundle is incomplete")
    return inventory


def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,delete=False) as temp:
        file=Path(temp.name)
        temp.write(data)
    try:
        os.replace(file,path)
    finally:
        file.unlink(missing_ok=True)


def state(path):
    if not path.is_file():
        return {"sequence":0,"files":{}}
    stored=json.loads(path.read_bytes())
    if (not isinstance(stored,dict) or type(stored.get("sequence")) is not int
            or not isinstance(stored.get("files"),dict) or len(stored["files"])>500
            or any(not managed(n) or not isinstance(d,str) or not HEX.fullmatch(d) for n,d in stored["files"].items())):
        raise ValueError("invalid installed-release record")
    return stored


def restore(root, work):
    journal=work/"pending.json"
    if not journal.is_file():
        return False
    staged=json.loads(journal.read_bytes())
    if not isinstance(staged,dict) or set(staged)!={"sequence","files"} or type(staged["sequence"]) is not int:
        raise ValueError("invalid rollback record")
    if state(work/"state.json")["sequence"]==staged["sequence"]:
        journal.unlink()
        return False
    manifest=staged["files"]
    if (not isinstance(manifest,dict) or len(manifest)>1000 or
            any(not managed(name) or type(existed) is not bool for name,existed in manifest.items())):
        raise ValueError("invalid rollback record")
    for name,was_present in manifest.items():
        target=destination(root,name)
        if was_present:
            atomic(target,(work/"previous"/name).read_bytes())
        else:
            target.unlink(missing_ok=True)
    journal.unlink()
    return True


def install(root,work,staged,previous,next_state):
    files=next_state["files"]
    removed=[]
    new_keys={name.casefold() for name in files}
    for name,old_hash in previous["files"].items():
        if name.casefold() in new_keys:
            continue
        target=destination(root,name)
        if target.is_file() and digest(target)==old_hash:
            removed.append(name)
    changes={}
    for name in (*files,*removed):
        target=destination(root,name)
        if target.is_file():
            atomic(work/"previous"/name,target.read_bytes())
        changes[name]=target.is_file()
    atomic(work/"pending.json",json.dumps({"sequence":next_state["sequence"],"files":changes}).encode("ascii"))
    try:
        for name in files:
            atomic(destination(root,name),(staged/name).read_bytes())
        for name in removed:
            destination(root,name).unlink()
    except Exception:
        restore(root,work)
        raise
    return len(removed)


def check_updates(root,work):
    key=root/KEY
    if not key.is_file() or key.is_symlink() or not 0<key.stat().st_size<=4096:
        return None
    installed=state(work/"state.json")
    with TemporaryDirectory(prefix="ezprop-verified-update-") as temp:
        folder=Path(temp)
        download(BASE+"latest/download/"+MANIFEST,folder/"manifest.json",16384)
        download(BASE+"latest/download/"+SIGNATURE,folder/"manifest.sig",4096)
        shutil.copyfile(key,folder/"trusted.xml")
        verify_signature(folder)
        release=decode_manifest((folder/"manifest.json").read_bytes())
        if release["sequence"]<=installed["sequence"]:
            return None
        if digest(root/LOCK)!=release["runtime_sha256"]:
            raise ValueError("this release needs new prerequisites; use its manual setup")
        bundle=folder/BUNDLE
        download(BASE+"download/"+release["tag"]+"/"+BUNDLE,bundle,release["size"])
        if bundle.stat().st_size!=release["size"] or digest(bundle)!=release["sha256"]:
            raise ValueError("release package checksum did not match")
        files=extract(bundle,folder/"payload")
        new_state={"sequence":release["sequence"],"files":files}
        removed=install(root,work,folder/"payload",installed,new_state)
        return new_state,release["tag"],removed


def app_port_available():
    try:
        with socket.socket() as listener:
            if hasattr(socket,"SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            port = launcher.port_number(os.environ.get("EZPROP_LAUNCH_PORT")) or launcher.PORT
            listener.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


class StartupBusy(Exception):
    pass


@contextmanager
def lock(path):
    import msvcrt
    with path.open("ab+") as f:
        f.seek(0)
        # Windows permits locking past EOF; no lock bytes need to be written.
        try:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as exc:
            raise StartupBusy from exc
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)


def launch():
    return subprocess.call([sys.executable,str(ROOT/"src/setup_toolkits.py"),*sys.argv[1:]],cwd=ROOT)


def main():
    if os.name != "nt" or "--check" in sys.argv[1:]:
        return launch()
    if existing := launcher.running_port():
        return launcher.open_browser(existing)
    requested = launcher.port_number(os.environ.pop("EZPROP_RESTART_PORT", ""))
    port = launcher.select_port(fixed=requested)
    if port is None:
        return launcher.report_busy()
    os.environ["EZPROP_LAUNCH_PORT"] = str(port)
    if (ROOT / ".git").exists() or sys.argv[1:] or not app_port_available():
        return launch()
    work=ROOT/"data"/"startup-updates"
    if not (ROOT/KEY).is_file() and not (work/"pending.json").is_file():
        return launch()
    if work.is_symlink() or work.is_junction() or (ROOT/"data").is_symlink() or (ROOT/"data").is_junction():
        print("EZProp update skipped: its update folder is redirected.")
        return launch()
    try:
        work.mkdir(parents=True,exist_ok=True)
        with lock(work/"startup.lock"):
            # Recheck after waiting for the installation lock: never update a live copy.
            if existing := launcher.running_port():
                return launcher.open_browser(existing)
            if not app_port_available():
                return launcher.report_busy()
            with lock(launcher.instance_lock_path()):
                restore(ROOT,work)
                try:
                    changed=check_updates(ROOT,work)
                except HTTPError as exc:
                    if exc.code!=404: print("Could not check EZProp updates. Starting the installed copy.")
                    changed=None
                except (OSError,ValueError,BadZipFile,subprocess.SubprocessError):
                    print("Could not verify or install the EZProp update. Starting the installed copy.")
                    changed=None
            result=launch()
            if not changed:
                return result
            if result!=0 and app_port_available():
                with lock(launcher.instance_lock_path()):
                    restore(ROOT,work)
                print("The update could not start. Restored the previous EZProp build.")
                return launch()
            atomic(work/"state.json",json.dumps(changed[0]).encode("ascii"))
            (work/"pending.json").unlink()
            print(f"Updated EZProp to {changed[1]}; retired {changed[2]} obsolete app files.")
            return result
    except StartupBusy:
        print("EZProp is already starting. Try again in a moment.")
        return launcher.ALREADY_OPEN
    except (OSError,ValueError):
        # If a rollback remains pending, fail closed rather than launch a partially replaced build.
        if (work/"pending.json").exists():
            print("EZProp could not safely finish recovering an update. Close other EZProp windows and retry.")
            return 1
        return launch()


if __name__=="__main__":
    raise SystemExit(main())
