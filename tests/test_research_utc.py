from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from clip_research import quota_cycle, report, research_slot, SLOT_SECONDS, TARGET, WINDOW
from research_curator import DAY, HOLD, tick
from research_library import encode
from social_suggestions import read_cache, research_worker

MIDNIGHT = 20_800 * DAY


class PacedResearchTest(TestCase):
    def test_six_utc_batches_reach_target_without_repeating_clips(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "trend.json"
            total = 0
            for age in range(0, WINDOW, SLOT_SECONDS):
                now = MIDNIGHT + age
                slot, budget, next_tick = research_slot(now)
                self.assertIn(budget, (33, 34))
                self.assertEqual(next_tick, now + SLOT_SECONDS)
                sources = (lambda ts: [{"id":f"PeerTube:{slot}-{i}", "platform":"PeerTube",
                                        "published":ts-5} for i in range(40)],)
                yt = lambda name, *_: [{"id":f"{name}-{slot}-{i}", "published":now-2} for i in range(6)]
                total += budget
                self.assertEqual(quota_cycle(path,Event(),now,sources=sources,youtube=yt,batch_limit=budget),total)
            self.assertEqual(total,TARGET)
            self.assertEqual(report(read_cache(path), MIDNIGHT+WINDOW-1)["total"],200)

    def test_quota_reset_keeps_history_and_allows_over_200(self):
        from clip_research import (active_quota_reset, claim_quota_reset, request_quota_reset)
        from pipeline import write_json
        with TemporaryDirectory() as root:
            path = Path(root) / "trend.json"
            stamp = MIDNIGHT + 5
            rows = [{"id": f"PeerTube:old-{i}", "platform": "PeerTube", "published": stamp-5,
                     "observed_at": stamp} for i in range(200)]
            write_json(path, {"posts": rows, "checked": stamp, "next_group": 0, "quota_version": 2})
            source = (lambda now: [{"id":f"PeerTube:new-{i}", "platform":"PeerTube",
                                    "published":now-2} for i in range(45)],)
            self.assertEqual(quota_cycle(path, Event(), stamp, sources=source, youtube=lambda *_: [],
                                         batch_limit=33), 200)
            self.assertTrue(request_quota_reset(path, stamp+10))
            self.assertFalse(request_quota_reset(path, stamp+10))
            self.assertFalse(claim_quota_reset(path, stamp+10))
            self.assertTrue(claim_quota_reset(path, stamp+11))
            self.assertFalse(claim_quota_reset(path, stamp+11))
            now = stamp+11
            self.assertEqual(quota_cycle(path, Event(), now, sources=source, youtube=lambda *_: [],
                                         batch_limit=33, reset_at=active_quota_reset(path, now), extra=True), 233)
            state = read_cache(path)
            self.assertEqual(state["checked"], stamp)
            self.assertEqual(report(state, now)["total"], 233)
            self.assertTrue({row["id"] for row in rows} <= {row["id"] for row in state["posts"]})

    def test_launch_starts_the_unattempted_slot_and_restart_never_replays_it(self):
        class StopAfterWait:
            def __init__(self):
                self.delay = None
            def is_set(self):
                return self.delay is not None
            def wait(self, duration):
                self.delay = duration
        with TemporaryDirectory() as root:
            path = Path(root)/"trend.json"
            with patch("social_suggestions.cache_path",return_value=path), \
                    patch("social_suggestions.time.time",return_value=MIDNIGHT+70), \
                    patch("social_suggestions.active",return_value=True), \
                    patch("clip_study.watch_research_batch") as watch, \
                    patch("clip_research.quota_cycle") as process:
                first = StopAfterWait()
                research_worker(first)
                self.assertEqual(first.delay,5)
                process.assert_called_once_with(path,first,MIDNIGHT+70,batch_limit=33)
                research_worker(StopAfterWait())
                process.assert_called_once()
                watch.assert_called_once_with(first, research_slot(MIDNIGHT+70)[0])


class CuratorUTCApprovalTest(TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.inbox=root/"incoming"
        self.inbox.mkdir()
        approved=root/"view-only"
        approved.mkdir()
        self.output=approved/"shared.json"
        self.ledger=root/"owner.sqlite3"
        self.bundle=self.inbox/("ezprop-contribution-"+"a"*32+".json")

    def row(self, platform="PeerTube", length=35):
        day=MIDNIGHT//DAY
        return (platform,"a"*32,day,day,length,2)

    def run_curator(self, now):
        return tick(self.inbox,self.output,self.ledger,["PeerTube"],now=now)

    def test_waits_until_first_utc_midnight_after_48_hours_from_receipt(self):
        self.bundle.write_bytes(encode([self.row()]))
        self.assertEqual(self.run_curator(MIDNIGHT+1)["pending"],1)
        self.assertEqual(self.run_curator(MIDNIGHT+HOLD+5)["approved"],0)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.run_curator(MIDNIGHT+HOLD+DAY)["approved"],1)
        self.assertEqual(self.output.read_bytes(),encode([self.row()]))
        self.assertEqual(self.run_curator(MIDNIGHT+HOLD+DAY+900)["approved"],0)

    def test_changed_file_restarts_hold_and_invalid_or_unapproved_files_never_publish(self):
        self.bundle.write_bytes(encode([self.row()]))
        self.run_curator(MIDNIGHT)
        self.bundle.write_bytes(encode([self.row(length=40)]))
        invalid=self.inbox/("ezprop-contribution-"+"b"*32+".json")
        invalid.write_text('{"version":1,"rows":[],"email":"private"}')
        denied=self.inbox/("ezprop-contribution-"+"c"*32+".json")
        denied.write_bytes(encode([self.row("YouTube Shorts")]))
        stats=self.run_curator(MIDNIGHT+HOLD)
        self.assertEqual((stats["pending"],stats["approved"],stats["excluded"]),(1,0,2))
        self.assertFalse(self.output.exists())
        self.assertEqual(self.run_curator(MIDNIGHT+2*HOLD)["approved"],1)
        self.assertEqual(self.output.read_bytes(),encode([self.row(length=40)]))

    def test_refuses_private_ledger_in_reader_folder(self):
        with self.assertRaisesRegex(ValueError,"separate"):
            tick(self.inbox,self.output,self.output.parent/"receipts.sqlite3",["PeerTube"],now=MIDNIGHT)
