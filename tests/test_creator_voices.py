import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import creator_voices
from setup_narration import allowed, valid
from video_creator import Scene, _key, build

class TestNarrationVoices(unittest.TestCase):
    def test_has_distinct_male_and_female_voices(self):
        voices = creator_voices.VOICES
        self.assertEqual(sum(key.startswith("af_") for key in voices), 2)
        self.assertEqual(sum(key.startswith("am_") for key in voices), 2)

    def test_deliveries_are_bounded_and_windows_fallback_still_works(self):
        with tempfile.TemporaryDirectory() as folder:
            def speak(lines, work):
                self.assertTrue(lines[0].startswith("Take a closer look."))
                (work / "spoken-0.wav").write_bytes(b"test audio")
            self.assertEqual(creator_voices.sample("windows", "Natural", speak), b"test audio")
            with self.assertRaises(ValueError):
                build([Scene("Title", "Narration.")], Path(folder), narrator="windows", delivery="Calm")
            with self.assertRaises(ValueError):
                build([Scene("Title", "Narration.")], Path(folder), narrator="not-a-voice")

    def test_uninstalled_neural_voice_never_calls_renderer_or_falls_back(self):
        with patch("creator_voices.ready", return_value=False), patch("creator_voices.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "aren't installed"):
                creator_voices.neural_speak(["Test"], Path("."), "af_heart", "Natural")
            run.assert_not_called()

    def test_voice_and_delivery_invalidate_cache_of_spoken_scenes_only(self):
        spoken = Scene("Test", "Narration.")
        silent = Scene("Test", "", hold=1)
        def key(scene, voice, pace):
            return _key(scene, (720, 720), (voice, pace))
        self.assertNotEqual(key(spoken, "af_heart", "Natural"), key(spoken, "am_fenrir", "Natural"))
        self.assertNotEqual(key(spoken, "af_heart", "Natural"), key(spoken, "af_heart", "Calm"))
        self.assertEqual(key(silent, "af_heart", "Natural"), key(silent, "am_fenrir", "Upbeat"))

    def test_download_checks_size_digest_and_origin(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "asset"
            file.write_bytes(b"test")
            digest = hashlib.sha256(b"test").hexdigest()
            self.assertTrue(valid(file, 4, digest))
            self.assertFalse(valid(file, 5, digest))
            self.assertFalse(valid(file, 4, "ab"*32))
        self.assertTrue(allowed("https://release-assets.githubusercontent.com/a"))
        self.assertFalse(allowed("http://github.com/a"))
        self.assertFalse(allowed("https://github.com.example.org/a"))
