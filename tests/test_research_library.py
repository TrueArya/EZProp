import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import research_library as r

NOW = int(datetime(2026,12,8,12,tzinfo=timezone.utc).timestamp())


def clip(i, platform="YouTube Shorts", **changes):
    return {"id":f"example-{i}", "platform":platform, "channel":"PRIVATE CHANNEL",
            "published":NOW-400, "observed_at":NOW, "duration_seconds":31,
            "views":735, "tags":["PRIVATE TAG"], "transcript":"PRIVATE TEXT", **changes}


class ResearchLibraryTest(unittest.TestCase):
    def test_roundtrip_excludes_identifiers_and_local_data(self):
        with TemporaryDirectory() as tmp:
            db=Path(tmp)/"library.sqlite3"
            r.archive_posts([clip(1),clip(2,source="local_import"),clip(3,source="twitch_api"),
                             clip(4,"Instagram Reels")],NOW,path=db)
            packed=r.encode(r.local_rows(NOW,path=db))
            self.assertNotIn(b"PRIVATE",packed)
            self.assertNotIn(b"example-1",packed)
            self.assertNotIn(b"735",packed)
            rows=r.read_bundle(packed,NOW)
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0][-2:],(30,2))

    def test_merging_two_users_deduplicates_and_prefers_newer_day(self):
        older=r.public_row(clip(1,observed_at=NOW-86400,published=NOW-86401),r.today(NOW))
        newer=r.public_row(clip(1,views=20_000),r.today(NOW))
        other=r.public_row(clip(2,"PeerTube"),r.today(NOW))
        bundle=r.read_bundle(r.encode(r.merge_rows([older],[newer,other],now=NOW)),NOW)
        self.assertEqual(len(bundle),2)
        self.assertIn(newer,bundle)
        self.assertNotIn(older,bundle)
        self.assertEqual(r.merge_rows(bundle,now=NOW+181*86400),())

    def test_rejects_private_fields_and_future_or_malformed_rows(self):
        row=r.public_row(clip(1),r.today(NOW))
        for invalid in (json.dumps({"version":1,"rows":[row],"email":"example@invalid"}).encode(),
                        r.encode([(*row,"title")]), r.encode([("Rumble",*row[1:])]),
                        r.encode([(row[0], row[1], row[2], row[3]+1, *row[4:])])):
            with self.assertRaises(ValueError):
                r.read_bundle(invalid,NOW)

    def test_background_scan_archives_only_when_enabled(self):
        from clip_research import quota_cycle
        from threading import Event
        with TemporaryDirectory() as tmp:
            base=Path(tmp)
            db=base/"public-research.sqlite3"
            path=base/"shorts.json"
            providers=(lambda now:[clip(1,"PeerTube")],)
            with patch("research_library.enabled",return_value=False):
                quota_cycle(path,Event(),NOW,sources=providers,youtube=lambda *_: [])
                self.assertFalse(db.exists())
            with patch("research_library.enabled",return_value=True):
                quota_cycle(path,Event(),NOW+13*3600,sources=providers,youtube=lambda *_: [])
                self.assertEqual(len(r.local_rows(NOW+13*3600,path=db)),1)

    def test_starter_requires_fresh_samples_across_platforms_and_opt_in(self):
        from picker_learning import profile_for
        rows=[r.public_row(clip(i,platform,duration_seconds=seconds),r.today(NOW))
              for platform,seconds in (("YouTube Shorts",30),("PeerTube",50)) for i in range(25)]
        self.assertEqual(r.starter_hint(rows,NOW),(40,50))
        self.assertEqual(r.starter_hint(rows[:25],NOW),(None,0))
        self.assertEqual(r.starter_hint(rows,NOW+31*86400),(None,0))
        with TemporaryDirectory() as tmp, patch("workspace.local_mode",return_value=True), \
                patch("social_suggestions.local_cache",return_value={"posts":[]}), \
                patch("research_library.shared_rows",return_value=rows) as shared, \
                patch("picker_learning.time.time",return_value=NOW):
            projects=Path(tmp)/"projects"
            self.assertIsNone(profile_for(projects,24).public_seconds)
            shared.assert_not_called()
            (projects.parent/"settings.json").write_text('{"research_library_enabled":true}',encoding="utf-8")
            profile=profile_for(projects,24)
            self.assertEqual(profile.public_seconds,40)
            self.assertTrue(profile.shared_reference)
