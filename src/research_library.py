"""Private archive and portable, opt-in public research bundles with optional authenticated sync."""
import argparse
from collections import Counter
from contextlib import closing, nullcontext
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
from statistics import median
from tempfile import NamedTemporaryFile
import time
from uuid import uuid4

from filelock import FileLock, Timeout

import research_cloud
import research_counts

PLATFORMS = ("YouTube Shorts", "Dailymotion", "PeerTube")
# Keep a tighter cap for anything from a contributor; approved snapshots can
# represent more contributors without allowing unbounded reads or writes.
MAX_ROWS, MAX_BYTES, KEEP_DAYS = 25_000, 4_000_000, 180
MAX_SHARED_ROWS, MAX_SHARED_BYTES = 100_000, 12_000_000
ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "assets" / "research_seed.json"
FIELDS = ("platform", "post", "published_day", "observed_day", "length_band", "reach_band")
HEX = re.compile(r"[0-9a-f]{32}\Z")


def today(now=None):
    return int(time.time() if now is None else now) // 86400


def enabled(projects=None):
    from picker_learning import read_json_local
    if projects is None:
        from pipeline import DATA
        projects = DATA
    settings = read_json_local(projects.parent / "settings.json", 262144)
    return isinstance(settings, dict) and settings.get("research_library_enabled") is True


def read_shared_enabled(projects=None):
    from picker_learning import read_json_local
    if projects is None:
        from pipeline import DATA
        projects = DATA
    settings = read_json_local(projects.parent / "settings.json", 262144)
    return not isinstance(settings, dict) or settings.get("read_shared_research") is not False


def _configured_snapshot():
    value = os.getenv("EZPROP_RESEARCH_LIBRARY_FILE", "").strip()
    return Path(value).expanduser() if value else None


def contribution_folder():
    if research_cloud.origin() is not None:
        return research_cloud.destination()
    value = os.getenv("EZPROP_RESEARCH_CONTRIBUTIONS_DIR", "").strip()
    if not value:
        return None
    folder = Path(value).expanduser()
    if not folder.is_absolute() or folder.is_symlink() or not folder.is_dir():
        return None
    folder = folder.resolve()
    snapshot = _configured_snapshot()
    if snapshot is not None and snapshot.is_absolute():
        try:
            readers = snapshot.resolve().parent
        except (OSError, RuntimeError):
            return None
        if readers.is_relative_to(folder) or folder.is_relative_to(readers):
            return None
    return folder


def _send_contribution(destination, rows, *, posts=(), media=(), now=None):
    if isinstance(destination, str):
        if posts and research_cloud.learning_ready(destination):
            from research_brain import build_submission
            raw=build_submission(rows,posts,now=now,media=media)
            if len(raw)<=MAX_BYTES and raw.startswith(b'{"version":2,'):
                research_cloud.submit(destination,raw,learning=True)
                return destination
        research_cloud.submit(destination, encode(rows))
        return destination
    target = destination / f"ezprop-contribution-{uuid4().hex}.json"
    write_bundle(target, rows)
    return target


def save_contribution(platforms, *, projects=None, permission=False, learning=False):
    """Place only explicitly authorized local public observations in an incoming folder."""
    if permission is not True or not enabled(projects):
        raise ValueError("Enable contributions and confirm permission first.")
    folder = contribution_folder()
    if folder is None:
        raise ValueError("A separate shared submissions folder is not configured or available.")
    selected = set(platforms) & set(PLATFORMS)
    rows = read_bundle(encode([row for row in local_rows() if row[0] in selected]))
    if not rows:
        raise ValueError("No local observations for the selected platforms.")
    if learning and isinstance(folder,str):
        from social_suggestions import local_cache
        from research_patterns import media_rows
        return _send_contribution(folder,rows,posts=local_cache().get("posts",()),media=media_rows())
    return _send_contribution(folder, rows)



def _sharing_path():
    return archive_path().with_name("research-auto-share.json")


def auto_share_settings(projects=None):
    """Fail closed if the app, permission, or the original destination changes."""
    from picker_learning import read_json_local
    from workspace import local_mode
    if not local_mode() or not enabled(projects) or (folder := contribution_folder()) is None:
        return {}
    value = read_json_local(_sharing_path(), 4096)
    if not isinstance(value, dict) or set(value) not in ({"platforms","destination","since"},{"platforms","destination","since","learning"}) or type(value.get("learning",False)) is not bool:
        return {}
    platforms = value["platforms"]
    if (value["destination"] != str(folder) or type(value["since"]) is not int or value["since"] < 0
            or not isinstance(platforms, list) or not platforms or not all(p in PLATFORMS for p in platforms)):
        return {}
    return value


def configure_auto_share(platforms=(), *, projects=None, permission=False, destination=None, now=None, learning=False):
    from pipeline import write_json
    from workspace import local_mode
    path = _sharing_path()
    selected = sorted(set(platforms) & set(PLATFORMS))
    if not selected and not path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(path.with_suffix(".lock")), timeout=3):
            if not selected:
                path.unlink(missing_ok=True)
                return
            folder = contribution_folder()
            if (not local_mode() or not enabled(projects) or permission is not True
                    or folder is None or str(folder) != destination):
                raise ValueError("Confirm permission for the currently configured submissions folder first.")
            checked={"platforms": selected, "destination": str(folder),
                     "since": int(time.time() if now is None else now)}
            if learning is True:
                checked["learning"]=True
            write_json(path, checked)
    except Timeout as exc:
        raise OSError("Research sharing is busy; try again.") from exc


def submit_new_observations(items, now=None, *, projects=None):
    """Send only one consented copy of each fresh background observation into private review."""
    if not auto_share_settings(projects):
        return 0
    path = _sharing_path()
    timestamp = int(time.time() if now is None else now)
    day = today(timestamp)
    try:
        with FileLock(str(path.with_suffix(".lock")), timeout=3):
            setting = auto_share_settings(projects)
            if not setting or timestamp < setting["since"]:
                return 0
            source_items = tuple(items)
            rows = merge_rows((r for item in source_items
                               if (r := public_row(item, day)) is not None and r[0] in setting["platforms"]
                               and item["observed_at"] == timestamp), now=timestamp)
            if not rows:
                return 0
            ledger = path.with_name("research-auto-share-sent.sqlite3")
            with closing(sqlite3.connect(ledger, timeout=3)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS sent (
                    destination TEXT, platform TEXT, post TEXT, sent_day INTEGER,
                    PRIMARY KEY(destination, platform, post))""")
                db.execute("DELETE FROM sent WHERE sent_day < ?", (day - KEEP_DAYS,))
                dest = setting["destination"]
                pending = [row for row in rows if not db.execute(
                    "SELECT 1 FROM sent WHERE destination=? AND platform=? AND post=?", (dest, *row[:2])
                ).fetchone()]
                if not pending:
                    return 0
                folder = contribution_folder()
                if folder is None or str(folder) != dest or not enabled(projects):
                    return 0
                compact=read_bundle(encode(pending),now=timestamp)
                if setting.get("learning") is True and isinstance(folder,str):
                    _send_contribution(folder,compact,posts=source_items,now=timestamp)
                else:
                    _send_contribution(folder,compact)
                db.executemany("INSERT INTO sent VALUES (?,?,?,?)", ((dest, *row[:2], day) for row in pending))
                return len(pending)
    except Timeout as exc:
        raise OSError("Research sharing is busy; try again.") from exc


def archive_path():
    from workspace import storage
    return storage() / "public-research.sqlite3"


def pack_path():
    return archive_path().with_name("shared-research.json")


def public_row(item, now_day):
    """Allowlist fields from background public scans; never use personal research inputs."""
    if not isinstance(item, dict) or item.get("source") is not None:
        return None
    platform = item.get("platform") or "YouTube Shorts"
    if platform not in PLATFORMS:
        return None
    raw_id = item.get("id")
    if not isinstance(raw_id, str):
        return None
    prefix = "YouTube" if platform == "YouTube Shorts" else platform
    ident = raw_id.removeprefix(prefix + ":")
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", ident):
        return None
    seconds, stamp, observed = (item.get(k) for k in ("duration_seconds", "published", "observed_at"))
    if (type(seconds) not in (int, float) or not 8 <= seconds <= 180 or type(stamp) is not int
            or type(observed) is not int or not now_day - KEEP_DAYS <= stamp//86400 <= observed//86400 <= now_day):
        return None
    views = item.get("views")
    # Missing views stay missing. A bucket is enough for reference; don't carry exact platform counts.
    reach = len([limit for limit in (10, 100, 1000, 10_000, 100_000, 1_000_000) if views >= limit]
                ) if type(views) is int and 0 <= views <= 10**12 else None
    post = hashlib.sha256(f"ezprop-public-research-v1:{platform}:{ident}".encode("ascii")).hexdigest()[:32]
    return (platform, post, stamp//86400, observed//86400, min(180, max(10, round(seconds/5)*5)), reach)


def archive_posts(items, now=None, *, path=None):
    day = today(now)
    rows = [row for item in items if (row := public_row(item, day)) is not None]
    if not rows:
        return
    path = archive_path() if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=3)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS posts(
            platform TEXT NOT NULL, post TEXT NOT NULL, published_day INTEGER NOT NULL,
            observed_day INTEGER NOT NULL, length_band INTEGER NOT NULL, reach_band INTEGER,
            PRIMARY KEY(platform, post)
        )""")
        db.executemany("""INSERT INTO posts VALUES(?,?,?,?,?,?) ON CONFLICT DO UPDATE SET
            published_day=excluded.published_day, observed_day=excluded.observed_day,
            length_band=excluded.length_band, reach_band=excluded.reach_band
            WHERE excluded.observed_day >= posts.observed_day""", rows)
        db.execute("DELETE FROM posts WHERE observed_day < ?", (day - KEEP_DAYS,))
        db.execute("""DELETE FROM posts WHERE rowid IN (
            SELECT rowid FROM posts ORDER BY observed_day DESC, rowid DESC LIMIT -1 OFFSET ?
        )""", (MAX_ROWS,))


def local_rows(now=None, *, path=None):
    path = archive_path() if path is None else path
    if not path.is_file() or path.is_symlink():
        return ()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
            return tuple(db.execute("SELECT * FROM posts WHERE observed_day>=? LIMIT ?",
                                    (today(now)-KEEP_DAYS, MAX_ROWS)))
    except (OSError, sqlite3.Error):
        logging.warning("The local public research archive could not be read")
        return ()


def check_row(row, day):
    if not isinstance(row, list) or len(row) != len(FIELDS):
        return False
    platform, post, published, observed, seconds, reach = row
    return (platform in PLATFORMS and isinstance(post, str) and HEX.fullmatch(post)
            and type(published) is int and type(observed) is int
            and 0 <= published <= observed <= day
            and type(seconds) is int and 10 <= seconds <= 180 and seconds % 5 == 0
            and (reach is None or type(reach) is int and 0 <= reach <= 6))


def read_bundle(data, now=None, *, snapshot=False):
    max_bytes, max_rows = (MAX_SHARED_BYTES, MAX_SHARED_ROWS) if snapshot else (MAX_BYTES, MAX_ROWS)
    if len(data) > max_bytes:
        raise ValueError(f"Use a research bundle under {max_bytes // 1_000_000} MB.")
    try:
        payload = json.loads(data)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Use a valid EZProp research bundle.") from exc
    if (not isinstance(payload, dict) or set(payload) != {"version", "rows"}
            or type(payload.get("version")) is not int or payload["version"] != 1
            or not isinstance(payload["rows"], list) or len(payload["rows"]) > max_rows):
        raise ValueError("This is not a supported EZProp research bundle.")
    day = today(now)
    if not all(check_row(row, day) for row in payload["rows"]):
        raise ValueError("The bundle has an invalid row or non-public fields.")
    return merge_rows(payload["rows"], now=now, snapshot=snapshot)


def _merge_into(rows, group, day):
    for raw in group:
        row = tuple(raw)
        key = row[:2]
        if row[3] < day - KEEP_DAYS:
            continue
        if key not in rows or row[3] > rows[key][3]:
            rows[key] = row

    # Do not let a large curator intake accumulate every row in memory.
    if len(rows) > 2 * MAX_SHARED_ROWS:
        kept = _finish_rows(rows, MAX_SHARED_ROWS)
        rows.clear()
        rows.update((row[:2], row) for row in kept)


def _finish_rows(rows, limit):
    return tuple(sorted(rows.values(), key=lambda row: (-row[3], row[0], row[1]))[:limit])


def merge_rows(*groups, now=None, snapshot=False):
    day = today(now)
    rows = {}
    for group in groups:
        _merge_into(rows, group, day)
    return _finish_rows(rows, MAX_SHARED_ROWS if snapshot else MAX_ROWS)


def encode(rows):
    return json.dumps({"version": 1, "rows": rows}, separators=(",", ":")).encode("ascii")


def load_bundle(path, now=None, *, snapshot=False):
    if path.is_symlink() or not path.is_file():
        return ()
    return _review_input(path, now, snapshot=snapshot)[0]


def write_bundle(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        stream.write(encode(rows))
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def _snapshot_for_reader(path, day):
    if path.is_symlink() or not path.is_file():
        raise ValueError("The approved snapshot is not a regular file.")
    stat = path.stat()
    if stat.st_size > MAX_SHARED_BYTES:
        raise ValueError("Use a research bundle under 12 MB.")
    # Refresh across UTC day boundaries and when the sync provider replaces or
    # updates the file. Do not cache missing, invalid, or partial snapshots.
    revision = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return _read_snapshot_revision(path, day, revision)


@lru_cache(maxsize=3)
def _read_snapshot_revision(path, day, revision):
    return _review_input(path, day * 86400, snapshot=True)[0]


def shared_library(now=None, *, include_cloud=True):
    """Return bounded reader data and a non-sensitive configured snapshot status."""
    groups = []
    for source in (ASSET, pack_path()):
        try:
            if source.is_file() and not source.is_symlink():
                groups.append(_snapshot_for_reader(source, today(now)))
        except (OSError, ValueError):
            logging.warning("A local research bundle is invalid or unavailable")
    state = "not configured"
    configured = _configured_snapshot()
    if configured is not None:
        state = "unavailable"
        if configured.is_absolute() and configured.suffix.lower() == ".json":
            try:
                groups.append(_snapshot_for_reader(configured, today(now)))
                state = "connected"
            except (OSError, ValueError):
                logging.warning("The configured approved research snapshot is invalid or unavailable")
    if include_cloud and research_cloud.origin() is not None:
        try:
            approved_cloud_total()
            state = "connected"
        except (OSError, ValueError):
            if state != "connected":
                state = "unavailable"
    if len(groups) == 1:
        return groups[0], state
    return merge_rows(*groups, now=now, snapshot=True), state


def approved_cloud_total():
    base = research_cloud.origin()
    if base is None:
        return None
    return research_counts.decode_cloud(research_cloud.read(base, research_counts.MAX_METADATA_BYTES))


def shared_rows(now=None):
    # A grand total has no editing insight and must not influence clip ranking.
    return shared_library(now, include_cloud=False)[0]


def starter_hint(rows, now=None):
    # Freshness and platform balance matter. Old research stays reference-only.
    day = today(now)
    buckets = {platform: [] for platform in PLATFORMS}
    for platform, _, published, seen, seconds, _ in rows:
        if day - published <= 30 and day - seen <= 30:
            buckets[platform].append(seconds)
    sufficient = [sorted(values) for values in buckets.values() if len(values) >= 25]
    if len(sufficient) < 2:
        return None, 0
    return float(median([median(values) for values in sufficient])), sum(map(len,sufficient))


def summary(rows):
    counts = Counter(row[0] for row in rows)
    return [{"Platform": p, "Unique clips": count,
             "Typical length (sec)": median(row[4] for row in rows if row[0] == p)}
            for p, count in counts.items()]


def _review_input(path, now, *, snapshot=False):
    # A missing, oversized, or invalid input stops the entire compile.
    if path.is_symlink() or not path.is_file():
        raise ValueError("An approved bundle is unavailable or is a symbolic link.")
    with path.open("rb") as stream:
        data = stream.read((MAX_SHARED_BYTES if snapshot else MAX_BYTES) + 1)
    return read_bundle(data, now, snapshot=snapshot), data


def compile_reviewed(inbox, output, *, expected=None, now=None):
    """Preview or apply a bounded snapshot using only curator-approved JSON files."""
    inbox, output = Path(inbox), Path(output)
    if inbox.is_symlink() or not inbox.is_dir() or output.is_symlink():
        raise ValueError("Choose a real reviewed inbox and a regular snapshot path.")
    inbox = inbox.resolve()
    output = output.resolve()
    if output.is_relative_to(inbox):
        raise ValueError("Keep the published snapshot outside the reviewed inbox.")
    if not output.parent.is_dir() or (output.exists() and not output.is_file()):
        raise ValueError("Choose an existing snapshot folder and a regular JSON output path.")
    if output.suffix.lower() != ".json":
        raise ValueError("The snapshot output must end in .json.")
    if expected is not None and not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("Use the exact review ID from the preview.")
    # On OneDrive, one named curator is still required; this lock is machine-local.
    with FileLock(str(output) + ".compile.lock", timeout=2) if expected is not None else nullcontext():
        names = []
        for item in inbox.iterdir():
            if item.suffix.lower() == ".json":
                names.append(item)
                if len(names) > 20:
                    raise ValueError("Review no more than 20 contribution files per compile.")
        if not names:
            raise ValueError("No approved JSON contributions found.")
        base_rows, base_bytes = _review_input(output, now, snapshot=True) if output.exists() else ((), b"")
        review = hashlib.sha256(b"EZProp-reviewed-compile-v1\\0" + str(today(now)).encode() + b"\\0")
        review.update(b"base\\0" + hashlib.sha256(base_bytes).digest())
        # Keep one working index and sort once. Same-day ties favor the current snapshot.
        day, rows = today(now), {row[:2]: row for row in base_rows}
        observed = 0
        for path in sorted(names, key=lambda p: (p.name.casefold(), p.name)):
            approved, raw = _review_input(path, now)
            if not approved:
                raise ValueError("An approved contribution has no current observations.")
            observed += len(approved)
            review.update(path.name.encode("utf-8") + b"\\0" + hashlib.sha256(raw).digest())
            _merge_into(rows, approved, day)
        rows = _finish_rows(rows, MAX_SHARED_ROWS)
        packed = encode(rows)
        review.update(hashlib.sha256(packed).digest())
        review_id = review.hexdigest()
        if expected is not None:
            if expected != review_id:
                raise ValueError("The review changed. Preview again; the snapshot was not replaced.")
            if output.exists() and not _review_input(output, now, snapshot=True)[1] == base_bytes:
                raise ValueError("The current snapshot changed. Preview again.")
            if packed != base_bytes:
                write_bundle(output, rows)
        hint, hint_count = starter_hint(rows, now=now)
        return {"review_id": review_id, "files": len(names), "input_observations": observed,
                "snapshot_rows": len(rows), "bytes": len(packed), "platforms": dict(Counter(r[0] for r in rows)),
                "hint_seconds": hint, "hint_samples": hint_count, "applied": expected is not None}


def main():
    parser = argparse.ArgumentParser(description="Merge reviewed EZProp public research bundles without uploading anything.")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("inputs", nargs="*", type=Path)
    parser.add_argument("--reviewed-inbox", type=Path, help="Preview only the JSON files a curator approved.")
    parser.add_argument("--apply-review", metavar="REVIEW_ID", help="Publish only if the preview still matches.")
    args = parser.parse_args()
    try:
        if args.reviewed_inbox:
            if args.inputs:
                parser.error("Use either explicit inputs or --reviewed-inbox, not both.")
            print(json.dumps(compile_reviewed(args.reviewed_inbox, args.output, expected=args.apply_review),
                             indent=2, sort_keys=True))
            return
        if args.apply_review or not args.inputs:
            parser.error("Provide approved inputs or use --reviewed-inbox.")
        groups = [load_bundle(p, snapshot=True) if p.is_file() and not p.is_symlink()
                  else parser.error(f"Cannot open input: {p}") for p in args.inputs]
        rows = merge_rows(*groups, snapshot=True)
        if not rows:
            parser.error("No current eligible observations were found.")
        write_bundle(args.output, rows)
        print(f"Saved {len(rows)} unique observations.")
    except (OSError, ValueError, Timeout) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
