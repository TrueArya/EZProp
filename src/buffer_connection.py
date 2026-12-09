"""Opt-in, draft-only Buffer authorization for the desktop app."""
import base64
import hashlib
import os
import re
import secrets
import threading
from time import monotonic
from urllib.parse import urlencode, urlsplit

import requests
from starlette.responses import RedirectResponse, Response

COOKIE = "ezprop_buffer_session"
AUTH = "https://auth.buffer.com/auth"
TOKEN = "https://auth.buffer.com/token"
SCOPES = "account:read posts:write assets:write"
LOCK = threading.Lock()
PENDING = {}
CONNECTED = {}


def config():
    client = os.getenv("BUFFER_OAUTH_CLIENT_ID", "").strip()
    origin = os.getenv("BUFFER_OAUTH_ORIGIN", "").strip().rstrip("/")
    registered = os.getenv("BUFFER_OAUTH_REDIRECT_URI", "").strip()
    if registered:
        try:
            parts = urlsplit(registered)
            port = int(os.getenv("EZPROP_LOCAL_PORT", "5000"))
            if (not client or not 1024 <= port <= 65535 or parts.scheme != "https"
                    or not parts.hostname or "." not in parts.hostname or parts.netloc != parts.hostname
                    or parts.hostname in {"127.0.0.1", "localhost"}
                    or not re.fullmatch(r"/[A-Za-z0-9_/-]*callback[.]html", parts.path)
                    or parts.query or parts.fragment or not registered.isascii()):
                return None
            return client, f"http://localhost:{port}"
        except ValueError:
            return None
    try:
        parts = urlsplit(origin)
        if not client or parts.scheme != "https" or parts.hostname not in {"localhost", "127.0.0.1"} or parts.username is not None:
            return None
        if parts.path or parts.query or parts.fragment or not origin.isascii():
            return None
        parts.port
    except ValueError:
        return None
    return client, origin


def _redirect_uri(origin):
    if origin.startswith("http://localhost:"):
        return os.getenv("BUFFER_OAUTH_REDIRECT_URI", "").strip()
    return origin + "/buffer/callback"


def _prune(now):
    for cache in (PENDING, CONNECTED):
        for key in tuple(cache):
            if cache[key][0] <= now:
                cache.pop(key, None)


def token_for(browser):
    if not browser:
        return None
    with LOCK:
        _prune(monotonic())
        item = CONNECTED.get(browser)
        return item[1] if item else None


def forget(browser):
    if browser:
        with LOCK:
            CONNECTED.pop(browser, None)
            PENDING.pop(browser, None)


def _response(where):
    return RedirectResponse(where, status_code=303, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })


def _accept(request):
    cfg = config()
    return cfg if cfg and request.headers.get("host", "").lower() == urlsplit(cfg[1]).netloc.lower() else None


def start(request):
    cfg = _accept(request)
    if not cfg:
        return Response("Open EZProp at its configured HTTPS address to connect Buffer.", status_code=404)
    client, origin = cfg
    browser = secrets.token_urlsafe(32)
    state = secrets.token_urlsafe(32)
    if origin.startswith("http://localhost:"):
        state = f"ezp1.{urlsplit(origin).port}.{state}"
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    now = monotonic()
    with LOCK:
        _prune(now)
        if len(PENDING) >= 32:
            return Response("Too many pending Buffer connections. Try again shortly.", status_code=429)
        prior = request.cookies.get(COOKIE)
        CONNECTED.pop(prior, None)
        PENDING.pop(prior, None)
        PENDING[browser] = (now + 300, state, verifier)
    response = _response(AUTH + "?" + urlencode({
        "client_id": client, "redirect_uri": _redirect_uri(origin), "response_type": "code",
        "scope": SCOPES, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    }))
    response.set_cookie(COOKIE, browser, secure=True, httponly=True, samesite="lax", path="/")
    return response


def callback(request):
    cfg = _accept(request)
    if not cfg:
        return Response(status_code=404)
    browser = request.cookies.get(COOKIE)
    state = request.query_params.get("state", "")
    code = request.query_params.get("code", "")
    now = monotonic()
    with LOCK:
        _prune(now)
        pending = PENDING.get(browser)
        if not pending or len(state) > 128 or not state.isascii() or not secrets.compare_digest(pending[1], state):
            return _response("/?buffer=not_connected")
        PENDING.pop(browser, None)
    if not code or len(code) > 4096 or request.query_params.get("error"):
        return _response("/?buffer=not_connected")
    client, origin = cfg
    try:
        res = requests.post(TOKEN, data={
            "grant_type": "authorization_code", "client_id": client,
            "redirect_uri": _redirect_uri(origin),
            "code": code, "code_verifier": pending[2],
        }, timeout=20, allow_redirects=False)
        if res.status_code != 200:
            return _response("/?buffer=not_connected")
        value = res.json()
        token = value.get("access_token")
        expiry = min(3600, int(value.get("expires_in", 0)))
        if not isinstance(token, str) or not token or expiry <= 0:
            return _response("/?buffer=not_connected")
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        return _response("/?buffer=not_connected")
    with LOCK:
        if len(CONNECTED) >= 32:
            return _response("/?buffer=not_connected")
        CONNECTED[browser] = (monotonic() + expiry, token)
    return _response("/?buffer=connected")
