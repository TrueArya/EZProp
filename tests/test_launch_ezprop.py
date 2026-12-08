import tempfile
import unittest
from pathlib import Path

from filelock import FileLock
from unittest.mock import patch

import launch_ezprop
import server


class LaunchEzPropTest(unittest.TestCase):
    def test_direct_server_never_starts_a_worker_when_port_is_occupied(self):
        with (
            tempfile.TemporaryDirectory() as lockdir,
            patch("server.tempfile.gettempdir", return_value=lockdir),
            patch("sys.argv", ["server.py", "--local", "--port", "5000"]),
            patch("server.is_available", return_value=False),
            patch("server.st.App") as app,
            patch("builtins.print"),
        ):
            self.assertEqual(server.main(), launch_ezprop.ALREADY_OPEN)
            app.assert_not_called()
            with FileLock(str(Path(lockdir) / "ezprop-loopback-5000.lock"), timeout=0):
                pass

    def test_direct_server_never_starts_a_worker_while_another_startup_holds_lock(self):
        with (
            tempfile.TemporaryDirectory() as lockdir,
            patch("server.tempfile.gettempdir", return_value=lockdir),
            patch("sys.argv", ["server.py", "--local", "--port", "5000"]),
            patch("server.is_available") as available,
            patch("server.st.App") as app,
            patch("builtins.print"),
            FileLock(str(Path(lockdir) / "ezprop-loopback-5000.lock"), timeout=0),
        ):
            self.assertEqual(server.main(), launch_ezprop.ALREADY_OPEN)
            available.assert_not_called()
            app.assert_not_called()

    def test_busy_port_never_starts_a_second_instance(self):
        with (
            patch("launch_ezprop.is_available", return_value=False) as available,
            patch("launch_ezprop.subprocess.Popen") as start,
            patch("builtins.print") as output,
        ):
            self.assertEqual(launch_ezprop.main(), launch_ezprop.ALREADY_OPEN)
        available.assert_called_once_with(5000)
        start.assert_not_called()
        self.assertEqual(output.call_args_list[0].args, ("error: ezprop already open",))
