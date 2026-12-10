from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from clip_research import TARGET, active_quota_reset, quota_cycle, request_quota_reset
from pipeline import write_json
from research_runs import claim, recover, request, run_batch, state, stop, WAIT_BETWEEN_BATCHES
from social_suggestions import read_cache, research_worker

NOW=20800*86400+10


def posts(label,n,stamp=NOW):
    return [{"id":f"PeerTube:{label}-{i}","platform":"PeerTube","published":stamp-5,
             "observed_at":stamp} for i in range(n)]


def fake_cycle(path,halt,stamp,**kw):
    return quota_cycle(path,halt,stamp,sources=(lambda now: posts(str(now),100,now),),
                       youtube=lambda *_:[],**kw)


class ManualResearchTest(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"cache.json"

    def seed(self,n):
        write_json(self.path,{"posts":posts("old",n),"checked":NOW,"next_group":0,"quota_version":2})

    def test_half_is_rounded_down_and_uses_same_quota(self):
        self.seed(151)
        self.assertTrue(request(self.path,"half",49,NOW))
        self.assertFalse(request(self.path,"limitless",49,NOW))
        run=claim(self.path,NOW)
        self.assertEqual(run["goal"],24)
        run_batch(self.path,Event(),run,NOW+1,collect=fake_cycle,clock=lambda:NOW+4)
        self.assertEqual((state(self.path)["status"],state(self.path)["added"]),("done",24))
        self.assertEqual(len(read_cache(self.path)["posts"]),175)
        self.assertEqual(read_cache(self.path)["checked"],NOW)
        self.assertIsNone(active_quota_reset(self.path,NOW+4))
        self.assertFalse(request(self.path,"half",1,NOW))

    def test_worker_rechecks_quota_if_scheduled_batch_completed_first(self):
        self.seed(100)
        request(self.path,"half",100,NOW)
        self.seed(180)
        run_batch(self.path,Event(),claim(self.path,NOW),NOW+1,collect=fake_cycle,clock=lambda:NOW+1)
        self.assertEqual(state(self.path)["added"],10)

    def test_active_reset_sets_new_allowance(self):
        self.seed(TARGET)
        request_quota_reset(self.path,NOW)
        request(self.path,"half",TARGET,NOW+2)
        run_batch(self.path,Event(),claim(self.path,NOW+2),NOW+2,collect=fake_cycle,clock=lambda:NOW+3)
        self.assertEqual(state(self.path)["added"],100)

    def test_limitless_exceeds_quota_in_paced_batches_and_stops(self):
        self.seed(TARGET)
        request(self.path,"limitless",0,NOW)
        r=claim(self.path,NOW+1)
        run_batch(self.path,Event(),r,NOW+1,collect=fake_cycle,clock=lambda:NOW+25)
        self.assertEqual((state(self.path)["status"],state(self.path)["added"]),("waiting",34))
        self.assertEqual(len(read_cache(self.path)["posts"]),234)
        self.assertIsNone(claim(self.path,NOW+24+WAIT_BETWEEN_BATCHES))
        r=claim(self.path,NOW+25+WAIT_BETWEEN_BATCHES)
        self.assertTrue(stop(self.path))
        with patch("clip_research.quota_cycle") as collector:
            run_batch(self.path,Event(),r,NOW+26+WAIT_BETWEEN_BATCHES,clock=lambda:NOW+26+WAIT_BETWEEN_BATCHES)
            collector.assert_not_called()
        self.assertEqual(state(self.path)["status"],"stopped")
        self.assertIsNone(claim(self.path,NOW+200))

    def test_interrupted_run_cannot_resume_after_restart(self):
        request(self.path,"limitless",50,NOW)
        self.assertIsNotNone(claim(self.path,NOW))
        recover(self.path)
        self.assertIsNone(claim(self.path,NOW+10))
        self.assertEqual(state(self.path)["status"],"stopped")

    def test_click_runs_worker_without_waiting_for_scheduled_slot(self):
        self.seed(100)
        request(self.path,"half",100,NOW)
        class ExitAfterWait:
            done=False
            def is_set(self): return self.done
            def wait(self,_): self.done=True
        with patch("social_suggestions.cache_path",return_value=self.path), patch("social_suggestions.active",return_value=True), \
             patch("social_suggestions.time.time",return_value=NOW+2), patch("clip_research.quota_cycle",side_effect=fake_cycle) as run:
            research_worker(ExitAfterWait())
        self.assertEqual(state(self.path)["added"],50)
        self.assertTrue(run.call_args.kwargs["extra"])
