import argparse
import getpass
import os
import re
import tempfile
import threading
from contextlib import ExitStack, asynccontextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import streamlit as st
from filelock import FileLock, Timeout
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from jobs import worker
from social_suggestions import active as shorts_research_active, research_worker
import launch_ezprop as launcher
from launch_ezprop import ALREADY_OPEN, INSTANCE, is_available
from publishing import read_review
import buffer_connection
import update_control
from workspace import (
    COOKIE, LOCAL_OWNER, PROJECT_ID, SESSION_SECONDS, create_account, local_mode,
    project_root, session_owner, sign_in, sign_out,
)


def request_owner(request):
    return LOCAL_OWNER if local_mode() else session_owner(request.cookies.get(COOKIE))


def buffer_start(request):
    return buffer_connection.start(request) if local_mode() else Response(status_code=404)


def buffer_callback(request):
    return buffer_connection.callback(request) if local_mode() else Response(status_code=404)


def launcher_status(request):
    if not local_mode():
        return Response(status_code=404)
    return JSONResponse({"local_instance": INSTANCE})


class ProtectUploads:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        from starlette.concurrency import run_in_threadpool

        if scope["type"] == "http" and scope["path"].startswith("/_stcore/upload_file/"):
            if not await run_in_threadpool(request_owner, Request(scope)):
                await Response(status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


ASSETS = Path(__file__).resolve().parents[1] / "assets"
STUDIO = ASSETS / "studio"
ICONS = """<link rel="icon" href="/studio/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/studio/apple-touch-icon.png">
<link rel="manifest" href="/studio/manifest.webmanifest">
<meta name="theme-color" content="#141019">
<link rel="stylesheet" href="/studio/tokens.css">"""
BOOT = """<div id="ez-boot" role="status" aria-label="Opening EZProp"><svg viewBox="0 0 64 64" aria-hidden="true">
<g stroke-width="5" stroke-linejoin="round">
<path class="keep" d="M13 11.5 32.2 22.4 22.6 47 13 52.5Z" fill="#FFC4A3" stroke="#FFC4A3"/>
<path class="cut" d="M43 24.6 55.5 32 32.6 45.4Z" fill="#CDBDF8" stroke="#CDBDF8"/></g></svg></div>"""


@lru_cache
def studio_page():
    """Streamlit's own page with EZProp's identity, so nothing unbranded flashes before the app connects."""
    page = Path(st.__file__).with_name("static").joinpath("index.html").read_text(encoding="utf-8")
    page = page.replace("<title>Streamlit</title>", "<title>EZProp</title>")
    page = page.replace('<link rel="shortcut icon" href="./favicon.png" />', "")
    page = page.replace("</head>", f"""{ICONS}
<script defer src="/studio/media.js"></script>
<script defer src="/studio/studio.js"></script>
</head>""")
    # Streamlit appends its styles to the head while it runs. Styles in the body come later, so EZProp's win ties.
    return page.replace('<div id="root"></div>', f"""<div id="root"></div>
<link rel="stylesheet" href="/studio/media.css">
<link rel="stylesheet" href="/studio/studio.css">
{BOOT}""")


def studio(request):
    if request_owner(request) is None:
        return RedirectResponse("/account/login")
    return HTMLResponse(studio_page(), headers={"Cache-Control": "no-cache"})


def static_file(root, asset):
    path = (root / asset).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return Response(status_code=404)
    media_type = "application/manifest+json" if path.suffix == ".webmanifest" else None
    return FileResponse(path, media_type=media_type,
                        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


def studio_asset(request):
    return static_file(STUDIO, request.path_params["asset"])


def favicon(request):
    return static_file(STUDIO, "favicon.ico")


def login_page(message="", status=200):
    error = f'<p role="alert">{message}</p>' if message else ""
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in · EZProp</title>
{ICONS}
<link rel="stylesheet" href="/studio/controls.css">
<link rel="stylesheet" href="/studio/login.css">
</head><body><main>
<img class="mark" src="/studio/mark.svg" alt="" width="56" height="56">
<h1>Sign in to EZProp</h1>{error}
<form method="post">
  <label class="ez-field">Username<input name="username" autocomplete="username" maxlength="128" required autofocus></label>
  <label class="ez-field">Password<input name="password" type="password" autocomplete="current-password" maxlength="128" required></label>
  <button class="ez-button is-primary">Sign in</button>
</form></main><img class="art" src="/studio/hero.svg" alt=""></body></html>""", status_code=status, headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; style-src 'self'; img-src 'self' data:; manifest-src 'self'; "
                                   "form-action 'self'; frame-ancestors 'none'",
    })


def login(request: Request):
    # Starlette runs sync handlers in its thread pool, including the password hash.
    return RedirectResponse("/") if request_owner(request) else login_page()


async def login_submit(request: Request):
    from starlette.concurrency import run_in_threadpool

    configured = os.getenv("EZPROP_ORIGIN", "")
    origin = request.headers.get("origin")
    allowed = configured or f"{request.url.scheme}://{request.url.netloc}"
    if origin != allowed or (not configured and request.url.hostname not in {"localhost", "127.0.0.1", "::1"}):
        return Response(status_code=403)
    # The login form contains two short URL-encoded fields.
    if request.headers.get("content-type") != "application/x-www-form-urlencoded":
        return Response(status_code=415)
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or int(size) > 4096:
        return Response(status_code=413)
    async with request.form() as form:
        token = await run_in_threadpool(
            sign_in, str(form.get("username", "")), str(form.get("password", "")),
            request.client.host if request.client else "unknown",
        )
    if not token:
        return login_page("Sign-in failed. Check your credentials or try again in a few minutes.", 401)
    await run_in_threadpool(sign_out, request.cookies.get(COOKIE))
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                        secure=allowed.startswith("https://"), samesite="lax")
    return response


def media(request: Request):
    owner = request_owner(request)
    if owner is None:
        return Response(status_code=401)
    project, clip = request.path_params["project"], request.path_params["clip"]
    if not PROJECT_ID.fullmatch(project) or not re.fullmatch(r"clip-[0-9]+\.mp4", clip):
        return Response(status_code=404)
    root = project_root(owner).resolve()
    path = (root / project / clip).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return Response(status_code=404)
    download = request.query_params.get("download") == "1"
    if download:
        clip_id = str(int(clip.removeprefix("clip-").removesuffix(".mp4")))
        decision = read_review(root / project)["clips"].get(clip_id, {}).get("decision")
        if decision != "Approved":
            return Response(status_code=404)
    return FileResponse(path, media_type="video/mp4", filename=clip if download else None, headers={
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
    })


def clip_editor(request):
    if not local_mode():
        return Response(status_code=404)
    asset = request.path_params["asset"] or "index.html"
    if asset == "assets/sample.mp4":
        return static_file(ASSETS / "samples", "sample.mp4")
    return static_file(ASSETS / "clip_editor", asset)


@asynccontextmanager
async def lifespan(app):
    stop = threading.Event()
    thread = threading.Thread(target=worker, args=(stop,), daemon=True, name="ezprop-jobs")
    thread.start()
    if shorts_research_active():
        threading.Thread(target=research_worker, args=(stop,), daemon=True, name="ezprop-shorts-research").start()
    try:
        yield
    finally:
        stop.set()


def busy_port():
    print("Error: Port full find another")
    print(f"Error code: {ALREADY_OPEN}")
    return ALREADY_OPEN


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true", help="Use the existing single-user library on loopback.")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--create-account", metavar="USERNAME")
    args = parser.parse_args()
    if args.create_account:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            parser.error("Passwords must match.")
        try:
            create_account(args.create_account, password)
        except ValueError as error:
            parser.error(str(error))
        print("Account created.")
        return
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535.")
    origin = os.getenv("EZPROP_ORIGIN", "")
    config = {"server.address": "127.0.0.1", "server.port": args.port}
    if origin:
        parts = urlsplit(origin)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.path or parts.query or parts.fragment):
            parser.error("EZPROP_ORIGIN must be the public HTTPS origin without a trailing slash.")
        config.update({"browser.serverAddress": parts.hostname, "browser.serverPort": parts.port or 443})
    os.environ["EZPROP_SERVER"] = "1"
    os.environ["EZPROP_LOCAL"] = "1" if args.local else "0"
    os.environ["EZPROP_LOCAL_PORT"] = str(args.port)
    # Hold the startup lock for the server's lifetime. A duplicate must not
    # enter Streamlit lifespan or claim jobs if it cannot own this port.
    lock_dir = Path(tempfile.gettempdir())
    try:
        with ExitStack() as locks:
            port_lock = FileLock(str(lock_dir / f"ezprop-loopback-{args.port}.lock"))
            port_lock.acquire(timeout=0)
            locks.callback(port_lock.release)
            if args.local:
                instance_lock = FileLock(str(lock_dir / f"ezprop-instance-{INSTANCE}.lock"))
                instance_lock.acquire(timeout=0)
                locks.callback(instance_lock.release)
            if not is_available(args.port):
                return busy_port()
            if args.local and hasattr(launcher, "active_port_path"):
                try:
                    launcher.write_port(launcher.active_port_path(), args.port)
                except OSError:
                    pass
            if args.local and not origin and os.name == "nt":
                update_control.enable()
            run_app(config)
    except Timeout:
        return busy_port()
    except KeyboardInterrupt:
        if not update_control.restarting():
            raise
    if update_control.restarting():
        update_control.launch_after_shutdown(port=args.port)


def run_app(config):
        st.App(
            Path(__file__).with_name("app.py"),
            lifespan=lifespan,
            middleware=[Middleware(ProtectUploads)],
            routes=[
                Route("/", studio),
                Route("/favicon.ico", favicon),
                Route("/studio/{asset:path}", studio_asset),
                Route("/account/login", login),
                Route("/account/login", login_submit, methods=["POST"]),
                Route("/private-media/{project}/{clip}", media),
                Route("/ezprop-launch", launcher_status),
                Route("/buffer/connect", buffer_start),
                Route("/buffer/callback", buffer_callback),
                Route("/clip-editor/{asset:path}", clip_editor),
            ],
        ).run(config=config)


if __name__ == "__main__":
    raise SystemExit(main())
