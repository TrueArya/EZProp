from unittest import TestCase
from research_counts import approved_count, decode, decode_cloud, encode, label_counts, study_counts

class ResearchCountsTest(TestCase):
    def test_count_once_and_never_put_fingerprints_on_wire(self):
        a=("YouTube Shorts", "a"*32, 5, 6, 25, 3)
        b=("PeerTube", "b"*32, 5, 6, 45, None)
        rows=[a, a, b]
        self.assertEqual(label_counts(rows),[("30 sec or less",1),("31–60 sec",1),("View count available",1)])
        self.assertEqual(encode(approved_count(rows)),b'{"v":2,"n":2}')
        self.assertEqual(decode(encode(100000)),100000)

    def test_no_personal_totals_in_shared_metadata(self):
        for raw in (b'{"v":2,"n":1,"jane":1}',b'{"v":2,"n":true}',
                    b'{"v":2,"n":100001}',b'{"version":1,"rows":[1]}'):
            with self.assertRaises(ValueError):
                decode_cloud(raw)
        self.assertEqual(decode_cloud(b'{"version":1,"rows":[]}'),0)

    def test_editing_patterns_use_observations_not_titles(self):
        rows=[{"seconds":5,"first_cut":2,"first_sound":0.3,"speech":"Opening question"},
              {"seconds":2,"first_cut":1,"first_sound":None,"speech":"Speech not checked"}]
        self.assertEqual(study_counts(rows), [("Cut in first 3 sec",1),("Sound in first sec",1),("Opening question",1)])
