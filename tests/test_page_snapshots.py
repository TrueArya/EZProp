from threading import Event
from time import monotonic, sleep
import unittest

from page_snapshots import PageSnapshots


class PageSnapshotsTest(unittest.TestCase):
    def test_refresh_retains_last_good_result_and_does_not_duplicate_requests(self):
        finish = Event()
        calls = []
        def load(key):
            calls.append(key)
            if len(calls) == 1:
                return ["original"]
            if not finish.wait(3):
                raise RuntimeError("unexpected test timeout")
            return []
        cache = PageSnapshots(load, accept=lambda old, new: not old or bool(new))
        self.addCleanup(cache.executor.shutdown)
        self.addCleanup(finish.set)
        self.assertEqual(cache.get("feed", grace=1).value, ["original"])
        cache.invalidate()
        for _ in range(4):
            state = cache.get("feed")
            self.assertEqual(state.value, ["original"])
            self.assertTrue(state.loading)
        finish.set()
        deadline = monotonic() + 3
        while cache.peek("feed").loading and monotonic() < deadline:
            sleep(.01)
        state = cache.peek("feed")
        self.assertFalse(state.loading)
        self.assertTrue(state.error)
        self.assertEqual(state.value, ["original"])
        self.assertEqual(calls, ["feed", "feed"])
