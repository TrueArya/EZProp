import threading
from pathlib import Path
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from clip_research import TARGET, WINDOW, _public_record, parse_observations, report, quota_cycle, twitch, usable_twitch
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
        self.assertEqual(TARGET, 200)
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
            self.assertEqual(report(cache,now)["platforms"], {"Dailymotion":40,"PeerTube":30,"YouTube Shorts":TARGET-70})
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

    def test_import_preserves_missing_vs_zero_and_stays_outside_quota(self):
        now = 1800000000
        stamp = datetime.fromtimestamp(now - 300, timezone.utc).isoformat()
        header = "platform,id,publisher,published_at,duration_seconds,views,likes,dislikes,comments"
        row = f"Rumble,rmb001,Publisher,{stamp},25,300,0,,9"
        import_data = f"{header}\n{row}\n{row}\n"
        observations = parse_observations(import_data.encode(), now)
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["likes"], 0)
        self.assertIsNone(observations[0]["dislikes"])
        summary = report({"supplemental": observations}, now)
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["imported"], {"Rumble": 1})
        self.assertEqual(summary["metrics"]["Rumble"], {"views": 1, "likes": 1, "comments": 1, "dislikes": 0})
        for invalid in ("-1", "text", "2.5"):
            with self.assertRaises(ValueError):
                parse_observations(import_data.replace(",300,", f",{invalid},").encode(), now)
        with self.assertRaises(ValueError):
            parse_observations(import_data.replace("rmb001", "https://bad.example").encode(), now)

    def test_streaming_observations_all_use_local_import_without_filling_live_quota(self):
        now = 1800000000
        stamp = datetime.fromtimestamp(now-60, timezone.utc).isoformat()
        header = "platform,id,publisher,published_at,duration_seconds,views,likes,comments"
        records = "\n".join(f"{site},clip001,Creator,{stamp},30,123,," for site in
                            ("Twitch Clips","Kick","Rumble","Kick Clips"))
        observations = parse_observations(f"{header}\n{records}".encode(),now)
        result = report({"supplemental":observations},now)
        self.assertEqual(result["imported"],{"Twitch Clips":1,"Kick Clips":1,"Rumble":1})
        self.assertEqual(result["total"],0)
        self.assertEqual(result["metrics"]["Kick Clips"]["likes"],0)
        self.assertTrue(all(row["source"]=="local_import" for row in observations))
        from research_library import public_row, today
        self.assertTrue(all(public_row(row,today(now)) is None for row in observations))

    def test_twitch_only_uses_fixed_read_endpoint_and_does_not_collect_clip_text(self):
        now = 1800000000
        stamp = datetime.fromtimestamp(now - 600, timezone.utc).isoformat()
        config = ("client-sample", "token-sample", ("123",))
        samples = [
            {"id":"RealClip","broadcaster_id":"123","duration":15.5,"created_at":stamp,
             "view_count":101,"title":"Untrusted #topic","url":"https://example.invalid/"},
            {"id":"Mismatch","broadcaster_id":"2","duration":15.5,"created_at":stamp,"view_count":101},
        ]
        with patch("clip_research.twitch_config", return_value=config), patch("clip_research._get", return_value={"data":samples}) as request:
            rows = twitch(now)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["views"], 101)
            self.assertIsNone(rows[0]["likes"])
            self.assertEqual(rows[0]["title_words"], 0)
            self.assertEqual(rows[0]["tags"], [])
            self.assertNotIn("url", rows[0])
            self.assertEqual(request.call_args.args[0], "https://api.twitch.tv/helix/clips")
            self.assertNotIn("token", str(request.call_args.args[1]))
            self.assertTrue(usable_twitch({**rows[0], "observed_at": now}, now))
            self.assertFalse(usable_twitch({**rows[0], "observed_at": now - WINDOW}, now))
        with patch("clip_research.twitch_config", return_value=None), patch("clip_research._get") as request:
            self.assertEqual(twitch(now), [])
            request.assert_not_called()

    def test_popularity_is_bounded_compared_within_platform_and_checks_real_dislikes(self):
        from picker_learning import public_lengths
        now = 1800000000
        rows = []
        for platform, view_base in (("Instagram Reels", 0), ("Rumble", 1000000)):
            for publisher in range(6):
                for high in (False, True):
                    rows.append({"id": f"{platform}{publisher}{high}", "platform": platform,
                                 "duration_seconds": 40 if high else 20, "channel": str(publisher),
                                 "published": now-100, "observed_at": now, "views": view_base + int(high) * 12})
        self.assertEqual(public_lengths({"supplemental": rows}, now), (32.5, 24))
        for row in rows:
            if row["duration_seconds"] == 40:
                row.update(likes=10, dislikes=20)
        self.assertEqual(public_lengths({"supplemental": rows}, now), (30, 24))
