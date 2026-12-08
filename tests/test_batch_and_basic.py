import tempfile
import unittest
from pathlib import Path

from clip_export import save_approved_batch
from pipeline import FPS, ExportSettings, basic_moments, clip_file, render_marker, write_json
from publishing import save_review


class BasicRankingTests(unittest.TestCase):
    def test_covers_the_whole_source_without_overlaps_or_duplicate_dialogue(self):
        def cut(i, offset, text):
            return {"id": i, "start": offset * FPS, "end": (offset + 15) * FPS, "excerpt": text}

        windows = [cut(i + 1, i * 20, f"An early draft sentence with sample paragraph {i}.") for i in range(8)]
        windows.extend([
            cut(10, 900, "Volcanic deposits preserve evidence of an ancient coastal eruption."),
            cut(11, 1600, "A solar telescope tracks eruptions using three independent cameras."),
            cut(12, 2500, "Butterfly wings produce brilliant colors through microscopic ridges."),
            cut(13, 3400, "The historian dated the shipwreck using inscribed pottery fragments."),
            cut(14, 3500, "The historian dated the shipwreck using inscribed pottery fragments."),
        ])
        picks = basic_moments(windows, 3600, 5)
        self.assertEqual(len(picks), 5)
        self.assertGreater(max(p["start"] for p in picks), 2800 * FPS)
        self.assertEqual(len({p["excerpt"] for p in picks}), 5)
        self.assertTrue(all(a["end"] <= b["start"] or b["end"] <= a["start"]
                            for i, a in enumerate(picks) for b in picks[:i]))


class BatchExportTests(unittest.TestCase):
    def test_copies_rendered_approved_clips_and_post_copy_without_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            projects = [root / str(i) for i in (1, 2)]
            clip = {"id": 1, "start": 0, "end": 15 * FPS}
            for project in projects:
                project.mkdir()
                mp4 = clip_file(project, 1)
                mp4.write_bytes(("render" + project.name).encode())
                write_json(mp4.with_suffix(".render.json"), render_marker(ExportSettings()))
                save_review(project, 1, "Approved", "Saved copy", title="Saved title", hashtags="#sample")
            write_json(projects[0] / "transcript.json", [[1, 2, "Test"], [2, 3, "subtitle."]])
            rows = [(project, 'Same / Source', clip) for project in projects]
            out, missing = save_approved_batch(rows, root)
            self.assertEqual(len(missing), 1)
            self.assertEqual(len(list(out.glob("*.mp4"))), 2)
            self.assertEqual(len(list(out.glob("*.srt"))), 1)
            self.assertIn("#sample", (out / "Post copy.txt").read_text(encoding="utf-8"))
            out2, missing = save_approved_batch(rows, root, include_srt=False)
            self.assertNotEqual(out, out2)
            self.assertFalse(missing)
            save_review(projects[1], 1, "Rejected", "Copy")
            before = set(root.iterdir())
            with self.assertRaisesRegex(ValueError, "no longer approved"):
                save_approved_batch(rows, root)
            self.assertEqual(before, set(root.iterdir()))
            self.assertTrue(out.is_dir())
            with self.assertRaisesRegex(ValueError, "up-to-date"):
                clip_file(projects[0], 1).with_suffix(".render.json").unlink()
                save_approved_batch(rows[:1], root)
