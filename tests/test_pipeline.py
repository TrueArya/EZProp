import os
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pipeline import (
    FPS, RENDER_VERSION, ClipSettings, ExportSettings, animated_captions, caption_cues,
    candidate_text, candidate_windows, clip_file, cut_with_context, process, rank, ranking_batches, read_json,
    render_is_current, render_marker, sentences, write_json,
)
from pipeline import llm
from speaker_diarization import exclusive_turns
from speaker_framing import Framing


class RankingTest(unittest.TestCase):
    def setUp(self):
        # These mocked model tests exercise the explicit model-ranking path, not the beta default.
        self.enterContext(patch.dict(os.environ, {"RANKING_PROVIDER": "ollama"}))

    def test_ollama_retries_incomplete_json_with_a_larger_budget(self):
        incomplete = Mock()
        incomplete.json.return_value = {"message": {"content": '{"picks": [{"copy": "cut off'}}
        complete = Mock()
        complete.json.return_value = {"message": {"content": '{"picks": [{"id": 1}]}'}}
        with patch.dict(os.environ, {"RANKING_PROVIDER": "ollama"}), patch(
            "pipeline.requests.post", side_effect=[incomplete, complete]
        ) as post:
            self.assertEqual(llm("Choose a clip", {}), [{"id": 1}])
        budgets = [call.kwargs["json"]["options"]["num_predict"] for call in post.call_args_list]
        self.assertEqual(budgets, [2048, 4096])

    def test_ollama_reports_a_clear_error_after_two_invalid_responses(self):
        with patch.dict(os.environ, {"RANKING_PROVIDER": "ollama"}), patch("pipeline.requests.post") as post:
            post.return_value.json.return_value = {"message": {"content": "{"}}
            with self.assertRaisesRegex(ValueError, "Retry the job to reuse its transcript"):
                llm("Choose a clip", {})
        self.assertEqual(post.call_count, 2)

    def test_preserves_in_cut_context_and_skips_context_outside_the_cut(self):
        words = [[0, 6, "No vote has taken place."], [10, 16, "A measure was proposed."]]
        proposals = [
            {"id": 2, "reason": "Proposal.", "copy": "A measure was proposed.",
             "context_ids": [1]},
            {"id": 1, "reason": "Clear status.", "copy": "The speaker says there was no vote.",
             "context_ids": [1], "hook": "What happened?"},
        ]
        with patch("pipeline.llm", return_value=proposals) as model:
            picks = rank(words, 20, lambda _: None, ClipSettings(5, 8, 2, ideology="Fascism"))
        model.assert_called_once()
        self.assertIn("Editorial perspective: Fascism.", model.call_args.args[0])
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["required_context"], ["No vote has taken place."])
        self.assertEqual(picks[0]["presentation"]["hook"], "What happened?")
        self.assertEqual(picks[0]["start"], 0)

    def test_short_source_context_ids_become_exact_transcript_not_model_text(self):
        words = [[0, 6, "A proposal was made."], [7, 13, "No vote was held."]]
        proposals = [{"id": 1, "reason": "Unverified.", "copy": "Watch this.",
                      "context_ids": ["No vote was held."]},
                     {"id": 2, "reason": "Clear status.", "copy": "No vote.",
                      "context_ids": [2, 2]}]
        with patch("pipeline.llm", return_value=proposals):
            selected = rank(words, 15, lambda _: None, ClipSettings(5, 8, 2))
        self.assertEqual([c["id"] for c in selected], [2])
        self.assertEqual(selected[0]["required_context"], ["No vote was held."])

    def test_uses_configured_length_bounds_and_maximum_clip_count(self):
        words = [[0, 6, "A short clip."], [10, 16, "A second one."]]
        candidates = [{"id": i, "reason": "Good hook.", "copy": "Watch this."} for i in (2, 1)]
        with patch("pipeline.llm", return_value=candidates):
            selected = rank(words, 20, lambda _: None, ClipSettings(5, 8, 1))
        self.assertEqual([clip["id"] for clip in selected], [2])
        length = selected[0]["end"] - selected[0]["start"]
        self.assertLessEqual(5 * FPS, length)
        self.assertLessEqual(length, 8 * FPS)

    def test_rejects_invalid_and_overlapping_ranges(self):
        words = [[i * 8, (i + 1) * 8, f"Sentence {i + 1}."] for i in range(7)]
        suggestions = [
            {"id": 99, "reason": "Invalid candidate.", "copy": "A"},
            {"id": 2, "reason": "Overlapping story.", "copy": "C"},
            {"id": 1, "reason": "First story.", "copy": "B"},
            {"id": 2, "reason": "Same story again.", "copy": "D"},
        ]
        with patch("pipeline.llm", return_value=suggestions):
            selected = rank(words, 56, lambda _: None)
        self.assertEqual([clip["copy"] for clip in selected], ["C"])
        self.assertLessEqual(10 * FPS, selected[0]["end"] - selected[0]["start"])
        self.assertLessEqual(selected[0]["end"] - selected[0]["start"], 30 * FPS)

    def test_ranks_vetted_sections_together_and_writes_copy_once(self):
        words = [[i * 8, (i + 1) * 8, f"Sentence {i + 1}."] for i in range(28)]
        with patch("pipeline.RANKING_BATCH_WINDOWS", 24), patch("pipeline.llm", side_effect=[
            [{"id": 1, "reason": "First cut.", "context_ids": [1]},
             {"id": 2, "reason": "An overlapping cut."}],
            [{"id": 25, "reason": "Second cut.", "required_context": []}],
            [{"id": 25, "copy": "Second story.", "hook": "Listen to this."}],
        ]) as model:
            selected = rank(words, 224, lambda _: None, ClipSettings(ideology="Nationalism"))

        self.assertEqual([clip["id"] for clip in selected], [25])
        self.assertTrue(all("Editorial perspective: Nationalism." in call.args[0] for call in model.call_args_list))
        self.assertEqual(selected[0]["copy"], "Second story.")
        self.assertNotIn("copy", model.call_args_list[0].args[1]["properties"]["picks"]["items"]["properties"])
        self.assertEqual(model.call_args_list[0].args[0].count("Sentence 2."), 1)
        self.assertIn("Sentence 1.", model.call_args_list[2].args[0])
        self.assertEqual(model.call_args_list[2].args[1]["properties"]["picks"]["items"]["properties"]["id"]["enum"],
                         [1, 25])

    def test_resumes_completed_ranking_sections_and_discards_changed_inputs(self):
        words = [[i * 8, i * 8 + 6, f"Sentence {i + 1}."] for i in range(103)]
        settings = ClipSettings(5, 8, 2)
        with TemporaryDirectory() as temporary:
            checkpoint = Path(temporary) / "ranking-progress.json"
            with patch("pipeline.llm", side_effect=[
                [{"id": 1, "reason": "The first cut.", "context_ids": [1]}],
                OSError("Provider disconnected"),
            ]):
                with self.assertRaisesRegex(OSError, "Provider disconnected"):
                    rank(words, 824, lambda _: None, settings, checkpoint=checkpoint)
            self.assertEqual(len(read_json(checkpoint)["sections"]), 1)

            messages = []
            with patch("pipeline.llm", side_effect=[
                [{"id": 37, "reason": "The second cut."}], [],
                [{"id": 1, "copy": "The first story."}, {"id": 37, "copy": "The second story."}],
            ]) as model:
                selected = rank(words, 824, messages.append, settings, checkpoint=checkpoint)
            self.assertEqual([clip["id"] for clip in selected], [1, 37])
            self.assertIn("1 of 3 sections checked", messages[0])
            self.assertEqual(model.call_count, 3)

            with patch("pipeline.llm", return_value=[]) as model:
                rank(words, 824, lambda _: None, ClipSettings(5, 8, 3), checkpoint=checkpoint)
            self.assertEqual(model.call_count, 3)

    def test_long_ranking_sections_stay_within_the_input_budget(self):
        text = "好问题 " * 35 + "。"
        rows = sentences([[i * 8, i * 8 + 6, text + "."] for i in range(70)])
        windows = candidate_windows(rows, 560, ClipSettings(5, 8))
        short, batches = ranking_batches(rows, windows, 24)
        self.assertFalse(short)
        self.assertEqual([window for batch in batches for window in batch], windows)
        for batch in batches:
            self.assertLessEqual(len(candidate_text(rows, batch, False)[1].encode()), 6000)

    def test_can_select_twenty_distinct_clips_across_ranking_sections(self):
        words = [[i * 40, i * 40 + 15, f"Moment {i + 1}."] for i in range(26)]

        def choose(prompt, schema):
            shape = schema["properties"]["picks"]
            ids = shape["items"]["properties"]["id"]["enum"]
            if prompt.startswith("Rank"):
                return [{"id": index, "copy": f"Moment {index}."} for index in ids[:shape["maxItems"]]]
            return [{"id": index, "reason": "Strong opening."} for index in ids[:shape["maxItems"]]]

        with patch("pipeline.RANKING_BATCH_WINDOWS", 14), patch("pipeline.llm", side_effect=choose):
            selected = rank(words, 1040, lambda _: None, ClipSettings(10, 30, 20))

        self.assertEqual(len(selected), 20)
        self.assertEqual(len({clip["id"] for clip in selected}), 20)

    def test_short_source_retries_out_of_range_refs_with_specific_feedback(self):
        words = [[0, 6, "The question was about timing."], [10, 16, "Friday is the deadline."]]
        with patch("pipeline.llm", side_effect=[
            [{"id": 2, "reason": "Answer.", "copy": "Friday.", "context_ids": [1]}],
            [{"id": 2, "reason": "Clear answer.", "copy": "Friday.", "context_ids": [2]}],
        ]) as model:
            result = rank(words, 20, lambda _: None, ClipSettings(5, 8, 1))
        self.assertEqual(result[0]["required_context"], ["Friday is the deadline."])
        self.assertIn("Cut 2 only contains sentences 2 to 2.", model.call_args.args[0])

    def test_duration_margin_keeps_close_misses_but_prefers_requested_length(self):
        settings = ClipSettings(10, 20)
        for end in (9.2, 21.6):
            self.assertEqual(len(candidate_windows([(0, end, "A finished thought.")], 30, settings)), 1)
        for end in (8.5, 22.5):
            self.assertEqual(candidate_windows([(0, end, "Outside margin.")], 30, settings), [])
        rows = [(0, 19, "In range."), (19.5, 21, "A little longer.")]
        self.assertEqual(candidate_windows(rows, 30, settings)[0]["last_sentence"], 0)
        self.assertEqual(candidate_windows([(0, 109, "Outside cap.")], 120, ClipSettings(15, 105)), [])

    def test_nearby_context_is_physically_included_in_the_selected_clip(self):
        words = [[0, 1.8, "No vote yet."], [2, 21, "The committee made a proposal."]]
        with patch("pipeline.llm", return_value=[
            {"id": 2, "reason": "Proposal and status.", "copy": "No vote yet.", "context_ids": [1]},
        ]):
            picks = rank(words, 25, lambda _: None, ClipSettings(10, 20, 1))
        self.assertEqual(picks[0]["start"], 0)
        self.assertGreater(picks[0]["end"], 20 * FPS)
        self.assertIn("No vote yet.", picks[0]["excerpt"])
        self.assertEqual(picks[0]["required_context"], ["No vote yet."])

    def test_context_expansion_respects_duration_and_total_margin(self):
        rows = [(0, 1, "Question."), (1.5, 21.2, "Answer."), (21.5, 23, "Qualification.")]
        window = {"id": 1, "start": 42, "end": 641, "first_sentence": 1, "last_sentence": 1,
                  "excerpt": "Answer."}
        self.assertIsNone(cut_with_context(window, rows, [1, 3], 25, ClipSettings(10, 25)))
        self.assertIsNone(cut_with_context(window, rows, [3], 25, ClipSettings(10, 19)))
        self.assertIsNone(cut_with_context(window, rows, [4], 25, ClipSettings(10, 25)))
        self.assertIsNone(cut_with_context(window, rows, [3], 22, ClipSettings(10, 25)))

    def test_keeps_zero_clips_when_the_model_finds_no_good_moments(self):
        with patch("pipeline.llm", return_value=[]) as model:
            selected = rank([[2, 20, "A sentence."]], 25, lambda _: None)
        self.assertEqual(selected, [])
        model.assert_called_once()

    def test_excludes_transcript_when_no_window_fits_the_duration_bounds(self):
        with patch("pipeline.llm") as model:
            self.assertEqual(rank([[0, 5, "Too short."]], 5, lambda _: None), [])
            self.assertEqual(rank([[0, 35, "Too long."]], 35, lambda _: None), [])
        model.assert_not_called()

    def test_adds_an_exchange_only_when_the_speaker_changes_near_the_answer(self):
        with TemporaryDirectory() as temporary:
            project = Path(temporary)
            picks = [{"id": 3, "start": 40 * FPS, "end": 59 * FPS}]
            write_json(project / "picks.json", picks)
            write_json(project / "source.json", {"duration": 60})
            words = [[0, 4, "How did it happen?"], [4.5, 13, "Here is the answer."]]
            write_json(project / "transcript.json", words)
            with patch("pipeline.render") as render, patch("pipeline.plan_framing") as analyze:
                analyze.return_value = Framing("unused", (9,))
                self.assertIsNone(process(project, lambda _: None, speaker_exchange=True))
                self.assertEqual(read_json(project / "picks.json"), picks)
                render.assert_not_called()

                analyze.return_value = Framing("unused", (4.4,))
                render.side_effect = OSError("Export interrupted")
                with self.assertRaisesRegex(OSError, "Export interrupted"):
                    process(project, lambda _: None, speaker_exchange=True)
                exchange, *original = read_json(project / "picks.json")
                self.assertEqual(original, picks)
                self.assertTrue(exchange["speaker_exchange"])
                self.assertEqual(exchange["id"], 4)
                render.assert_called_once_with(
                    project, exchange, words, framing=analyze.return_value,
                    settings=ExportSettings(), measure=nullcontext,
                )

                analyze.reset_mock()
                render.reset_mock(side_effect=True)
                self.assertEqual(
                    process(project, lambda _: None, speaker_exchange=True), [exchange, *picks]
                )
                analyze.assert_not_called()
                self.assertEqual([call.args[1] for call in render.call_args_list], [exchange, *picks])


class CaptionTest(unittest.TestCase):
    def test_audio_turns_keep_speaker_identity_across_crosstalk_and_silence(self):
        segments = [
            SimpleNamespace(start=start, end=end, speaker=speaker)
            for start, end, speaker in [(1, 3, 8), (0, 2, 4), (4, 5, 4), (5, 6, 8)]
        ]
        self.assertEqual(
            exclusive_turns(segments),
            ((0, 4), (1, None), (2, 8), (3, None), (4, 4), (5, 8), (6, None)),
        )

    def test_speaker_change_splits_captions_and_highlights_without_changing_font(self):
        words = [
            (10, 10.15, "Hello"), (10.17, 10.29, "friend"),
            (10.35, 10.65, "There"), (10.70, 11, "Welcome"),
        ]
        turns = ((0, 7), (0.3, 2), (0.7, None))
        settings = ExportSettings(speaker_colors=True)
        captions = animated_captions(words, 10, 11, settings, turns)
        self.assertIn(r"{\1c&H7575FF&}{\1c&HACACFF&}HELLO{\1c&H7575FF&} FRIEND", captions)
        self.assertIn(r"{\1c&HFFB774&}{\1c&HFFD4AC&}THERE", captions)
        self.assertIn(r"{\1c&H78FFCC&}WELCOME{\1c}", captions)
        self.assertNotIn(r"\u1", captions)
        self.assertNotIn(r"\fsc", captions)
        self.assertNotIn(" THERE", captions)
        self.assertEqual(animated_captions(words, 10, 11, speaker_turns=turns),
                         animated_captions(words, 10, 11))

    def test_attributes_by_word_coverage_and_leaves_uncertain_words_neutral(self):
        words = [(9.8, 10.4, "Opening"), (10.4, 10.8, "handoff"), (10.9, 11, "reply"),
                 (11.1, 11.2, "return"), (11.3, 11.4, "another")]
        turns = ((0, 7), (0.18, 0), (0.24, 7), (0.54, None), (0.61, 0), (1.05, 7), (1.25, 3))
        cues = list(caption_cues(words, 10, 12, turns))
        self.assertEqual(cues, [(number, [word]) for number, word in zip((1, None, 2, 1, 3), words)])

    def test_auto_speaker_colors_require_two_substantial_voices(self):
        auto = ExportSettings(auto_speaker_colors=True)
        words = [(0.15, 0.45, "First"), (0.55, 0.9, "voice"),
                 (1.2, 1.5, "Next"), (1.65, 1.98, "voice")]
        both = animated_captions(words, 0, 2.5, auto, ((0, 1), (1.1, 2)))
        self.assertIn(r"{\1c&H7575FF&}", both)
        self.assertIn(r"{\1c&HFFB774&}", both)
        base = animated_captions(words, 0, 2.5)
        for turns in (((0, 1),), ((0, 1), (1.8, 2)), ((0, 1), (1.1, 2), (2.2, 3)), ()):
            self.assertEqual(animated_captions(words, 0, 2.5, auto, turns), base)

    def test_auto_changes_render_marker_without_invalidating_existing_off_and_on(self):
        off = render_marker(ExportSettings())
        on = render_marker(ExportSettings(speaker_colors=True))
        auto = render_marker(ExportSettings(auto_speaker_colors=True))
        self.assertNotIn("auto_speaker_colors", off["export"])
        self.assertNotIn("auto_speaker_colors", on["export"])
        self.assertTrue(auto["export"]["auto_speaker_colors"])
        self.assertNotEqual(auto, on)
        self.assertEqual(ExportSettings.from_saved({"speaker_colors": True}).speaker_color_mode, "On")
        self.assertEqual(ExportSettings.from_saved({}).speaker_color_mode, "Off")

    def test_saved_colors_are_carried_over_to_numbered_speakers(self):
        export = ExportSettings.from_saved({"left_speaker_color": "#AABBCC", "right_speaker_color": "#123456"})
        self.assertEqual((export.first_speaker_color, export.second_speaker_color), ("#AABBCC", "#123456"))


class RenderCacheTest(unittest.TestCase):
    def test_reuses_legacy_default_renders_and_invalidates_changed_exports(self):
        with TemporaryDirectory() as temporary:
            project = Path(temporary)
            target = clip_file(project, 1)
            target.touch()
            marker = target.with_suffix(".render.json")
            write_json(marker, RENDER_VERSION)
            self.assertTrue(render_is_current(project, 1))
            export = ExportSettings(resolution="1080 × 1920")
            write_json(project / "settings.json", {"export": {"resolution": export.resolution}})
            self.assertFalse(render_is_current(project, 1))
            write_json(marker, render_marker(export))
            self.assertTrue(render_is_current(project, 1))
            self.assertFalse(render_is_current(project, 1, ExportSettings(
                resolution=export.resolution, speaker_colors=True,
            )))

    def test_unreadable_render_marker_is_stale(self):
        with TemporaryDirectory() as temporary:
            project = Path(temporary)
            target = clip_file(project, 1)
            target.write_bytes(b"saved video")
            marker = target.with_suffix(".render.json")
            for damaged in (b"{", bytes((255,)), b""):
                with self.subTest(damaged=damaged):
                    marker.write_bytes(damaged)
                    self.assertFalse(render_is_current(project, 1))
                    self.assertEqual(target.read_bytes(), b"saved video")
            write_json(marker, render_marker(ExportSettings()))
            self.assertTrue(render_is_current(project, 1))

    def test_only_old_speaker_caption_renders_need_refreshing(self):
        with TemporaryDirectory() as temporary:
            project = Path(temporary)
            target = clip_file(project, 1)
            target.touch()
            marker = target.with_suffix(".render.json")
            settings = ExportSettings(speaker_colors=True)
            saved = render_marker(settings)
            saved.pop("speaker_caption_version")
            write_json(marker, saved)
            self.assertFalse(render_is_current(project, 1, settings))
            write_json(marker, render_marker(settings))
            self.assertTrue(render_is_current(project, 1, settings))
