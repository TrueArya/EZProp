import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pipeline import clip_file, read_json, write_json
from publishing import read_review, save_review
from trash_retention import MARKER, OPTION, RETENTION_SECONDS, sweep
from workspace import database
from jobs import enqueue, restore_source, trash_source


class TrashRetentionTest(TestCase):
    def test_only_explicitly_enabled_expired_trash_is_removed(self):
        now = 2_000_000_000
        with TemporaryDirectory() as d:
            base = Path(d).resolve()
            root = base / "projects"
            settings = base / "settings.json"
            root.mkdir()
            project = root / ("a"*64)
            project.mkdir()
            (project/"source.mp4").write_bytes(b"keep source")
            for clip_id, decision, days in ((1,"Trash",16), (2,"Trash",3), (3,"Approved",99), (4,"Trash",0)):
                clip_file(project,clip_id).write_bytes(b"clip")
                save_review(project,clip_id,decision,"copy")
                review = read_review(project)
                item = review["clips"][str(clip_id)]
                item.pop("trashed_at", None)
                if days:
                    item["trashed_at"] = now-days*86400
                write_json(project/"review.json",review)
            trash = base/"trash"
            trash.mkdir()
            old = trash/("b"*64+"-"+"0"*16)
            old.mkdir()
            write_json(old/"source.json",{})
            write_json(old/MARKER,now-RETENTION_SECONDS)
            legacy = trash/("c"*64+"-"+"0"*16)
            legacy.mkdir()
            write_json(legacy/"source.json",{})
            with patch.dict(os.environ,{"EZPROP_LOCAL":"1","EZPROP_STORAGE":str(base/"private")}), patch("workspace.DATA",root):
                self.assertEqual(sweep(now=now),(0,0))
                write_json(settings,{OPTION:True})
                job = enqueue("local","link","Test",{})
                self.assertEqual(sweep(now=now),(0,0))
                with database() as db:
                    db.execute("UPDATE jobs SET state='complete' WHERE id=?",(job,))
                self.assertEqual(sweep(now=now),(1,1))
                self.assertFalse(old.exists())
                self.assertEqual(read_json(legacy/MARKER),now)
                self.assertTrue((project/"source.mp4").exists())
                self.assertFalse(clip_file(project,1).exists())
                self.assertEqual(read_review(project)["clips"]["1"],{"decision":"Purged"})
                self.assertEqual(read_review(project)["clips"]["4"]["trashed_at"],now)
                self.assertTrue(all(clip_file(project,i).exists() for i in (2,3,4)))

    def test_new_trash_and_restore_reset_retention_clock(self):
        with TemporaryDirectory() as d:
            base=Path(d).resolve()
            project=base/"projects"/("a"*64)
            project.mkdir(parents=True)
            write_json(project/"source.json",{})
            with patch.dict(os.environ,{"EZPROP_LOCAL":"1","EZPROP_STORAGE":str(base/"private")}), patch("workspace.DATA",project.parent):
                trash_source("local",project.name)
                dropped,=list((base/"trash").iterdir())
                self.assertGreater(read_json(dropped/MARKER),0)
                restore_source("local",dropped.name)
                self.assertFalse((project/MARKER).exists())
                with patch("publishing.time.time",return_value=500):
                    save_review(project,1,"Trash","copy")
                save_review(project,1,"Rejected","copy")
                self.assertNotIn("trashed_at",read_review(project)["clips"]["1"])
