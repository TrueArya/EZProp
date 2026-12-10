import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from urllib.error import HTTPError

import update_control as u
from jobs import enqueue
from workspace import database


class CheckUpdateTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"EZPROP_STORAGE": str(self.root / "storage")}))
        self.enterContext(patch.multiple(u, ROOT=self.root, _pending=False, _active=0, _enabled=True))

    def test_current_unverified_and_update_queue_gate(self):
        lock = self.root / u.updater.LOCK
        lock.parent.mkdir()
        lock.write_text("runtime")
        release = {"tag": "v1.2.3", "runtime_sha256": u.updater.digest(lock)}
        with patch.object(u, "available_release", return_value=None) as fetch, patch.object(u.threading, "Timer") as timer:
            self.assertEqual(u.check_and_restart(), ("current", "Up to date!"))
            timer.assert_not_called()
            fetch.side_effect = ValueError
            self.assertEqual(u.check_and_restart()[0], "error")
            timer.assert_not_called()
            fetch.side_effect = None
            fetch.return_value = release
            job = enqueue("local", "link", "Test", {})
            for state in ("queued", "running"):
                with database() as db:
                    db.execute("UPDATE jobs SET state=? WHERE id=?", (state, job))
                self.assertEqual(u.check_and_restart(), ("busy", "Check running jobs and queues and retry"))
                timer.assert_not_called()
            with database() as db:
                db.execute("UPDATE jobs SET state='complete' WHERE id=?", (job,))
            self.assertEqual(u.protect_work(u.check_and_restart)(), ("busy", u.BUSY))
            self.assertEqual(u.check_and_restart()[0], "restarting")
            timer.return_value.start.assert_called_once()
            with self.assertRaisesRegex(ValueError, "restarting"):
                enqueue("local", "link", "Late job", {})
            self.assertEqual(u.check_and_restart()[0], "restarting")
            timer.return_value.start.assert_called_once()

    def test_release_check_validates_signed_metadata_without_fetching_bundle(self):
        (self.root / u.updater.KEY).write_text("fixture")
        release = {"tag": "v1.2.3", "sequence": 4, "size": 100, "sha256": "0"*64, "runtime_sha256": "1"*64}
        def download(url, path, max_size):
            if url.endswith(u.updater.MANIFEST):
                path.write_text(json.dumps(release))
            elif url.endswith(u.updater.SIGNATURE):
                path.write_bytes(b"fixture")
            else:
                self.fail("The check must not request the update ZIP.")
        with patch.object(u.updater, "download", side_effect=download) as get, patch.object(u.updater, "verify_signature") as verify:
            self.assertEqual(u.available_release(self.root), release)
            self.assertEqual(get.call_count, 2)
            verify.assert_called_once()
            verify.side_effect = ValueError("invalid signature")
            with self.assertRaises(ValueError):
                u.available_release(self.root)
            get.side_effect = HTTPError("https://github.com/", 404, "", {}, None)
            self.assertIsNone(u.available_release(self.root))

    @skipUnless(os.name == "nt", "Windows restart")
    def test_server_relaunch_handoff_releases_port_lock_first(self):
        from unittest.mock import Mock
        import server
        order = []
        lock = Mock()
        lock.acquire.side_effect = lambda **kwargs: order.append("lock")
        lock.release.side_effect = lambda: order.append("release")
        app = Mock()
        def stop_cleanly(**kwargs):
            order.append("stop")
            raise KeyboardInterrupt
        app.run.side_effect = stop_cleanly
        with (patch.object(sys, "argv", ["server.py", "--local", "--port", "5000"]),
              patch.dict(os.environ, {}, clear=True), patch.object(server, "FileLock", return_value=lock),
              patch.object(server.launcher, "write_port"),
              patch.object(server, "is_available", return_value=True), patch.object(server.st, "App", return_value=app),
              patch.object(u, "restarting", return_value=True),
              patch.object(u, "launch_after_shutdown", side_effect=lambda **kw: order.append(("launch", kw["port"])))):
            server.main()
        self.assertEqual(order, ["lock", "lock", "stop", "release", "release", ("launch", 5000)])

    @skipUnless(os.name == "nt", "Windows restart")
    def test_windows_signal_gracefully_exits_uvicorn(self):
        # A throwaway listener on an OS-selected port. No actual app update,
        # user app shutdown, or request to GitHub occurs in this test.
        script = """import threading
import uvicorn
from starlette.applications import Starlette
from contextlib import asynccontextmanager
from update_control import _request_shutdown

@asynccontextmanager
async def lifespan(app):
    threading.Timer(0.5, _request_shutdown).start()
    try:
        yield
    finally:
        print("shutdown hook ran", flush=True)

try:
    uvicorn.Server(uvicorn.Config(Starlette(lifespan=lifespan), host="127.0.0.1", port=0)).run()
except KeyboardInterrupt:
    pass
print("returned to launcher handoff", flush=True)
"""
        run = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                             cwd=Path(__file__).resolve().parents[1] / "src",
                             timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("shutdown hook ran", run.stdout)
        self.assertIn("returned to launcher handoff", run.stdout)
