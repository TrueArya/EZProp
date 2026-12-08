import io
import os
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request
from streamlit import cache_data, cache_resource
from streamlit.testing.v1 import AppTest

from feeds import Story
from jobs import claim_job, configure_import, enqueue, list_jobs, restore_source, retry_job, run_job, trash_source, trashed_sources
from pipeline import ExportSettings, clip_file, read_json, write_json
from publishing import clean_rejected, read_review, review_decision, save_review
from server import media
from workspace import database

APP = Path(__file__).resolve().parents[1] / "src/app.py"


class SidebarTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=APP.parent)))
        self.projects = self.root / "projects"
        self.settings = self.root / "settings.json"
        self.enterContext(patch.dict(os.environ, {
            "EZPROP_LOCAL": "1", "EZPROP_SERVER": "1", "EZPROP_STORAGE": str(self.root / "storage"),
        }))
        self.enterContext(patch("workspace.DATA", self.projects))
        self.story = Story("Test recording", "https://example.com/article", "Test publisher", "Economics",
                           None, "https://example.com/test.mp4")
        self.enterContext(patch("feeds.collect_feeds", return_value=(
            [self.story, Story("Test article", "https://example.com/news", "Test publisher", "Economics", None)], [],
        )))
        self.enterContext(patch("feeds.collect_followed_feeds", return_value=([], [])))
        self.enterContext(patch("feeds.add_engagement_counts", return_value={}))
        cache_data.clear()
        cache_resource.clear()

    def await_archive(self, app, predicate):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.02)
            app.run()
        self.fail("Archive refresh did not settle")

    def app(self):
        return AppTest.from_file(str(APP)).run()

    def click(self, app, label, *, sidebar=False):
        controls = app.sidebar.button if sidebar else app.button
        next(item for item in controls if item.label == label).click().run()
        self.assertFalse(app.exception)

    def source(self, identifier, count=1):
        project = self.projects / (identifier * 64)
        project.mkdir(parents=True)
        write_json(project / "source.json", {"name": f"Example {identifier}.mp4", "duration": 10})
        (project / "source.mp4").write_bytes(b"Original recording")
        write_json(project / "picks.json", [
            {"id": item, "start": 0, "end": 180, "reason": "Example", "copy": "Example copy"}
            for item in range(1, count + 1)
        ])
        for item in range(1, count + 1):
            clip_file(project, item).write_bytes(b"Rendered clip")
        return project

    def media_response(self, project, *, download=True):
        return media(Request({"type": "http", "headers": [], "path_params": {
            "project": project.name, "clip": "clip-01.mp4",
        }, "query_string": b"download=1" if download else b""}))

    def test_every_sidebar_destination_opens_without_error(self):
        app=AppTest.from_file(str(APP),default_timeout=12).run()
        for label,target in (
            ("Discover","Find Content"),("Add video","Add Source"),("Create video","Create video"),
            ("Saved videos","Saved"),("Processing queue","Queue"),("Needs review","Waiting"),
            ("Approved","Approved"),("Rejected","Rejected"),("How it works","How it works"),
            ("Settings","Settings"),("Home","Home"),
        ):
            with self.subTest(page=label):
                self.click(app,label,sidebar=True)
                self.assertEqual(app.session_state["page"],target)
                if target=="Home":
                    self.assertIn("Open Discover",[element.label for element in app.button])
                else:
                    self.assertTrue(app.title)
                self.assertFalse(app.error)

    def test_research_library_is_off_by_default_and_toggle_persists(self):
        from research_library import archive_path
        app = self.app()
        self.click(app, "Settings", sidebar=True)
        toggle = app.toggle(key="research_library_enabled")
        self.assertFalse(toggle.value)
        self.assertIn("Nothing is uploaded automatically", toggle.proto.help)
        self.assertTrue(any(item.label == "General" for item in app.expander))
        toggle.set_value(True).run()
        self.assertTrue(read_json(self.settings)["research_library_enabled"])
        self.click(app, "Discover", sidebar=True)
        app.radio(key="discover-browse").set_value("Research library").run()
        self.assertTrue(app.button(key="research-bundle-import").disabled)
        self.assertFalse(app.exception)
        self.click(app, "Settings", sidebar=True)
        app.toggle(key="research_library_enabled").set_value(False).run()
        self.assertFalse(read_json(self.settings)["research_library_enabled"])
        self.click(app, "Discover", sidebar=True)
        app.radio(key="discover-browse").set_value("Research library").run()
        self.assertTrue(any("Research library is off" in item.value for item in app.info))
        self.assertFalse(archive_path().exists())

    def test_home_shortcuts_only_appear_for_work_that_exists(self):
        app = self.app()
        self.assertNotIn("home-review-clips", [button.key for button in app.button])
        self.assertNotIn("home-processing-queue", [button.key for button in app.button])
        project = self.source("a")
        enqueue("local", "render", "Queued test", {}, project=project.name)
        app.run()
        self.assertEqual(app.button(key="home-review-clips").label, "Review clips")
        app.button(key="home-processing-queue").click().run()
        self.assertEqual(app.session_state["page"], "Queue")
        self.assertFalse(app.exception)

    def test_review_filter_shows_only_selected_source_and_preserves_decisions(self):
        first = self.source("a")
        second = self.source("b")
        app = self.app()
        self.click(app, "Needs review", sidebar=True)
        app.selectbox(key="clip-source-filter-Waiting").set_value(first.name).run()
        rendered = "\n".join(element.proto.body for element in app.get("html"))
        self.assertIn("Example a", rendered)
        self.assertNotIn("Example b", rendered)
        self.click(app, "Approve")
        self.assertEqual(review_decision(read_review(first)["clips"]["1"]), "Approved")
        self.assertFalse(read_review(second)["clips"])

    def test_finished_queue_job_can_open_source_review_directly(self):
        project = self.source("a")
        finished = enqueue("local", "render", "Finished test", {}, project=project.name)
        with database() as db:
            db.execute("UPDATE jobs SET state='complete' WHERE id=?", (finished,))
        app = self.app()
        self.click(app, "Processing queue", sidebar=True)
        app.button(key=f"job-review-{finished}").click().run()
        self.assertEqual(app.session_state["page"], "Waiting")
        self.assertEqual(app.session_state["waiting_source"], project.name)
        self.assertFalse(app.exception)

    def test_how_it_works_sidebar_guide_links_to_picker_settings(self):
        app = self.app()
        self.click(app, "How it works", sidebar=True)
        self.assertIn("How it works", [element.value for element in app.title])
        self.assertIn("What makes it useful", [element.value for element in app.subheader])
        self.assertTrue(any(x.label == "How picker learning works" for x in app.expander))
        guide = "\n".join(element.value for element in app.markdown)
        self.assertIn("at least 24 usable samples", guide)
        self.assertIn("at least 12 eligible decisions", guide)
        self.click(app, "Open picker settings")
        self.assertTrue(any(x.label == "Learn from public research and my reviews" for x in app.toggle))

    def test_discover_research_shows_authorized_observations_and_clears_them(self):
        from clip_research import import_path
        with patch.dict(os.environ, {"EZPROP_SHORTS_RESEARCH": "1"}):
            path = import_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, [{"platform": "Facebook Reels", "id": "Facebook Reels:post1",
                               "published": int(time.time()) - 60, "views": 0}])
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            self.assertTrue(any(x.label == "Research coverage and observations" for x in app.expander))
            self.assertTrue(any("Facebook Reels: 1 with views" in x.value for x in app.caption))
            self.click(app, "Clear imported observations")
            self.assertEqual(read_json(path), [])

    def test_picker_learning_toggle_saves_locally(self):
        app = self.app()
        self.click(app, "Settings", sidebar=True)
        toggle = next(x for x in app.toggle if x.label == "Learn from public research and my reviews")
        self.assertTrue(toggle.value)
        toggle.set_value(False).run()
        self.assertFalse(app.exception)
        self.assertIs(read_json(self.settings)["picker_learning"], False)

    def test_batch_export_from_approved_skips_unapproved_clips(self):
        from pipeline import ExportSettings, render_marker
        from publishing import save_review

        project = self.source("c", 2)
        for clip_id in (1, 2):
            write_json(clip_file(project, clip_id).with_suffix(".render.json"), render_marker(ExportSettings()))
        save_review(project, 1, "Approved", "Example approved copy", title="Title")
        write_json(self.settings, {"export_folder": str(self.root)})
        app = self.app()
        self.click(app, "Approved", sidebar=True)
        self.click(app, "Export batch")
        options = next(x for x in app.multiselect if x.label == "Approved clips")
        self.assertEqual(len(options.options), 1)
        options.set_value([f"{project.name}-1"]).run()
        next(x for x in app.checkbox if x.label == "Include separate SRT captions").set_value(False).run()
        self.click(app, "Save batch")
        batch, = self.root.glob("EZProp approved *")
        self.assertEqual(len(list(batch.glob("*.mp4"))), 1)
        self.assertIn("Example approved copy", (batch / "Post copy.txt").read_text(encoding="utf-8"))

    def test_social_fields_save_and_reopen_without_replacing_caption(self):
        project = self.source("b")
        picks = read_json(project / "picks.json")
        picks[0].update(title="A solar eclipse", excerpt="A solar eclipse passed by")
        write_json(project / "picks.json", picks)
        self.enterContext(patch("social_suggestions.topic_hashtags", return_value=["#SolarEclipse"]))
        app = self.app()
        self.click(app, "Needs review", sidebar=True)
        fields = {x.label: x for x in app.text_input}
        self.assertEqual(fields["Suggested title"].value, "A solar eclipse")
        # Save a deliberate blank rather than reintroducing the research suggestion.
        fields["Suggested title"].set_value("My edited title")
        fields["Suggested hashtags"].set_value("")
        next(x for x in app.text_area if x.label == "Suggested caption").set_value("My edited caption")
        self.click(app, "Save edits")
        result = read_review(project)["clips"]["1"]
        self.assertEqual((result["decision"], result["title"], result["copy"], result["hashtags"]),
                         ("Waiting", "My edited title", "My edited caption", ""))
        self.click(app, "Approve")
        self.assertEqual(read_review(project)["clips"]["1"], {**result, "decision": "Approved"})
        self.click(app, "Approved", sidebar=True)
        self.assertIn("My edited title", [element.value for element in app.text])
        self.assertIn("My edited caption", [element.value for element in app.text])

    def test_discover_refresh_bypasses_cache_and_adds_new_items(self):
        from unittest.mock import Mock

        fresh = Story("Fresh upload after refresh", "https://example.com/current", "Example",
                      "History", None, "https://example.com/current.mp4")
        feed = Mock(return_value=([self.story], []))
        with patch("feeds.collect_feeds", feed):
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            self.assertIn(self.story.title, [item.value for item in app.text])
            self.assertEqual(feed.call_count, 1)
            feed.return_value = ([fresh], [])
            app.run()
            self.assertEqual(feed.call_count, 1)
            self.click(app, "Refresh")
            self.assertIn(fresh.title, [item.value for item in app.text])
            self.assertEqual(feed.call_count, 2)

    def test_automatic_publisher_rank_and_follow(self):
        from discovery_publishers import Publisher, load_publishers

        popular = Publisher("UC" + "x" * 22, "Popular channel", sample_views=4500)
        smaller = Publisher("UC" + "z" * 22, "Smaller channel", sample_views=400)
        with patch("discovery_publishers.PublisherDirectory.get", return_value=((smaller, popular), 0, False)):
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            next(x for x in app.radio if x.label == "Browse").set_value("Publishers").run()
            self.assertFalse(app.exception)
            self.assertEqual([x.value for x in app.text if x.value.startswith("#")],
                             ["#1 · Popular channel · 4,500 views", "#2 · Smaller channel · 400 views"])
            self.click(app, "Follow")
            self.assertEqual(load_publishers(self.root / "followed-publishers.json")[0].channel_id, popular.channel_id)
            self.assertTrue(any(x.label == "Following" and x.disabled for x in app.button))

    def test_deep_follow_adds_public_feed_and_home_snapshot_then_adds_articles(self):
        from discovery_publishers import DeepPublisherResults, Publisher, load_publishers

        item = Publisher("UC" + "p" * 22, "Fixture follow")
        video = Story("Followed video", "https://www.youtube.com/watch?v=aBcDeFg1234", item.name,
                      "Other", None, "https://www.youtube.com/watch?v=aBcDeFg1234", followed=True)
        article = Story("Followed article", "https://example.org/fresh", item.name,
                        "Other", None, followed=True)
        def feed(followed):
            return ([video, article] if followed[0].article_feed else [video], [])
        with (patch("discovery_publishers.deep_discover_publishers",
                    return_value=DeepPublisherResults((item,), 4, 0)),
              patch("feeds.collect_followed_feeds", side_effect=feed),
              patch("feeds.followed_articles", return_value=[article]),
              patch("feeds.add_engagement_counts", return_value={})):
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            next(box for box in app.text_input if box.label == "Topic or publisher name").set_value("science")
            self.click(app, "Deep search")
            self.click(app, "Follow")
            self.assertIn(video.title, [element.value for element in app.text])
            self.assertIn(item.name, next(widget for widget in app.selectbox if widget.label == "Publisher").options)
            self.click(app, "Home", sidebar=True)
            self.assertTrue(any(video.title in element.proto.body for element in app.get("html")))
            self.click(app, "Discover", sidebar=True)
            next(box for box in app.text_input if "Atom URL" in box.label).set_value("https://example.org/rss")
            self.click(app, "Add article feed")
            saved, = load_publishers(self.root / "followed-publishers.json")
            self.assertEqual(saved.article_feed, "https://example.org/rss")
            self.assertIn(article.title, [element.value for element in app.text])
            self.click(app, "Home", sidebar=True)
            self.assertTrue(any(article.title in element.proto.body for element in app.get("html")))
            self.click(app, "Discover", sidebar=True)
            self.click(app, "Unfollow")
            self.assertFalse(any(element.value == video.title for element in app.text))
            self.assertEqual(list_jobs("local"), [])

    def test_deep_publisher_search_shows_results_without_following(self):
        from discovery_publishers import DeepPublisherResults, Publisher

        candidate = Publisher("UC" + "y" * 22, "Deep result channel")
        with patch("discovery_publishers.deep_discover_publishers",
                   return_value=DeepPublisherResults((candidate,), 5, 1)) as search:
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            self.assertFalse(search.called)
            next(box for box in app.text_input if box.label == "Topic or publisher name").set_value("science")
            self.click(app, "Deep search")
            self.assertEqual(search.call_args.args[0], "science")
            self.assertIn(candidate.name, [item.value for item in app.text])
            self.assertIn("1 new channels from 4 of 5 searches.", [item.value for item in app.caption])
            self.assertFalse((self.root / "followed-publishers.json").exists())

    def test_discovery_previews_from_feed_video_id_and_missing_image(self):
        article = Story("With image", "https://example.com/photo", "Test publisher", "Economics", None,
                        thumbnail="https://example.com/photo.jpg")
        bare = Story("Text only", "https://example.com/text", "Test publisher", "Economics", None)
        video = Story("YouTube video", "https://www.youtube.com/watch?v=aBcDeFg1234", "Test publisher",
                      "Economics", None, "https://www.youtube.com/watch?v=aBcDeFg1234")
        with (patch("feeds.collect_feeds", return_value=([article, bare, video], [])),
              patch("feeds.collect_video_catalog", return_value=([video], [], []))):
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            next(widget for widget in app.radio if widget.label == "Show").set_value("All").run()
            cards = [node.proto.body for node in app.get("html") if '<div class="discover-preview">' in node.proto.body]
            self.assertEqual(len(cards), 3)
            self.assertTrue(any("i.ytimg.com/vi/aBcDeFg1234" in card for card in cards))
            self.assertTrue(any("example.com/photo.jpg" in card for card in cards))
            self.assertTrue(any("Article" in card and "<img" not in card for card in cards))
            next(widget for widget in app.radio if widget.label == "Browse").set_value("Video archives").run()
            self.assertFalse(app.exception)
            self.await_archive(app, lambda: any("i.ytimg.com/vi/aBcDeFg1234" in node.proto.body for node in app.get("html")))

    def test_deep_follow_keeps_the_panel_and_results_for_following_again(self):
        from discovery_publishers import DeepPublisherResults, Publisher, load_publishers
        first = Publisher("UC" + "a" * 22, "First test channel")
        second = Publisher("UC" + "b" * 22, "Second test channel")
        with patch("discovery_publishers.deep_discover_publishers",
                   return_value=DeepPublisherResults((first, second), 4, 0)) as search:
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            app.session_state["publisher-finder-open"] = True
            next(box for box in app.text_input if box.label == "Topic or publisher name").set_value("science")
            self.click(app, "Deep search")
            app.button(key=f"follow-{first.channel_id}").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.session_state["publisher-finder-open"])
            self.assertEqual(app.button(key=f"follow-{first.channel_id}").label, "Following")
            self.assertTrue(app.button(key=f"follow-{first.channel_id}").disabled)
            self.assertEqual(app.button(key=f"follow-{second.channel_id}").label, "Follow")
            self.assertEqual(next(box.value for box in app.text_input if box.label == "Topic or publisher name"), "science")
            self.assertEqual(load_publishers(self.root / "followed-publishers.json"), (first,))
            search.assert_called_once()

    def test_discover_follow_search_selects_and_persists_a_publisher(self):
        from discovery_publishers import Publisher, load_publishers

        new = Publisher("UC" + "p" * 22, "New test publisher")
        recording = Story("New publisher recording", "https://example.com/new", new.name,
                          "Other", None, "https://example.com/new.mp4")
        with (patch("discovery_publishers.discover_publishers", return_value=[new]) as search,
              patch("feeds.collect_video_catalog", return_value=([recording], [], [])) as archives):
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            self.assertFalse(search.called)
            next(box for box in app.text_input if box.label == "Topic or publisher name").set_value("documentaries")
            self.click(app, "Find publishers")
            search.assert_called_once()
            path = self.root / "followed-publishers.json"
            self.assertFalse(path.exists())
            self.click(app, "Follow")
            self.assertEqual(load_publishers(path), (new,))
            next(widget for widget in app.radio if widget.label == "Browse").set_value("Video archives").run()
            self.assertFalse(app.exception)
            self.await_archive(app, lambda: any(item.value == recording.title for item in app.text))
            self.assertEqual(archives.call_args.kwargs["followed"], (new,))
            self.assertIn(recording.title, [item.value for item in app.text])
            self.click(app, "Refresh")
            self.await_archive(app, lambda: archives.call_count == 2)
            self.click(app, "Unfollow")
            self.assertEqual(load_publishers(path), ())
            self.await_archive(app, lambda: bool(archives.call_args and archives.call_args.kwargs["followed"] == ()))
            self.assertEqual(list_jobs("local"), [])

    def test_find_content_prefills_without_queueing_and_settings_are_per_upload(self):
        app = self.app()
        self.assertFalse(app.exception)
        self.assertEqual([item.label for item in app.sidebar.button], [
            "Home", "Discover", "Add video", *(["Create video"] if os.name == "nt" else []),
            "Saved videos", "Processing queue", "Needs review", "Approved", "Rejected",
            "How it works", "Settings",
        ])
        self.assertTrue(any("Test article" in item.proto.body for item in app.get("html")))
        self.click(app, "Discover", sidebar=True)
        self.click(app, "Use this video")
        self.assertEqual(app.text_input(key="add_source_url").value, self.story.recording)
        self.assertEqual(list_jobs("local"), [])

        app.slider[1].set_value(2).run()
        next(item for item in app.toggle if item.label == "Burn captions into video").set_value(False).run()
        self.click(app, "Generate clips")
        self.assertFalse(self.settings.exists())
        job = claim_job()
        self.assertEqual(job["kind"], "link")
        self.assertIn('"count": 2', job["payload"])
        self.assertIn('"captions": false', job["payload"])

        self.click(app, "Add video", sidebar=True)
        self.assertEqual(app.slider[1].value, 5)
        app.slider[1].set_value(3).run()
        self.click(app, "Save settings as defaults")
        self.assertEqual(read_json(self.settings)["clips"]["count"], 3)
        self.assertEqual(len(list_jobs("local")), 1)

    def test_speaker_auto_detect_can_be_saved_without_forcing_speaker_colors(self):
        app = self.app()
        self.click(app, "Add video", sidebar=True)
        choice = next(widget for widget in app.selectbox if widget.label == "Speaker colors")
        self.assertEqual(choice.options, ["Off", "Auto-detect", "On"])
        choice.set_value("Auto-detect").run()
        self.assertFalse(app.exception)
        self.click(app, "Save settings as defaults")
        export = read_json(self.settings)["export"]
        self.assertTrue(export["auto_speaker_colors"])
        self.assertFalse(export["speaker_colors"])

    def test_discover_and_home_show_ranked_stories_with_real_metrics(self):
        from datetime import datetime, timezone
        date = datetime.now(timezone.utc)
        routine = Story("Routine notice", "https://example.org/routine", "Test publisher", "Economics", date)
        strong = Story("Breakthrough announced", "https://example.org/new", "Test publisher", "Economics", date,
                       view_count=3500, like_count=0)
        with patch("feeds.collect_feeds", return_value=([routine, strong], [])):
            app = self.app()
            cards = [item.proto.body for item in app.get("html") if 'class="snapshot-item"' in item.proto.body]
            self.assertIn(strong.title, cards[0])
            self.assertIn("3,500 views", cards[0])
            self.assertIn("0 likes", cards[0])
            self.assertNotIn("snapshot-metrics", cards[1])
            self.click(app, "Discover", sidebar=True)
            app.radio(key="find-content-show").set_value("Story leads").run()
            self.assertFalse(app.exception)
            shown = [item.value for item in app.text]
            self.assertLess(shown.index(strong.title), shown.index(routine.title))
            self.assertTrue(any("Posted" in item.value and "3,500 views" in item.value and "0 likes" in item.value
                                for item in app.caption))

    def test_settings_save_when_changed_and_apply_to_new_videos(self):
        app = self.app()
        self.click(app, "Settings", sidebar=True)
        self.assertFalse(self.settings.exists())
        app.slider[0].set_value((20, 20)).run()
        self.assertEqual(len(app.error), 1)
        self.assertFalse(self.settings.exists())
        app.slider[0].set_value((20, 45)).run()
        app.slider[1].set_value(7).run()
        app.toggle(key="auto_clean_rejected").set_value(True).run()
        self.assertFalse(app.exception)
        saved = read_json(self.settings)
        self.assertEqual((saved["clips"]["minimum"], saved["clips"]["maximum"], saved["clips"]["count"]), (20, 45, 7))
        self.assertTrue(saved["auto_clean_rejected"])
        self.click(app, "Add video", sidebar=True)
        self.assertEqual(app.slider[1].value, 7)

    def test_home_snapshot_shows_public_video_counts_and_thumbnails(self):
        article = Story("Test article", "https://example.com/news", "Test publisher", "Economics", None,
                        thumbnail="https://example.com/photo.jpg")
        video = Story("Test recording", "https://example.com/article", "Test publisher", "Economics", None,
                      "https://www.youtube.com/watch?v=aBcDeFg1234", view_count=42)
        with (patch("feeds.collect_feeds", return_value=([video, article], [])),
              patch("feeds.add_engagement_counts", return_value={"view_count": 1234, "like_count": 0})):
            app = self.app()
            self.assertFalse(app.exception)
            titles = [item.value for item in app.subheader]
            self.assertIn("Today’s snapshot", titles)
            cards = [item.proto.body for item in app.get("html") if 'class="snapshot-item"' in item.proto.body]
            self.assertEqual(len(cards), 2)
            self.assertIn("https://i.ytimg.com/vi/aBcDeFg1234/mqdefault.jpg", cards[0])
            self.assertIn("1,234 views · 0 likes", cards[0])
            self.assertIn("https://example.com/photo.jpg", cards[1])
            self.assertNotIn("snapshot-metrics", cards[1])
            self.click(app, "Use this video")
            self.assertEqual(app.text_input(key="add_source_url").value, video.recording)

    @unittest.skipUnless((APP.parents[1] / "assets/sample.mp4").is_file(), "sample media is unavailable")
    def test_movie_discovery_starters_and_import_handoff(self):
        app = self.app()
        self.click(app, "Discover", sidebar=True)
        self.assertEqual([item.value for item in app.caption if item.value in
                          {"Westerns", "War films", "Heroic epics"}][:3],
                         ["Westerns", "War films", "Heroic epics"])
        self.click(app, "Browse movie clips")
        self.assertFalse(app.exception)
        self.assertFalse(any(widget.label == "Movie topic" for widget in app.selectbox))
        self.assertIn("The Mummy: Imhotep", [item.value for item in app.text])
        entry = next(button for button in app.button if button.key == "movie-use-YL_90r0J120")
        entry.click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_input(key="add_source_url").value,
                         "https://www.youtube.com/watch?v=YL_90r0J120")
        self.assertEqual(list_jobs("local"), [])

    def test_movie_discovery_custom_search_shows_matching_scene(self):
        with patch("movie_discovery.discover_movie_clips", return_value=[
            {"url": "https://www.youtube.com/watch?v=aaaaaaa0001", "title": "Cleopatra movie scene",
             "channel": "Test studio", "view_count": 1234, "like_count": 0},
        ]) as search:
            app = self.app()
            self.click(app, "Discover", sidebar=True)
            next(r for r in app.radio if r.label == "Browse").set_value("Movie clips").run()
            next(box for box in app.text_input if box.label == "Film or scene (optional)").set_value("Cleopatra")
            self.click(app, "Find movie clips")
            search.assert_called_once_with("Custom topic or film", "Cleopatra")
            self.assertIn("Cleopatra movie scene", [item.value for item in app.text])
            self.assertTrue(any("1,234 views" in item.value and "0 likes" in item.value for item in app.caption))

    def test_online_sample_prefills_youtube_without_queueing(self):
        self.source("a")
        app = self.app()
        self.click(app, "Try a sample")
        self.assertEqual(app.radio(key="source_method").value, "Link")
        self.assertEqual(app.text_input(key="add_source_url").value,
                         "https://www.youtube.com/watch?v=pRSaSwbiMhE")
        self.assertEqual(list_jobs("local"), [])

    def test_selected_sample_prefills_an_existing_local_excerpt(self):
        sample = self.root / "selected-sample.mp4"
        sample.write_bytes(b"Local sample")
        app = self.app()
        self.click(app, "Try a sample")
        self.assertEqual(app.radio(key="source_method").value, "Local path")
        self.assertEqual(app.text_input(key="local_video_path").value, str(sample))
        self.assertEqual(app.text_input(key="add_source_url").value,
                         "https://www.youtube.com/watch?v=pRSaSwbiMhE&t=84s")
        self.assertEqual(list_jobs("local"), [])

    def test_sample_opens_add_source_without_queueing(self):
        app = self.app()
        self.click(app, "Try offline sample")
        self.assertEqual(app.radio[0].value, "Sample")
        self.assertEqual(list_jobs("local"), [])
        self.click(app, "Generate clips")
        job = claim_job()
        self.assertEqual((job["kind"], job["label"]), ("local", "sample.mp4"))

    def test_queue_shows_completed_by_default_and_links_to_needs_review(self):
        first = self.source("a")
        finished = enqueue("local", "render", "Finished example", {}, project=first.name)
        with database() as db:
            db.execute("UPDATE jobs SET state='complete', message='Clips ready' WHERE id=?", (finished,))
        app = self.app()
        self.click(app, "Processing queue", sidebar=True)
        toggle = app.toggle(key="show_completed_jobs")
        self.assertTrue(toggle.value)
        self.assertIn("Finished example", "\n".join(element.proto.body for element in app.get("html")))
        self.assertEqual(app.button(key=f"job-source-{finished}").label, "Video details")

        toggle.set_value(False).run()
        self.assertFalse(app.exception)
        self.assertNotIn("Finished example", "\n".join(element.proto.body for element in app.get("html")))
        self.assertEqual(app.button(key="queue-review-clips").label, "Review clips")
        self.click(app, "Review clips")
        self.assertEqual([entry.value for entry in app.title], ["Clips to review"])
        self.assertIn("Example a", "\n".join(element.proto.body for element in app.get("html")))

    def test_saved_video_details_and_clip_review_go_to_separate_pages(self):
        first = self.source("a", 2)
        self.source("b")
        save_review(first, 2, "Approved", "Already reviewed")
        app = self.app()
        self.click(app, "Saved videos", sidebar=True)
        self.assertEqual(app.button(key=f"open-{first.name}").label, "Video details")
        self.assertEqual(app.button(key=f"delete-{first.name}").label, "Move to Trash")
        app.button(key=f"open-{first.name}").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["page"], "Review")
        self.assertEqual(app.session_state["source_selection"], first.name)

        self.click(app, "Saved videos", sidebar=True)
        review_button = app.button(key=f"review-{first.name}")
        self.assertEqual(review_button.label, "Review clips")
        review_button.click().run()
        self.assertFalse(app.exception)
        field = next(widget for widget in app.text_area if widget.label == "Suggested caption")
        self.assertEqual(field.value, "Example copy")
        self.assertEqual(app.session_state["page"], "Waiting")
        self.assertEqual([entry.value for entry in app.title], ["Clips to review"])
        self.assertEqual([b.label for b in app.button].count("Approve"), 1)
        self.assertIn("Example a", "\n".join(element.proto.body for element in app.get("html")))
        self.assertNotIn("Example b", "\n".join(element.proto.body for element in app.get("html")))
        self.click(app, "Show all videos")
        self.assertEqual([b.label for b in app.button].count("Approve"), 2)

        self.click(app, "Saved videos", sidebar=True)
        app.button(key=f"review-{first.name}").click().run()
        next(widget for widget in app.text_area if widget.label == "Suggested caption").set_value("Edited caption")
        self.click(app, "Approve")
        self.assertEqual(read_review(first)["clips"]["1"]["copy"], "Edited caption")
        self.assertIn("No clips from this video are waiting to be reviewed.", [entry.value for entry in app.info])
        self.click(app, "Saved videos", sidebar=True)
        self.click(app, "Needs review", sidebar=True)
        self.assertIn("Example b", "\n".join(element.proto.body for element in app.get("html")))

    def test_approved_spans_sources_and_undo_trash_restore_preserve_files(self):
        first, second = self.source("a"), self.source("b")
        app = self.app()
        self.click(app, "Needs review", sidebar=True)
        self.assertEqual(self.media_response(first).status_code, 404)
        self.click(app, "Approve")
        self.click(app, "Approve")
        self.click(app, "Approved", sidebar=True)
        export_controls = app.button if os.name == "nt" else app.get("link_button")
        self.assertEqual([item.label for item in export_controls].count("Export MP4"), 2)
        if os.name == "nt":
            self.click(app, "Export MP4")
            aspect = next(widget for widget in app.selectbox if widget.label == "Aspect ratio")
            self.assertEqual(aspect.options, ["Vertical (9:16)", "Landscape (16:9)", "Square (1:1)"])
        response = self.media_response(first)
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="clip-01.mp4"')
        app.button(key=f"decision-{first.name}-1").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(self.media_response(first).status_code, 404)
        self.click(app, "Needs review", sidebar=True)
        self.click(app, "Reject")
        self.click(app, "Rejected", sidebar=True)
        self.click(app, "Move to Trash")
        self.assertEqual(read_review(first)["clips"]["1"]["decision"], "Trash")
        app.radio[0].set_value("Trash").run()
        self.click(app, "Restore to Rejected")
        self.assertEqual(read_review(first)["clips"]["1"]["decision"], "Rejected")
        for project in (first, second):
            self.assertEqual((project / "source.mp4").read_bytes(), b"Original recording")
            self.assertEqual(clip_file(project, 1).read_bytes(), b"Rendered clip")

    @unittest.skipUnless(os.name == "nt", "File-save UI is Windows-only")
    def test_manual_export_and_safe_zone_do_not_bake_guides_or_repeat_render(self):
        project = self.source("a")
        save_review(project, 1, "Approved", "Approved")
        def encode(_project, _clip, work, *_args, **_kwargs):
            (work / "clip.mp4").write_bytes(b"Preview")
        with patch("clip_export.prepare_export", side_effect=encode) as render:
            app = self.app()
            self.click(app, "Approved", sidebar=True)
            self.click(app, "Export MP4")
            select = lambda label: next(w for w in app.selectbox if w.label == label)
            select("Framing").select("Screen over presenter").run()
            self.assertFalse(app.exception)
            select("Captions").select("None").run()
            select("Aspect ratio").select("Landscape (16:9)").run()
            self.click(app, "Generate preview")
            self.assertEqual(render.call_count, 1)
            self.assertEqual(render.call_args.args[5], "Screen over presenter")
            self.assertEqual(render.call_args.kwargs["panels"][0].zoom, 100)
            select("Preview guides").select("Social overlays").run()
            self.assertFalse(app.exception)
            styles = "\n".join(item.proto.body for item in app.get("html"))
            self.assertIn("aspect-ratio:16/9", styles)
            self.assertIn("inset:8% 10% 15% 8%", styles)
            self.assertEqual(render.call_count, 1)
            next(w for w in app.slider if w.label == "Zoom (%)").set_value(130).run()
            self.click(app, "Generate preview")
            self.assertEqual(render.call_count, 2)
            self.assertEqual(render.call_args.kwargs["panels"][0].zoom, 130)

    def test_cleanup_moves_ten_oldest_across_sources_only_above_fifty(self):
        first, second = self.source("a", 26), self.source("b", 25)
        for item in range(1, 26):
            with patch("publishing.time.time", return_value=float(item * 2)):
                save_review(first, item, "Rejected", "first")
            with patch("publishing.time.time", return_value=float(item * 2 + 1)):
                save_review(second, item, "Skipped" if item == 1 else "Rejected", "second")
        clean_rejected((first, second))
        self.assertEqual(review_decision(read_review(second)["clips"]["1"]), "Rejected")
        save_review(first, 26, "Rejected", "last")
        app = self.app()
        self.click(app, "Settings", sidebar=True)
        self.assertEqual(read_review(second)["clips"]["1"]["decision"], "Skipped")
        self.assertFalse(app.toggle(key="auto_clean_rejected").value)
        app.toggle(key="auto_clean_rejected").set_value(True).run()
        self.assertFalse(app.exception)
        archived = {
            (project, str(item)) for project in (first, second) for item in range(1, 6)
        }
        actual = {(project, item) for project in (first, second) for item, saved in read_review(project)["clips"].items()
                  if review_decision(saved) == "Trash"}
        self.assertEqual(actual, archived)
        self.assertEqual((first / "source.mp4").read_bytes(), b"Original recording")

    def test_retry_keeps_the_step_and_uses_saved_work(self):
        job_id = enqueue("local", "upload", "Test.mp4", {"name": "Test.mp4", "url": "", "defaults": {}},
                         upload=io.BytesIO(b"Fixture"))
        project = self.source("a")
        write_json(project / "transcript.json", [[0, 6, "Test transcript."]])
        with patch("jobs.import_source", return_value=project), patch("pipeline.render", side_effect=ValueError):
            with self.assertRaises(ValueError):
                run_job(claim_job())
        self.assertEqual(list_jobs("local")[0]["step"], "Rendering")
        with database() as db:
            db.execute("UPDATE jobs SET state = 'failed' WHERE id = ?", (job_id,))
        retry_job("local", job_id)
        with (patch("jobs.import_source") as import_source, patch("pipeline.transcribe") as transcribe,
              patch("pipeline.rank") as rank, patch("pipeline.render")):
            self.assertEqual(run_job(claim_job()), "Clips ready")
        import_source.assert_not_called()
        transcribe.assert_not_called()
        rank.assert_not_called()

    def test_source_trash_restore_preserves_files_and_job_history(self):
        project = self.source("a")
        job_id = enqueue("local", "render", "Disposable", {}, project=project.name)
        with self.assertRaises(ValueError):
            trash_source("local", project.name)
        with database() as db:
            db.execute("UPDATE jobs SET state = 'complete' WHERE id = ?", (job_id,))
        trash_source("local", project.name)
        self.assertFalse(project.exists())
        trashed, = trashed_sources("local")
        self.assertEqual((trashed / "source.mp4").read_bytes(), b"Original recording")
        self.assertEqual(list_jobs("local")[0]["id"], job_id)
        restore_source("local", trashed.name)
        self.assertTrue(clip_file(project, 1).exists())
        self.assertEqual(trashed_sources("local"), [])

    def test_reimport_with_different_settings_preserves_the_original(self):
        original = self.source("a")
        settings = {"export": asdict(ExportSettings(captions=False))}
        changed = configure_import(original, settings)
        self.assertNotEqual(changed, original)
        self.assertEqual(configure_import(original, settings), changed)
        self.assertEqual((changed / "source.mp4").read_bytes(), (original / "source.mp4").read_bytes())
        self.assertFalse((original / "settings.json").exists())
        self.assertFalse(read_json(changed / "settings.json")["export"]["captions"])
        self.assertEqual(clip_file(original, 1).read_bytes(), b"Rendered clip")
