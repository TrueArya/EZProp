import io
import os
import shutil
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from video_creator import Media, Scene, build, ff, phrase_chunks, split_script


class CreatorLogicTest(TestCase):
    def test_script_and_idea_dont_invent_facts(self):
        planned=split_script("", "A topic")
        self.assertEqual(len(planned),3)
        self.assertTrue(all(not line for _,line in planned))
        self.assertEqual(split_script("First line.\n\nSecond line.","")[1],("Scene 2","Second line."))
        self.assertIn("End.",phrase_chunks("Start here. End."))
        with self.assertRaises(ValueError):
            split_script("\n".join("Scene" for _ in range(7)),"")

    def test_rejects_non_mp4_before_render(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError,"supported MP4"):
                build([Scene("Invalid","A sentence.",Media("remote.mp4",b"https://invalid.example/"))],Path(folder))

    def test_rebuilds_scene_when_cached_result_is_bad(self):
        if not shutil.which(os.getenv("FFMPEG", "ffmpeg")):
            self.skipTest("Local FFmpeg is required")
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            scenes = [Scene("Cache check", "", hold=1)]
            first, duration = build(scenes, root, caption_mode="Off")
            marker, = (root / "scenes").glob("*/result.json")
            expected = json.loads(marker.read_text(encoding="utf-8"))
            for bad in (b"{", b"{}", b"\xff", b'{"frames":24,"cues":[[0,1]]}'):
                with self.subTest(bad=bad):
                    marker.write_bytes(bad)
                    output, seconds = build(scenes, root, caption_mode="Off")
                    self.assertEqual(seconds, duration)
                    self.assertEqual(json.loads(marker.read_text(encoding="utf-8")), expected)
                    ff(["-xerror", "-i", output / "video.mp4", "-f", "null", "-"], root)
                    self.assertEqual((output / "video.mp4").read_bytes(), (first / "video.mp4").read_bytes())

    @skipUnless(os.name=="nt","Installed Windows voice is required")
    def test_real_narration_mixed_inputs_and_reuse(self):
        if not all(shutil.which(os.getenv(t.upper(),t)) for t in ("ffmpeg","ffprobe")):
            self.skipTest("Local FFmpeg is required")
        from PIL import Image
        from pipeline import probe
        from video_creator import speak
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            ff(["-f","lavfi","-i","sine=frequency=220","-t","3","music.wav"],root)
            ff(["-f","lavfi","-i","testsrc2=size=160x90:rate=24","-t","0.6","-c:v","libx264","footage.mp4"],root)
            photo=io.BytesIO()
            Image.new("RGB",(160,90),(100,20,45)).save(photo,format="PNG")
            scenes=[Scene("Opening","First look at the scene.",Media("still.png",photo.getvalue())),
                    Scene("Detail","Next, watch the second scene.",Media("clip.mp4",(root/"footage.mp4").read_bytes()))]
            music=Media("music.wav",(root/"music.wav").read_bytes())
            remembered=[]
            def voice(lines,work):
                remembered.append(lines)
                return speak(lines,work)
            for i, mode in enumerate(("Separate SRT","Burned in")):
                out,length=build(scenes,root,"Square (1:1)",mode,music=music,speech=voice)
                clip=out/"video.mp4"
                data=probe(clip)
                video=next(item for item in data["streams"] if item["codec_type"]=="video")
                audio=next(item for item in data["streams"] if item["codec_type"]=="audio")
                self.assertEqual((video["width"],video["height"]),(720,720))
                self.assertEqual(audio["codec_name"],"aac")
                self.assertAlmostEqual(length,float(data["format"]["duration"]),delta=.1)
                self.assertIn("Next, watch the second scene.",(out/"video.srt").read_text(encoding="utf-8"))
                ff(["-xerror","-i",clip,"-f","null","-"],root)
                if i==0:
                    first=clip.read_bytes()
                else:
                    self.assertNotEqual(first,clip.read_bytes())
                self.assertEqual(len(remembered),2)
            new=[scenes[0],Scene("Detail","This replaces only the second line.",scenes[1].visual)]
            build(new,root,"Square (1:1)","Off",speech=voice)
            self.assertEqual(len(remembered),3)


@skipUnless(os.name=="nt","Create video is a local Windows preview")
class CreateVideoAppTest(TestCase):
    def test_open_from_sidebar_build_example_and_hide_stale_download(self):
        from streamlit.testing.v1 import AppTest
        app_path=Path(__file__).resolve().parents[1]/"src"/"app.py"
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"EZPROP_LOCAL":"1","EZPROP_SERVER":"1",
                "EZPROP_STORAGE":d,"EZPROP_SHORTS_RESEARCH":"0"}), patch("workspace.DATA",Path(d)/"projects"), \
                patch("feeds.collect_feeds",return_value=([],[])),patch("feeds.collect_followed_feeds",return_value=([],[])):
            app=AppTest.from_file(str(app_path),default_timeout=12).run()
            self.assertFalse(app.exception)
            app.sidebar.button(key="nav-Create video").click().run()
            self.assertFalse(app.exception)
            app.button(key="create-example").click().run()
            lines=[w for w in app.text_area if w.label=="Narration"]
            self.assertEqual(len(lines),3)
            self.assertIn("one example",lines[1].value)
            scene=app.session_state["create-scenes"][0]
            def click_action(key, expected_index):
                control = app.button(key=key)
                self.assertFalse(control.disabled)
                control.click()
                app.run()
                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["create-scenes"][expected_index], scene)

            click_action(f"create-down-{scene}", 1)
            click_action("create-order-undo", 0)
            click_action("create-order-redo", 1)
            app.number_input(key=f"create-hold-{scene}").set_value(8.).run()
            def fake(scenes,root,*args,**kwargs):
                folder=root/"preview-qa"
                folder.mkdir()
                (folder/"video.mp4").write_bytes(b"test fixture")
                return folder,12.
            with patch("video_creator_panel.build",side_effect=fake) as render:
                app.button(key="create-render").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(render.call_count,1)
                self.assertEqual(render.call_args.args[0][1].hold,8.)
                self.assertEqual(len(app.get("download_button")),1)
                app.text_area(key=f"create-words-{scene}").set_value("A changed script.").run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.get("download_button")),0)
