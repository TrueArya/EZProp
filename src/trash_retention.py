"""Opt-in, desktop-only expiry for the two EZProp Trash views."""
import logging
import math
import shutil
import time

from pipeline import clip_file, read_json, write_json
from publishing import REVIEW_LOCK, read_review, review_decision
from subtitle_edits import edit_path
from update_control import protect_work, restarting
from workspace import LOCAL_OWNER, PROJECT_ID, database, local_mode, project_root
from jobs import _source_trash_id

DAYS = 14
RETENTION_SECONDS = DAYS * 24 * 3600
BATCH = 10
MARKER = ".ezprop-trashed-at.json"
OPTION = "expire_trash_after_14_days"


def _plain(path):
    try:
        return not path.is_symlink() and not path.is_junction() and path.resolve() == path
    except (OSError, RuntimeError):
        return False


def _timestamp(value, now):
    return value if (type(value) in (int, float) and math.isfinite(value) and 0 < value <= now) else None


def _sources(root, now, limit):
    trash = root.parent / "trash"
    if not _plain(trash) or not trash.is_dir():
        return 0
    removed = 0
    for path in trash.iterdir():
        if not _source_trash_id(path.name) or not _plain(path) or path.parent != trash or not path.is_dir():
            continue
        record = path / "source.json"
        marker = path / MARKER
        if not _plain(record) or not record.is_file() or not _plain(marker):
            continue
        try:
            stamp = _timestamp(read_json(marker), now) if marker.is_file() else None
            if stamp is None:
                write_json(marker, now)
            elif now - stamp >= RETENTION_SECONDS:
                # All candidates are verified children of this exact Trash root.
                # Python's Windows rmtree does not descend into junctions.
                shutil.rmtree(path)
                removed += 1
                if removed == limit:
                    break
        except (OSError, ValueError):
            logging.warning("Could not finish expiring a trashed video; it will be retried.")
    return removed


def _clips(root, now, limit):
    removed = 0
    if not root.is_dir():
        return 0
    with REVIEW_LOCK:
        for project in root.iterdir():
            review_path = project / "review.json"
            if not PROJECT_ID.fullmatch(project.name) or not _plain(project) or not project.is_dir():
                continue
            if not _plain(review_path) or not review_path.is_file():
                continue
            try:
                review = read_review(project)
                modified = False
                for key, saved in review["clips"].items():
                    if (review_decision(saved) != "Trash" or not key.isascii()
                            or not key.isdecimal() or not 1 <= len(key) <= 8 or str(int(key)) != key):
                        continue
                    stamp = _timestamp(saved.get("trashed_at"), now)
                    if stamp is None:
                        saved["trashed_at"] = now
                        modified = True
                        continue
                    if now - stamp < RETENTION_SECONDS:
                        continue
                    video = clip_file(project, int(key))
                    files = (video, video.with_suffix(".render.json"), edit_path(project, int(key)))
                    if not all(_plain(path) for path in files):
                        continue
                    for path in files:
                        path.unlink(missing_ok=True)
                    # Keep a tombstone so re-rendering the original cannot resurrect this clip.
                    review["clips"][key] = {"decision": "Purged"}
                    modified = True
                    removed += 1
                    if removed == limit:
                        break
                if modified:
                    write_json(review_path, review)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                logging.warning("Could not finish expiring an item in clip Trash.")
            if removed == limit:
                break
    return removed


@protect_work
def sweep(*, now=None):
    """Only configured local installs, once the processing queue is idle."""
    if not local_mode() or restarting():
        return 0, 0
    root = project_root(LOCAL_OWNER).absolute()
    if not _plain(root) or not _plain(root.parent):
        return 0, 0
    settings = root.parent / "settings.json"
    if not _plain(settings) or not settings.is_file():
        return 0, 0
    now = time.time() if now is None else now
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            if read_json(settings).get(OPTION) is not True:
                return 0, 0
        except (OSError, ValueError, AttributeError):
            return 0, 0
        if db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running') LIMIT 1").fetchone():
            return 0, 0
        return _sources(root, now, BATCH), _clips(root, now, BATCH)
