import os
import sys
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import research_counts
from research_curator_review import Curator, enrollment
from research_library import encode, today

NAME = "ezprop-contribution-" + "a" * 32 + ".json"
OTHER = "ezprop-contribution-" + "b" * 32 + ".json"
KEY = "d" * 64
READER = "c" * 64


def row(platform, digest, day=None):
    day = today() if day is None else day
    return (platform, digest * 32, day, day, 30, 3)


class CuratorReviewTest(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.review = Curator("https://research.test.workers.dev", KEY, Path(directory.name))
        self.post = row("Dailymotion", "1")
        self.second = row("PeerTube", "2")
        self.raw = encode([self.post, self.second, self.post])

    def test_preview_and_platform_permission(self):
        with patch.object(self.review, "get", return_value=self.raw):
            p = self.review.preview(NAME)
            self.assertEqual((p.eligible, p.new), (2, 2))
            self.assertEqual(dict(p.platforms), {"Dailymotion":1, "PeerTube":1})
            self.assertNotIn("11111111", repr(p))
            self.assertRaises(ValueError, self.review.decide, NAME, p.digest, [])
            self.assertEqual(self.review.decide(NAME, p.digest, ["Dailymotion"]), 1)
            self.assertRaises(ValueError, self.review.decide, NAME, p.digest, ["Dailymotion"])
            q = self.review.preview(OTHER)
            self.assertEqual(q.new, 1)
            self.assertEqual(self.review.decide(OTHER, q.digest, ["Dailymotion", "PeerTube"]), 1)
            self.assertEqual(self.review.totals(), (2, 0))

    def test_modified_record_cannot_be_approved(self):
        with patch.object(self.review, "get", side_effect=[self.raw, encode([self.second])]):
            p = self.review.preview(NAME)
            with self.assertRaisesRegex(ValueError, "changed"):
                self.review.decide(NAME, p.digest, ["PeerTube"])
        self.assertEqual(self.review.totals(), (0, 0))

    def test_invalid_and_old_can_be_rejected_but_not_approved(self):
        for n, data in ((NAME, b'{"unknown":[]}'), (OTHER, encode([row("PeerTube", "5", today()-181)]))):
            with patch.object(self.review, "get", return_value=data):
                p = self.review.preview(n)
                self.assertEqual(p.eligible, 0)
                self.assertRaises(ValueError, self.review.decide, n, p.digest, ["PeerTube"])
                self.assertEqual(self.review.decide(n, p.digest), 0)
        self.assertEqual(self.review.totals(), (0, 0))

    def test_inbox_hides_reviewed_and_rejects_untrusted_names(self):
        with patch.object(self.review, "get", return_value=self.raw):
            self.review.decide(NAME, self.review.preview(NAME).digest)
        with patch.object(self.review, "http", return_value=f'["{NAME}","{OTHER}"]'.encode()):
            self.assertEqual(self.review.inbox(), (OTHER,))
        with patch.object(self.review, "http", return_value=b'["../../private"]'):
            self.assertRaises(ValueError, self.review.inbox)

    def test_publish_canonical_total_only_and_blocks_old_gateway(self):
        with patch.object(self.review, "get", return_value=self.raw):
            self.review.decide(NAME, self.review.preview(NAME).digest, ["PeerTube"])
        with patch.object(self.review, "http", return_value=b'{"version":1,"rows":[]}') as http:
            with self.assertRaisesRegex(ValueError, "paused"):
                self.review.publish(READER, 1)
            self.assertEqual(http.call_count, 1)
        with patch.object(self.review, "http", return_value=research_counts.encode(4)) as http:
            with self.assertRaisesRegex(ValueError, "differs"):
                self.review.publish(READER, 1)
            self.assertEqual(http.call_count, 1)
        with patch.object(self.review, "http", side_effect=[research_counts.encode(0), b"", research_counts.encode(1)]) as http:
            self.assertEqual(self.review.publish(READER, 1), 1)
            self.assertEqual(http.call_args_list[1].kwargs["payload"], b'{"v":2,"n":1}')
        self.assertEqual(self.review.totals(), (1, 1))

    def test_disabled_in_shared_mode(self):
        with patch.dict(os.environ, {"EZPROP_LOCAL": "0"}):
            self.assertIsNone(enrollment())

    def test_screen_hidden_without_owner_enrollment(self):
        from streamlit.testing.v1 import AppTest
        with patch("research_curator_panel.enrollment", return_value=None):
            page = AppTest.from_string("from research_curator_panel import curator_review_panel\ncurator_review_panel()").run()
            self.assertFalse(page.exception)
            self.assertFalse(page.expander)
