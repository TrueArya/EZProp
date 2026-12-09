import math
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import pipeline
from silent_clip import rank_visual_clips, render_voiceover
from speech_local import normalize_timed_words


class VisualPickingTests(unittest.TestCase):
    def test_prioritizes_movement_and_retains_distinct_visual_drafts(self):
        def frames(source, offset, seconds):
            return [bytes([80 if i < 35 or i % 2 else 130]) * 1296 for i in range(60)]

        settings = pipeline.ClipSettings(minimum=4, maximum=6, count=3)
        picks = rank_visual_clips(Path("source.mp4"), 30, settings, can_voiceover=True, sample=frames)
        self.assertEqual(len(picks), 3)
        self.assertGreaterEqual(picks[0]["start"], 15 * pipeline.FPS)
        for i, clip in enumerate(picks):
            self.assertTrue(clip["visual_only"])
            self.assertTrue(clip["can_voiceover"])
            self.assertEqual(clip["excerpt"], "")
            self.assertLessEqual(clip["end"], 30 * pipeline.FPS)
            for other in picks[:i]:
                self.assertFalse(pipeline.clips_overlap(clip, other))

    def test_short_visible_footage_is_eligible_and_black_is_not(self):
        settings = pipeline.ClipSettings()
        picks = rank_visual_clips(Path("source.mp4"), 2.1, settings,
                                  sample=lambda *_: [bytes([120]) * 1296] * 4)
        self.assertEqual([(c["start"], c["end"]) for c in picks], [(0, 63)])
        self.assertEqual(rank_visual_clips(Path("source.mp4"), 2.1, settings,
                                         sample=lambda *_: [bytes(1296)] * 4), [])

    def test_transcription_errors_are_not_treated_as_absent_speech(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            pipeline.write_json(project / "source.json", {"duration": 3, "has_audio": True})
            with patch("pipeline.load_transcript", side_effect=RuntimeError("speech engine missing")):
                with self.assertRaisesRegex(RuntimeError, "speech engine missing"):
                    pipeline.process(project, lambda _: None)
            self.assertFalse((project / "picks.json").exists())


class CaptionTimingTests(unittest.TestCase):
    def test_duplicate_decoder_timestamp_is_removed_but_true_repetition_is_preserved(self):
        self.assertEqual(normalize_timed_words([
            (-.02, .32, "Really"), (.02, .33, "really"), (.53, .72, "really"),
            (.80, .78, "reversed"), (.81, math.inf, "invalid"), (1.4, 1.8, "last."),
            (2.1, 2.3, "outside"), (1.0, 1.2, " "),
        ], 1.5), [[0, .33, "Really"], [.53, .72, "really"], [1.4, 1.5, "last."]])


class SilentMediaSmokeTests(unittest.TestCase):
    def test_video_only_import_to_render_to_local_narration(self):
        import os
        for tool in ("ffmpeg", "ffprobe"):
            if not shutil.which(os.getenv(tool.upper(), tool)):
                self.skipTest(f"{tool} is not available")

        def synthesize(lines, work):
            for index, line in enumerate(lines):
                with wave.open(str(work / f"spoken-{index}.wav"), "wb") as wav:
                    wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                    wav.writeframes(b"\0\x10" * 5500)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "silent.mp4"
            pipeline.run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=128x72:rate=30",
                         "-t", "2.2", "-c:v", "libx264", "-an", source)
            original = source.read_bytes()
            with source.open("rb") as file:
                project = pipeline.import_source(file, source.name, "", projects=root / "projects")

            with patch("pipeline.transcribe", side_effect=AssertionError("silent footage called speech engine")):
                picks = pipeline.process(project, lambda _: None)
            self.assertFalse(pipeline.read_json(project / "source.json")["has_audio"])
            self.assertEqual(len(picks), 1)
            clip = pipeline.clip_file(project, picks[0]["id"])
            self.assertTrue(clip.is_file())
            before = clip.read_bytes()
            self.assertEqual([s["codec_type"] for s in pipeline.probe(clip)["streams"]], ["video"])
            narrated = root / "narrated.mp4"
            narrated.write_bytes(render_voiceover(clip, "A video test.", synthesize=synthesize))
            self.assertEqual({s["codec_type"] for s in pipeline.probe(narrated)["streams"]}, {"video", "audio"})
            with self.assertRaisesRegex(ValueError, "without an audio track"):
                render_voiceover(narrated, "Do not replace audio.", synthesize=synthesize)
            self.assertEqual(clip.read_bytes(), before)
            self.assertEqual(source.read_bytes(), original)
