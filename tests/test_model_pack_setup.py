"""Check installer file handling without fetching or running external binaries."""
import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import setup_narration as narration
import setup_nvidia as nvidia


class NarrationDownloadTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.dest = self.root / "model.onnx"
        self.good = b"fixture"
        self.digest = hashlib.sha256(self.good).hexdigest()
        self.opener = self.enterContext(patch.object(narration, "build_opener")).return_value

    def test_verified_download_replaces_old_file_then_reuses_local_copy(self):
        self.dest.write_bytes(b"old")
        self.opener.open.return_value = io.BytesIO(self.good)
        narration.download(self.dest, len(self.good), self.digest)
        self.assertEqual(self.dest.read_bytes(), self.good)
        self.assertEqual(list(self.root.iterdir()), [self.dest])
        self.opener.open.assert_called_once_with(narration.BASE + self.dest.name, timeout=45)
        self.opener.open.reset_mock()
        narration.download(self.dest, len(self.good), self.digest)
        self.opener.open.assert_not_called()

    def test_failed_download_preserves_old_file_and_cleans_staging(self):
        self.dest.write_bytes(b"old")
        for data, message in [(b"too many bytes", "expected size"), (b"FIXTURE", "Checksum"), (b"short", "Checksum")]:
            with self.subTest(message=message, size=len(data)):
                self.opener.open.return_value = io.BytesIO(data)
                with self.assertRaisesRegex(ValueError, message):
                    narration.download(self.dest, len(self.good), self.digest)
                self.assertEqual(self.dest.read_bytes(), b"old")
                self.assertEqual(list(self.root.iterdir()), [self.dest])


class NvidiaSetupTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.zip = self.root / "runtime.zip"
        self.model = self.root / "model.gguf"
        self.model.write_bytes(b"model fixture")
        self.dest = self.root / "installed"

    def make_archive(self, *, executable=True):
        with ZipFile(self.zip, "w") as archive:
            if executable:
                archive.writestr(f"{nvidia.BUNDLE}/bin/nemo-speech.exe", b"not an executable")
            archive.writestr(f"{nvidia.BUNDLE}/share/licenses/nemo-speech/LICENSE", "license fixture")
            archive.writestr(f"{nvidia.BUNDLE}/README.md", "not installed")
        self.enterContext(patch.multiple(nvidia,
            ARCHIVE_SHA=hashlib.sha256(self.zip.read_bytes()).hexdigest(),
            MODEL_SHA=hashlib.sha256(self.model.read_bytes()).hexdigest(),
        ))

    def test_installs_verified_files_and_terms_without_overwriting(self):
        self.make_archive()
        nvidia.prepare(self.zip, self.model, self.dest)
        files = {path.relative_to(self.dest).as_posix() for path in self.dest.rglob("*") if path.is_file()}
        self.assertEqual(files, {nvidia.MODEL, "bin/nemo-speech.exe", "licenses/LICENSE",
                                 "licenses/NEMOTRON-MODEL-NOTICE.txt"})
        self.assertEqual((self.dest / nvidia.MODEL).read_bytes(), b"model fixture")
        with self.assertRaisesRegex(RuntimeError, "Nothing overwritten"):
            nvidia.prepare(self.zip, self.model, self.dest)
        self.assertEqual((self.dest / "licenses/LICENSE").read_text(), "license fixture")

    def test_missing_executable_does_not_leave_an_install_or_staging(self):
        self.make_archive(executable=False)
        with self.assertRaisesRegex(RuntimeError, "expected executable"):
            nvidia.prepare(self.zip, self.model, self.dest)
        self.assertEqual(set(self.root.iterdir()), {self.zip, self.model})

    def test_checksum_mismatch_stops_before_install(self):
        self.make_archive()
        self.model.write_bytes(b"changed model")
        with self.assertRaisesRegex(RuntimeError, "mismatched SHA-256"):
            nvidia.prepare(self.zip, self.model, self.dest)
        self.assertEqual(set(self.root.iterdir()), {self.zip, self.model})
