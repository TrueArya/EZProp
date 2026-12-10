import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
import research_patterns as r


def make_row(i, creator, views, speech, platform="YouTube Shorts", age=3):
    return dict(id=str(i),platform=platform,creator=creator,age=age,views=views,
                facts={"early_speech":speech})


class TestComparisons(TestCase):
    def sample(self):
        samples = []
        for c in range(3):
            for i in range(40):
                high = i >= 20
                present = i < (7 if c == 0 else 6) if not high else i-20 < 14
                samples.append(make_row(f"{c}-{i}", f"Creator {c}", i, present))
        return samples

    def test_expected_counts_and_no_personal_fields(self):
        rows = r.compare(self.sample(),shared=True)
        self.assertEqual(rows,[("early_speech",42,60,19,60,3)])
        raw = r.pack(rows)
        self.assertNotIn(b"Creator",raw)
        self.assertEqual(r.unpack(raw),[["early_speech",42,60,19,60,3]])

    def test_suppresses_sparse_or_tied_samples(self):
        rows = self.sample()
        self.assertFalse(r.compare(rows[:40],shared=True))
        self.assertFalse(r.compare([dict(row,views=10) for row in rows]))
        self.assertFalse(r.compare([dict(row,facts={"early_speech":None}) for row in rows]))
        self.assertFalse(r.compare([dict(row,creator=row["id"]) for row in rows]))

    def test_matches_by_platform_creator_and_age(self):
        a = self.sample()
        for key, split in (("platform",lambda x:"A" if x<20 else "B"),
                           ("age",lambda x:2 if x<20 else 3),
                           ("creator",lambda x:"A" if x<20 else "B")):
            rows = [dict(row, **{key:split(row["views"])}) for row in a]
            self.assertNotEqual(r.compare(rows,shared=True), [("early_speech",42,60,19,60,3)])
        self.assertEqual(r.compare(a+a,shared=True),r.compare(a,shared=True))

    def test_sound_is_not_speech_and_old_metadata_is_excluded(self):
        self.assertIsNone(r.media_facts(dict(seconds=10, audio="audible", first_sound=0))["early_speech"])
        self.assertIs(r.media_facts(dict(seconds=10, audio="no track"))["early_speech"],False)
        self.assertIs(r.media_facts(dict(seconds=10, first_speech=0.2))["early_speech"],True)
        self.assertFalse(list(r.metadata_rows([dict(id="a",published=0,observed_at=14*86400)])))

    def test_local_media_save_and_validation(self):
        raw=b"filename,platform,creator,age_days,views\nclip.mp4,PeerTube,Example,4,120\n"
        info=r.read_manifest(raw)
        with tempfile.TemporaryDirectory() as d, patch.object(r,"_path",return_value=Path(d)/"study.sqlite3"):
            self.assertEqual(r.save_pairs({"clip.mp4":b"a"}, info, make_measure=lambda *a,**k:
                dict(seconds=10,first_speech=.25)),1)
            self.assertIs(r.media_rows()[0]["facts"]["early_speech"],True)
            self.assertRaises(ValueError, r.save_pairs, {"wrong.mp4":b"a"}, info)
        self.assertRaises(ValueError, r.read_manifest, raw.replace(b"clip.mp4", b"../clip.mp4"))

    def test_reader_format_rejects_small_groups_and_extra_fields(self):
        for value in ({"v":1,"rows":[["early_speech",2,5,1,5,3]]},
                      {"v":1,"rows":[["early_speech",2,30,1,30,3]],"source":"raw"},
                      {"v":1,"rows":[["early_speech",2,30,1,30,2]]},
                      {"v":True,"rows":[["early_speech",2,30,1,30,3]]},
                      {"v":1,"rows":[["early_speech",2,30,1,30,3]]*2}):
            self.assertRaises(ValueError,r.unpack,json.dumps(value).encode())

    def test_screen_shows_denom_and_no_false_viral_claim(self):
        from streamlit.testing.v1 import AppTest
        raw = 'from research_patterns_panel import show; show([("early_speech",42,60,19,60,3)])'
        app=AppTest.from_string(raw).run()
        self.assertFalse(app.exception)
        self.assertIn("42 of 60 higher-view clips vs. 19 of 60 lower-view",app.markdown[0].value)
