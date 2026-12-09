"""Optional HTTPS transport for shared public research; local storage remains the fallback."""
import ctypes as c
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

def _unprotect(data):
    buf = (c.c_ubyte * len(data)).from_buffer_copy(data)
    src, dst = _Blob(len(buf), buf), _Blob()
    if not c.WinDLL("crypt32").CryptUnprotectData(c.byref(src), None, None, None, None, 1, c.byref(dst)):
        raise OSError("Could not open this Windows user's research key.")
    try:
        return c.string_at(dst.data, dst.size).decode("ascii")
    finally:
        c.windll.kernel32.LocalFree(c.cast(dst.data, c.c_void_p))

def origin():
    value = os.getenv("EZPROP_RESEARCH_ORIGIN", "").strip().rstrip("/")
    return value if ORIGIN_RE.fullmatch(value) else None

def role_key(role):
    # An enrolled app only receives reader or contributor keys, never the curator key.
    if role not in ("READER", "CONTRIBUTOR"):
        return None
    value = os.getenv(f"EZPROP_RESEARCH_{role}_KEY", "").strip()
    filename = os.getenv(f"EZPROP_RESEARCH_{role}_KEY_FILE", "").strip()
    if not value and filename and os.name == "nt":
        try:
            path = Path(filename)
            if path.is_absolute() and not path.is_symlink() and path.is_file():
                with path.open("rb") as stream:
                    data = stream.read(4097)
                if 0 < len(data) <= 4096:
                    value = _unprotect(data)
        except (ValueError, OSError):
            return None
    return value if KEY_RE.fullmatch(value) else None

class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def _call(base, role, path, *, payload=None, max_size=0):
    if not ORIGIN_RE.fullmatch(base):
        raise ValueError("Private research is not configured.")
    key = role_key(role)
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
