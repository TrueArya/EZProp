import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pipeline
from subtitle_edits import editor_rows, effective_words, revision, save


WORDS = [[0.2, 0.48, "Bad"], [0.48, 0.8, "nmae"], [0.8, 1.05, "here"],
         [1.8, 2.0, "Second"], [2.0, 2.4, "line"]]
CLIP = {"id": 1, "start": 3, "end": 90, "reason": "Proof", "copy": "Post caption"}


class SubtitleEditTest(unittest.TestCase):
    def create(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        project = Path(folder.name)
        pipeline.write_json(project / "transcript.json", WORDS)
        return project

    def test_edit_changes_text_only_and_stale_until_rendered(self):
        project = self.create()
        transcript = project / "transcript.json"
        original = transcript.read_bytes()
        start, end = CLIP["start"] / pipeline.FPS, CLIP["end"] / pipeline.FPS
        target = pipeline.clip_file(project, 1)
        target.write_bytes(b"old video")
        settings = pipeline.ExportSettings()
        pipeline.write_json(target.with_suffix(".render.json"), pipeline.render_marker(settings))
        version, rows = editor_rows(project, CLIP, WORDS)
        self.assertEqual(rows[0][2:], ("Bad nmae here", "Bad nmae here"))
        self.assertTrue(pipeline.render_is_current(project, 1))
        self.assertTrue(save(project, CLIP, WORDS, {0: "Correct spelling now and here"}, expected=version))
        self.assertFalse(pipeline.render_is_current(project, 1))
        self.assertEqual(target.read_bytes(), b"old video")
        corrected = effective_words(project, CLIP, WORDS)
        self.assertEqual([tuple(row[:2]) for row in corrected], [tuple(row[:2]) for row in WORDS])
        self.assertEqual(transcript.read_bytes(), original)
        before = list(pipeline.caption_cues(WORDS, start, end))
        after = list(pipeline.caption_cues(corrected, start, end))
        self.assertEqual([[tuple(row[:2]) for row in group] for _, group in before],
                         [[tuple(row[:2]) for row in group] for _, group in after])
        self.assertEqual(" ".join(row[2] for row in after[0][1]), "Correct spelling now and here")

        def encode(_, clip, words, work, settings, **kwargs):
            text = pipeline.animated_captions(words, start, end, settings)
            # A complete neutral frame contains the corrected phrase (highlight markup splits words).
            self.assertIn("CORRECT", text)
            self.assertIn("SPELLING", text)
            self.assertNotIn("NMAE", text)
            (work / "clip.mp4").write_bytes(b"updated video")

        with patch("pipeline.encode_clip", side_effect=encode) as encoder:
            pipeline.render(project, CLIP, WORDS)
            pipeline.render(project, CLIP, WORDS)
            self.assertEqual(encoder.call_count, 1)
        self.assertEqual(target.read_bytes(), b"updated video")
        self.assertTrue(pipeline.render_is_current(project, 1))
        self.assertEqual(transcript.read_bytes(), original)
        self.assertTrue(save(project, CLIP, WORDS, {}, expected=revision(project, 1), reset=True))
        self.assertFalse(pipeline.render_is_current(project, 1))
        self.assertIs(effective_words(project, CLIP, WORDS), WORDS)

    def test_edits_look_up_each_line_once_and_keep_unedited_word_slots(self):
        from subtitle_edits import _cue_key

        project = self.create()
        self.assertTrue(save(project, CLIP, WORDS, {0: "Correct name here"}, expected=None))
        with patch("subtitle_edits._cue_key", wraps=_cue_key) as key:
            corrected = effective_words(project, CLIP, WORDS)
        self.assertEqual(key.call_count, 2)
        self.assertEqual(tuple(corrected[1]), (*WORDS[1][:2], "name"))
        self.assertIs(corrected[-1], WORDS[-1])

    def test_srt_and_ass_injection_characters_are_not_control_syntax(self):
        project = self.create()
        replacement = r'<b>Name</b> {\pos(10,10)} \N'
        self.assertTrue(save(project, CLIP, WORDS, {0: replacement}, expected=None))
        corrected = effective_words(project, CLIP, WORDS)
        text = pipeline.animated_captions(corrected, .1, 3)
        self.assertNotIn(r'{\POS', text)
        self.assertNotIn(r'\N', text)
        from clip_export import srt_captions
        srt = srt_captions(corrected, .1, 3)
        self.assertNotIn("<b>", srt)
        self.assertIn("&lt;b&gt;", srt)

    def test_mismatched_revision_scope_and_text_constraints(self):
        project = self.create()
        with self.assertRaisesRegex(ValueError, "characters"):
            save(project, CLIP, WORDS, {0: "  "}, expected=None)
        save(project, CLIP, WORDS, {0: "New text"}, expected=None)
        with self.assertRaisesRegex(ValueError, "another window"):
            save(project, CLIP, WORDS, {1: "Another edit"}, expected=None)
        self.assertIs(effective_words(project, {**CLIP, "start": 4}, WORDS), WORDS)
        stale_transcript = [[0.2, 0.48, "Other"], *WORDS[1:]]
        self.assertIs(effective_words(project, CLIP, stale_transcript), stale_transcript)
        from publishing import save_review
        save_review(project, 1, "Approved", "Post caption")
        with self.assertRaisesRegex(ValueError, "Needs review"):
            save(project, CLIP, WORDS, {1: "Another edit"}, expected=revision(project, 1))

    def test_review_ui_saves_edits_and_blocks_stale_approval(self):
        from streamlit import cache_data, cache_resource
        from streamlit.testing.v1 import AppTest
        base = self.create()
        projects = base / "projects"
        project = projects / ("a" * 64)
        project.mkdir(parents=True)
        pipeline.write_json(project / "source.json", {"name": "Demo.mp4", "duration": 3})
        pipeline.write_json(project / "picks.json", [CLIP])
        transcript = project / "transcript.json"
        pipeline.write_json(transcript, WORDS)
        rendered = pipeline.clip_file(project, 1)
        rendered.write_bytes(b"Original render")
        pipeline.write_json(rendered.with_suffix(".render.json"), pipeline.render_marker(pipeline.ExportSettings()))
        cache_data.clear()
        cache_resource.clear()
        with patch.dict(os.environ, {"EZPROP_LOCAL": "1", "EZPROP_SERVER": "1",
                                     "EZPROP_STORAGE": str(base / "storage"), "EZPROP_SHORTS_RESEARCH": "0"}), \
             patch("workspace.DATA", projects), patch("feeds.collect_feeds", return_value=([], [])), \
             patch("feeds.collect_followed_feeds", return_value=([], [])):
            app = AppTest.from_file(str(Path(pipeline.__file__).with_name("app.py"))).run()
            self.assertFalse(app.exception)
            next(btn for btn in app.sidebar.button if btn.label == "Needs review").click().run()
            self.assertFalse(app.exception)
            next(btn for btn in app.button if btn.label == "Edit subtitles").click().run()
            line = next(item for item in app.text_input if item.label.startswith("Line 1 at "))
            line.input("Correct name here")
            next(btn for btn in app.button if btn.label == "Save subtitle corrections").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(editor_rows(project, CLIP, WORDS)[1][0][3], "Correct name here")
            self.assertEqual(pipeline.read_json(transcript), WORDS)
            self.assertTrue(next(btn for btn in app.button if btn.label == "Approve").disabled)
            self.assertTrue(any(btn.label == "Refresh clip preview" for btn in app.button))
