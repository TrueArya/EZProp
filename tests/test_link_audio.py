import unittest
from unittest.mock import patch

from link_audio import probe_link_audio, youtube_audio


class LinkAudioTest(unittest.TestCase):
    def test_video_only_requires_explicit_audio_absence(self):
        self.assertFalse(youtube_audio({"formats": [{"vcodec": "h264", "acodec": "none"}]}))
        self.assertIsNone(youtube_audio({"formats": [{"vcodec": "h264"}]}))
        self.assertIsNone(youtube_audio({"formats": [{"vcodec": "none", "acodec": "none", "protocol": "mhtml"}]}))
        self.assertTrue(youtube_audio({"formats": [{"vcodec": "h264", "acodec": "none"},
                                                 {"vcodec": "none", "acodec": "opus"}]}))

    def test_direct_metadata_never_downloads_unrecognized_targets(self):
        with patch("link_audio._json_command", return_value={"streams": [{"codec_type": "video"}]}) as run:
            for url in ("http://localhost/local.mp4", "https://example.com/local.mp4",
                        "https://www.cdc.gov@localhost/video.mp4", "https://www.cdc.gov/test.mp4?query=yes",
                        "https://www.cdc.gov:8443/test.mp4"):
                self.assertIsNone(probe_link_audio(url))
            run.assert_not_called()
            self.assertFalse(probe_link_audio("https://www.cdc.gov/visual.mp4"))
            self.assertIn("-protocol_whitelist", run.call_args.args[0])
            run.return_value={"streams": [{"codec_type": "video"}, {"codec_type": "audio"}]}
            self.assertTrue(probe_link_audio("https://www.cdc.gov/sound.mp4"))
            run.return_value={}
            self.assertIsNone(probe_link_audio("https://www.cdc.gov/unknown.mp4"))

    def test_youtube_requests_only_the_canonical_single_video(self):
        with patch("link_audio._json_command", return_value={"acodec": "aac", "vcodec": "h264"}) as run:
            self.assertTrue(probe_link_audio("https://youtu.be/aBcDeFg1234?t=12"))
            args=run.call_args.args[0]
            self.assertIn("--skip-download", args)
            self.assertEqual(args[-1], "https://www.youtube.com/watch?v=aBcDeFg1234")
