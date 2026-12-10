"""Windows integration check: verify a signed update and roll it back."""
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from zipfile import ZipFile

import startup_updater as updater


@skipUnless(os.name == "nt", "Windows signature verifier")
class SignedUpdateIntegrationTest(TestCase):
    def test_signed_bundle_installs_and_rolls_back_without_touching_user_files(self):
        with TemporaryDirectory(prefix="ezprop-signed-test-") as temp:
            root = Path(temp)
            app, work = root / "app", root / "work"
            source = app / "src" / "app.py"
            source.parent.mkdir(parents=True)
            source.write_text("# old app", encoding="utf-8")
            user_data = app / ".env"
            user_data.write_text("fixture only", encoding="utf-8")
            lock = app / updater.LOCK
            lock.parent.mkdir(parents=True)
            lock.write_text("fixture requirements", encoding="utf-8")
            bundle = root / updater.BUNDLE
            with ZipFile(bundle, "w") as archive:
                archive.writestr("src/app.py", "# new app")
                archive.writestr("src/server.py", "# new server")
                archive.writestr("README.md", "Fixture release")
            manifest = root / updater.MANIFEST
            manifest.write_text(json.dumps({
                "sequence": 2, "tag": "v1.2.3", "size": bundle.stat().st_size,
                "sha256": updater.digest(bundle), "runtime_sha256": updater.digest(lock),
            }), encoding="ascii")
            shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            sign = r"""
$ErrorActionPreference='Stop'
$key=[System.Security.Cryptography.RSACryptoServiceProvider]::new(2048)
$key.PersistKeyInCsp=$false
try {
    [IO.File]::WriteAllText('public.xml',$key.ToXmlString($false))
    $oid=[System.Security.Cryptography.CryptoConfig]::MapNameToOID('SHA256')
    [IO.File]::WriteAllBytes($env:EZPROP_TEST_SIGNATURE,$key.SignData([IO.File]::ReadAllBytes($env:EZPROP_TEST_MANIFEST),$oid))
} finally {$key.Dispose()}
"""
            subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", sign],
                           cwd=root, env=dict(os.environ, EZPROP_TEST_SIGNATURE=updater.SIGNATURE,
                                              EZPROP_TEST_MANIFEST=updater.MANIFEST),
                           check=True, timeout=20, capture_output=True)
            copyfile(root / "public.xml", app / updater.KEY)

            def fetch(url, target, limit):
                fixture = root / url.rsplit("/", 1)[1]
                self.assertLessEqual(fixture.stat().st_size, limit)
                copyfile(fixture, target)

            with patch.object(updater, "download", side_effect=fetch) as download:
                installed, tag, removed = updater.check_updates(app, work)
                self.assertEqual((installed["sequence"], tag, removed), (2, "v1.2.3", 0))
                self.assertEqual(source.read_text(encoding="utf-8"), "# new app")
                self.assertEqual(user_data.read_text(encoding="utf-8"), "fixture only")
                self.assertTrue(updater.restore(app, work))
                self.assertEqual(source.read_text(encoding="utf-8"), "# old app")
                self.assertFalse((app / "src" / "server.py").exists())
                self.assertEqual(user_data.read_text(encoding="utf-8"), "fixture only")
                manifest.write_bytes(manifest.read_bytes() + b" ")
                download.reset_mock()
                with self.assertRaisesRegex(ValueError, "signature failed"):
                    updater.check_updates(app, work)
                self.assertEqual(download.call_count, 2)
                self.assertEqual(source.read_text(encoding="utf-8"), "# old app")
