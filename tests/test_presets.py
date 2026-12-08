import os
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from clip_presets import change_preset, normalize_settings, read_presets
from pipeline import ClipSettings, ExportSettings, read_json, write_json


APP = Path(__file__).resolve().parents[1] / "src" / "app.py"


def settings():
    return {"clips": asdict(ClipSettings(12, 30, 5)), "export": asdict(ExportSettings()),
            "destinations": ["instagram"]}


class PresetStorageTest(TestCase):
    def test_duplicates_replace_and_delete_leave_other_presets_intact(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "presets.json"
            change_preset(path, "create", "Speaker clips", settings())
            change_preset(path, "create", "Different", settings())
            original = read_presets(path)["speaker clips"]
            self.assertNotIn("destinations", original)
            with self.assertRaisesRegex(ValueError, "already used"):
                change_preset(path, "create", "SPEAKER  CLIPS", settings())
            replacement = settings()
            replacement["clips"]["count"] = 9
            change_preset(path, "replace", "speaker clips", replacement, expected=original)
            current = read_presets(path)["speaker clips"]
            self.assertEqual(current["clips"]["count"], 9)
            self.assertEqual(current["name"], "Speaker clips")
            with self.assertRaisesRegex(ValueError, "changed"):
                change_preset(path, "delete", "Speaker clips", expected=original)
            change_preset(path, "delete", "Speaker clips", expected=current)
            self.assertEqual(set(read_presets(path)), {"different"})

    def test_corrupt_storage_and_invalid_ranges_are_not_overwritten(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "presets.json"
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not been changed"):
                change_preset(path, "create", "New preset", settings())
            self.assertEqual(path.read_text(encoding="utf-8"), "{broken")
        value = settings()
        value["clips"]["maximum"] = value["clips"]["minimum"]
        with self.assertRaises(ValueError):
            normalize_settings(value)


class SourcePresetAppTest(TestCase):
    def test_add_video_preset_workflow_and_defaults_remain_unchanged(self):
        root = Path(self.enterContext(TemporaryDirectory(dir=APP.parent)))
        self.enterContext(patch.dict(os.environ, {
            "EZPROP_LOCAL": "1", "EZPROP_SERVER": "1", "EZPROP_STORAGE": str(root / "storage"),
        }))
        self.enterContext(patch("workspace.DATA", root / "projects"))
        path = root / "settings.json"
        original = settings()
        original["destinations"] = ["youtube"]
        write_json(path, original)
        app = AppTest.from_file(str(APP))
        app.session_state["page"] = "Add Source"
        app.run()

        def widget(kind, label):
            return next(item for item in getattr(app, kind) if item.label == label)

        def click(label):
            widget("button", label).click().run()
            self.assertFalse(app.exception)

        widget("slider", "Target clip count").set_value(7).run()
        widget("toggle", "Burn captions into video").set_value(False).run()
        widget("text_input", "New preset name").input("Desk review").run()
        click("Save preset")
        click("Use defaults")
        self.assertEqual(widget("slider", "Target clip count").value, 5)
        self.assertTrue(widget("toggle", "Burn captions into video").value)
        widget("multiselect", "Destinations").set_value(["instagram"]).run()
        widget("selectbox", "Saved preset").select("desk review").run()
        click("Apply preset")
        self.assertEqual(widget("slider", "Target clip count").value, 7)
        self.assertFalse(widget("toggle", "Burn captions into video").value)
        self.assertEqual(widget("multiselect", "Destinations").value, ["instagram"])
        self.assertTrue(widget("button", "Delete preset").disabled)
        widget("slider", "Target clip count").set_value(8).run()
        widget("checkbox", "Allow changes to Desk review").check().run()
        click("Replace preset")
        self.assertEqual(read_presets(root / "storage" / "clip-presets.json")["desk review"]["clips"]["count"], 8)
        self.assertTrue(widget("button", "Delete preset").disabled)
        widget("checkbox", "Allow changes to Desk review").check().run()
        click("Delete preset")
        self.assertEqual(read_presets(root / "storage" / "clip-presets.json"), {})
        self.assertEqual(read_json(path), original)

    def test_generate_copies_applied_preset_to_one_job_then_resets(self):
        root = Path(self.enterContext(TemporaryDirectory(dir=APP.parent)))
        self.enterContext(patch.dict(os.environ, {
            "EZPROP_LOCAL": "1", "EZPROP_SERVER": "1", "EZPROP_STORAGE": str(root / "storage"),
        }))
        self.enterContext(patch("workspace.DATA", root / "projects"))
        chosen = settings()
        chosen["clips"]["count"] = 9
        change_preset(root / "storage" / "clip-presets.json", "create", "Nine clips", chosen)
        app = AppTest.from_file(str(APP))
        app.session_state["page"] = "Add Source"
        app.run()

        def widget(kind, label):
            return next(item for item in getattr(app, kind) if item.label == label)

        widget("selectbox", "Saved preset").select("nine clips").run()
        widget("button", "Apply preset").click().run()
        widget("text_input", "Link").input("https://example.invalid/source.mp4").run()
        with patch("jobs.enqueue") as enqueue:
            widget("button", "Generate clips").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(enqueue.call_args.args[1], "link")
        self.assertEqual(enqueue.call_args.args[3]["defaults"]["clips"]["count"], 9)
        self.assertEqual(enqueue.call_args.args[3]["defaults"]["destinations"], [])
        self.assertEqual(app.session_state["page"], "Queue")
        app.session_state["page"] = "Add Source"
        app.run()
        self.assertEqual(widget("slider", "Target clip count").value, 5)
        self.assertFalse((root / "settings.json").exists())
