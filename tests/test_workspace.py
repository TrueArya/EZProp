import io
from pathlib import Path
from jobs import upload_path
from pipeline import import_source
from workspace import LOCAL_OWNER

import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from starlette.requests import Request

from jobs import claim_job, enqueue, list_jobs, retry_job, run_job, worker
from pipeline import ClipSettings, project_settings, read_json, write_json
from server import STUDIO, media, static_file, studio, studio_page
from workspace import COOKIE, create_account, database, project_root, sign_in, sign_out


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"EZPROP_STORAGE": directory, "EZPROP_LOCAL": "0"}))
        self.owner = "a" * 32
        self.other = "b" * 32
        self.project = "c" * 64

    def test_private_media_requires_owning_accounts_active_session(self):
        password = "temporary test password"
        owner = create_account("alice", password)
        create_account("bob", password)
        clip = project_root(owner) / self.project / "clip-01.mp4"
        clip.parent.mkdir(parents=True)
        clip.touch()

        def access(token=None):
            return media(Request({
                "type": "http",
                "headers": [(b"cookie", f"{COOKIE}={token}".encode())] if token else [],
                "query_string": b"",
                "path_params": {"project": self.project, "clip": clip.name},
            })).status_code

        self.assertEqual(access(), 401)
        self.assertEqual(access(sign_in("bob", password, "test-b")), 404)
        alice = sign_in("ALICE", password, "test-a")
        self.assertEqual(access(alice), 200)
        sign_out(alice)
        self.assertEqual(access(alice), 401)

    def test_studio_page_needs_an_account_and_carries_the_brand(self):
        response = studio(Request({"type": "http", "headers": [], "query_string": b""}))
        self.assertEqual((response.status_code, response.headers["location"]), (307, "/account/login"))
        page = studio_page()
        self.assertIn("<title>EZProp</title>", page)
        self.assertNotIn("favicon.png", page)
        # Streamlit updates could change the markup these rely on.
        for part in ('id="root"', 'id="ez-boot"', "/studio/favicon.svg", "/studio/studio.css", "/studio/studio.js"):
            self.assertIn(part, page)

    def test_studio_files_stay_inside_their_folder(self):
        self.assertEqual(static_file(STUDIO, "tokens.css").status_code, 200)
        for asset in ("../server.py", "..\server.py", str(STUDIO.parent / "server.py"), "", "missing.css"):
            self.assertEqual(static_file(STUDIO, asset).status_code, 404, asset)

    def test_queue_retries_are_scoped_and_project_jobs_are_deduplicated(self):
        first = enqueue(self.owner, "render", "Source", {}, project=self.project)
        self.assertEqual(enqueue(self.owner, "render", "Source", {}, project=self.project), first)
        self.assertEqual(list_jobs(self.other), [])
        with database() as db:
            db.execute("UPDATE jobs SET state = 'failed' WHERE id = ?", (first,))
        retry_job(self.other, first)
        self.assertEqual(list_jobs(self.owner)[0]["state"], "failed")
        retry_job(self.owner, first)
        self.assertEqual(list_jobs(self.owner)[0]["state"], "queued")

    def test_duplicate_link_clicks_reuse_only_matching_active_job(self):
        from concurrent.futures import ThreadPoolExecutor
        from jobs import update_link_details

        url = "https://example.invalid/recording"
        with database():
            pass
        gate = threading.Barrier(2)
        def submit(click):
            gate.wait(timeout=5)
            return enqueue(LOCAL_OWNER, "link", "Video link",
                           {"url": url if click else " " + url + " ", "defaults": {"count": 2}})
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(submit, range(2))
        self.assertEqual(first, second)
        self.assertEqual(len(list_jobs(LOCAL_OWNER)), 1)
        self.assertEqual(claim_job()["id"], first)
        update_link_details(first, "Recording title", "https://example.invalid/preview")
        payload = {"url": url, "defaults": {"count": 2}}
        self.assertEqual(enqueue(LOCAL_OWNER, "link", "Video link", payload), first)
        changed = enqueue(LOCAL_OWNER, "link", "Video link", {**payload, "defaults": {"count": 3}})
        self.assertNotEqual(changed, first)
        with database() as db:
            db.execute("UPDATE jobs SET state = 'complete' WHERE id = ?", (first,))
        self.assertNotIn(enqueue(LOCAL_OWNER, "link", "Video link", payload), (first, changed))

    def test_link_details_are_visible_before_the_import_finishes(self):
        url = "https://example.com/recording"
        thumbnail = "https://example.com/preview.jpg"
        project = project_root(self.owner) / self.project
        project.mkdir(parents=True)
        enqueue("local", "link", "Video link", {"url": url, "defaults": {}})
        job = claim_job()

        def import_link(link, *, projects, on_details, **kwargs):
            write_json(project / "source.json", {"duration": 20})
            self.assertEqual(link, url)
            on_details("Recording title", thumbnail)
            card = list_jobs("local")[0]
            self.assertEqual((card["label"], card["thumbnail"]), ("Recording title", thumbnail))
            self.assertEqual(card["state"], "running")
            self.assertIsNone(card["project"])
            on_details(" ", None)
            return project

        with patch("jobs.import_video_link", side_effect=import_link), patch("jobs.process", return_value=[]):
            self.assertEqual(run_job(job), "0 clips found")
        card = list_jobs("local")[0]
        self.assertEqual((card["label"], card["thumbnail"]), ("Recording title", thumbnail))
        self.assertEqual(card["project"], self.project)

    def test_selection_retry_reuses_the_transcript_and_retains_saved_picks(self):
        project = project_root(self.owner) / self.project
        project.mkdir(parents=True)
        write_json(project / "source.json", {"duration": 35})
        words = [[1, 16, "A complete moment."]]
        write_json(project / "transcript.json", words)
        write_json(project / "picks.json", [])

        enqueue(self.owner, "render", "Source", {}, project=self.project)
        with patch("pipeline.rank") as rank:
            self.assertEqual(run_job(claim_job()), "0 clips found")
            rank.assert_not_called()
        with database() as db:
            db.execute("UPDATE jobs SET state = 'complete' WHERE state = 'running'")

        enqueue(self.owner, "retry_selection", "Source", {}, project=self.project)
        retry = claim_job()
        with patch("pipeline.transcribe") as transcribe, patch("pipeline.rank", return_value=[]) as rank:
            self.assertEqual(run_job(retry), "0 clips found")
            self.assertEqual(rank.call_args.args[:2], (words, 35))
            transcribe.assert_not_called()

        picks = [{"id": 1}]
        with patch("pipeline.rank", return_value=picks), patch("pipeline.render", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                run_job(retry)
        self.assertEqual(read_json(project / "picks.json"), picks)
        with patch("pipeline.rank") as rank, patch("pipeline.render") as render:
            self.assertEqual(run_job(retry), "Clips ready")
            rank.assert_not_called()
            self.assertEqual(render.call_args.args[:3], (project, picks[0], words))

    def test_worker_recovers_an_interrupted_job_without_a_session(self):
        job_id = enqueue(self.owner, "render", "Source", {}, project=self.project)
        self.assertEqual(claim_job()["id"], job_id)
        stop = threading.Event()

        def finish(job):
            self.assertEqual(job["id"], job_id)
            stop.set()
            return "Clips ready"

        with patch("jobs.run_job", side_effect=finish):
            worker(stop)
        self.assertEqual(list_jobs(self.owner)[0]["state"], "complete")

    def test_new_jobs_and_retries_share_the_queue_limit(self):
        failed = enqueue(self.owner, "render", "Unfinished", {}, project="d" * 64)
        with database() as db:
            db.execute("UPDATE jobs SET state = 'failed' WHERE id = ?", (failed,))
        active = enqueue(self.owner, "render", "Source", {}, project=self.project)
        for _ in range(9):
            enqueue(self.owner, "upload", "Pending upload", {})

        self.assertEqual(enqueue(self.owner, "render", "Source", {}, project=self.project), active)
        with self.assertRaisesRegex(ValueError, "queue is full"):
            enqueue(self.owner, "upload", "Another upload", {})
        with self.assertRaisesRegex(ValueError, "queue is full"):
            retry_job(self.owner, failed)
        self.assertTrue(enqueue(self.other, "render", "Source", {}, project=self.project))

        with database() as db:
            db.execute("UPDATE jobs SET state = 'complete' WHERE id = ?", (active,))
        retry_job(self.owner, failed)
        self.assertEqual(next(job["state"] for job in list_jobs(self.owner) if job["id"] == failed), "queued")

    def test_upload_and_local_file_use_the_same_import_and_keep_the_original(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        recording = directory / "recording.mp4"
        video = b"test recording"
        recording.write_bytes(video)
        shared = {"url": "https://example.com/recording", "defaults": {"clips": {
            "count": 3, "ideology": "Christianity",
        }}}

        def import_video(source, name, url, *, projects, ideology):
            self.assertEqual(source.read_bytes() if isinstance(source, Path) else source.read(), video)
            self.assertEqual(name, recording.name)
            self.assertEqual(url, shared["url"])
            self.assertEqual(ideology, "Christianity")
            project = projects / self.project
            project.mkdir(parents=True)
            (project / "source.json").write_text('{"duration": 30}', encoding="utf-8")
            return project

        with patch.dict(os.environ, {"EZPROP_LOCAL": "1"}), patch(
            "jobs.project_root", side_effect=lambda owner: directory / owner
        ), patch("jobs.import_source", side_effect=import_video), patch("jobs.process", return_value=[]):
            with self.assertRaisesRegex(ValueError, "Upload the recording"):
                enqueue(self.owner, "local", recording.name, {**shared, "path": str(recording)})

            for owner, kind, payload, upload in (
                (self.owner, "upload", {**shared, "name": recording.name}, io.BytesIO(video)),
                (LOCAL_OWNER, "local", {**shared, "path": str(recording)}, None),
            ):
                with self.subTest(kind=kind):
                    job_id = enqueue(owner, kind, recording.name, payload, upload=upload)
                    self.assertEqual(run_job(claim_job()), "0 clips found")
                    self.assertEqual(list_jobs(owner)[0]["project"], self.project)
                    project = directory / owner / self.project
                    self.assertEqual(project_settings(project)[0], ClipSettings(count=3, ideology="Christianity"))
                    self.assertFalse(upload_path(job_id).exists())
        self.assertEqual(recording.read_bytes(), video)

    def test_eta_uses_recent_job_timing_and_live_render_progress(self):
        previous = enqueue(self.owner, "upload", "Finished", {})
        current = enqueue(self.owner, "upload", "Current", {})
        claim_job()
        claim_job()
        with database() as db:
            db.execute("UPDATE jobs SET state = 'complete' WHERE id = ?", (previous,))
            db.execute("UPDATE job_timing SET started = 100, finished = 220, duration = 120 WHERE job_id = ?",
                       (previous,))
            db.execute("UPDATE job_timing SET started = 200, duration = 130 WHERE job_id = ?", (current,))
        with patch("jobs.time.time", return_value=230):
            self.assertEqual(list_jobs(self.owner)[0]["eta_seconds"], 90)
            self.assertIsNone(list_jobs(self.owner)[1]["eta_seconds"])
        with database() as db:
            db.execute(
                "UPDATE job_timing SET render_started = 260, rendered_at = 280, rendered = 2, total = 5 "
                "WHERE job_id = ?", (current,),
            )
        with patch("jobs.time.time", return_value=285):
            self.assertEqual(list_jobs(self.owner)[0]["eta_seconds"], 25)

    def test_staged_source_remains_retryable_until_the_project_is_recorded(self):
        staged = upload_path("test-upload")
        staged.parent.mkdir()
        staged.write_bytes(b"test recording")
        projects = project_root(self.owner)
        info = {"streams": [{"codec_type": "video", "duration": "20"}, {"codec_type": "audio"}]}
        with patch("pipeline.probe", return_value=info) as probe, patch(
            "pipeline.os.link", side_effect=OSError("Hard links unavailable")
        ):
            project = import_source(staged, "recording.mp4", "", projects=projects)
            self.assertEqual(import_source(staged, "recording.mp4", "", projects=projects), project)
        probe.assert_called_once_with(staged)
        self.assertEqual(staged.read_bytes(), (project / "source.mp4").read_bytes())

    def test_stage_times_accumulate_across_retries_for_the_same_job(self):
        job_id = enqueue(self.owner, "render", "Source", {}, project=self.project)

        def run_pipeline(project, report, *, measure, **kwargs):
            with measure("ranking"):
                if len(attempts) == 1:
                    raise ValueError("Interrupted")
            with measure("encoding"):
                return []

        attempts = []
        with patch("jobs.process", side_effect=run_pipeline), patch(
            "jobs.time.perf_counter", side_effect=[0, 2, 5, 8, 9, 13]
        ):
            attempts.append(claim_job())
            with self.assertRaisesRegex(ValueError, "Interrupted"):
                run_job(attempts[-1])
            with database() as db:
                db.execute("UPDATE jobs SET state = 'failed' WHERE id = ?", (job_id,))
            self.assertEqual(list_jobs(self.owner)[0]["stage_seconds"], {"ranking": 2})
            retry_job(self.owner, job_id)
            attempts.append(claim_job())
            self.assertEqual(run_job(attempts[-1]), "0 clips found")
        self.assertEqual(list_jobs(self.owner)[0]["stage_seconds"], {"ranking": 5, "encoding": 4})
        self.assertEqual(list_jobs(self.other), [])


if __name__ == "__main__":
    unittest.main()
