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

    def test_fallback_tries_only_five_ports_in_order(self):
        with patch("launch_ezprop.is_available", side_effect=(False, False, True)) as probe:
            self.assertEqual(launch_ezprop.fallback_port(), 5003)
            self.assertEqual([call.args[0] for call in probe.call_args_list], [5001, 5002, 5003])
        with patch("launch_ezprop.is_available", return_value=False) as probe:
            self.assertIsNone(launch_ezprop.fallback_port())
            self.assertEqual([call.args[0] for call in probe.call_args_list], list(range(5001, 5006)))

    def test_manual_port_rejects_invalid_and_occupied_values(self):
        with patch("launch_ezprop.is_available", side_effect=lambda p: p == 6100) as probe:
            for value in ("", "-1", "80", "65536", "5000; action", "４４４４"):
                self.assertIsNone(launch_ezprop.checked_manual_port(value)[0])
            probe.assert_not_called()
            self.assertIsNone(launch_ezprop.checked_manual_port("5005")[0])
            self.assertEqual(launch_ezprop.checked_manual_port("6100"), (6100, ""))

    def test_existing_instance_is_opened_at_its_own_port(self):
        with (patch("launch_ezprop.running_port", return_value=5003),
              patch("launch_ezprop.open_browser", return_value=0) as browser,
              patch("launch_ezprop.subprocess.Popen") as create):
            self.assertEqual(launch_ezprop.main(), 0)
            browser.assert_called_once_with(5003)
            create.assert_not_called()

    def test_restarting_uses_exact_port_without_searching(self):
        import startup_updater
        with (patch.dict("os.environ", {"EZPROP_RESTART_PORT": "6100"}, clear=True),
              patch("sys.argv", ["startup_updater.py", "--approved-core"]),
              patch("launch_ezprop.running_port", return_value=None),
              patch("launch_ezprop.is_available", return_value=True) as available,
              patch("launch_ezprop.choose_replacement") as dialog,
              patch("startup_updater.launch", side_effect=lambda: int(__import__("os").environ["EZPROP_LAUNCH_PORT"]))):
            self.assertEqual(startup_updater.main(), 6100)
            available.assert_called_once_with(6100)
            dialog.assert_not_called()

    def test_second_port_cannot_start_the_same_local_install(self):
        with (
            tempfile.TemporaryDirectory() as lockdir,
            patch("server.tempfile.gettempdir", return_value=lockdir),
            patch("sys.argv", ["server.py", "--local", "--port", "6098"]),
            patch("server.st.App") as app,
            patch("builtins.print"),
            FileLock(str(Path(lockdir) / f"ezprop-instance-{launch_ezprop.INSTANCE}.lock"), timeout=0),
        ):
            self.assertEqual(server.main(), launch_ezprop.ALREADY_OPEN)
            app.assert_not_called()

    def test_busy_port_never_starts_a_second_instance(self):
        with (
            patch("launch_ezprop.preferred_port", return_value=5000),
            patch("launch_ezprop.running_port", return_value=None),
            patch("launch_ezprop.choose_replacement", return_value=None),
            patch("launch_ezprop.is_available", return_value=False) as available,
            patch("launch_ezprop.subprocess.Popen") as start,
            patch("builtins.print") as output,
        ):
            self.assertEqual(launch_ezprop.main(), launch_ezprop.ALREADY_OPEN)
        available.assert_called_once_with(5000)
        start.assert_not_called()
        self.assertEqual(output.call_args_list[0].args, ("Error: Port full find another",))
