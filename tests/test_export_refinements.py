import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from clip_export import prepare_export, safe_insets, save_export
from manual_layout import MANUAL_FRAMINGS, default_panels
from pipeline import probe, run, write_json
from publishing import save_review
from subtitle_edits import editor_rows, revision, save


class ExportRefinementsTest(TestCase):
    def test_safe_insets_are_preview_only_and_aspect_specific(self):
        self.assertIsNone(safe_insets("Vertical (9:16)", "Off"))
        self.assertEqual(safe_insets("Vertical (9:16)", "Social overlays"), (12, 20, 26, 8))
        self.assertEqual(safe_insets("Landscape (16:9)", "Title safe"), (10, 10, 10, 10))

    def test_corrected_srt_manual_layout_and_stale_preview_protection(self):
        if not all(shutil.which(os.getenv(tool.upper(), tool)) for tool in ("ffmpeg", "ffprobe")):
            self.skipTest("FFmpeg is required for real encode.")
        with TemporaryDirectory() as temp:
            project = Path(temp)
            work = project / "work"
            work.mkdir()
            source = project / "source.mp4"
            run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440", "-t", "1.3", "-c:v", "libx264",
                "-c:a", "aac", source)
            words = [[.1, .4, "Original"], [.4, .8, "words."]]
            write_json(project / "transcript.json", words)
            clip = {"id": 1, "start": 0, "end": 30}
            token, _ = editor_rows(project, clip, words)
            self.assertTrue(save(project, clip, words, {0: "Corrected & clear."}, expected=token))
            revised = (revision(project, 1),)
            save_review(project, 1, "Approved", "Test")
            manual = MANUAL_FRAMINGS[0]
            prepare_export(project, clip, work, "Square (1:1)", "Separate SRT", manual, 290,
                           panels=default_panels(manual))
            captions = (work / "clip.srt").read_text(encoding="utf-8")
            self.assertIn("00:00:00,100 --> 00:00:00,800", captions)
            self.assertIn("Corrected &amp; clear.", captions)
            stream = next(row for row in probe(work / "clip.mp4")["streams"] if row["codec_type"] == "video")
            self.assertEqual((stream["width"], stream["height"]), (720, 720))
            self.assertEqual(len(save_export(project, 1, work, project, "corrected", expected_subtitles=revised)), 2)
            save_review(project, 1, "Waiting", "Test")
            self.assertTrue(save(project, clip, words, {0: "Second correction."}, expected=revised[0]))
            save_review(project, 1, "Approved", "Test")
            with self.assertRaisesRegex(ValueError, "Subtitles changed"):
                save_export(project, 1, work, project, "stale", expected_subtitles=revised)
            self.assertFalse((project / "stale.mp4").exists())


class FramingValidationTest(TestCase):
    def test_unrecognized_source_framing_is_reported_before_encoding(self):
        from pipeline import ExportSettings, SOURCE_FRAMINGS, encode_clip
        for label in SOURCE_FRAMINGS:
            self.assertEqual(ExportSettings.from_saved({"framing":label}).framing,label)
        with self.assertRaisesRegex(ValueError,"supported framing option"):
            encode_clip(Path("unused"),{},[],Path("unused"),ExportSettings(framing="Fit inside"))
