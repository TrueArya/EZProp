from datetime import date
from unittest import TestCase
from movie_discovery import CUSTOM, discover_movie_clips, mixed_movie_clips, starter_clips


class MovieDiscoveryTest(TestCase):
    def test_egypt_scenes_exclude_trailers_and_bad_urls(self):
        rows = [
            {"url": "https://youtu.be/aaaaaaa0001", "title": "The Mummy movie clip", "view_count": 1},
            {"url": "https://youtu.be/aaaaaaa0002", "title": "Egypt Documentary clip", "view_count": 1000},
            {"url": "https://youtu.be/aaaaaaa0003", "title": "Egypt official trailer clip"},
            {"url": "https://youtu.be/aaaaaaa0001", "title": "The Mummy movie clip"},
            {"url": "https://example.com/watch?v=aaaaaaa0004", "title": "Egypt scene"},
            {"url": "https://youtu.be/aaaaaaa0005", "title": "Egypt scene", "duration": 1500},
            {"url": "https://youtu.be/aaaaaaa0006", "title": "Unrelated comedy scene"},
        ]
        result = discover_movie_clips("Ancient Egypt", "", lambda _: rows)
        self.assertEqual([row["url"] for row in result], ["https://www.youtube.com/watch?v=aaaaaaa0001"])

    def test_search_uses_custom_keywords_and_optional_engagement(self):
        rows = [
            {"url": "https://youtu.be/aaaaaaa0001", "title": "The Northman Amleth clip", "view_count": 1},
            {"url": "https://youtu.be/aaaaaaa0002", "title": "Beowulf dragon scene"},
            {"url": "https://youtu.be/aaaaaaa0003", "title": "The Northman Amleth scene", "view_count": 1000},
        ]
        self.assertEqual(discover_movie_clips(CUSTOM, "", lambda _: self.fail("No search expected")), [])
        results = discover_movie_clips(CUSTOM, "Northman Amleth", lambda _: rows)
        self.assertEqual([r["url"][-1] for r in results], ["3", "1"])

    def test_featured_genres_lead_the_daily_mix_without_duplicates(self):
        first = mixed_movie_clips(date(2026, 12, 8))
        second = mixed_movie_clips(date(2026, 12, 9))
        self.assertEqual([r["genre"] for r in first[:3]], ["Westerns", "War films", "Heroic epics"])
        self.assertEqual(len({r["url"] for r in first}), len(first))
        self.assertNotEqual(first[0]["url"], second[0]["url"])
        self.assertTrue({"Ancient Egypt", "Indo-European cultures", "Mythology"}.issubset(
            {r["genre"] for r in first}))

    def test_heroic_epics_are_mythic_films_not_superheroes(self):
        selected = [r for r in mixed_movie_clips(date(2026, 12, 8)) if r["genre"] == "Heroic epics"]
        self.assertTrue(any(r["title"].startswith("Troy:") for r in selected))
        self.assertFalse(any("Superman" in r["title"] for r in selected))
        candidates = [
            {"url": "https://youtu.be/aaaaaaa0001", "title": "Superman rescue movie clip", "view_count": 100000},
            {"url": "https://youtu.be/aaaaaaa0002", "title": "The Odyssey: Odysseus returns home scene"},
        ]
        results = discover_movie_clips("Heroic epics", "", lambda _: candidates)
        self.assertEqual([r["url"][-1] for r in results], ["2"])

    def test_starter_links_are_available_for_requested_topics(self):
        for name in ("Euro-American centrism", "Indo-European cultures", "Ancient Egypt", "Mythology"):
            self.assertTrue(starter_clips(name))
