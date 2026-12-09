import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import research_library as r
from research_curator import DAY, HOLD, tick


NOW = 20_000 * DAY


def clip(key, **changes):
    observation = {"platform": "PeerTube", "id": key, "duration_seconds": 35,
                   "published": NOW - 10, "observed_at": NOW, "views": 1234,
                   "url": "https://example.invalid/private", "transcript": "DO NOT SHARE"}
    return {**observation, **changes}


class CrossDeviceResearchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.inbox = self.folder("incoming")
        self.approved = self.folder("approved-reader")
        self.snapshot = self.approved / "shared.json"
        self.ledger = self.folder("curator") / "receipt.sqlite3"
        self.sender = self.folder("device-a")
        self.reader = self.folder("device-b")

    def folder(self, name):
        folder = self.root / name
        folder.mkdir()
        return folder

    def config(self, device, inbox="", snapshot=None):
        return patch.dict(os.environ, {"EZPROP_STORAGE": str(device / "private"),
                                      "EZPROP_RESEARCH_CONTRIBUTIONS_DIR": str(inbox),
                                      "EZPROP_RESEARCH_LIBRARY_FILE": str(snapshot or self.snapshot)})

    def curator(self, now):
        return tick(self.inbox, self.snapshot, self.ledger, ["PeerTube"], now=now)

    def test_separate_device_configs_share_only_curator_approved_observations(self):
        with self.config(self.sender, self.inbox), patch("research_library.time.time", return_value=NOW):
            r.archive_posts([clip("public-synthetic"), clip("private-synthetic", source="local_import")], NOW)
            with self.assertRaisesRegex(ValueError, "Enable contributions"):
                r.save_contribution(["PeerTube"], projects=self.sender / "projects", permission=True)
            (self.sender / "settings.json").write_text('{"research_library_enabled":true}')
            with self.assertRaisesRegex(ValueError, "confirm permission"):
                r.save_contribution(["PeerTube"], projects=self.sender / "projects")
            submitted = r.save_contribution(["PeerTube"], projects=self.sender / "projects", permission=True)
            payload = submitted.read_bytes()
            for restricted in (b"example.invalid", b"DO NOT SHARE", b"1234", b"synthetic"):
                self.assertNotIn(restricted, payload)
            self.assertEqual(len(r.read_bundle(payload, NOW)), 1)
        unsolicited = self.inbox / ("ezprop-contribution-" + "f" * 32 + ".json")
        unsolicited.write_bytes(b'{"version":1,"rows":[],"email":"private@example.invalid"}')
        self.assertEqual(self.curator(NOW + 1)["excluded"], 1)
        self.assertEqual(self.curator(NOW + HOLD)["approved"], 0)
        with self.config(self.reader):
            self.assertEqual(r.shared_library(NOW + HOLD), ((), "unavailable"))
            self.assertTrue(r.read_shared_enabled(self.reader / "projects"))
            self.assertFalse(r.enabled(self.reader / "projects"))
        self.assertEqual(self.curator(NOW + HOLD + DAY)["approved"], 1)
        with self.config(self.reader):
            rows, state = r.shared_library(NOW + HOLD + DAY)
            self.assertEqual(state, "connected")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows, r.read_bundle(payload, NOW + HOLD + DAY))
            self.assertEqual(r.local_rows(NOW + HOLD + DAY), ())
            self.assertIsNone(r.contribution_folder())

    def test_intake_must_not_be_inside_or_above_approved_folder(self):
        for unsafe in [self.root, self.approved, self.approved / "nested-intake"]:
            unsafe.mkdir(exist_ok=True)
            with self.subTest(folder=unsafe.name), self.config(self.sender, unsafe):
                self.assertIsNone(r.contribution_folder())

    def test_reader_accepts_larger_snapshots_without_loosening_contribution_limit(self):
        day = r.today(NOW)
        rows = [("PeerTube", f"{n:032x}", day, day, 35, 4) for n in range(r.MAX_ROWS + 1)]
        self.snapshot.write_bytes(r.encode(rows))
        with self.config(self.reader):
            actual, state = r.shared_library(NOW)
            self.assertEqual((len(actual), state), (len(rows), "connected"))
        submission = self.inbox / ("ezprop-contribution-" + "a" * 32 + ".json")
        submission.write_bytes(self.snapshot.read_bytes())
        self.assertEqual(self.curator(NOW)["excluded"], 1)
        self.assertEqual(self.snapshot.read_bytes(), submission.read_bytes())

    def test_snapshot_growth_cap_and_expiry(self):
        day = r.today(NOW)
        rows = [("PeerTube", f"{n:032x}", day, day, 35, 4) for n in range(5)]
        self.snapshot.write_bytes(r.encode(rows[:2]))
        submission = self.inbox / ("ezprop-contribution-" + "a" * 32 + ".json")
        submission.write_bytes(r.encode(rows[2:]))
        with patch.object(r, "MAX_SHARED_ROWS", 4), patch("research_curator.MAX_SHARED_ROWS", 4):
            self.assertEqual(self.curator(NOW)["pending"], 1)
            self.assertEqual(self.curator(NOW + HOLD)["shared_clips"], 4)
            self.assertEqual(r.load_bundle(self.snapshot, NOW + HOLD, snapshot=True), tuple(rows[:4]))
            expired = NOW + (r.KEEP_DAYS + 1) * DAY
            self.assertEqual(self.curator(expired)["shared_clips"], 0)
            self.assertEqual(self.snapshot.read_bytes(), r.encode([]))


    def test_reader_refreshes_after_curator_replacement(self):
        day = r.today(NOW)
        first = ("PeerTube", "1" * 32, day, day, 35, 4)
        second = ("PeerTube", "1" * 32, day, day, 40, 4)
        with self.config(self.reader):
            r.write_bundle(self.snapshot, (first,))
            self.assertEqual(r.shared_library(NOW), ((first,), "connected"))
            r.write_bundle(self.snapshot, (second,))
            self.assertEqual(r.shared_library(NOW), ((second,), "connected"))
            self.snapshot.write_bytes(b"invalid")
            self.assertEqual(r.shared_library(NOW), ((), "unavailable"))

    def test_discover_library_panel_reflects_private_connection_and_opt_in(self):
        from streamlit.testing.v1 import AppTest

        day = r.today(NOW)
        r.write_bundle(self.snapshot, (("PeerTube", "1" * 32, day, day, 40, 4),))
        code = ("import os\nfrom pathlib import Path\n"
                "from research_library_panel import library_panel\n"
                "library_panel(Path(os.environ['TEST_RESEARCH_PROJECTS']), lambda: None)")
        with self.config(self.reader), patch.dict(os.environ, {
                "TEST_RESEARCH_PROJECTS": str(self.reader / "projects")}), \
                patch("research_library.time.time", return_value=NOW), \
                patch("research_library_panel.active", return_value=False):
            screen = AppTest.from_string(code).run()
            self.assertFalse(screen.exception)
            self.assertIn("connected to the approved read-only", " ".join(c.value for c in screen.caption))
            self.assertTrue(screen.button(key="research-share-button").disabled)
            self.assertEqual(next(m.value for m in screen.metric if m.label == "Clips in shared research"), "1")
            (self.reader / "settings.json").write_text('{"read_shared_research":false}')
            screen.run()
            self.assertEqual(next(m.value for m in screen.metric if m.label == "Clips in shared research"), "0")
