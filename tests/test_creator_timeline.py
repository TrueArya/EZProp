import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import TestCase

from creator_timeline import preview_timings, track_data, valid_order
from video_creator import Scene, Media, build, ff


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
