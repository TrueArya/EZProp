import unittest
from unittest.mock import patch

from feeds import HEALTH_TOPIC, Story, collect_feeds, reviewed_health_download, reviewed_health_stories, story_source_only
from health_media import HEALTH_DOWNLOADS, fetch_health_visual


class HealthMediaTest(unittest.TestCase):
    def test_only_catalog_file_is_importable_and_stays_out_of_speech_clipper(self):
        item = HEALTH_DOWNLOADS[0]
        with patch("feeds.fetch_feed", return_value=[]):
            for recordings_only in (False, True):
                stories, unavailable = collect_feeds(include_pbs=False, recordings_only=recordings_only)
                self.assertEqual(unavailable, [])
                self.assertEqual(stories, [])
        (story,) = reviewed_health_stories()
        self.assertEqual(reviewed_health_download(story), item)
        self.assertTrue(story_source_only(story))
        for story in (
            Story("FDA video copy", item.page, item.source, HEALTH_TOPIC, None,
                  "https://www.youtube.com/watch?v=aaaaaaaaaaa"),
            Story("Unverified", item.page, item.source, HEALTH_TOPIC, None, item.url + "other"),
            Story("Other source", "https://example.com/", item.source, HEALTH_TOPIC, None, item.url),
            Story("Blocked", item.page, item.source, HEALTH_TOPIC, None, item.url, restricted_recording=True),
        ):
            self.assertIsNone(reviewed_health_download(story))
            self.assertTrue(story_source_only(story))

    def test_download_rejects_unknown_urls_and_invalid_media(self):
        item = HEALTH_DOWNLOADS[0]
        with patch("creator_stock._read", return_value=b"not a video") as read:
            with self.assertRaisesRegex(ValueError, "reviewed catalog"):
                fetch_health_visual(item.url + "other")
            read.assert_not_called()
            with self.assertRaisesRegex(ValueError, "MP4"):
                fetch_health_visual(item.url)

    def test_credits_remain_attached_to_the_asset(self):
        item = HEALTH_DOWNLOADS[0]
        with patch("creator_stock._read", return_value=b"1234ftypabcd"), patch("video_creator._validate_media"):
            asset = fetch_health_visual(item.url)
        self.assertIn(item.page, asset.credit)
        self.assertIn(item.terms, asset.credit)
        self.assertIn("U.S. Food and Drug Administration", asset.credit)
        self.assertTrue(asset.credit_required)
