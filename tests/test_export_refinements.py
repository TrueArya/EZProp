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


class OutputFormatTest(TestCase):
    def test_dimensions_legacy_presets_and_marker_compatibility(self):
        from dataclasses import asdict
        from clip_presets import normalize_settings
        from pipeline import ASPECT_RATIOS, RESOLUTIONS, ClipSettings, ExportSettings, output_size, render_marker
        tiers = {size[0]: label for label, size in RESOLUTIONS.items()}
        self.assertEqual(output_size("Landscape (16:9)", tiers[480]), (854, 480))
        self.assertEqual(output_size("Portrait (4:5)", tiers[1080]), (1080, 1350))
        self.assertEqual(output_size("Classic (4:3)", tiers[1440]), (1920, 1440))
        self.assertEqual(output_size("Vertical (9:16)", tiers[2160]), (2160, 3840))
        for aspect in ASPECT_RATIOS:
            for tier in RESOLUTIONS:
                self.assertTrue(all(dim % 2 == 0 for dim in output_size(aspect, tier)))
        saved = ExportSettings.from_saved({"resolution": tiers[720]})
        self.assertEqual(saved.size, (720, 1280))
        self.assertNotIn("aspect", render_marker(saved)["export"])
        export = ExportSettings(resolution=tiers[1440], aspect="Classic (4:3)")
        settings = normalize_settings({"clips": asdict(ClipSettings()), "export": asdict(export)})
        self.assertEqual(ExportSettings.from_saved(settings["export"]).size, (1920, 1440))
        self.assertEqual(render_marker(export)["export"]["aspect"], "Classic (4:3)")
        settings["export"]["aspect"] = "Unknown"
        with self.assertRaises(ValueError):
            normalize_settings(settings)

    def test_real_clip_and_creator_exports_honor_new_formats(self):
        if not all(shutil.which(os.getenv(tool.upper(), tool)) for tool in ("ffmpeg", "ffprobe")):
            self.skipTest("FFmpeg is required for real encode.")
        from pipeline import RESOLUTIONS, ExportSettings, render
        from video_creator import Scene, build
        tiers = {size[0]: label for label, size in RESOLUTIONS.items()}
        def dimensions(path):
            stream = next(item for item in probe(path)["streams"] if item["codec_type"] == "video")
            return stream["width"], stream["height"]
        with TemporaryDirectory() as temp:
            project = Path(temp)
            work = project / "work"
            work.mkdir()
            run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.8",
                "-c:v", "libx264", "-c:a", "aac", project / "source.mp4")
            clip = {"id": 1, "start": 0, "end": 15}
            export = ExportSettings(resolution=tiers[480], aspect="Portrait (4:5)", framing="Center crop", captions=False)
            self.assertEqual(dimensions(render(project, clip, [], settings=export)), (480, 600))
            prepare_export(project, clip, work, "Classic (4:3)", "None", "Fit full source", 290,
                           resolution=tiers[1440])
            self.assertEqual(dimensions(work / "clip.mp4"), (1920, 1440))
            full = project / "full"
            full.mkdir()
            prepare_export(project, clip, full, "Landscape (16:9)", "None", "Center crop", 290,
                           resolution=tiers[2160])
            self.assertEqual(dimensions(full / "clip.mp4"), (3840, 2160))
            scenes = [Scene("Opening", "", hold=.75), Scene("Close", "", hold=.75, transition="Crossfade")]
            output, _ = build(scenes, project, "Landscape (16:9)", "Off", resolution=tiers[2160],
                              transition_ms=250)
            self.assertEqual(dimensions(output / "video.mp4"), (3840, 2160))


class FramingValidationTest(TestCase):
    def test_unrecognized_source_framing_is_reported_before_encoding(self):
        from pipeline import ExportSettings, SOURCE_FRAMINGS, encode_clip
        for label in SOURCE_FRAMINGS:
            self.assertEqual(ExportSettings.from_saved({"framing":label}).framing,label)
        with self.assertRaisesRegex(ValueError,"supported framing option"):
            encode_clip(Path("unused"),{},[],Path("unused"),ExportSettings(framing="Fit inside"))
