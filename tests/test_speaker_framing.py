import unittest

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
