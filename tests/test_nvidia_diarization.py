import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from speaker_diarization import LIMIT, checked_file, detect_speaker_turns, read_result, read_turns

class NvidiaTests(unittest.TestCase):
    def test_missing_model_never_starts_native_process(self):
        with tempfile.TemporaryDirectory() as root, patch("speaker_diarization.subprocess.run") as launch:
            with self.assertRaisesRegex(RuntimeError, "missing"):
                detect_speaker_turns(bytes(16),Path(root))
            launch.assert_not_called()

    def test_bad_checksum(self):
        with tempfile.TemporaryDirectory() as root:
            model=Path(root)/"model"
            model.write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError,"checksum mismatch"):
                checked_file(model,"00"*32)

    def test_overlap_is_neutral(self):
        a="SPEAKER f 1 0 2 <NA> <NA> speaker_1 <NA> <NA>"
        b="SPEAKER f 1 1 2 <NA> <NA> speaker_2 <NA> <NA>"
        self.assertEqual(read_turns(a+"\n"+b,3),((0.0,"speaker_1"),(1.0,None),(2.0,"speaker_2"),(3.0,None)))

    def test_invalid_output(self):
        for x in ("nan","-1","99"):
            with self.assertRaises(RuntimeError):
                read_turns(f"SPEAKER f 1 {x} 1 <NA> <NA> speaker_1 <NA> <NA>",3)

    def test_missing_oversized_or_unreadable_result_is_a_recoverable_error(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "speakers.rttm"
            for data in (None, bytes((255,)), b" " * (LIMIT + 1)):
                with self.subTest(size=len(data) if data is not None else None):
                    if data is not None:
                        output.write_bytes(data)
                    with self.assertRaisesRegex(RuntimeError, "valid speaker result"):
                        read_result(output, 3)
            output.write_bytes(b"")
            self.assertEqual(read_result(output, 3), ())

    def test_partial_audio_sample_is_a_recoverable_error(self):
        with self.assertRaisesRegex(RuntimeError, "audio|Audio"):
            detect_speaker_turns(bytes(3), Path("."))

    def test_silence(self):
        self.assertEqual(read_turns("",3),())
