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

    def test_auto_share_requires_separate_opt_in_and_only_sends_new_eligible_rows(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            inbox = base / "incoming"
            inbox.mkdir()
            other = base / "other"
            other.mkdir()
            projects = base / "projects"
            settings = base / "settings.json"
            settings.write_text('{"research_library_enabled":true}', encoding="utf-8")
            with (patch("workspace.local_mode", return_value=True),
                  patch("research_library.archive_path", return_value=base / "archive.sqlite3"),
                  patch.dict(r.os.environ, {"EZPROP_RESEARCH_CONTRIBUTIONS_DIR": str(inbox)})):
                items = [clip(1, "PeerTube"), clip(2, source="local_import"), clip(3)]
                self.assertEqual(r.submit_new_observations(items, NOW, projects=projects), 0)
                with self.assertRaises(ValueError):
                    r.configure_auto_share(["PeerTube"], projects=projects, destination=str(inbox), now=NOW)
                with self.assertRaises(ValueError):
                    r.configure_auto_share(["PeerTube"], projects=projects, permission=True, destination=str(other), now=NOW)
                r.configure_auto_share(["PeerTube"], projects=projects, permission=True, destination=str(inbox), now=NOW)
                self.assertEqual(r.submit_new_observations(items, NOW-1, projects=projects), 0)
                self.assertEqual(r.submit_new_observations(items, NOW, projects=projects), 1)
                self.assertEqual(r.submit_new_observations(items, NOW, projects=projects), 0)
                file, = inbox.glob("*.json")
                packed = file.read_bytes()
                self.assertNotIn(b"PRIVATE", packed)
                self.assertNotIn(b"example-1", packed)
                row, = r.read_bundle(packed, NOW)
                self.assertEqual(row[0], "PeerTube")
                with patch.dict(r.os.environ, {"EZPROP_RESEARCH_CONTRIBUTIONS_DIR": str(other)}):
                    self.assertEqual(r.submit_new_observations([clip(5, "PeerTube")], NOW, projects=projects), 0)
                    self.assertFalse(list(other.iterdir()))
                r.configure_auto_share(projects=projects)
                self.assertFalse(r.auto_share_settings(projects))
                self.assertEqual(r.submit_new_observations([clip(5, "PeerTube")], NOW, projects=projects), 0)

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

    def test_starter_reads_by_default_independently_of_contributions(self):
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
            profile=profile_for(projects,24)
            self.assertEqual(profile.public_seconds,40)
            self.assertTrue(profile.shared_reference)
            self.assertFalse(r.enabled(projects))
            shared.assert_called_once()
            (projects.parent/"settings.json").write_text(
                '{"read_shared_research":false,"research_library_enabled":true}',encoding="utf-8")
            self.assertTrue(r.enabled(projects))
            self.assertIsNone(profile_for(projects,24).public_seconds)
            shared.assert_called_once()

    def test_shared_inbox_requires_explicit_permission_and_uses_local_rows_only(self):
        with TemporaryDirectory() as tmp:
            base=Path(tmp)
            projects=base/"projects"
            inbox=base/"submissions"
            inbox.mkdir()
            approved=base/"approved"
            approved.mkdir()
            snapshot=approved/"shared.json"
            shared=r.public_row(clip(9,"PeerTube"),r.today(NOW))
            snapshot.write_bytes(r.encode([shared]))
            eligible=r.public_row(clip(1,"PeerTube"),r.today(NOW))
            with patch.dict(r.os.environ, {"EZPROP_RESEARCH_LIBRARY_FILE":str(snapshot),
                                          "EZPROP_RESEARCH_CONTRIBUTIONS_DIR":str(inbox),
                                          "EZPROP_STORAGE":str(base/"private")}), \
                    patch("research_library.time.time", return_value=NOW):
                r.archive_posts([clip(1,"PeerTube"),clip(2,"Dailymotion"),clip(3,"PeerTube",source="local_import")],NOW)
                with self.assertRaises(ValueError):
                    r.save_contribution(["PeerTube"],projects=projects,permission=True)
                (base/"settings.json").write_text('{"research_library_enabled":true}',encoding="utf-8")
                with self.assertRaises(ValueError):
                    r.save_contribution(["PeerTube"],projects=projects)
                self.assertEqual(list(inbox.iterdir()),[])
                target=r.save_contribution(["PeerTube"],projects=projects,permission=True)
                self.assertEqual(target.parent,inbox)
                self.assertEqual(r.load_bundle(target,NOW),(eligible,))
                self.assertEqual(r.load_bundle(snapshot,NOW),(shared,))
                with patch.dict(r.os.environ,{"EZPROP_RESEARCH_CONTRIBUTIONS_DIR":str(base)}):
                    with self.assertRaises(ValueError):
                        r.save_contribution(["PeerTube"],projects=projects,permission=True)
