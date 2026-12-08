import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clip_research import _public_record
from picker_learning import MIN_PUBLIC, PickerProfile, build_profile, profile_for, public_lengths, review_samples
from pipeline import FPS, ClipSettings, basic_moments, candidate_windows, picker_learning_available, write_json


def cache(now, seconds=24):
    return {"posts": [{"id": f"example-{publisher}-{clip}", "channel": f"Publisher {publisher}",
                       "platform": ["YouTube Shorts", "Dailymotion"][publisher % 2],
                       "duration_seconds": seconds, "published": now - 60}
                      for publisher in range(8) for clip in range(4)]}


class PickerLearningTests(unittest.TestCase):
    def test_public_signal_uses_fresh_measured_lengths_and_balances_publishers(self):
        now = 1800000000
        public = cache(now)
        public["posts"] += [{"id": f"spam-{i}", "platform": "YouTube Shorts", "channel": "Publisher 0",
                             "duration_seconds": 179, "published": now - 100} for i in range(200)]
        public["posts"] += [{"id": f"old-{i}", "channel": "Old", "duration_seconds": 9,
                             "published": now - 60 * 86400} for i in range(100)]
        target, count = public_lengths(public, now)
        self.assertEqual((target, count), (24, 32))
        self.assertIsNone(public_lengths({"posts": public["posts"][:MIN_PUBLIC-1]}, now)[0])
        self.assertEqual(_public_record("Dailymotion", "xyz", "Chan", "Test", "", 31,
                                        now, 12, 0, now)["duration_seconds"], 31)

    def test_feedback_changes_a_close_pick_and_respects_boundaries(self):
        now = 1800000000
        votes = [(1, "question", True)] * 9 + [(1, "direct", False)] * 9
        profile = build_profile(cache(now), votes, now)
        cuts = [{"id": 1, "start": 0, "end": 20 * FPS, "excerpt": "Solar panels measure energy."},
                {"id": 2, "start": 100 * FPS, "end": 120 * FPS, "excerpt": "How does pollen travel?"}]
        self.assertEqual(basic_moments(cuts, 180, 1)[0]["id"], 1)
        result = basic_moments(cuts, 180, 1, profile=profile)[0]
        self.assertEqual(result["id"], 2)
        self.assertIn("review feedback", result["picker_signals"])
        self.assertIn("opening question", profile.guidance(12, 30))
        bounds = ClipSettings(10, 20)
        windows = candidate_windows([(0, 14, "A complete sentence."), (15, 30, "Too far.")],
                                    60, bounds, profile=PickerProfile(public_seconds=179))
        self.assertEqual(len(windows), 2)
        self.assertTrue(all(10 * FPS <= cut["end"] - cut["start"] <= 20 * FPS for cut in windows))
        self.assertFalse(build_profile(cache(now), votes[:9], now).openings)

    def test_review_feedback_is_bounded_and_opt_out_is_immediate(self):
        with tempfile.TemporaryDirectory() as temp:
            projects = Path(temp) / "projects"
            projects.mkdir()
            for letter in ("a", "b"):
                project = projects / (letter * 64)
                project.mkdir()
                picks = [{"id": i, "start": 0, "end": 20 * FPS, "excerpt": "A line."} for i in range(10)]
                write_json(project / "picks.json", picks)
                write_json(project / "review.json", {"clips": {str(i): {"decision": "Approved",
                           "copy": "Not part of the signal"} for i in range(10)}})
            self.assertEqual(len(review_samples(projects, FPS)), 16)
            self.assertEqual(len(review_samples(projects, FPS, exclude=project)), 8)
            with patch.dict("os.environ", {"EZPROP_LOCAL": "1"}):
                self.assertEqual(profile_for(projects, FPS).review_count, 16)
                write_json(projects.parent / "settings.json", {"picker_learning": False})
                self.assertEqual(profile_for(projects, FPS), PickerProfile())

    def test_no_learning_policy_for_hosted_ranker_or_remote_ollama(self):
        with patch.dict("os.environ", {"RANKING_PROVIDER": "openai"}):
            self.assertFalse(picker_learning_available())
        with patch.dict("os.environ", {"RANKING_PROVIDER": "ollama", "OLLAMA_URL": "https://example.org"}):
            self.assertFalse(picker_learning_available())
        with patch.dict("os.environ", {"RANKING_PROVIDER": "ollama", "OLLAMA_URL": "http://127.0.0.1:11434"}):
            self.assertTrue(picker_learning_available())
