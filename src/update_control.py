"""Local-only signed update check and coordinated restart."""
import logging
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError

import startup_updater as updater

ROOT = updater.ROOT
BUSY = "Check running jobs and queues and retry"
_lock = threading.Lock()
_active = 0
_pending = False
_enabled = False


def enable():
    global _enabled
    _enabled = True


def restarting():
    with _lock:
        return _pending


def protect_work(function):
    """Prevent an admitted job or synchronous export being cut off by a restart."""
    @wraps(function)
    def call(*args, **kwargs):
        global _active
        with _lock:
            if _pending:
                raise ValueError("EZProp is restarting to install an update. Try again once it opens.")
            _active += 1
        try:
            return function(*args, **kwargs)
        finally:
            with _lock:
                _active -= 1
    return call


def installed_state(root):
    work = root / "data" / "startup-updates"
    if any(path.is_symlink() or path.is_junction() for path in (work, work.parent)):
        raise ValueError("The update folder is redirected.")
    return updater.state(work / "state.json")


def available_release(root=ROOT):
    """Check only signed metadata. Never download or install app files here."""
    key = root / updater.KEY
    if not key.is_file() or key.is_symlink() or not 0 < key.stat().st_size <= 4096:
        raise ValueError("The release verification key is missing.")
    installed = installed_state(root)
    with TemporaryDirectory(prefix="ezprop-update-check-") as temp:
        folder = Path(temp)
        try:
            updater.download(updater.BASE + "latest/download/" + updater.MANIFEST,
                             folder / "manifest.json", 16384)
        except HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        updater.download(updater.BASE + "latest/download/" + updater.SIGNATURE,
                         folder / "manifest.sig", 4096)
        shutil.copyfile(key, folder / "trusted.xml")
        updater.verify_signature(folder)
        release = updater.decode_manifest((folder / "manifest.json").read_bytes())
    return release if release["sequence"] > installed["sequence"] else None


def _request_shutdown():
    # The Windows server has Uvicorn's SIGINT handler installed. This lets it
    # close sockets and run the ASGI shutdown hooks rather than killing a PID.
    signal.raise_signal(signal.SIGINT)


def reserve_restart():
    from workspace import database
    global _pending
    with _lock:
        if _pending:
            return "restarting"
        if _active:
            return "busy"
        with database() as db:
            # Include all jobs, not just those shown on the current queue page.
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running') LIMIT 1").fetchone():
                return "busy"
            _pending = True
        try:
            task = threading.Timer(1.2, _request_shutdown)
            task.daemon = True
            task.start()
        except Exception:
            _pending = False
            raise
    return "restarting"


def check_and_restart():
    if not _enabled or (ROOT / ".git").exists():
        return "unavailable", "Automatic updates are available in a packaged Windows copy, not a Git checkout."
    if restarting():
        return "restarting", "EZProp is already restarting."
    try:
        release = available_release()
        if release is None:
            return "current", "Up to date!"
        if updater.digest(ROOT / updater.LOCK) != release["runtime_sha256"]:
            return "manual", "This update needs newer prerequisites. Install it using its release setup instructions."
        if reserve_restart() == "busy":
            return "busy", BUSY
        return "restarting", f"Update {release['tag']} found. Restarting EZProp to install it…"
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        logging.warning("EZProp could not check its signed update feed or safely reserve a restart.")
        return "error", "Could not verify updates. EZProp is still open. Try again."


def launch_after_shutdown(root=ROOT, *, port=5000):
    log_path = root / "data" / "ezprop-startup.log"
    log_path.parent.mkdir(exist_ok=True)
    with log_path.open("ab") as log:
        subprocess.Popen([sys.executable, str(root / "src" / "startup_updater.py")], cwd=root,
                         env={**os.environ, "EZPROP_RESTART_PORT": str(port)},
                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
