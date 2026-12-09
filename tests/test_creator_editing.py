import unittest
import io, os, shutil, tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from creator_editing import CaptionStyle, captions_ass, transition_graph
from video_creator import FPS, Media, Scene, build, ff


class CreatorEditingLogicTest(TestCase):
    def test_styles_and_transition_validation(self):
        with self.assertRaises(ValueError):
            CaptionStyle(font="Arial,Injected")
        with self.assertRaises(ValueError):
            Scene("Bad trim","A sentence.",trim_start=2,trim_end=1)
        with self.assertRaises(ValueError):
            transition_graph([48,48],["Cut","Unknown"],500,FPS)
        style=CaptionStyle("Georgia",44,"#FFDD37","Top","#201010",4)
        ass=captions_ass([(0,1,r"Keep {\pos(0,0)} literal.")],style,(720,1280))
        self.assertIn("Georgia,44,&H0037DDFF",ass)
        self.assertNotIn(r"\pos(0,0)",ass)


@skipUnless(os.name=="nt","Uses an installed Windows voice")
class CreatorEditingRenderTest(TestCase):
    def test_mixed_transitions_preserve_frames_and_draw_color(self):
        if not all(shutil.which(os.getenv(t.upper(),t)) for t in ("ffmpeg","ffprobe")):
            self.skipTest("FFmpeg required")
        from PIL import Image
        from pipeline import probe
        def col(color):
            b=io.BytesIO()
            Image.new("RGB",(160,90),color).save(b,format="PNG")
            return Media("fixture.png",b.getvalue())
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            modes=("Cut","Crossfade","Cut","Dip to black","Slide left")
            colors=("red","blue","lime","red","blue")
            scenes=[Scene("Title",f"Scene number {n+1} is visible.",col(color),transition=mode)
                    for n,(mode,color) in enumerate(zip(modes,colors))]
            style=CaptionStyle("Georgia",44,"#FFDD37","Top")
            preview,length=build(scenes,root,"Landscape (16:9)","Burned in",style=style)
            movie=preview/"video.mp4"
            video=next(s for s in probe(movie)["streams"] if s["codec_type"]=="video")
            self.assertEqual(int(video["nb_frames"]),round(length*FPS))
            ff(["-xerror","-i",movie,"-f","null","-"],root)
            def frame(t):
                data=ff(["-ss",t,"-i",movie,"-frames:v",1,"-f","rawvideo","-pix_fmt","rgb24","pipe:1"],root)
                return Image.frombytes("RGB",(1280,720),data)
            top=frame(.6).crop((150,36,1130,145))
            # Yellow styling is really visible near the top of a red frame.
            self.assertGreater(sum(1 for r,g,b in top.getdata() if r>180 and g>145 and b<110),25)
            scene_manifest={(p.parent/"scene.mp4"):p for p in (root/"scenes").glob("*/result.json")}
            self.assertEqual(len(scene_manifest),5)
            import json
            first_order=(preview/"scenes.txt").read_text().splitlines()[0].split("'")[1]
            boundary=json.loads(scene_manifest[(preview/first_order).resolve()].read_text())["frames"]/FPS
            rr,gg,bb=frame(round(boundary+.25,4)).getpixel((640,350))
            self.assertGreater(rr,50)
            self.assertGreater(bb,50)
            self.assertLess(gg,40)

    def test_trim_selects_source_range_and_fill_crops(self):
        if not shutil.which(os.getenv("FFMPEG","ffmpeg")):
            self.skipTest("FFmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            ff(["-f","lavfi","-i","color=red:s=160x90:r=24:d=1","-f","lavfi","-i","color=blue:s=160x90:r=24:d=1",
                "-filter_complex","[0:v][1:v]concat=n=2:v=1:a=0","-c:v","libx264",root/"source.mp4"],root)
            asset=Media("source.mp4",(root/"source.mp4").read_bytes())
            out,_=build([Scene("trim","The blue section stays visible.",asset,"Fill frame",1.1,1.5)],
                        root,"Square (1:1)","Off")
            data=ff(["-ss","0.25","-i",out/"video.mp4","-vf","crop=2:2:10:10",
                     "-frames:v",1,"-f","rawvideo","-pix_fmt","rgb24","pipe:1"],root)
            self.assertGreater(data[2],150)  # A corner is blue, not black pillarbox/pad.
            self.assertLess(data[0],50)


@skipUnless(os.name=="nt","Windows creator UI")
class CreatorEditingAppTest(TestCase):
    def test_edited_options_reach_renderer_and_invalidate_download(self):
        from streamlit.testing.v1 import AppTest
        app_path=Path(__file__).resolve().parents[1]/"src"/"app.py"
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{"EZPROP_LOCAL":"1","EZPROP_SERVER":"1",
                "EZPROP_STORAGE":tmp,"EZPROP_SHORTS_RESEARCH":"0"}),patch("workspace.DATA",Path(tmp)/"projects"):
            app=AppTest.from_file(str(app_path))
            app.session_state["page"]="Create video"
            app.run()
            app.button(key="create-example").click().run()
            scene=app.session_state["create-scenes"][1]
            entrance=app.selectbox(key=f"create-transition-{scene}")
            self.assertEqual(entrance.options[0],"None")
            self.assertEqual(entrance.value,"Cut")
            app.selectbox(key=f"create-transition-{scene}").select("Crossfade").run()
            app.selectbox(key="create-caption-font").select("Georgia").run()
            app.slider(key="create-caption-size").set_value(48).run()
            app.color_picker(key="create-caption-color").set_value("#FFE033").run()
            def fake(scenes,root,*args,**kwargs):
                output=root/("preview-"+str(kwargs.get("resolution")))
                output.mkdir()
                (output/"video.mp4").write_bytes(b"fixture")
                return output,12.
            with patch("video_creator_panel.build",side_effect=fake) as render:
                app.button(key="create-render").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(render.call_args.args[0][1].transition,"Crossfade")
                self.assertEqual(render.call_args.kwargs["style"],CaptionStyle("Georgia",48,"#FFE033"))
                self.assertEqual(len(app.get("download_button")),1)
                app.selectbox(key="create-resolution").select("1080p | 1080 × 1920").run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.get("download_button")),0)
                app.button(key="create-render").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(render.call_args.kwargs["resolution"],"1080 × 1920")
                app.slider(key="create-caption-size").set_value(50).run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.get("download_button")),0)

@skipUnless(os.name=="nt", "Windows Create video workspace")
class CreatorWorkspaceTest(unittest.TestCase):
    def test_studio_groups_controls_and_scene_edits_survive_tab_changes(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
            "EZPROP_LOCAL":"1", "EZPROP_SERVER":"1", "EZPROP_STORAGE":d, "EZPROP_SHORTS_RESEARCH":"0"
        }), patch("workspace.DATA", Path(d)/"projects"):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"src"/"app.py"),
                                  default_timeout=10)
            app.session_state["page"]="Create video"
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual([tab.label for tab in app.tabs], ["Scenes", "Audio", "Voice & captions", "Export settings"])
            self.assertTrue(any("No preview yet" in item.proto.body for item in app.get("html")))
            keys=app.session_state["create-scenes"]
            first=keys[0]
            app.text_input(key=f"create-title-{first}").set_value("Keep this scene").run()
            app.selectbox(key="create-aspect").select("Square (1:1)").run()
            self.assertEqual(app.text_input(key=f"create-title-{first}").value, "Keep this scene")
            app.button(key="create-add").click().run()
            self.assertEqual(len(app.session_state["create-scenes"]),3)
            self.assertEqual(app.text_input(key=f"create-title-{first}").value, "Keep this scene")


class CreatorLocalStorageTest(TestCase):
    def test_image_music_and_voice_render_in_local_session_and_are_cleaned_up(self):
        if not all(shutil.which(os.getenv(t.upper(), t)) for t in ("ffmpeg", "ffprobe")):
            self.skipTest("FFmpeg required")
        import wave
        from PIL import Image
        from video_creator import new_creator_workspace
        image = io.BytesIO()
        Image.new("RGB", (40, 40), "navy").save(image, format="PNG")
        audio = io.BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            wav.writeframes(b"\x00\x00" * 24000)
        sound = audio.getvalue()
        with tempfile.TemporaryDirectory() as local, patch.dict(os.environ, {"LOCALAPPDATA": local}):
            with new_creator_workspace() as work:
                root = Path(work)
                self.assertEqual(root.parent, Path(local) / "EZProp" / "CreatorScratch")
                preview, _ = build([Scene("Test", "", Media("local.png", image.getvalue()), hold=1.2)],
                                   root, caption_mode="Off", music=Media("local-music.wav", sound),
                                   imported_voice=Media("local-voice.wav", sound))
                self.assertTrue(preview.is_relative_to(root))
                self.assertTrue((preview / "video.mp4").is_file())
                self.assertEqual((preview / "audio-0.wav").read_bytes(), sound)
                self.assertEqual((preview / "voice.wav").read_bytes(), sound)
                with Image.open(next(root.glob("scenes/*/visual.png"))) as saved_visual:
                    self.assertEqual(saved_visual.getpixel((0, 0)), (0, 0, 128))
            self.assertFalse(root.exists())
