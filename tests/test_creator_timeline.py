import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from creator_timeline import preview_timings, split_spec, track_data, valid_order
from video_creator import AudioTrack, Scene, Media, build, ff, visual_duration


class CreatorTimelineTest(TestCase):
    def test_reorder_validation_and_estimate_invalidation(self):
        rows=["one","two"]
        a=("Title","First sentence.",None,"Fit inside",0,0,"Cut",2.0)
        b=("Second","",None,"Fit inside",0,0,"Cut",3.0)
        self.assertTrue(valid_order(rows,["two","one"]))
        for proposed in (["one","one"], ["two","rogue"], ["one", ["two"]], "one"):
            self.assertFalse(valid_order(rows,proposed))
        old={"one":(("First sentence.",2.0),2.5,[(.1,1.2,"First sentence.")]),
             "two":(("",3.0),3.,[])}
        tracks=track_data(rows[::-1],[b,a],old,captions="Burned in",music=True,music_start=1,music_end=20)
        self.assertTrue(tracks["exact"])
        self.assertEqual(tracks["music"],[1,5.5])
        self.assertEqual(tracks["scenes"][1]["start"],3.)
        self.assertEqual(tracks["scenes"][1]["cues"][0][2],"First sentence.")
        revised=track_data(rows,[a,(*b[:-1],4.)],old,captions="Off",music=False,music_start=0,music_end=0)
        self.assertFalse(revised["exact"])
        self.assertFalse(revised["captions"])
        self.assertAlmostEqual(revised["duration"],6.5)

    def test_silent_hold_and_delayed_music_at_export(self):
        if not shutil.which(os.getenv("FFMPEG","ffmpeg")):
            self.skipTest("FFmpeg required")
        from array import array
        def no_speech(*args):
            self.fail("Silent scenes must not invoke speech synthesis")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            ff(["-f","lavfi","-i","sine=frequency=220:duration=3","music.wav"],root)
            music=Media("music.wav",(root/"music.wav").read_bytes())
            scene=Scene("Silent title","",hold=3.0)
            with self.assertRaisesRegex(ValueError,"end must be after"):
                build([scene],root,music=music,music_start=1.8,music_end=1.6,speech=no_speech)
            with self.assertRaisesRegex(ValueError,"starts after"):
                build([scene],root,music=music,music_start=3.,speech=no_speech)
            output,duration=build([scene],root,caption_mode="Burned in",music=music,music_level=.3,
                                  music_start=.75,music_end=1.75,music_fade=True,speech=no_speech)
            self.assertEqual(duration,3.)
            self.assertEqual(json.loads((output/"timeline.json").read_text()),[{"seconds":3.,"cues":[]}])
            self.assertEqual(preview_timings(output,["a"],[("Silent title","",None,"Fit inside",0,0,"Cut",3.)]),
                             {"a":(("",3.),3.,[])})
            data=ff(["-i",output/"video.mp4","-map","0:a","-ar","24000","-ac","1","-f","s16le","pipe:1"],root)
            samples=array("h",data)
            self.assertLess(max(map(abs,samples[2400:12000])),10)
            self.assertGreater(max(map(abs,samples[24000:28000])),500)
            self.assertLess(max(map(abs,samples[48000:60000])),10)


    def test_scene_split_preserves_visual_trims_and_outer_transitions(self):
        from creator_editing import EXIT_TRANSITIONS
        media = Media("visual.mp4", b"sample")
        spec = ("Title", "One two three four", media, "Fit inside", 1, 4, "Cut", 4., "Slide left")
        a, b = split_spec(spec, 4, 1.5, [(0., 1., "One two"), (2., 3., "three four")], video_duration=5)
        self.assertEqual((a[1], a[4:]), ("One two", (1, 2.5, "Cut", 1.5, EXIT_TRANSITIONS[0])))
        self.assertEqual((b[1], b[4:]), ("three four", (2.5, 4, "Cut", 2.5, "Slide left")))
        self.assertIs(b[2], media)
        _, tail = split_spec(spec, 4, 2.5, video_duration=2)
        self.assertLess(tail[4], 2)
        with self.assertRaisesRegex(ValueError, "half a second"):
            split_spec(spec, 4, .1)

    def test_create_page_accepts_component_split_and_more_audio_controls(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "EZPROP_LOCAL": "1", "EZPROP_SERVER": "1", "EZPROP_STORAGE": tmp, "EZPROP_SHORTS_RESEARCH": "0",
        }), patch("workspace.DATA", Path(tmp) / "projects"), patch("creator_timeline._timeline") as component:
            component.return_value = None
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src" / "app.py"))
            app.session_state["page"] = "Create video"
            app.run()
            self.assertTrue(app.checkbox(key="create-snap").value)
            self.assertTrue(component.call_args.kwargs["snap"])
            first = app.session_state["create-scenes"][0]
            app.number_input(key=f"create-hold-{first}").set_value(2.0).run()
            component.return_value = {"type": "split", "id": "test-split", "seconds": 1.25}
            app.run()
            self.assertFalse(app.exception)
            left, right, _ = app.session_state["create-scenes"]
            self.assertEqual(left, first)
            self.assertEqual(app.number_input(key=f"create-hold-{left}").value, 1.25)
            self.assertEqual(app.number_input(key=f"create-hold-{right}").value, .75)
            component.return_value = None
            app.button(key="create-audio-add").click().run()
            app.button(key="create-audio-add").click().run()
            self.assertTrue(app.button(key="create-audio-add").disabled)
            self.assertTrue(app.number_input(key="create-audio-1-start"))
            self.assertTrue(app.number_input(key="create-audio-2-end"))
            self.assertFalse(app.exception)

    def test_scene_picker_preserves_edits_and_current_preview(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "EZPROP_LOCAL": "1", "EZPROP_SERVER": "1", "EZPROP_STORAGE": tmp, "EZPROP_SHORTS_RESEARCH": "0",
        }), patch("workspace.DATA", Path(tmp) / "projects"), patch("creator_timeline._timeline", return_value=None):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src" / "app.py"))
            app.session_state["page"] = "Create video"
            app.run()
            first, second = app.session_state["create-scenes"]
            app.text_input(key=f"create-title-{first}").set_value("My opening")
            app.number_input(key=f"create-hold-{first}").set_value(1.0)
            app.run()
            app.selectbox(key="create-scene-picker").set_value(second).run()
            self.assertEqual(app.session_state["create-selected"], second)
            self.assertFalse(app.checkbox(key="create-show-all-scenes").value)
            focus_styles = [el.proto.body for el in app.get("html")]
            self.assertTrue(any(f".st-key-creator-scene-{first} {{ display: none; }}" in body for body in focus_styles))
            app.checkbox(key="create-show-all-scenes").check().run()
            self.assertFalse(any(f".st-key-creator-scene-{first} {{ display: none; }}" in el.proto.body for el in app.get("html")))
            self.assertEqual(app.session_state["create-selected"], second)
            self.assertEqual(app.text_input(key=f"create-title-{first}").value, "My opening")
            app.number_input(key=f"create-hold-{second}").set_value(1.0).run()
            if not shutil.which(os.getenv("FFMPEG", "ffmpeg")):
                self.skipTest("FFmpeg is required for real preview verification")
            self.assertTrue(app.toggle(key="create-auto-preview").value)
            self.assertTrue(any("Preview will update automatically" in item.value for item in app.caption))
            pending = app.session_state["create-preview-pending"]
            app.session_state["create-preview-pending"] = (pending[0], 0)
            app.run()
            before = app.session_state["create-preview"][1]
            self.assertTrue((before / "video.mp4").is_file())
            app.selectbox(key="create-scene-picker").set_value(first).run()
            self.assertTrue(app.button(key="create-render").disabled)
            app.number_input(key=f"create-hold-{first}").set_value(.5).run()
            self.assertTrue(any("Preview will update automatically" in item.value for item in app.caption))
            self.assertFalse(app.get("download_button"))
            pending = app.session_state["create-preview-pending"]
            app.session_state["create-preview-pending"] = (pending[0], 0)
            app.run()
            self.assertEqual(app.session_state["create-preview"][2], 1.5)
            self.assertFalse(before.exists())
            self.assertFalse(app.exception)

    def test_auto_preview_paces_edits_and_does_not_retry_failed_inputs(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "EZPROP_LOCAL": "1", "EZPROP_SERVER": "1", "EZPROP_STORAGE": tmp, "EZPROP_SHORTS_RESEARCH": "0",
        }), patch("workspace.DATA", Path(tmp) / "projects"), patch("creator_timeline._timeline", return_value=None):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src" / "app.py"))
            app.session_state["page"] = "Create video"
            app.run()
            first, second = app.session_state["create-scenes"]
            with patch("video_creator_panel.monotonic", return_value=100) as clock, patch(
                "video_creator_panel.build", side_effect=ValueError("Fixture cannot render")
            ) as render:
                for scene in (first, second):
                    app.number_input(key=f"create-hold-{scene}").set_value(1.).run()
                pending = app.session_state["create-preview-pending"]
                clock.return_value = 101
                app.number_input(key=f"create-hold-{first}").set_value(1.5).run()
                self.assertGreater(app.session_state["create-preview-pending"][1], pending[1])
                clock.return_value = 102
                app.run()
                render.assert_not_called()
                clock.return_value = 103
                app.run()
                render.assert_called_once()
                app.run()
                render.assert_called_once()
                self.assertTrue(any("Fixture cannot render" in item.value for item in app.error))
                self.assertFalse(app.get("download_button"))
                app.toggle(key="create-auto-preview").set_value(False).run()
                app.number_input(key=f"create-hold-{first}").set_value(2.).run()
                clock.return_value = 200
                app.run()
                render.assert_called_once()
                app.button(key="create-render").click().run()
                self.assertEqual(render.call_count, 2)
                self.assertFalse(app.exception)

    def test_video_trim_controls_are_outside_advanced_settings(self):
        from streamlit.testing.v1 import AppTest

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "EZPROP_LOCAL": "1", "EZPROP_SERVER": "1", "EZPROP_STORAGE": tmp, "EZPROP_SHORTS_RESEARCH": "0",
        }), patch("workspace.DATA", Path(tmp) / "projects"), patch("creator_timeline._timeline", return_value=None):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src" / "app.py"))
            app.session_state["page"] = "Create video"
            app.run()
            first, second = app.session_state["create-scenes"]
            app.session_state["create-split-visuals"] = {first: Media("source.mp4", b"test")}
            app.run()
            start = app.number_input(key=f"create-in-{first}")
            end = app.number_input(key=f"create-out-{first}")
            self.assertEqual((start.label, end.label), ("Trim start (seconds)", "Trim end (seconds)"))
            for popover in app.get("popover"):
                self.assertNotIn(start.key, [item.key for item in popover.get("number_input")])
                self.assertNotIn(end.key, [item.key for item in popover.get("number_input")])
            start.set_value(.2)
            end.set_value(.8)
            app.selectbox(key="create-scene-picker").set_value(second).run()
            self.assertEqual(app.session_state["create-split-specs"][first][4:6], (.2, .8))
            self.assertFalse(app.exception)

    def test_video_probe_and_all_audio_lanes_survive_real_export(self):
        if not all(shutil.which(os.getenv(name.upper(),name)) for name in ("ffprobe", "ffmpeg")):
            self.skipTest("FFmpeg and FFprobe required")
        from array import array
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ff(["-f", "lavfi", "-i", "color=red:size=64x64:rate=24:duration=2", "source.mp4"], root)
            media = Media("source.mp4", (root / "source.mp4").read_bytes())
            self.assertAlmostEqual(visual_duration(media), 2)
            ff(["-f", "lavfi", "-i", "sine=frequency=380:duration=1", "tone.wav"], root)
            wav = Media("tone.wav", (root / "tone.wav").read_bytes())
            out, duration = build([Scene("One", "", media, hold=3.5)], root, caption_mode="Off",
                                  music=wav, music_level=.25, music_end=.5,
                                  audio_tracks=[AudioTrack(wav, .25, 1, 1.5),
                                                AudioTrack(wav, .25, 2, 2.5)],
                                  imported_voice=wav, voice_start=3)
            self.assertEqual(duration, 3.5)
            self.assertEqual(json.loads((out / "audio-durations.json").read_text()), [1, 1, 1])
            raw = ff(["-i", out / "video.mp4", "-map", "0:a", "-ar", "24000", "-ac", "1",
                      "-f", "s16le", "pipe:1"], root)
            samples = array("h", raw)
            def peak(t):
                return max(map(abs, samples[int(t*24000):int((t+.1)*24000)]))
            for t in (.15, 1.15, 2.15, 3.15):
                self.assertGreater(peak(t), 500)
            for t in (.7, 1.7, 2.7):
                self.assertLess(peak(t), 15)
