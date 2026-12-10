import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from speaker_framing import fit_full_source, plan_framing

import numpy as np

from speaker_framing import SAMPLE_FPS, Face, LastFrameFaces, crop_needs_wide, face_tracks, picture_band, speaker_cuts


class SpeakerFramingTest(unittest.TestCase):
    def test_static_frames_reuse_detection_but_preserve_timeline(self):
        calls = []

        def detect(rgb):
            calls.append(int(rgb[0, 0, 0]))
            return [Face(0.25 if calls[-1] == 0 else 0.75, 0.42, 0.12, 0.1)]

        scan = LastFrameFaces(detect)
        first = np.zeros((2, 2, 3), dtype=np.uint8)
        changed = first.copy()
        changed[0, 0, 0] = 1
        frames = [first, first.copy(), changed, changed.copy(), first.copy()]
        observations = [scan(frame) for frame in frames]
        self.assertEqual(calls, [0, 1, 0])
        self.assertEqual([faces[0].x for faces in observations], [0.25, 0.25, 0.75, 0.75, 0.25])

    def test_cuts_between_speakers_despite_detection_order_and_a_brief_reaction(self):
        frames = 5 * SAMPLE_FPS
        observations = []
        for index in range(frames):
            left_speaks = index < 2 * SAMPLE_FPS
            left = Face(0.25, 0.42, 0.12, 0.10 * (index % 2) if left_speaks else 0)
            right = Face(0.75, 0.52, 0.12, 0.10 * (index % 2) if not left_speaks else 0)
            if index == 17:
                right = Face(right.x, right.y, right.height, 0.16)
            observations.append([right, left] if index % 2 else [left, right])
        cuts = speaker_cuts(face_tracks(observations), frames, np.ones(frames, dtype=bool))
        self.assertEqual([track for _, track in cuts], [0, 1])
        self.assertEqual(cuts[0][0], 0)
        self.assertLessEqual(abs(cuts[1][0] - 2 * SAMPLE_FPS), 5)

    def test_ignores_mouth_motion_during_silence(self):
        frames = SAMPLE_FPS * 2
        tracks = face_tracks([
            [Face(0.25, 0.42, 0.12, 0.15 * (index % 2)), Face(0.75, 0.52, 0.12, 0)]
            for index in range(frames)
        ])
        self.assertEqual(speaker_cuts(tracks, frames, np.zeros(frames, dtype=bool)), [])

    def test_widens_when_speaker_is_outside_crop_at_opening(self):
        frames = [[Face(0.85, 0.42, 0.22, 0)]] * SAMPLE_FPS
        frames += [[Face(0.50, 0.42, 0.22, 0)]] * (3 * SAMPLE_FPS)
        self.assertTrue(crop_needs_wide(frames, 16 / 9, 9 / 16, ()))

    def test_widens_for_a_sustained_wide_shot_even_with_center_face(self):
        group = [Face(0.22, 0.48, 0.10, 0), Face(0.50, 0.48, 0.10, 0),
                 Face(0.78, 0.48, 0.10, 0)]
        self.assertTrue(crop_needs_wide([group] * SAMPLE_FPS, 16 / 9, 9 / 16, ()))

    def test_keeps_stable_closeup_after_a_brief_detection_gap(self):
        frames = [[Face(0.48, 0.42, 0.25, 0)]] * SAMPLE_FPS + [[]] * 4
        self.assertFalse(crop_needs_wide(frames, 16 / 9, 9 / 16, ()))

    def test_widens_when_the_planned_crop_loses_the_face(self):
        target = Face(0.25, 0.45, 0.15, 0)
        frames = [[Face(0.70, 0.46, 0.17, 0)]] * SAMPLE_FPS
        self.assertTrue(crop_needs_wide(frames, 16 / 9, 9 / 16, [(0, 0)], [target],
                                       fraction=0.55))

    def test_uses_the_picture_band_instead_of_sparse_chat_above_it(self):
        rows = np.zeros((3, 100))
        rows[:, :15] = 0.15
        rows[:, 24:74] = 0.8
        self.assertEqual(picture_band(rows, 0.39, 0.52, 0.33), (0.24, 0.74))

    def test_planner_fits_full_source_when_analysis_has_no_frames(self):
        source = Path("fixture.mp4")
        run = Mock(return_value=b"")
        result = plan_framing(run, source, 3, 9, [], Path("fixture-models"), (720, 1280))
        self.assertEqual(result.video_filter, fit_full_source(720, 1280))
        self.assertEqual(result.changes, ())
        self.assertIn(source, run.call_args.args)
        self.assertIn("6.000000000", run.call_args.args)

    def test_offline_missing_model_preserves_full_frame_but_bad_checksum_fails(self):
        from tempfile import TemporaryDirectory
        from requests import ConnectionError

        run = Mock(return_value=b"fixture")
        with TemporaryDirectory() as temp:
            models = Path(temp) / "models"
            with patch("speaker_framing.requests.get", side_effect=ConnectionError("offline")):
                result = plan_framing(run, Path("source.mp4"), 0, 1, [], models)
            self.assertTrue(result.model_unavailable)
            self.assertEqual(result.changes, ())
            self.assertEqual(result.video_filter, fit_full_source(720, 1280))
            self.assertFalse(models.exists())
            bad = Mock(content=b"incorrect checksum")
            with patch("speaker_framing.requests.get", return_value=bad):
                with self.assertRaisesRegex(ValueError, "checksum"):
                    plan_framing(run, Path("source.mp4"), 0, 1, [], models)
            self.assertFalse(models.exists())

    def test_planner_tracks_two_speakers_and_returns_a_timed_crop(self):
        import mediapipe as mp

        frames = 5 * SAMPLE_FPS
        video = MagicMock()
        decoded = []
        for index in range(frames):
            rgb = np.full((36, 64, 3), 32 + index, dtype=np.uint8)
            frame = Mock(width=64, height=36)
            frame.to_ndarray.return_value = rgb
            decoded.append(frame)
        video.__enter__.return_value.decode.return_value = decoded

        def detect(_mp, _landmarker, rgb, _regions):
            index = int(rgb[0, 0, 0]) - 32
            left_mouth = 0.1 * (index % 2) if index < 2 * SAMPLE_FPS else 0
            right_mouth = 0.1 * (index % 2) if index >= 2 * SAMPLE_FPS else 0
            return [Face(.25, .42, .18, left_mouth), Face(.75, .52, .18, right_mouth)]

        with (patch("av.open", return_value=video),
              patch("speaker_framing.model_path", return_value=Path("unused.task")),
              patch.object(mp.tasks.vision.FaceLandmarker, "create_from_options"),
              patch("speaker_framing.detect_faces", side_effect=detect)):
            result = plan_framing(Mock(return_value=b"fixture"), Path("source.mp4"),
                                  10, 15, [(10, 15, "speech")], Path("fixture-models"))
        self.assertEqual(len(result.changes), 1)
        self.assertAlmostEqual(result.changes[0], 2, delta=.35)
        self.assertIn("0.250000", result.video_filter)
        self.assertIn("0.750000", result.video_filter)
        self.assertIn("scale=720:1280", result.video_filter)
