"""Create video exits, bounded audio search, and local voice captions."""
import io
import json
import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from creator_editing import EXIT_TRANSITIONS, TRANSITIONS, transition_graph
from creator_stock import _parse, fetch_asset, search
from video_creator import FPS, Media, Scene, build, ff


def wave_bytes():
    b=io.BytesIO()
    with wave.open(b,"wb") as wav:
        wav.setparams((1,2,24000,0,"NONE","not compressed"))
        wav.writeframes(b"\0\0"*24000)
    return b.getvalue()


def commons_fixture():
    return {"title":"File:Wind.wav","imageinfo":[{"mime":"audio/wav","mediatype":"AUDIO","size":48044,
             "url":"https://upload.wikimedia.org/wikipedia/commons/a/ab/Wind.wav","extmetadata":{
                 "LicenseShortName":{"value":"CC BY 4.0"},"Artist":{"value":"A. Writer"},
                 "LicenseUrl":{"value":"https://creativecommons.org/licenses/by/4.0/"}}}]}


class CreatorAudioTest(unittest.TestCase):
    def test_commons_audio_is_bounded_and_keeps_credit(self):
        page=commons_fixture()
        with patch("creator_stock._read",return_value=json.dumps({"query":{"pages":[page]}}).encode()) as api:
            item,=search("wind","Audio")
            self.assertIn("filetype%3Aaudio",api.call_args.args[0])
        with patch("creator_stock._read",return_value=wave_bytes()) as fetch:
            media=fetch_asset(item,kind="music")
            self.assertEqual(fetch.call_args.args[1],10*1024*1024)
            self.assertTrue(media.credit_required)
            self.assertIn("A. Writer",media.credit)
        self.assertIsNone(_parse(page,"Videos"))
        page["imageinfo"][0]["extmetadata"]["LicenseUrl"]["value"]="https://creativecommons.org/licenses/by-sa/4.0/"
        self.assertIsNone(_parse(page,"Audio"))
        page["imageinfo"][0]["size"]=50_000_000
        self.assertIsNone(_parse(page,"Audio"))

    def test_all_effects_can_compile_at_exit_and_end(self):
        self.assertEqual(EXIT_TRANSITIONS[1:],tuple(TRANSITIONS))
        for effect,name in TRANSITIONS.items():
            with self.subTest(effect=effect):
                self.assertTrue(effect=="Cut" or f"transition={name}" in ";".join(
                    transition_graph([24,24],["Cut",effect],500,FPS,final=effect)[0]))
        with self.assertRaises(ValueError):
            Scene("bad","",exit_transition="unknown")

    @unittest.skipUnless(shutil.which(os.getenv("FFMPEG","ffmpeg")),"FFmpeg required")
    def test_real_render_exits_credit_cards_and_aligned_auto_captions(self):
        from PIL import Image
        from pipeline import probe
        picture=io.BytesIO()
        Image.new("RGB",(80,80),"red").save(picture,format="PNG")
        visual=Media("visual.png",picture.getvalue())
        wave=wave_bytes()
        music=Media("commons.wav",wave,"Wind - A. Writer\nCC BY 4.0",True)
        scenes=[Scene("One","",visual,hold=1,exit_transition="Wipe right"),
                Scene("Two","",visual,hold=1,transition="Slide left",exit_transition="Slide down")]
        signature=[]
        def transcribe(raw):
            signature.append(len(raw))
            return [(.1,.4,"Local captions"),(.41,.65,"follow voice")]
        with tempfile.TemporaryDirectory() as path:
            root=Path(path)
            folder,duration=build(scenes,root,"Square (1:1)","Separate SRT",music,
                                  imported_voice=Media("voice.wav",wave),voice_start=.5,auto_voice_captions=True,
                                  voice_transcriber=transcribe,music_fade=True,end_credits=True)
            movie=folder/"video.mp4"
            self.assertEqual(signature,[64000])
            self.assertEqual(duration,10)
            nb=next(s for s in probe(movie)["streams"] if s["codec_type"]=="video")["nb_frames"]
            self.assertEqual(int(nb),round(duration*FPS))
            self.assertIn("00:00:00,600 --> 00:00:01,150", (folder/"video.srt").read_text())
            self.assertIn("Wind - A. Writer",(folder/"credits.txt").read_text())
            sample=ff(["-i",movie,"-frames:v",1,"-vf",r"select=eq(n\,47),crop=2:2:350:350",
                       "-f","rawvideo","-pix_fmt","rgb24","pipe:1"],root)
            self.assertEqual(len(sample),12)
            self.assertLess(max(sample),24)
            ff(["-xerror","-i",movie,"-f","null","-"],root)

    @unittest.skipUnless(shutil.which(os.getenv("FFMPEG", "ffmpeg")), "FFmpeg required")
    def test_export_credit_heading_matches_media_type(self):
        from PIL import Image
        from video_creator import AudioTrack

        picture = io.BytesIO()
        Image.new("RGB", (16, 16)).save(picture, format="PNG")
        visual = Media("image.png", picture.getvalue(), "Image creator", True)
        audio = Media("music.wav", wave_bytes(), "Audio creator", True)
        for case, scene, options, heading, expected in (
            ("extra lane", Scene("Scene", "", hold=.5), {"audio_tracks": [AudioTrack(audio)]},
             "Media credits", ["Audio creator"]),
            ("main lane", Scene("Scene", "", hold=.5), {"music": audio},
             "Media credits", ["Audio creator"]),
            ("both kinds", Scene("Scene", "", visual, hold=.5), {"audio_tracks": [AudioTrack(audio)]},
             "Media credits", ["Image creator", "Audio creator"]),
            ("visual only", Scene("Scene", "", visual, hold=.5), {},
             "Visual credits", ["Image creator"]),
        ):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                folder, _ = build([scene], Path(tmp), caption_mode="Off", **options)
                credits = (folder / "credits.txt").read_text(encoding="utf-8")
                self.assertEqual(credits.splitlines()[0], heading)
                for creator in expected:
                    self.assertIn(creator, credits)

    def test_audio_widget_mounts_and_uses_license_checked_results(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
            "EZPROP_LOCAL":"1","EZPROP_SERVER":"1","EZPROP_STORAGE":d,"EZPROP_SHORTS_RESEARCH":"0"
        }),patch("workspace.DATA",Path(d)/"projects"):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"src"/"app.py"))
            app.session_state["page"]="Create video"
            app.run()
            self.assertEqual([t.label for t in app.tabs],["Scenes","Audio","Voice & captions","Export settings"])
            self.assertEqual(len(app.get("audio_input")),1)
            self.assertTrue(any("creator-fx-grid" in item.proto.body for item in app.get("html")))
            item=_parse(commons_fixture(),"Audio")
            with patch("video_creator_panel.search",return_value=[item]) as found:
                app.text_input(key="create-audio-query").set_value("wind")
                next(b for b in app.button if b.label=="Find music and sounds").click().run()
                found.assert_called_once_with("wind","Audio")
            with patch("video_creator_panel.fetch_asset",return_value=Media("commons.wav",wave_bytes(),item.credit(),True)):
                app.button(key="create-use-audio").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.radio(key="create-audio-choice").value,"Commons")
            self.assertTrue(app.session_state["create-stock-audio"].credit_required)
