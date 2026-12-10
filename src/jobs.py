import hashlib
import json
import logging
import secrets
import shutil
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from statistics import median

from filelock import FileLock, Timeout

from pipeline import ClipSettings, ExportSettings, InvalidVideoUpload, import_source, process, project_settings, read_json, write_json
from publishing import save_destinations
from workspace import LOCAL_OWNER, PROJECT_ID, database, project_root, storage
from youtube import import_video_link
from update_control import protect_work


JOB_STATUS = """
    SELECT jobs.*, job_timing.*,
        json_extract(payload, '$.thumbnail') AS thumbnail,
        json_extract(payload, '$.step') AS step, (
        SELECT json_group_object(stage, seconds) FROM job_stage_timing WHERE job_id = jobs.id
    ) AS stage_seconds
    FROM jobs LEFT JOIN job_timing ON job_timing.job_id = jobs.id
"""
STAGE_LABELS = {
    "download": "Download", "import": "Import", "transcription": "Transcription",
    "ranking": "Ranking", "framing": "Speaker framing",
    "speaker_detection": "Audio speaker detection", "encoding": "Encoding",
}


def upload_path(job_id):
    return storage() / "uploads" / job_id


def check_queue_admission(db, owner, project):
    active = db.execute(
        "SELECT id, project FROM jobs WHERE owner = ? AND state IN ('queued', 'running')",
        (owner,),
    ).fetchall()
    if project:
        existing = next((job["id"] for job in active if job["project"] == project), None)
        if existing:
            return existing
    if len(active) >= 10:
        raise ValueError("Your queue is full. Try again after a job completes.")
    return None


@protect_work
def enqueue(owner, kind, label, payload, *, project=None, upload=None):
    job_id = secrets.token_hex(16)
    staged = upload_path(job_id)
    if project is not None and not PROJECT_ID.fullmatch(project):
        raise ValueError("Invalid source.")
    if kind in {"link", "local"} and owner != LOCAL_OWNER:
        raise ValueError("Upload the recording to process it in your account.")
    try:
        if upload is not None:
            staged.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            upload.seek(0)
            with staged.open("xb") as target:
                shutil.copyfileobj(upload, target, length=1024 * 1024)
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if kind == "link" and upload is None and isinstance(payload.get("url"), str):
                # Keep the lookup and insert in the same transaction across browser tabs.
                for row in db.execute(
                    "SELECT id, payload FROM jobs WHERE owner = ? AND kind = 'link' "
                    "AND state IN ('queued', 'running') ORDER BY created, id",
                    (owner,),
                ):
                    active = json.loads(row["payload"])
                    if (active.get("url", "").strip() == payload["url"].strip()
                            and active.get("defaults", {}) == payload.get("defaults", {})):
                        return row["id"]
            if existing := check_queue_admission(db, owner, project):
                staged.unlink(missing_ok=True)
                return existing
            db.execute("INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, 'queued', 'Waiting to start', ?)",
                       (job_id, owner, kind, json.dumps(payload), project, label, time.time()))
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    return job_id


def list_jobs(owner, *, include_completed=True):
    with database() as db:
        rows = db.execute(
            JOB_STATUS + "WHERE owner = ? AND (? OR state != 'complete') "
            "ORDER BY (state IN ('queued', 'running')) DESC, created DESC LIMIT 30",
            (owner, include_completed),
        ).fetchall()
        return [with_eta(db, row) for row in rows]


def with_eta(db, row):
    job = dict(row)
    job["stage_seconds"] = json.loads(job["stage_seconds"])
    job["eta_seconds"] = None
    if job["state"] != "running" or job["started"] is None:
        return job
    now = time.time()
    if job["rendered"] and job["rendered"] < job["total"]:
        per_clip = (job["rendered_at"] - job["render_started"]) / job["rendered"]
        remaining = per_clip * (job["total"] - job["rendered"]) - (now - job["rendered_at"])
        if remaining > 0:
            job["eta_seconds"] = remaining
    elif not job["rendered"] and job["duration"]:
        samples = db.execute("""
            SELECT finished - started AS seconds
            FROM job_timing JOIN jobs ON jobs.id = job_timing.job_id
            WHERE owner = ? AND kind = ? AND state = 'complete' AND finished > started
              AND duration BETWEEN ? AND ?
            ORDER BY finished DESC LIMIT 7
        """, (job["owner"], job["kind"], job["duration"] / 2, job["duration"] * 2)).fetchall()
        if samples:
            remaining = median(sample["seconds"] for sample in samples) - (now - job["started"])
            if remaining > 0:
                job["eta_seconds"] = remaining
    return job


def update_link_details(job_id, title, thumbnail):
    with database() as db:
        db.execute(
            "UPDATE jobs SET label = COALESCE(?, label), "
            "payload = json_set(payload, '$.thumbnail', COALESCE(?, json_extract(payload, '$.thumbnail'))) "
            "WHERE id = ? AND kind = 'link'",
            ((title or "").strip() or None, thumbnail, job_id),
        )


def active_job(owner, project):
    with database() as db:
        row = db.execute(
            JOB_STATUS + "WHERE owner = ? AND project = ? AND state IN ('queued', 'running') LIMIT 1",
            (owner, project),
        ).fetchone()
        return with_eta(db, row) if row else None


def trash_source(owner, project_id):
    if not PROJECT_ID.fullmatch(project_id):
        raise ValueError("Invalid source.")
    root = project_root(owner).resolve()
    project = root / project_id
    trash = root.parent / "trash"
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM jobs WHERE owner = ? AND state IN ('queued', 'running') "
            "AND (project = ? OR project IS NULL) LIMIT 1",
            (owner, project_id),
        ).fetchone():
            raise ValueError("Wait for the active import or render to finish before deleting.")
        if project.resolve() != project or not (project / "source.json").is_file():
            raise ValueError("This source is no longer in Saved sources.")
        trash.mkdir(exist_ok=True, mode=0o700)
        if trash.resolve() != trash:
            raise ValueError("The trash folder is unavailable.")
        from trash_retention import MARKER
        moved = trash / f"{project_id}-{secrets.token_hex(8)}"
        project.rename(moved)
        try:
            write_json(moved / MARKER, time.time())
        except OSError:
            logging.warning("Trashed video was moved, but its retention clock could not be saved.")



def trashed_sources(owner):
    folder = project_root(owner).resolve().parent / "trash"
    if folder.resolve() != folder:
        return []
    return sorted(
        (entry for entry in folder.iterdir() if _source_trash_id(entry.name) and
         entry.resolve() == entry and (entry / "source.json").is_file()),
        key=lambda entry: entry.stat().st_mtime, reverse=True,
    ) if folder.is_dir() else []


def _source_trash_id(name):
    project_id, separator, suffix = name.partition("-")
    if separator and PROJECT_ID.fullmatch(project_id) and len(suffix) == 16:
        if all(character in "0123456789abcdef" for character in suffix):
            return project_id
    return None


def restore_source(owner, name):
    project_id = _source_trash_id(name)
    if project_id is None:
        raise ValueError("Invalid source.")
    root = project_root(owner).resolve()
    source = root.parent / "trash" / name
    target = root / project_id
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if source.resolve() != source or not (source / "source.json").is_file():
            raise ValueError("This source is no longer in Trash.")
        if target.exists() or db.execute(
            "SELECT 1 FROM jobs WHERE owner = ? AND state IN ('queued', 'running') "
            "AND (project = ? OR project IS NULL) LIMIT 1", (owner, project_id),
        ).fetchone():
            raise ValueError("This source is already saved or has an active job.")
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        source.rename(target)
        from trash_retention import MARKER
        try:
            (target / MARKER).unlink(missing_ok=True)
        except OSError:
            logging.warning("Could not clear the old retention clock.")


def retry_needs_upload(job):
    return job["kind"] == "upload" and not job["project"] and not upload_path(job["id"]).is_file()


@protect_work
def retry_job(owner, job_id):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute("SELECT id, kind, project FROM jobs WHERE id = ? AND owner = ? AND state = 'failed'",
                         (job_id, owner)).fetchone()
        if not job:
            return
        if retry_needs_upload(job):
            raise ValueError("This upload is no longer available. Upload the video again to retry.")
        if check_queue_admission(db, owner, job["project"]):
            return
        db.execute("UPDATE jobs SET state = 'queued', message = 'Waiting to start' WHERE id = ?", (job_id,))


def claim_job():
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute("SELECT * FROM jobs WHERE state = 'queued' ORDER BY created LIMIT 1").fetchone()
        if job:
            db.execute("UPDATE jobs SET state = 'running', message = 'Preparing source' WHERE id = ?",
                       (job["id"],))
            db.execute("INSERT OR REPLACE INTO job_timing (job_id, started) VALUES (?, ?)",
                       (job["id"], time.time()))
        return job


def configure_import(project, defaults):
    clips = ClipSettings(**defaults.get("clips", {}))
    export = ExportSettings.from_saved(defaults.get("export", {}))
    settings = {"clips": asdict(clips), "export": asdict(export)}
    if (project / "settings.json").exists() or (project / "picks.json").exists():
        if project_settings(project) == (clips, export):
            return project
        # Use a stable ID so retrying an interrupted import reuses the same version.
        key = hashlib.sha256((project.name + json.dumps(settings, sort_keys=True)).encode()).hexdigest()
        variant = project.with_name(key)
        if (variant / "source.json").exists():
            return variant
        variant.mkdir(exist_ok=True)
        shutil.copyfile(project / "source.mp4", variant / "source.mp4")
        if (project / "transcript.json").is_file():
            shutil.copyfile(project / "transcript.json", variant / "transcript.json")
        metadata = {**read_json(project / "source.json"), "settings_variant": True}
        write_json(variant / "settings.json", settings)
        save_destinations(variant, defaults.get("destinations", []))
        write_json(variant / "source.json", metadata)
        return variant
    if not (project / "review.json").exists():
        save_destinations(project, defaults.get("destinations", []))
    write_json(project / "settings.json", settings)
    return project


def run_job(job):
    job_id, kind, owner = job["id"], job["kind"], job["owner"]
    payload = json.loads(job["payload"])
    projects = project_root(owner)
    staged = upload_path(job_id)

    def report(message):
        with database() as db:
            db.execute("UPDATE jobs SET message = ? WHERE id = ?", (message, job_id))

    def step(name):
        with database() as db:
            db.execute("UPDATE jobs SET payload = json_set(payload, '$.step', ?), message = ? WHERE id = ?",
                       (name, name, job_id))

    @contextmanager
    def measure(stage):
        started = time.perf_counter()
        try:
            yield
        finally:
            seconds = time.perf_counter() - started
            with database() as db:
                db.execute(
                    "INSERT INTO job_stage_timing VALUES (?, ?, ?) ON CONFLICT(job_id, stage) "
                    "DO UPDATE SET seconds = seconds + excluded.seconds",
                    (job_id, stage, seconds),
                )

    def render_progress(completed, total):
        now = time.time()
        with database() as db:
            db.execute(
                "UPDATE job_timing SET render_started = COALESCE(render_started, ?), rendered_at = ?, "
                "rendered = ?, total = ? WHERE job_id = ?", (now, now, completed, total, job_id),
            )

    project = projects / job["project"] if job["project"] else None
    if project is None:
        step("Importing")
        defaults = payload.get("defaults", {})
        clip_defaults = defaults.get("clips", {})
        ideology = ClipSettings(**clip_defaults).ideology
        if kind == "link" and owner == LOCAL_OWNER:
            report("Importing video from link")
            project = import_video_link(
                payload["url"], projects=projects, measure=measure, ideology=ideology,
                on_details=lambda title, thumbnail: update_link_details(job_id, title, thumbnail),
            )
        elif kind == "upload":
            report("Importing uploaded MP4")
            try:
                with measure("import"):
                    project = import_source(staged, payload["name"], payload["url"], projects=projects, ideology=ideology)
            except InvalidVideoUpload:
                staged.unlink(missing_ok=True)
                raise
        elif kind == "local" and owner == LOCAL_OWNER:
            report("Importing local MP4")
            path = Path(payload["path"]).expanduser()
            with measure("import"), path.open("rb") as source:
                project = import_source(source, path.name, payload["url"], projects=projects, ideology=ideology)
        else:
            raise ValueError("The job has no source.")
        project = configure_import(project, defaults)
        with database() as db:
            db.execute("UPDATE jobs SET project = ? WHERE id = ?", (project.name, job_id))
    staged.unlink(missing_ok=True)
    if kind in {"upload", "link", "local"} and not (project / "transcript.json").exists():
        duration = read_json(project / "source.json")["duration"]
        with database() as db:
            db.execute("UPDATE job_timing SET duration = ? WHERE job_id = ?", (duration, job_id))
    if "export" in payload:
        clips, _ = project_settings(project)
        write_json(project / "settings.json", {"clips": asdict(clips), "export": payload["export"]})
    picks = process(project, report, speaker_exchange=kind == "exchange",
                    retry_selection=kind == "retry_selection", render_progress=render_progress,
                    measure=measure, step=step)
    if picks is None:
        return "No clear speaker exchange found"
    return "Clips ready" if picks else "0 clips found"


def worker(stop):
    storage().mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = FileLock(str(storage() / "worker.lock"))
    from trash_retention import sweep
    next_sweep = 0
    while not stop.is_set():
        try:
            with lock.acquire(timeout=1):
                with database() as db:
                    db.execute("UPDATE jobs SET state = 'queued', message = 'Recovering interrupted job' "
                               "WHERE state = 'running'")
                while not stop.is_set():
                    if time.monotonic() >= next_sweep:
                        next_sweep = time.monotonic() + 60
                        try:
                            sweep()
                        except Exception:
                            logging.exception("Trash cleanup was skipped.")
                    job = claim_job()
                    if job is None:
                        stop.wait(1)
                        continue
                    try:
                        message, state = run_job(job), "complete"
                    except Exception as error:
                        logging.exception("Could not finish job %s", job["id"])
                        if job["kind"] == "upload" and isinstance(error, InvalidVideoUpload):
                            message = str(error)
                        else:
                            message = str(error) if job["owner"] == LOCAL_OWNER else "Could not finish processing this recording."
                        state = "failed"
                    with database() as db:
                        db.execute("UPDATE jobs SET state = ?, message = ? WHERE id = ?",
                                   (state, message, job["id"]))
                        db.execute("UPDATE job_timing SET finished = ? WHERE job_id = ?", (time.time(), job["id"]))
        except Timeout:
            continue
        except Exception:
            logging.exception("Background queue is temporarily unavailable")
            stop.wait(2)
