"""Offline acceptance tests for staged uploads and queue recovery."""
import io
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import jobs
from pipeline import RESOLUTIONS, clip_file, read_json
from workspace import LOCAL_OWNER, database, storage


class UploadRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"EZPROP_STORAGE": str(self.root / "private")}))
        self.projects = self.root / "projects"
        self.enterContext(patch("jobs.project_root", return_value=self.projects))

    def enqueue(self, data):
        return jobs.enqueue(LOCAL_OWNER, "upload", "Video", {
            "name": "video.mp4", "url": "",
            "defaults": {"clips": {"minimum": 5, "maximum": 10, "count": 1},
                         "export": {"framing": "Fit full source", "resolution": next(iter(RESOLUTIONS))}},
        }, upload=io.BytesIO(data))

    def test_rejected_files_are_removed_and_next_video_renders(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and ffprobe are required for the real-media check")
        sample = self.root / "sample.mp4"
        command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                   "testsrc2=size=160x90:rate=24", "-t", "11", "-an",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", str(sample)]
        subprocess.run(command, check=True, capture_output=True, timeout=15)
        good = sample.read_bytes()
        # A regular MP4 written without fast-start has its index at the end.
        index = good.index(b"moov") - 4
        self.assertGreater(index, 128)
        invalid = [b"", b"ordinary text", b"{}", bytes(64)]
        invalid.extend(good[:int((index - 1) * i / 25)] for i in range(1, 25))
        bad_total, clean_total, good_total = 0, 0, 0
        for offset in range(0, len(invalid), 8):
            bad_ids = [self.enqueue(data) for data in invalid[offset:offset + 8]]
            valid_id = self.enqueue(good)
            stop = threading.Event()
            with self.assertLogs(level=logging.ERROR) as logs:
                thread = threading.Thread(target=jobs.worker, args=(stop,), daemon=True)
                thread.start()
                try:
                    end = time.monotonic() + 15
                    while time.monotonic() < end:
                        rows = {row["id"]: row for row in jobs.list_jobs(LOCAL_OWNER)}
                        if all(rows[j]["state"] in {"failed", "complete"} for j in [*bad_ids, valid_id]):
                            break
                        time.sleep(.05)
                    else:
                        self.fail("The isolated queue did not drain")
                finally:
                    stop.set()
                    thread.join(timeout=5)
                self.assertFalse(thread.is_alive())
            self.assertTrue(any("Could not finish job" in line for line in logs.output))
            for job_id in bad_ids:
                bad_total += 1
                job = rows[job_id]
                self.assertEqual(job["state"], "failed")
                self.assertEqual(job["message"], "This MP4 could not be read. Export it again and re-upload it.")
                self.assertFalse(jobs.upload_path(job_id).exists())
                clean_total += 1
                self.assertTrue(jobs.retry_needs_upload(job))
                with self.assertRaisesRegex(ValueError, "Upload the video again"):
                    jobs.retry_job(LOCAL_OWNER, job_id)
            result = rows[valid_id]
            self.assertEqual(result["state"], "complete", result["message"])
            self.assertFalse(jobs.upload_path(valid_id).exists())
            project = self.projects / result["project"]
            picks = read_json(project / "picks.json")
            self.assertEqual(len(picks), 1)
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
                            "-i", str(clip_file(project, picks[0]["id"])), "-f", "null", "-"],
                           check=True, capture_output=True, timeout=15)
            good_total += 1
        self.assertEqual((bad_total, clean_total, good_total), (28, 28, 4))
        self.assertFalse(list((storage() / "uploads").glob("*")))

    def test_transient_import_failure_preserves_retryable_upload(self):
        job_id = self.enqueue(b"offline retry fixture")
        with patch("jobs.import_source", side_effect=OSError("Temporary storage error")):
            with self.assertRaises(OSError):
                jobs.run_job(jobs.claim_job())
        with database() as db:
            db.execute("UPDATE jobs SET state='failed' WHERE id=?", (job_id,))
        self.assertEqual(jobs.upload_path(job_id).read_bytes(), b"offline retry fixture")
        self.assertFalse(jobs.retry_needs_upload(jobs.list_jobs(LOCAL_OWNER)[0]))
        jobs.retry_job(LOCAL_OWNER, job_id)
        self.assertEqual(jobs.list_jobs(LOCAL_OWNER)[0]["state"], "queued")


class TestNetworkIsolation(unittest.TestCase):
    def test_runner_accepts_loopback_and_blocks_other_destinations(self):
        from run_tests import block_nonlocal_network

        block_nonlocal_network("socket.getaddrinfo", ("localhost", 8000))
        block_nonlocal_network("socket.connect", (None, ("127.0.0.1", 8000)))
        with self.assertRaisesRegex(OSError, "loopback"):
            block_nonlocal_network("socket.getaddrinfo", ("example.invalid", 443))
