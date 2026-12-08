import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from clip_research import TARGET, WINDOW, _public_record, report, quota_cycle
from discovery_publishers import Publisher, _pick, ranked_publishers, themed_discover_publishers, load_publishers, update_publishers
from social_suggestions import read_cache


class ClipResearchTest(TestCase):
    def test_sample_is_public_metadata_not_caption_archive(self):
        now = 1800000000
        sample = _public_record("PeerTube", "public-id", "Channel", "Short title #space",
                                "Example social caption #science", 60, now - 600, 32, 0, now)
        self.assertEqual(sample["tags"], ["space", "science"])
        self.assertEqual(sample["title_words"], 2)
        self.assertEqual(sample["description_words"], 3)
        self.assertNotIn("description", sample)
        self.assertIsNone(_public_record("Dailymotion", "long", "x", "Long", "", 900, now, 10, 0, now))

    def test_quota_counts_metadata_from_multiple_platforms_and_ignores_repeats(self):
        now = 1800000000
        def group(platform, count):
            return [{"id": f"{platform}:{k}", "platform": platform, "channel": "example",
                     "published": now-200, "has_description": True} for k in range(count)]
        sources = (lambda _: group("Dailymotion",40)*2, lambda _: group("PeerTube",30))
        def youtube(channel, stop, ts):
            return [{"id": f"{channel}-{i}", "published": now-200} for i in range(6)]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"quota.json"
            self.assertEqual(quota_cycle(path, threading.Event(), now, sources=sources, youtube=youtube), TARGET)
            cache = read_cache(path)
            self.assertEqual(report(cache,now)["platforms"], {"Dailymotion":40,"PeerTube":30,"YouTube Shorts":30})
            self.assertEqual(report(cache,now+WINDOW)["total"], 0)
            self.assertEqual(len({p["id"] for p in cache["posts"]}), TARGET)
            self.assertEqual(cache["quota_version"],1)

    def test_movie_publisher_search_interleaves_multiple_public_queries(self):
        def lookup(term, limit):
            ident = {"official": "a", "classic": "b", "war": "c",
                     "historical": "d", "movie": "e", "international": "f"}[term.split()[0]]
            return [{"channel_id": "UC"+ident*22, "channel": term, "title": "A Western movie clip"},
                    {"channel_id": "UC"+ident.upper()*22, "channel": "Trailers " + term,
                     "title": "Official trailer clip"},
                    {"channel_id": "UC"+"m"*22, "channel": "Marvel Universe",
                     "title": "Official movie scene"}]
        with patch("discovery_publishers._lookup", side_effect=lookup):
            picks = themed_discover_publishers("movie")
        self.assertEqual(picks.searches,6)
        self.assertEqual(len(picks.publishers),6)

    def test_channel_ranking_uses_distinct_matches_and_leaves_unknown_last(self):
        def item(letter, views):
            return {"channel_id": "UC" + letter * 22, "channel": letter, "view_count": views}
        results = _pick([item("a", 50), item("b", 99), item("c", None), item("a", 105), item("d", 0)], 4)
        other = Publisher("UC" + "b" * 22, "b", sample_views=101)
        ranked = ranked_publishers(results, [other])
        self.assertEqual([(p.name, p.sample_views) for p in ranked], [("a", 105), ("b", 101), ("d", 0), ("c", None)])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "follow.json"
            update_publishers(path, follow=ranked[0])
            self.assertIsNone(load_publishers(path)[0].sample_views)
