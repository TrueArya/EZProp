"""Optional HTTPS transport for shared public research; local storage remains the fallback."""
import ctypes as c
import json
from tempfile import NamedTemporaryFile
from functools import lru_cache
import os
from pathlib import Path
import re
from time import monotonic
from urllib import error, request
from uuid import uuid4

ORIGIN_RE = re.compile(r"https://[a-z0-9-]+\.[a-z0-9-]+\.workers\.dev\Z")
KEY_RE = re.compile(r"[a-f0-9]{64}\Z")

class _Blob(c.Structure):
    _fields_ = [("size", c.c_ulong), ("data", c.POINTER(c.c_ubyte))]

def _windows_crypt(data, encrypt=False):
    buf = (c.c_ubyte * len(data)).from_buffer_copy(data)
    src, dst = _Blob(len(buf), buf), _Blob()
    lib = c.WinDLL("crypt32", use_last_error=True)
    call = lib.CryptProtectData if encrypt else lib.CryptUnprotectData
    if not call(c.byref(src), None, None, None, None, 1, c.byref(dst)):
        raise OSError("Could not open this Windows user's research key.")
    try:
        return c.string_at(dst.data, dst.size)
    finally:
        c.windll.kernel32.LocalFree(c.cast(dst.data, c.c_void_p))

def _config():
    from workspace import storage
    return storage() / "research-connection.dpapi"

def _stored():
    if os.name != "nt":
        return None
    try:
        p = _config()
        if not p.is_file():
            return None
        if p.is_symlink() or p.stat().st_size > 4096:
            return {}
        value = json.loads(_windows_crypt(p.read_bytes()))
        if not isinstance(value,dict) or set(value) != {"url","reader","contributor"}:
            return {}
        return value
    except (OSError,ValueError):
        return {}

def _save(value):
    p = _config()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = _windows_crypt(json.dumps(value).encode("ascii"), True)
    with NamedTemporaryFile(dir=p.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(data)
    try:
        os.replace(temp,p)
    finally:
        temp.unlink(missing_ok=True)
    _fetch.cache_clear()

def connect(url, reader, contributor=""):
    from research_counts import MAX_METADATA_BYTES, decode_cloud
    url, reader, contributor = url.strip().rstrip("/"), reader.strip(), contributor.strip()
    if os.name != "nt":
        raise ValueError("The connection form requires Windows. Use protected environment settings instead.")
    if not ORIGIN_RE.fullmatch(url) or not KEY_RE.fullmatch(reader):
        raise ValueError("Enter a valid Cloudflare Worker URL and reader key.")
    if contributor and (not KEY_RE.fullmatch(contributor) or contributor == reader):
        raise ValueError("Use a separate contributor key.")
    decode_cloud(_call(url, "READER", "/v1/approved", max_size=MAX_METADATA_BYTES, key=reader))
    _save({"url":url,"reader":reader,"contributor":contributor})

def disconnect():
    _save({"url":"","reader":"","contributor":""})

def origin():
    config = _stored()
    if config is not None:
        value = config.get("url","")
        return value if isinstance(value,str) and ORIGIN_RE.fullmatch(value) else None
    return _configured_origin()

def _configured_origin():
    value = os.getenv("EZPROP_RESEARCH_ORIGIN", "").strip().rstrip("/")
    return value if ORIGIN_RE.fullmatch(value) else None

def operator_setup_available():
    return bool(_configured_origin() and _configured_role_key("READER"))

def connect_using_operator_setup():
    base, key = _configured_origin(), _configured_role_key("READER")
    if not base or not key:
        raise ValueError("This device has no connection set up by the operator.")
    connect(base, key, _configured_role_key("CONTRIBUTOR") or "")

def role_key(role):
    # An enrolled app only receives reader or contributor keys, never the curator key.
    if role not in ("READER", "CONTRIBUTOR"):
        return None
    config = _stored()
    if config is not None:
        value = config.get(role.lower(),"")
        return value if isinstance(value,str) and KEY_RE.fullmatch(value) else None
    return _configured_role_key(role)

def _configured_role_key(role):
    value = os.getenv(f"EZPROP_RESEARCH_{role}_KEY", "").strip()
    filename = os.getenv(f"EZPROP_RESEARCH_{role}_KEY_FILE", "").strip()
    if not value and filename and os.name == "nt":
        try:
            path = Path(filename)
            if path.is_absolute() and not path.is_symlink() and path.is_file():
                with path.open("rb") as stream:
                    data = stream.read(4097)
                if 0 < len(data) <= 4096:
                    value = _windows_crypt(data).decode("ascii")
        except (ValueError, OSError):
            return None
    return value if KEY_RE.fullmatch(value) else None

class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def _call(base, role, path, *, payload=None, max_size=0, key=None):
    if not ORIGIN_RE.fullmatch(base):
        raise ValueError("Private research is not configured.")
    key = key or role_key(role)
    if key is None:
        raise ValueError("This device has no permission for private research.")
    headers = {"Authorization": "Bearer " + key, "User-Agent": "EZProp-Research/1.0"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
        headers["X-EZProp-Bundle"] = f"ezprop-contribution-{uuid4().hex}.json"
    req = request.Request(base + path, data=payload, headers=headers)
    try:
        with request.build_opener(_NoRedirect()).open(req, timeout=4) as resp:
            if resp.status != (204 if payload is not None else 200):
                raise OSError("The research gateway returned an unexpected status.")
            data = resp.read(max_size + 1)
    except (error.URLError, TimeoutError) as exc:
        raise OSError("Private research is temporarily unavailable.") from exc
    if len(data) > max_size:
        raise ValueError("Research reply exceeds the allowed size.")
    return data

@lru_cache(maxsize=3)
def _fetch(base, key_tag, tick, max_size):
    # Cache successful results only; a stale cached role cannot authorize an opt-out.
    return _call(base, "READER", "/v1/approved", max_size=max_size)

def read(base, max_size):
    import hashlib
    key = role_key("READER")
    if key is None:
        raise ValueError("No reader key is configured.")
    return _fetch(base, hashlib.sha256(key.encode()).digest(), int(monotonic()) // 600, max_size)

def submit(base, payload):
    _call(base, "CONTRIBUTOR", "/v1/contributions", payload=payload)

def destination():
    base = origin()
    return base if base and role_key("CONTRIBUTOR") else None
