from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import os
import shutil

from manual_layout import MANUAL_FRAMINGS, Panel, default_panels, manual_filter
from pipeline import ExportSettings, FPS, encode_clip, probe, run


class ManualLayoutTest(TestCase):
    def test_invalid_panels_and_sizes_are_rejected(self):
        for params in ({"x": -1}, {"y": True}, {"zoom": 301}):
            with self.assertRaises(ValueError):
                Panel(**params)
        with self.assertRaises(ValueError):
            manual_filter(MANUAL_FRAMINGS[0], (160, 284), None, FPS)
        with self.assertRaises(ValueError):
            manual_filter(MANUAL_FRAMINGS[0], (161, 284), default_panels(MANUAL_FRAMINGS[0]), FPS)

    def test_real_encode_places_selected_regions_and_preserves_screen_and_audio(self):
        if not all(shutil.which(os.getenv(tool.upper(), tool)) for tool in ("ffmpeg", "ffprobe")):
            self.skipTest("FFmpeg and ffprobe are required for a real layout encode.")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "input.mp4"
            # Two easily distinguishable people/regions, square pixels, and real audio.
            run("ffmpeg", "-v", "error",
                "-f", "lavfi", "-i", "color=c=red:s=160x90:r=30",
                "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=30",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-filter_complex", "[0:v][1:v]hstack[v]", "-map", "[v]", "-map", "2:a",
                "-t", "1.2", "-c:v", "libx264", "-c:a", "aac", source)
            clip = {"start": 0, "end": 30}
            def first_frame(result, point):
                # Extract one RGB point well inside a panel, not the chroma boundary.
                x, y = point
                return run("ffmpeg", "-v", "error", "-i", result,
                           "-vf", f"crop=2:2:{x}:{y},format=rgb24",
                           "-frames:v", 1, "-f", "rawvideo", "pipe:1")[:3]

            top, bottom = default_panels(MANUAL_FRAMINGS[0])
            for n, (layout, size, selections, colors) in enumerate((
                (MANUAL_FRAMINGS[0], (90, 160), (top, bottom), (0, 2)),
                (MANUAL_FRAMINGS[0], (144, 144), (bottom, top), (2, 0)),
                (MANUAL_FRAMINGS[1], (160, 90), default_panels(MANUAL_FRAMINGS[1]), (0, 2)),
            )):
                with self.subTest(layout=layout, size=size), TemporaryDirectory(dir=root) as temp:
                    work = Path(temp)
                    settings = replace(ExportSettings(), framing=layout, captions=n == 1)
                    encode_clip(source, clip, [(0.1, 0.5, "Example")], work, settings,
                                size=size, panels=selections)
                    output = work / "clip.mp4"
                    info = probe(output)
                    self.assertTrue(any(s["codec_type"] == "audio" for s in info["streams"]))
                    for point, expected in zip(((size[0]//4, size[1]//4), (size[0]//2, 3*size[1]//4)), colors):
                        r, g, b = first_frame(output, point)
                        self.assertGreater((r, g, b)[expected], 150, (r, g, b))
                    if layout == MANUAL_FRAMINGS[1]:
                        r, g, b = first_frame(output, (size[0]*3//4, size[1]//4))
                        self.assertGreater(b, 150, (r,g,b))

    def test_display_rotation_is_applied_before_manual_pan(self):
        if not all(shutil.which(os.getenv(tool.upper(), tool)) for tool in ("ffmpeg", "ffprobe")):
            self.skipTest("FFmpeg and ffprobe are required for a real layout encode.")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sideways.mp4"
            rotated = root / "rotation.mp4"
            run("ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                "color=c=red:s=160x90:r=30,drawbox=x=80:y=0:w=80:h=90:color=blue:t=fill,setsar=2/1",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "1.2", "-c:v", "libx264", "-c:a", "aac", source)
            run("ffmpeg", "-v", "error", "-display_rotation:v:0", "90", "-i", source, "-map", "0",
                "-c", "copy", rotated)
            layout = MANUAL_FRAMINGS[0]
            settings = replace(ExportSettings(), framing=layout, captions=False)
            encode_clip(rotated, {"start": 0, "end": 30}, [], root, settings,
                        size=(90,160), panels=(Panel(y=0, zoom=200), Panel(y=100, zoom=200)))
            output = root / "clip.mp4"
            video = next(s for s in probe(output)["streams"] if s["codec_type"] == "video")
            self.assertEqual(video["sample_aspect_ratio"], "1:1")
            for y, expected in ((40, 2), (120, 0)):
                pix = run("ffmpeg", "-v", "error", "-i", output, "-vf",
                          f"crop=2:2:44:{y},format=rgb24", "-frames:v", 1, "-f", "rawvideo", "pipe:1")[:3]
                self.assertGreater(pix[expected], 150, tuple(pix))
