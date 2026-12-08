from datetime import datetime, timedelta, timezone
import socket
import unittest
from unittest.mock import patch

from discovery_publishers import Publisher
from feeds import Story, followed_articles, followed_videos, snapshot_selection
from publisher_articles import article_feed_url, read_article_feed


class FollowedFeedTest(unittest.TestCase):
    def setUp(self):
        self.pub = Publisher("UC" + "x" * 22, "New example", "History", "https://feeds.example.org/rss")

    @patch("feeds.fetch_archive")
    @patch("feeds.fetch_feed_url")
    def test_youtube_upload_feed_falls_back_without_inventing_dates(self, atom, archive):
        atom.return_value = []
        url = "https://www.youtube.com/watch?v=aBcDeFg1234"
        archive.return_value = [Story("Public recording", url, self.pub.name, "History", None, url)]
        story, = followed_videos(self.pub)
        self.assertTrue(story.followed)
        self.assertIsNone(story.published)
        self.assertEqual(story.recording, url)
        self.assertEqual(archive.call_args.kwargs["limit"], 8)

    @patch("feeds.read_article_feed")
    def test_public_article_reference_is_same_publisher_and_has_no_embeds(self, read):
        read.return_value = b"""<rss><channel>
          <item><title>Article</title><link>https://www.example.org/story</link>
          <enclosure url="https://example.org/file.mp4" type="video/mp4"/></item>
          <item><title>Offsite</title><link>https://other.example/story</link></item>
        </channel></rss>"""
        story, = followed_articles(self.pub)
        self.assertTrue(story.followed)
        self.assertEqual((story.title, story.recording, story.thumbnail), ("Article", "", ""))

    def test_snapshot_prioritizes_follows_without_expanding_the_grid(self):
        stories = [Story(f"Story {i}", f"https://example.org/{i}", "Pub", "History", None) for i in range(4)]
        stories.append(Story("Followed article", "https://example.org/followed", "Pub", "History", None,
                             followed=True))
        self.assertEqual([story.title for story in snapshot_selection(stories, recording=False)],
                         ["Followed article", "Story 0", "Story 1"])

    def test_snapshot_keeps_one_important_outside_story_and_diversifies_follows(self):
        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        def row(title, key, source, followed=False, days=0, views=None):
            return Story(title, f"https://example.org/{key}", source, "History", now - timedelta(days=days),
                         followed=followed, view_count=views)

        stories = [
            row("Amazing reaction!", "hype", "Viral", views=100_000_000),
            row("Supreme Court blocks policy", "major", "News"),
            row("Recent essay", "a", "Follow 1", True),
            row("More from the same source", "aa", "Follow 1", True),
            row("Short documentary", "b", "Follow 2", True, days=1),
            row("Ceasefire announced last month", "old", "News", days=30, views=100_000_000),
        ]
        selection = snapshot_selection(stories, recording=False, now=now)
        self.assertEqual([story.title for story in selection],
                         ["Supreme Court blocks policy", "Recent essay", "Short documentary"])

    def test_snapshot_does_not_show_duplicate_copies(self):
        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        title = "Supreme Court rules on education funding"
        followed = Story(title, "https://example.org/followed", "Followed", "Politics", now, followed=True)
        news = Story(title, "https://example.org/independent", "News", "Politics", now)
        second = Story("Ceasefire clears key hurdle", "https://example.org/ceasefire", "News", "Politics", now,
                       related=(("News 2", "https://example.com/2"), ("News 3", "https://example.com/3")))
        self.assertEqual(set(snapshot_selection([followed, news, second], recording=False, now=now)),
                         {followed, second})

    @patch("publisher_articles.HTTPSConnectionPool")
    @patch("publisher_articles.socket.getaddrinfo")
    def test_rss_binds_verified_ip_and_rejects_nonpublic_results(self, dns, pool):
        url = "https://feeds.example.org/rss"
        row = lambda address: (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
        dns.return_value = [row("127.0.0.1")]
        with self.assertRaises(ValueError):
            read_article_feed(url)
        pool.assert_not_called()
        dns.return_value = [row("1.1.1.1"), row("192.168.1.2")]
        with self.assertRaises(ValueError):
            read_article_feed(url)
        pool.assert_not_called()
        dns.return_value = [row("1.1.1.1")]
        response = pool.return_value.urlopen.return_value
        response.status = 200
        response.headers = {}
        response.read.return_value = b"<rss/>"
        self.assertEqual(read_article_feed(url), b"<rss/>")
        self.assertEqual(pool.call_args.args[0], "1.1.1.1")
        self.assertEqual(pool.call_args.kwargs["assert_hostname"], "feeds.example.org")
        self.assertFalse(pool.return_value.urlopen.call_args.kwargs["redirect"])
        response.read.return_value = b"<!DOCTYPE rss><rss/>"
        with self.assertRaises(ValueError):
            read_article_feed(url)
        response.status = 302
        with self.assertRaises(ValueError):
            read_article_feed(url)
        for invalid in ("http://example.org/rss", "https://example.org:8080/rss",
                        "https://localhost/rss", "https://user@example.org/feed"):
            with self.assertRaises(ValueError):
                article_feed_url(invalid)
