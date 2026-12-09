import json
from pathlib import Path
import tempfile
import unittest

from research_library import (
    PLATFORMS, archive_posts, compile_reviewed, encode, local_rows, load_bundle, starter_hint,
)


class ReviewedResearchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.inbox = self.root / "reviewed"
        self.inbox.mkdir()
        self.dest = self.root / "shared-research.json"
        self.now = 20_000 * 86_400
        self.db = self.root / "public.sqlite3"

    def seed(self):
        posts = [
            {"id": f"sample-{i:03}", "platform": p, "duration_seconds": length,
             "published": self.now, "observed_at": self.now, "views": 50,
             "url": "https://example.com/not-shared", "title": "never included"}
            for p, length in zip(PLATFORMS, (30, 50)) for i in range(25)
        ]
        archive_posts(posts + [{**posts[0], "id": "private-1", "source": "private_csv"}],
                      self.now, path=self.db)
        rows = local_rows(self.now, path=self.db)
        self.assertEqual(len(rows), 50)
        self.assertNotIn(b"example.com", encode(rows))
        self.assertNotIn(b"never included", encode(rows))
        (self.inbox / "a.json").write_bytes(encode(rows))
        (self.inbox / "b.json").write_bytes(encode(rows[:4]))

    def test_preview_and_apply_then_fresh_reader(self):
        self.seed()
        report = compile_reviewed(self.inbox, self.dest, now=self.now)
        self.assertFalse(self.dest.exists())
        self.assertEqual(report["input_observations"], 54)
        self.assertEqual(report["snapshot_rows"], 50)
        self.assertEqual(report["hint_seconds"], 40)
        result = compile_reviewed(self.inbox, self.dest, now=self.now, expected=report["review_id"])
        self.assertTrue(result["applied"])
        self.assertEqual(starter_hint(load_bundle(self.dest, self.now), self.now), (40.0, 50))

    def test_tampering_and_private_fields_do_not_replace_good_snapshot(self):
        self.seed()
        report = compile_reviewed(self.inbox, self.dest, now=self.now)
        compile_reviewed(self.inbox, self.dest, now=self.now, expected=report["review_id"])
        old = self.dest.read_bytes()
        preview = compile_reviewed(self.inbox, self.dest, now=self.now)
        b = self.inbox / "b.json"
        b.write_bytes(b.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "review changed"):
            compile_reviewed(self.inbox, self.dest, now=self.now, expected=preview["review_id"])
        b.write_text(json.dumps({"version": 1, "rows": [], "private": "not allowed"}))
        with self.assertRaises(ValueError):
            compile_reviewed(self.inbox, self.dest, now=self.now)
        self.assertEqual(self.dest.read_bytes(), old)

    def test_output_cannot_be_inside_inbox(self):
        self.seed()
        with self.assertRaisesRegex(ValueError, "outside"):
            compile_reviewed(self.inbox, self.inbox / "snapshot.json", now=self.now)
