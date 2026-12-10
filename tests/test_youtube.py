import io
from pathlib import Path
from tempfile import TemporaryDirectory
from pipeline import import_source, read_json, write_json
from youtube import import_video_link

import unittest
from unittest.mock import patch

from yt_dlp.utils import DownloadError

from youtube import search_youtube, unavailable_reason, video_id


class YouTubeInputTest(unittest.TestCase):
    @patch("yt_dlp.YoutubeDL")
    def test_search_returns_single_video_links_without_downloading(self, downloader):
        extract = downloader.return_value.__enter__.return_value.extract_info
        first_url = "https://www.youtube.com/watch?v=yOz3L_bDK6s"
        second_url = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
        entries = [
            {"id": "yOz3L_bDK6s", "title": "First video", "duration": 40, "view_count": 1200},
            {"id": "yOz3L_bDK6s", "title": "Duplicate"},
            {"id": "jNQXAC9IVRw", "title": "Second video", "view_count": 800},
            {"id": "Y6e8RrunT4s", "title": "Live", "live_status": "is_live"},
            {"id": "https://example.com", "title": "Invalid"},
        ]

        def extract_info(url, *, download):
            self.assertFalse(download)
            if url == "ytsearch10:public hearing":
                return {"entries": entries}
            if url == first_url:
                return {"view_count": 1234, "like_count": 0, "upload_date": "20261207"}
            if url == second_url:
                raise DownloadError("Metadata request failed")
            self.fail(f"Unexpected metadata request for {url}")

        extract.side_effect = extract_info
        picks = search_youtube(" public hearing ")
        self.assertEqual([pick["url"] for pick in picks], [first_url, second_url])
        self.assertEqual(picks[0]["view_count"], 1234)
        self.assertEqual(picks[0]["like_count"], 0)
        self.assertEqual(picks[0]["post_date"], "2026-12-07")
        self.assertIsNone(picks[1]["post_date"])
        self.assertEqual(picks[1]["view_count"], 800)
        self.assertNotIn("like_count", picks[1])
        self.assertEqual(extract.call_count, 3)

    def test_accepts_single_video_links_and_discards_playlist_and_timestamp(self):
        identifier = "yOz3L_bDK6s"
        urls = [
            f"https://www.youtube.com/watch?v={identifier}&list=PL123",
            f"https://youtu.be/{identifier}?t=60",
            f"https://m.youtube.com/shorts/{identifier}",
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(video_id(url), identifier)

    def test_rejects_playlists_and_other_hosts(self):
        urls = [
            "https://www.youtube.com/playlist?list=PL123",
            "https://www.youtube.com.evil.example/watch?v=yOz3L_bDK6s",
            "https://www.youtube.com@evil.example/watch?v=yOz3L_bDK6s",
            "file:///watch?v=yOz3L_bDK6s",
        ]
        for url in urls:
            with self.subTest(url=url), self.assertRaises(ValueError):
                video_id(url)

    def test_accepts_available_recordings_and_skips_live_or_restricted_videos(self):
        self.assertIsNone(unavailable_reason({"live_status": "was_live", "availability": "unlisted"}))
        self.assertIsNotNone(unavailable_reason({"live_status": "is_live"}))
        self.assertIsNotNone(unavailable_reason({"availability": "private"}))
        self.assertIsNotNone(unavailable_reason({"age_limit": 18}))

    def test_download_limit_rejects_known_total_streamed_total_or_final_file(self):
        from youtube import LinkDownloadLimit
        url = "https://example.com/recording.mp4"

        class Downloader:
            def __init__(self, options):
                self.path = Path(options["outtmpl"].replace("%(ext)s", "mp4"))
                self.progress = options["progress_hooks"][0]

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def process_info(self, info):
                pass

            def extract_info(self, *_args, **_kwargs):
                self.path.with_suffix(".part").write_bytes(b"partial")
                if case == "known":
                    self.process_info({"requested_formats": [{"filesize": 6}, {"filesize": 5}]})
                if case == "streamed":
                    for name, status, size in (("video", "downloading", 4), ("video", "finished", 6),
                                                ("audio", "downloading", 5)):
                        self.progress({"status": status, "filename": name, "downloaded_bytes": size})
                if case == "interrupted":
                    raise DownloadError("Connection interrupted")
                self.path.write_bytes(b"x" * 11)
                return {"title": "Test fixture"}

        for case in ("known", "streamed", "final", "interrupted"):
            with self.subTest(case=case), TemporaryDirectory() as directory, patch(
                "yt_dlp.YoutubeDL", Downloader
            ), patch("youtube.shutil.which", return_value="tool"), patch(
                "youtube.MAX_LINK_DOWNLOAD_BYTES", 10
            ), patch("youtube.import_source") as import_source:
                projects = Path(directory)
                error = RuntimeError if case == "interrupted" else LinkDownloadLimit
                message = "interrupted" if case == "interrupted" else "limited"
                with self.assertRaisesRegex(error, message):
                    import_video_link(url, projects=projects)
                self.assertEqual(list(projects.iterdir()), [])
                import_source.assert_not_called()

    def test_progress_allows_exact_limit_and_does_not_double_count_updates(self):
        from youtube import LinkDownloadLimit, _link_progress_limit
        with patch("youtube.MAX_LINK_DOWNLOAD_BYTES", 10):
            check = _link_progress_limit()
            for status, name, size in (("downloading", "video", 2), ("finished", "video", 6),
                                       ("finished", "video", 6), ("downloading", "audio", 4)):
                check({"status": status, "filename": name, "downloaded_bytes": size})
            with self.assertRaises(LinkDownloadLimit):
                check({"status": "downloading", "filename": "audio", "downloaded_bytes": 5})

    def test_reimports_replace_stale_link_metadata_and_preserve_the_saved_name(self):
        recording = b"same video from every source"
        youtube_url = "https://www.youtube.com/watch?v=yOz3L_bDK6s"
        direct_url = "https://example.com/video.mp4"
        manual_url = "https://example.org/recording"
        downloaded = []

        class Downloader:
            def __init__(self, options):
                self.output = Path(options["outtmpl"].replace("%(ext)s", "mp4"))

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def extract_info(self, url, *, download):
                if download:
                    downloaded.append(url)
                    self.output.write_bytes(recording)
                return {"title": "Imported recording"}

        info = {"streams": [{"codec_type": "video", "duration": "20"}, {"codec_type": "audio"}]}
        with TemporaryDirectory() as directory, patch("yt_dlp.YoutubeDL", Downloader), patch(
            "youtube.shutil.which", return_value="configured-tool"
        ), patch("pipeline.probe", return_value=info) as probe:
            projects = Path(directory)
            project = import_video_link(youtube_url, projects=projects)
            metadata_path = project / "source.json"
            metadata = read_json(metadata_path)
            self.assertEqual(metadata["youtube_id"], "yOz3L_bDK6s")
            write_json(metadata_path, {**metadata, "display_name": "Saved name", "url": manual_url})

            self.assertEqual(import_video_link(youtube_url, projects=projects), project)
            self.assertEqual(import_video_link(youtube_url, projects=projects), project)
            self.assertEqual(import_video_link(direct_url, projects=projects), project)
            self.assertEqual(downloaded, [youtube_url, youtube_url, direct_url])
            self.assertEqual(read_json(metadata_path), {
                "name": "Imported recording.mp4", "duration": 20, "display_name": "Saved name", "has_audio": True,
                "url": direct_url, "link_host": "example.com",
            })

            themed = import_video_link(direct_url, projects=projects, ideology="Nationalism")
            self.assertNotEqual(themed, project)
            self.assertEqual((themed / "source.mp4").read_bytes(), recording)
            self.assertEqual(read_json(themed / "source.json")["ideology"], "Nationalism")
            self.assertEqual(import_video_link(direct_url, projects=projects, ideology="Nationalism"), themed)
            self.assertEqual(import_video_link(direct_url, projects=projects), project)
            self.assertEqual(downloaded, [youtube_url, youtube_url, direct_url])

            import_source(io.BytesIO(recording), "upload.mp4", "", projects=projects)
            self.assertEqual(read_json(metadata_path)["url"], direct_url)
            import_source(io.BytesIO(recording), "upload.mp4", manual_url, projects=projects)
            self.assertEqual(read_json(metadata_path), {
                "name": "Imported recording.mp4", "duration": 20, "display_name": "Saved name", "has_audio": True,
                "url": manual_url,
            })
            self.assertEqual(probe.call_count, 2)
