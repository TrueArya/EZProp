import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from publishing import read_review, save_review
from social_suggestions import (
    LOOKBACK_SECONDS, metadata_sample, read_cache, research_cycle,
    short_title, topic_hashtags, typical_title_words,
)


class SocialSuggestionsTest(unittest.TestCase):
    def test_collects_visible_tags_without_retaining_caption_or_title(self):
        sample = metadata_sample({
            "id": "aBcDeFg1234", "availability": "public", "duration": 35,
            "upload_date": "20261117", "title": "A solar eclipse #SolarEclipse #shorts",
            "description": "Example #NASA #solareclipse https://a.test/#ignoretag",
            "view_count": 1234, "like_count": 19,
        }, "NASA", 1794960000)
        self.assertEqual(sample["tags"], ["SolarEclipse", "NASA"])
        self.assertEqual(sample["title_words"], 3)
        self.assertEqual(sample["views"], 1234)
        self.assertNotIn("description", sample)
        self.assertNotIn("title", sample)

    def test_public_only_and_short_only(self):
        base = {"id": "aBcDeFg1234", "upload_date": "20261117", "duration": 60}
        for fields in ({"availability": "unlisted"}, {"duration": 181}, {"live_status": "is_live"},
                       {"upload_date": "20250117"}, {"upload_date": None}):
            self.assertIsNone(metadata_sample({**base, **fields}, "NASA", 1794960000))

    def test_relevance_and_fresh_reach_rank_only_observed_tags(self):
        now = 1794960000
        def post(id, channel, tags, days=1, views=100, title_words=8):
            return {"id": id, "channel": channel, "published": now - days * 86400,
                    "tags": tags, "views": views, "title_words": title_words}
        cache = {"posts": [
            post("a", "x", ["SolarEclipse", "viral"], views=100),
            post("b", "y", ["solareclipse"], views=30),
            post("b", "y", ["solareclipse"], views=30),
            post("c", "z", ["CutePuppy", "Astronomy"], views=100000),
            post("d", "z", ["MeteorShower"], days=30, views=999999),
            post("e", "z", ["Earth"], views=None),
            post("f", "w", ["LunarOrbit"], views=5),
        ]}
        self.assertEqual(topic_hashtags("Solar eclipse astronomy viral meteor shower earth lunar orbit", cache, now),
                         ["#SolarEclipse", "#Astronomy", "#LunarOrbit"])
        self.assertEqual(topic_hashtags("unrelated clip", cache, now), [])
        self.assertEqual(typical_title_words(cache, now), 8)
        self.assertEqual(short_title("Who saw the solar eclipse? Another detail."), "Who saw the solar eclipse?")

    def test_background_cycle_is_bounded_and_deduplicates(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "cache.json"
            stop = threading.Event()
            now = int(time.time())
            def collect(channel, stop, stamp):
                return [{"id": "a", "published": stamp, "channel": channel}]
            with patch(__name__ + ".read_cache", wraps=read_cache):
                self.assertEqual(research_cycle(path, stop, now, collect), 3)
            first = read_cache(path)
            self.assertEqual(len(first["posts"]), 1)
            self.assertEqual(first["checked"], now)
            self.assertEqual(first["next_group"], 3)
            stop.set()
            self.assertEqual(research_cycle(path, stop, now, collect), 0)
            self.assertEqual(first, read_cache(path))

    def test_records_real_view_growth_only_when_reobserved(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "cache.json"
            stop = threading.Event()
            now = int(time.time())
            def collect(channel, stop, stamp):
                return [{"id": channel, "published": now, "channel": channel,
                         "views": 100 if stamp == now else 130}]
            research_cycle(path, stop, now, collect)
            self.assertNotIn("added_views_per_day", read_cache(path)["posts"][0])
            # Rotation returns to the first channels on the fourth cycle.
            for day in range(1, 4):
                research_cycle(path, stop, now + day * 86400, collect)
            first = next(p for p in read_cache(path)["posts"] if p["id"] == "BBCNews")
            self.assertEqual(first["added_views_per_day"], 10)

    def test_review_preserves_edits_and_blank_tags_through_approval(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            save_review(path, 1, "Waiting", " Edited caption ", title=" Edited title ", hashtags="")
            self.assertFalse(save_review(path, 1, "Rejected", "Other", expected="Approved"))
            save_review(path, 1, "Approved", "Edited caption", expected="Waiting")
            self.assertEqual(read_review(path)["clips"]["1"], {
                "decision": "Approved", "copy": "Edited caption", "title": "Edited title", "hashtags": "",
            })
