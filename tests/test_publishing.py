
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from publishing import Buffer, DraftRejected, queue, save_destinations, save_review, submit_drafts


class PublishingTest(unittest.TestCase):
    def test_export_uses_shared_duplicate_guard_and_refuses_unapproved_calls(self):
        from publishing import submit_exported_draft
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            file = project / "custom.mp4"
            file.write_bytes(b"custom export")
            buffer = Mock()
            buffer.channels = {"youtube": "yt"}
            buffer.connected_channels.return_value = buffer.channels
            with self.assertRaisesRegex(ValueError, "permission"):
                submit_exported_draft(project, 1, "youtube", file, buffer)
            with self.assertRaisesRegex(ValueError, "no longer approved"):
                submit_exported_draft(project, 1, "youtube", file, buffer, approved=True)
            buffer.connected_channels.assert_not_called()
            save_review(project, 1, "Approved", "Caption")
            buffer.upload.return_value = "asset"
            buffer.draft.return_value = "post"
            result = submit_exported_draft(project, 1, "youtube", file, buffer, approved=True)
            self.assertEqual(result["id"], "post")
            self.assertEqual(submit_exported_draft(project, 1, "youtube", file, buffer, approved=True), result)
            save_destinations(project, ["youtube"])
            submit_drafts(project, [{"id": 1}], buffer, lambda _: None)
            buffer.upload.assert_called_once_with(file)
            buffer.draft.assert_called_once_with("yt", "youtube", "Caption", "asset")

    def test_retry_skips_successes_and_uncertain_submissions(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            picks = [{"id": 1}, {"id": 2}]
            save_review(project, 1, "Approved", "Edited copy")
            save_review(project, 2, "Skipped", "Skipped copy")
            save_destinations(project, ["youtube", "instagram", "tiktok"])
            buffer = Mock(spec=Buffer)
            buffer.connected_channels.return_value = {
                "youtube": "yt", "instagram": "ig", "tiktok": "tt",
            }
            buffer.upload.return_value = "asset-id"
            buffer.draft.side_effect = [
                "yt-draft", DraftRejected("Fix settings"), requests.Timeout("Timed out"),
                "ig-draft",
            ]
            submit_drafts(project, picks, buffer, lambda _: None)
            rows = queue(project, picks)
            self.assertEqual([row["clip_id"] for row in rows], [1, 1, 1])
            self.assertEqual([row["copy"] for row in rows], ["Edited copy"] * 3)
            self.assertEqual([row["draft"]["status"] for row in rows],
                             ["Draft created", "Failed", "Check Buffer"])
            buffer.upload.assert_called_once()
            submit_drafts(project, picks, buffer, lambda _: None)
            self.assertEqual([call.args[0] for call in buffer.draft.call_args_list],
                             ["yt", "ig", "tt", "ig"])
            self.assertEqual(queue(project, picks)[1]["draft"]["id"], "ig-draft")

    def test_buffer_adapter_attaches_uploaded_video_to_a_draft(self):
        buffer = Buffer("test", "org", {"youtube": "channel"})
        with tempfile.TemporaryDirectory() as directory, patch("publishing.requests.post") as post:
            clip = Path(directory) / "clip.mp4"
            clip.write_bytes(b"video")

            def response(status, value):
                item = Mock(status_code=status)
                item.json.return_value = value
                return item

            post.side_effect = [
                response(200, {"data": {"channels": [{
                    "id": "channel", "service": "youtube",
                    "isDisconnected": False, "isLocked": False,
                }]}}),
                response(201, {"id": "asset", "type": "video", "status": "ready"}),
                response(200, {"data": {"createPost": {"post": {"id": "post", "status": "draft"}}}}),
            ]
            self.assertEqual(buffer.connected_channels(), {"youtube": "channel"})
            self.assertEqual(buffer.upload(clip), "asset")
            self.assertEqual(buffer.draft("channel", "youtube", "Caption", "asset"), "post")
            upload = post.call_args_list[1]
            self.assertEqual(upload.args[0], "https://uploads.buffer.com/uploads")
            self.assertEqual(upload.kwargs["headers"]["Upload-Length"], "5")
            payload = post.call_args_list[2].kwargs["json"]["variables"]["input"]
            self.assertTrue(payload["saveToDraft"])
            self.assertEqual(payload["assets"], [{"video": {"id": "asset"}}])
            self.assertEqual(payload["metadata"]["youtube"]["privacy"], "private")

    def test_facebook_reel_and_one_explicit_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            save_review(project, 1, "Approved", "One clip")
            save_destinations(project, ["youtube", "instagram", "facebook"])
            buffer = Mock(spec=Buffer)
            buffer.connected_channels.return_value = {"facebook": "page", "youtube": "yt", "instagram": "ig"}
            buffer.upload.return_value = "asset"
            buffer.draft.return_value = "draft-id"
            submit_drafts(project, [{"id": 1}], buffer, lambda _: None, only={"1/facebook"})
            buffer.draft.assert_called_once_with("page", "facebook", "One clip", "asset")
            self.assertEqual([r["draft"]["status"] for r in queue(project, [{"id": 1}])],
                             ["Pending", "Pending", "Draft created"])
        api = Buffer("synthetic", "org", {"facebook": "page"})
        with patch.object(api, "graphql", return_value={"createPost": {"post": {"id": "123", "status": "draft"}}}) as gql:
            self.assertEqual(api.draft("page", "facebook", "caption", "asset"), "123")
            data = gql.call_args.args[1]["input"]
            self.assertTrue(data["saveToDraft"])
            self.assertEqual(data["metadata"], {"facebook": {"type": "reel"}})

    def test_queue_and_progress_keep_review_labels_with_a_speaker_exchange(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            picks = [{"id": 3, "speaker_exchange": True}, {"id": 1}, {"id": 2}]
            save_review(project, 3, "Approved", "Exchange")
            save_review(project, 1, "Skipped", "First ranked clip")
            save_review(project, 2, "Approved", "Second ranked clip")
            save_destinations(project, ["youtube"])
            buffer = Mock(spec=Buffer)
            buffer.connected_channels.return_value = {"youtube": "yt"}
            buffer.upload.return_value = "asset"
            buffer.draft.side_effect = ["exchange-draft", "ranked-draft"]
            report = Mock()

            self.assertEqual([row["label"] for row in queue(project, picks)], ["Speaker exchange", "Clip 2"])
            submit_drafts(project, picks, buffer, report)
            self.assertEqual([call.args[0] for call in report.call_args_list], [
                "Preparing Speaker exchange · YouTube Shorts", "Preparing Clip 2 · YouTube Shorts",
            ])


class CreatorDraftTest(unittest.TestCase):
    def setUp(self):
        from publishing import submit_creator_draft
        self.submit = submit_creator_draft
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "video.mp4").write_bytes(b"synthetic render")
        self.ledger = self.folder / "drafts.sqlite3"
        self.buffer = Mock(spec=Buffer)
        self.buffer.organization = "test"
        self.buffer.channels = {"youtube": "yt", "instagram": "ig", "tiktok": "tt"}
        self.buffer.connected_channels.return_value = {"youtube": "yt", "instagram": "ig", "tiktok": "tt"}
        self.buffer.upload.return_value = "asset"
        self.buffer.draft.return_value = "draft-id"

    def send(self, destination="youtube", **options):
        return self.submit(self.folder, self.ledger, self.buffer, destination, "Demo", "Caption", **options)

    def test_one_draft_with_full_credits_and_no_duplicate(self):
        (self.folder / "credits.txt").write_text("Example CC BY source", encoding="utf-8")
        self.assertEqual(self.send(approved=True, credits_required=True), ("Draft created", "draft-id"))
        self.assertEqual(self.send(approved=True), ("Draft created", "draft-id"))
        self.buffer.upload.assert_called_once_with(self.folder / "video.mp4")
        self.buffer.draft.assert_called_once_with("yt", "youtube", "Caption\n\nExample CC BY source", "asset", title="Demo")

    def test_explicit_approval_supported_channel_and_required_credits(self):
        self.assertEqual(self.send()[0], "Failed")
        self.assertEqual(self.send("tiktok", approved=True)[0], "Failed")
        self.assertEqual(self.send(approved=True, credits_required=True)[0], "Failed")
        self.buffer.upload.assert_not_called()

    def test_uncertain_mutation_blocks_retry(self):
        self.buffer.draft.side_effect = requests.Timeout("response lost")
        self.assertEqual(self.send(approved=True)[0], "Check Buffer")
        self.assertEqual(self.send(approved=True)[0], "Check Buffer")
        self.buffer.upload.assert_called_once()
        self.buffer.draft.assert_called_once()

    def test_credit_and_text_limit_does_not_truncate(self):
        from publishing import creator_post_text
        with self.assertRaises(ValueError):
            creator_post_text("Caption", "x" * 2000)

    def test_disconnected_channel_and_retry_after_upload_failure(self):
        self.buffer.connected_channels.return_value = {"youtube": "changed"}
        self.assertEqual(self.send(approved=True)[0], "Failed")
        self.buffer.upload.assert_not_called()
        self.buffer.connected_channels.return_value = {"youtube": "yt"}
        self.buffer.upload.side_effect = [requests.Timeout("failed upload"), "asset"]
        self.assertEqual(self.send(approved=True)[0], "Failed")
        self.assertEqual(self.send(approved=True)[0], "Draft created")
        self.buffer.draft.assert_called_once()
