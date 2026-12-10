import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import research_brain as b
from research_curator_review import Curator
from research_library import public_row, today

A="ezprop-contribution-"+"a"*32+".json"
B="ezprop-contribution-"+"b"*32+".json"


class BrainTest(TestCase):
    def data(self):
        day=today()
        return [dict(id=f"YouTube:sample-{c}-{i}", platform="YouTube Shorts", channel=f"Creator {c}",
                     published=(day-3)*86400, observed_at=day*86400, duration_seconds=25 if i>=10 else 50,
                     has_description=True, tags=["tag"] if i>=10 else [], views=1000 if i>=10 else 2)
                for c in range(6) for i in range(20)]

    def test_two_contributors_merge_and_duplicate_clips_do_not_inflate_counts(self):
        data=self.data()
        with TemporaryDirectory() as folder:
            c=Curator("https://research.test.workers.dev","a"*64,folder)
            for name, posts in ((A,data[:80]),(B,data[40:])):
                raw=b.build_submission(tuple(public_row(p,today()) for p in posts),posts)
                self.assertNotIn(b"Creator",raw)
                self.assertNotIn(b"sample-",raw)
                with patch.object(c,"get", return_value=raw):
                    preview=c.preview(name)
                    self.assertTrue(preview.valid)
                    c.decide(name,preview.digest,["YouTube Shorts"])
            n,rows=b.unpack(c.learning_metadata())
            self.assertEqual(n,120)
            self.assertIn(["tag",60,60,0,60,6],rows)
            self.assertGreater(b.strong(rows)["short"],0)
            self.assertNotIn("early_speech",b.strong(rows))
            self.assertFalse(b.strong([["short",42,60,19,60,3]]))
            payload=c.learning_metadata()
            with patch.object(c,"http",side_effect=[b.pack(0,[]),b"",payload]) as send:
                self.assertEqual(c.publish_learning("b"*64,payload),120)
                self.assertEqual(send.call_args_list[1].kwargs["payload"],payload)
                self.assertNotIn(b"Creator",payload)
            self.assertEqual(c.totals(),(120,120))

    def test_audio_requires_a_matched_authorized_public_clip(self):
        p=self.data()[0]
        row=public_row(p,today())
        m=dict(platform=p["platform"],creator=p["channel"],public_id="sample-0-0",
               age=3,views=p["views"],facts={"early_speech":True})
        _,signals=b.decode_submission(b.build_submission([row],[p],media=[m]))
        self.assertTrue(signals[0][-1]&(1<<b.FIELDS.index("early_speech")))
        _,other=b.decode_submission(b.build_submission([row],[p],media=[dict(m,views=99)]))
        self.assertFalse(other[0][-2]&(1<<b.FIELDS.index("early_speech")))

    def test_brain_rejects_extra_private_fields_and_bad_counts(self):
        with self.assertRaises(ValueError):
            b.unpack(b'{"v":3,"n":0,"rows":[],"creator":"not allowed"}')
        with self.assertRaises(ValueError):
            b.pack(50,[["tag",42,60,19,60,3]])
        posts=self.data()[:1]
        raw=json.loads(b.build_submission([public_row(posts[0],today())],posts))
        raw["signals"][0][1]="3"*32
        with self.assertRaises(ValueError):
            b.decode_submission(json.dumps(raw).encode())
