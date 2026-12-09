import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clip_study import clear, findings, history, measure, observe


class ClipStudyTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("clip_study.storage", return_value=self.root))

    def test_requires_permission_and_rejects_bad_input(self):
        with self.assertRaisesRegex(ValueError, "permission"):
            observe(b"video")
        with self.assertRaises(ValueError):
            observe(b"", permission=True)
        self.assertEqual(history(), [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_dedupe_and_clear_without_storing_media(self):
        row = {"seconds": 4, "cuts": 1, "first_cut": 2, "audio": "audible", "first_sound": 1}
        with patch("clip_study.measure", return_value=row) as decoder:
            self.assertEqual(observe(b"authorized clip", permission=True), (row, True))
            self.assertEqual(observe(b"authorized clip", permission=True), (row, False))
        decoder.assert_called_once()
        self.assertEqual(findings(history()), (1, 1, 1, 1))
        db = self.root / "local-clip-study.sqlite3"
        self.assertNotIn(b"authorized clip", db.read_bytes())
        clear()
        self.assertEqual(history(), [])

    @unittest.skipUnless(all(shutil.which(os.getenv(t.upper(), t)) for t in ("ffmpeg", "ffprobe")),
                         "FFmpeg/ffprobe are not installed")
    def test_actual_cut_delayed_sound_and_no_audio(self):
        clip = self.root / "generated.mp4"
        no_audio = self.root / "silent.mp4"
        exe = os.getenv("FFMPEG", "ffmpeg")
        subprocess.run([exe, "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:d=2",
                        "-f", "lavfi", "-i", "color=white:s=160x90:d=2",
                        "-f", "lavfi", "-i", "sine=d=3", "-filter_complex",
                        "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a]adelay=1000[a]",
                        "-map", "[v]", "-map", "[a]", "-c:v", "mpeg4", "-c:a", "aac", str(clip)],
                       capture_output=True, timeout=15, check=True)
        result = measure(clip.read_bytes())
        self.assertEqual(result["seconds"], 4)
        self.assertAlmostEqual(result["first_cut"], 2, delta=.3)
        self.assertAlmostEqual(result["first_sound"], 1, delta=.15)
        subprocess.run([exe, "-v", "error", "-i", str(clip), "-an", "-c:v", "copy", str(no_audio)],
                       capture_output=True, timeout=15, check=True)
        self.assertEqual(measure(no_audio.read_bytes())["audio"], "no track")
        with self.assertRaises(ValueError):
            measure(b"not an MP4")

    def test_batch_counts_distinct_footage_and_fills_target(self):
        from creator_stock import Stock
        from clip_study import search_and_study
        from video_creator import Media

        rows = [Stock(str(i), "Creator", "CC0 1.0", "", "https://commons.wikimedia.org/wiki/File:Example",
                      f"https://upload.wikimedia.org/wikipedia/commons/a/a0/{i}.webm", ".webm")
                for i in range(30)]
        def fetch(entry):
            if entry.title == "0":
                raise ValueError("Unavailable")
            data = b"same bytes" if entry.title in {"1", "2"} else entry.title.encode()
            return Media("commons.webm", data)
        with (patch("creator_stock.iter_search", return_value=iter(rows)) as search,
              patch("creator_stock.fetch_asset", side_effect=fetch) as fetch_asset,
              patch("clip_study.speech_reader", return_value=None),
              patch("clip_study.measure", return_value={"cuts": 0, "topic_match": True}) as decode):
            results, failed = search_and_study("night trains")
        search.assert_called_once_with("night trains", "Videos", page_limit=4, study=True)
        self.assertEqual(len(results), 20)
        self.assertEqual(failed, 1)
        self.assertEqual(fetch_asset.call_count, 22)
        self.assertEqual(decode.call_count, 20)
        self.assertEqual(decode.call_args.kwargs, {"suffix": ".webm", "deep": True, "speech": None})
        self.assertTrue(all("topic_match" not in row for row in history()))
        with self.assertRaisesRegex(ValueError, "20, 35, or 50"):
            search_and_study("trains", target=51)

    def test_batch_summary_distinguishes_measurements_from_engagement(self):
        from clip_study import batch_summary
        row = {"seconds": 10, "first_cut": 1, "first_sound": 0, "cut_rate": 12,
               "speech": "Opening question", "topic_match": True}
        results = batch_summary([row] * 5)
        self.assertTrue(any("5 of 5" in item and "spoken question" in item for item in results))
        self.assertTrue(any("12 likely cuts per minute" in item for item in results))
        self.assertTrue(any("compare watch time" in item for item in results))
