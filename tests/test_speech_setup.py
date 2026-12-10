"""Offline regression tests for first-run speech and caption generation."""
import hashlib
import os
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from huggingface_hub.errors import LocalEntryNotFoundError

import setup_first_run as setup
from speech_local import transcribe_samples


class SpeechSetupTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.snapshot = self.root / "cache"
        self.snapshot.mkdir()
        self.model = self.root / "models" / "speech"
        self.payload = {"config.json": b"config", "model.bin": b"weights"}
        self.enterContext(patch.object(setup, "FILES", {
            name: (len(data), hashlib.sha256(data).hexdigest())
            for name, data in self.payload.items()
        }))
        self.fetch = self.enterContext(patch("huggingface_hub.snapshot_download", return_value=self.snapshot))
        for name, data in self.payload.items():
            (self.snapshot / name).write_bytes(data)

    def test_cached_model_is_verified_installed_and_reused_offline(self):
        setup.install(self.model, offline=True)
        self.fetch.assert_called_once()
        for key, expected in {"revision": setup.REVISION, "token": False, "local_files_only": True}.items():
            self.assertEqual(self.fetch.call_args.kwargs[key], expected)
        self.assertTrue(setup.valid(self.model))
        self.assertEqual({p.name: p.read_bytes() for p in self.model.iterdir()}, self.payload)
        self.assertEqual(list(self.model.parent.glob("whisper-stage-*")), [])
        self.fetch.reset_mock()
        setup.install(self.model, offline=True)
        self.fetch.assert_not_called()

    def test_cache_miss_does_not_try_network_when_offline(self):
        (self.snapshot / "model.bin").unlink()
        with self.assertRaises(LocalEntryNotFoundError):
            setup.install(self.model, offline=True)
        self.fetch.assert_called_once()
        self.assertIs(self.fetch.call_args.kwargs["local_files_only"], True)
        self.assertFalse(self.model.exists())

    def test_checksum_failure_leaves_no_partial_install_and_can_retry(self):
        (self.snapshot / "model.bin").write_bytes(b"WEIGHTS")
        with self.assertRaisesRegex(RuntimeError, "pinned checksum"):
            setup.install(self.model, offline=True)
        self.assertFalse(self.model.exists())
        self.assertEqual(list(self.model.parent.iterdir()), [])
        (self.snapshot / "model.bin").write_bytes(self.payload["model.bin"])
        setup.install(self.model, offline=True)
        self.assertTrue(setup.valid(self.model))

    def test_invalid_existing_install_is_not_overwritten(self):
        self.model.mkdir(parents=True)
        existing = self.model / "model.bin"
        existing.write_bytes(b"old build")
        with self.assertRaisesRegex(RuntimeError, "failed verification"):
            setup.install(self.model, offline=False)
        self.fetch.assert_not_called()
        self.assertEqual(existing.read_bytes(), b"old build")


class SpeechCaptionTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.report = Mock()
        self.model = self.enterContext(patch("faster_whisper.WhisperModel"))
        self.enterContext(patch.dict(os.environ, {"WHISPER_MODEL": "", "EZPROP_PINNED_WHISPER": ""}))

    def test_local_mode_passes_samples_and_produces_bounded_timed_words(self):
        word = lambda start, end, value: SimpleNamespace(start=start, end=end, word=value)
        segments = [
            SimpleNamespace(end=1.0, words=[word(-0.1, 0.5, " Hello "), word(0.03, 0.48, "hello")]),
            SimpleNamespace(end=62.0, words=[word(61.5, 64.0, " there "), word(64.5, 65.0, "late")]),
        ]
        self.model.return_value.transcribe.return_value = iter(segments), None
        words = transcribe_samples(pack("<2f", 0.25, -0.5), 62.0, self.report, self.root, local_only=True)
        self.assertEqual(words, [[0.0, 0.5, "Hello"], [61.5, 62.0, "there"]])
        self.assertTrue(self.model.call_args.kwargs["local_files_only"])
        args, settings = self.model.return_value.transcribe.call_args
        self.assertEqual(args[0].tolist(), [0.25, -0.5])
        self.assertTrue(settings["word_timestamps"])
        self.assertEqual(self.report.call_count, 3)
        self.assertIn("62 / 62 seconds", self.report.call_args.args[0])

    def test_invalid_pinned_model_stops_before_model_initialization(self):
        with patch.dict(os.environ, {"EZPROP_PINNED_WHISPER": str(self.root / "missing")}):
            with self.assertRaisesRegex(RuntimeError, "failed verification"):
                transcribe_samples(b"", 1, self.report, self.root, local_only=True)
        self.model.assert_not_called()
        self.report.assert_not_called()

    def test_model_unavailable_only_wraps_error_for_offline_caption_requests(self):
        cause = OSError("Missing model")
        self.model.side_effect = cause
        with self.assertRaisesRegex(ValueError, "Run EZProp setup") as error:
            transcribe_samples(b"", 1, self.report, self.root, local_only=True)
        self.assertIs(error.exception.__cause__, cause)
        with self.assertRaises(OSError) as error:
            transcribe_samples(b"", 1, self.report, self.root)
        self.assertIs(error.exception, cause)
        self.report.assert_not_called()
