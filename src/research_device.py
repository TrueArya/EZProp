"""Device-bound research history. The nickname is not a credential."""
import hashlib
import json
import os
import secrets
from tempfile import NamedTemporaryFile
from pathlib import Path

from filelock import FileLock
import research_cloud as cloud

def enabled():
    return os.name == "nt" and os.getenv("EZPROP_DEVICE_RESEARCH") == "1"

def device_key(base, *, create=False):
    from workspace import storage
    if not enabled() or not cloud.ORIGIN_RE.fullmatch(base or ""):
        return None
    path = storage() / "research-devices" / (hashlib.sha256(base.encode()).hexdigest()+".dpapi")
    def read():
        if not path.is_file() or path.is_symlink() or path.stat().st_size>4096:
            raise ValueError("This research device key cannot be read.")
        value=cloud._windows_crypt(path.read_bytes()).decode("ascii")
        if not cloud.KEY_RE.fullmatch(value):
            raise ValueError("This research device key is invalid.")
        return value
    if path.exists():
        return read()
    if not create:
        return None
    path.parent.mkdir(parents=True,exist_ok=True)
    with FileLock(str(path)+".lock",timeout=3):
        if path.exists():
            return read()
        value=secrets.token_hex(32)
        with NamedTemporaryFile(dir=path.parent,delete=False) as f:
            tmp=Path(f.name)
        try:
            tmp.write_bytes(cloud._windows_crypt(value.encode("ascii"),True))
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)
        return value

def history(base):
    from research_receipts import parse
    if not cloud.connection_username() or not (secret:=device_key(base)):
        raise ValueError("Connect with a research username on this device first.")
    value=json.loads(cloud._call(base,"READER","/v1/device-history",max_size=32768,device=secret))
    if (not isinstance(value,dict) or set(value)!={"v","items","more"} or value["v"]!=1
            or not isinstance(value["items"],list) or len(value["items"])>20
            or type(value["more"]) is not bool):
        raise ValueError("Invalid research history.")
    return [parse(json.dumps(row)) for row in value["items"]],value["more"]
