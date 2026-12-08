import io
import json
import os
from array import array
from pathlib import Path
import shutil
import tempfile
from unittest import TestCase, skipUnless
from unittest.mock import patch

from creator_import_tracks import combine_cues, offset_cues, read_srt
from creator_stock import _parse
from creator_timeline import track_data
from video_creator import Media, Scene, build, ff

SRT=b"1\r\n00:00:00,250 --> 00:00:00,750\r\n<b>Imported &amp; timed</b>\r\n"


class CreatorSafeguardTests(TestCase):
    def test_srt_offset_and_overlap_do_not_shift_generated_cues(self):
        cues=read_srt(b"\xef\xbb\xbf"+SRT)
        self.assertEqual(cues,[(.25,.75,"Imported & timed")])
        self.assertEqual(offset_cues(cues,1.,1.5),[(1.25,1.5,"Imported & timed")])
        result=combine_cues([(1.,2.,"Generated")],offset_cues(cues,1.,2.))
        self.assertEqual(result,[(1.,1.25,"Generated"),(1.25,1.75,"Generated / Imported & timed"),
                                 (1.75,2.,"Generated")])
        for data in (b"\xff",b"1\ninvalid\nhi",b"1\n00:00:02,000 --> 00:00:01,000\nhi"):
            with self.assertRaises(ValueError):
                read_srt(data)

    def test_imported_offsets_do_not_follow_reordered_scenes(self):
        a=("One","Narration",None,"Fit inside",0,0,"Cut",2.)
        b=("Two","",None,"Fit inside",0,0,"Cut",2.)
        saved={"a":(("Narration",2.),2.,[(.1,1.1,"Narration")]),"b":(("",2.),2.,[])}
        options=dict(captions="Burned in",music=False,music_start=0,music_end=0,credits_seconds=8,
                     imports={"voice":(1.,2.),"captions":(1.5,.75)})
        first=track_data(["a","b"],[a,b],saved,**options)
        second=track_data(["b","a"],[b,a],saved,**options)
        self.assertEqual(first["imports"],second["imports"])
        self.assertEqual(first["scenes"][0]["start"],0.)
        self.assertEqual(second["scenes"][1]["start"],2.)
        self.assertEqual(second["credits"],[4.,12.])

    def test_cuts_keep_repeated_scenes_in_order_and_append_credit_once(self):
        if not shutil.which(os.getenv("FFMPEG","ffmpeg")):
            self.skipTest("Local media tools required")
        from PIL import Image
        def image(color,credit=""):
            data=io.BytesIO()
            Image.new("RGB",(160,90),color).save(data,format="PNG")
            return Media("fixture.png",data.getvalue(),credit)
        repeated=Scene("First and third","",image((200,10,10),
                       "Fixture - Test artist\nCC0 1.0\nSource: https://example.org/fixture"),
                       "Fill frame",hold=.5)
        middle=Scene("Middle","",image((10,200,10)),"Fill frame",hold=.5)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            result,duration=build([repeated,middle,repeated],root,"Square (1:1)","Off",end_credits=True)
            self.assertEqual(duration,9.5)
            timeline=json.loads((result/"timeline.json").read_text())
            self.assertEqual([scene["seconds"] for scene in timeline],[.5,.5,.5])
            manifest=(result/"scenes.txt").read_text().splitlines()
            self.assertEqual(manifest[0],manifest[2])
            self.assertNotEqual(manifest[0],manifest[1])
            self.assertEqual(manifest[3:],["file 'credit-1/scene.mp4'"])
            def pixel(time):
                return ff(["-ss",time,"-i",result/"video.mp4","-vf","crop=2:2:4:4",
                           "-frames:v",1,"-f","rawvideo","-pix_fmt","rgb24","pipe:1"],root)[:3]
            first,second,third,card=[pixel(t) for t in (.2,.7,1.2,2.)]
            self.assertGreater(first[0],150)
            self.assertGreater(second[1],150)
            self.assertEqual(first,third)
            self.assertLess(card[0],40)

    def test_end_card_credits_and_positioned_imports_survive_real_export(self):
        if not all(shutil.which(os.getenv(t.upper(),t)) for t in ("ffmpeg","ffprobe")):
            self.skipTest("Local media tools required")
        from PIL import Image
        from pipeline import probe
        from test_creator_stock import page
        fixture=page("CC BY 4.0","cc-by-4.0","https://creativecommons.org/licenses/by/4.0/")
        fixture["imageinfo"][0]["extmetadata"]["CopyrightNotice"]={"value":"<b>Test copyright notice</b>"}
        stock=_parse(fixture,"Images")
        pic=io.BytesIO()
        Image.new("RGB",(160,90),(201,12,16)).save(pic,format="PNG")
        asset=Media("commons.png",pic.getvalue(),stock.credit(),True)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            ff(["-f","lavfi","-i","sine=frequency=330:duration=1.2","voice.wav"],root)
            voice=Media("voice.wav",(root/"voice.wav").read_bytes())
            scenes=[Scene("Source","",asset,"Fill frame",hold=1.5),Scene("Again","",asset,transition="Crossfade",hold=1.5)]
            output,duration=build(scenes,root,"Square (1:1)","Separate SRT",imported_voice=voice,
                                  imported_captions=SRT,voice_start=1.1,captions_start=1.,end_credits=True)
            self.assertEqual(duration,11.)
            credits=(output/"credits.txt").read_text(encoding="utf-8")
            self.assertEqual(credits.count("Source:"),1)
            for field in ("Test Author","creativecommons.org/licenses/by/4.0/","Test copyright notice","cropped to fill frame","transition added"):
                self.assertIn(field,credits)
            self.assertIn("00:00:01,250 --> 00:00:01,750",(output/"video.srt").read_text())
            data=probe(output/"video.mp4")
            tags=data["format"]["tags"]
            self.assertIn("Test copyright notice",tags["comment"])
            video=next(s for s in data["streams"] if s["codec_type"]=="video")
            self.assertEqual(int(video["nb_frames"]),264)
            pixel=ff(["-ss","4","-i",output/"video.mp4","-vf","crop=2:2:6:6",
                      "-frames:v",1,"-f","rawvideo","-pix_fmt","rgb24","pipe:1"],root)
            self.assertLess(pixel[0],40)  # End card, not red story footage.
            audio=array("h",ff(["-i",output/"video.mp4","-map","0:a","-ar","24000","-ac","1","-f","s16le","pipe:1"],root))
            self.assertLess(max(map(abs,audio[2400:22000])),10)
            self.assertGreater(max(map(abs,audio[31000:37000])),500)
            self.assertLess(max(map(abs,audio[80000:90000])),10)
            plain,duration=build([Scene("No visual credit","",hold=1.)],root,end_credits=True)
            self.assertEqual(duration,1.)
            self.assertFalse((plain/"credits.txt").exists())

    @skipUnless(os.name=="nt","Windows creator preview")
    def test_import_controls_forward_offsets_and_invalidate_preview(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"EZPROP_LOCAL":"1","EZPROP_SERVER":"1",
                "EZPROP_STORAGE":d,"EZPROP_SHORTS_RESEARCH":"0"}),patch("workspace.DATA",Path(d)/"projects"):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"src"/"app.py"),default_timeout=12)
            app.session_state["page"]="Create video"
            app.run()
            app.button(key="create-example").click().run()
            app.file_uploader(key="create-local-srt").upload("caption.srt",SRT).run()
            app.file_uploader(key="create-local-voice").upload("voice.wav",b"fixture").run()
            app.number_input(key="create-voice-start").set_value(1.5).run()
            app.number_input(key="create-captions-start").set_value(2.).run()
            def render(scenes,root,*args,**kwargs):
                folder=root/"fake-preview"
                folder.mkdir()
                (folder/"video.mp4").write_bytes(b"fixture")
                return folder,10.
            with patch("video_creator_panel.build",side_effect=render) as mocked:
                app.button(key="create-render").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(mocked.call_args.kwargs["voice_start"],1.5)
                self.assertEqual(mocked.call_args.kwargs["captions_start"],2.)
                self.assertEqual(mocked.call_args.kwargs["imported_captions"],SRT)
                self.assertEqual(len(app.get("download_button")),1)
                app.session_state["create-import-move"]=("voice",.75)
                app.run()
                self.assertEqual(app.number_input(key="create-voice-start").value,.75)
                self.assertEqual(app.number_input(key="create-captions-start").value,2.)
                self.assertFalse(app.exception)
                self.assertEqual(len(app.get("download_button")),0)



    @skipUnless(os.name=="nt","Windows creator preview")
    def test_disabled_captions_do_not_block_render_but_enabling_validates(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"EZPROP_LOCAL":"1","EZPROP_SERVER":"1",
                "EZPROP_STORAGE":d,"EZPROP_SHORTS_RESEARCH":"0"}),patch("workspace.DATA",Path(d)/"projects"):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"src"/"app.py"),default_timeout=12)
            app.session_state["page"]="Create video"
            app.run()
            app.button(key="create-example").click().run()
            app.file_uploader(key="create-local-srt").upload("bad.srt",b"not an SRT").run()
            self.assertTrue(app.button(key="create-render").disabled)
            app.selectbox(key="create-captions").select("Off").run()
            self.assertFalse(app.button(key="create-render").disabled)
            self.assertFalse(app.error)
            app.selectbox(key="create-captions").select("Separate SRT").run()
            self.assertTrue(app.button(key="create-render").disabled)
            self.assertTrue(app.error)
