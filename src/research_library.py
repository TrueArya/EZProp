"""Private archive and portable, opt-in public research bundles. No network access."""
import argparse
from collections import Counter
from contextlib import closing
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

PLATFORMS = ("YouTube Shorts", "Dailymotion", "PeerTube")
MAX_ROWS, MAX_BYTES, KEEP_DAYS = 25_000, 4_000_000, 180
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


def read_bundle(data, now=None):
    if len(data) > MAX_BYTES:
        raise ValueError("Use a research bundle under 4 MB.")
    try:
        payload = json.loads(data)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Use a valid EZProp research bundle.") from exc
    if (not isinstance(payload, dict) or set(payload) != {"version", "rows"}
            or type(payload.get("version")) is not int or payload["version"] != 1
            or not isinstance(payload["rows"], list) or len(payload["rows"]) > MAX_ROWS):
        raise ValueError("This is not a supported EZProp research bundle.")
    day = today(now)
    if not all(check_row(row, day) for row in payload["rows"]):
        raise ValueError("The bundle has an invalid row or non-public fields.")
    return merge_rows(payload["rows"], now=now)


def merge_rows(*groups, now=None):
    day = today(now)
    rows = {}
    for group in groups:
        for raw in group:
            row = tuple(raw)
            key = row[:2]
            if row[3] < day - KEEP_DAYS:
                continue
            if key not in rows or row[3] > rows[key][3]:
                rows[key] = row
    return tuple(sorted(rows.values(), key=lambda row: (-row[3], row[0], row[1]))[:MAX_ROWS])


def encode(rows):
    return json.dumps({"version": 1, "rows": rows}, separators=(",", ":")).encode("ascii")


def load_bundle(path, now=None):
    if path.is_symlink() or not path.is_file():
        return ()
    with path.open("rb") as stream:
        return read_bundle(stream.read(MAX_BYTES+1), now)


def write_bundle(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        stream.write(encode(rows))
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def shared_rows(now=None):
    sources = [ASSET, pack_path()]
    location = os.getenv("EZPROP_RESEARCH_LIBRARY_FILE", "").strip()
    if location:
        configured = Path(location).expanduser()
        if configured.is_absolute():
            sources.append(configured)
    groups = []
    for source in sources:
        try:
            groups.append(load_bundle(source, now))
        except (OSError, ValueError):
            logging.warning("An optional shared research bundle is invalid or unavailable")
    return merge_rows(*groups, now=now)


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


def main():
    parser = argparse.ArgumentParser(description="Merge reviewed EZProp public research bundles without uploading anything.")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("inputs", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        groups = [load_bundle(p) if p.is_file() and not p.is_symlink()
                  else parser.error(f"Cannot open input: {p}") for p in args.inputs]
        rows = merge_rows(*groups)
        if not rows:
            parser.error("No current eligible observations were found.")
        write_bundle(args.output, rows)
        print(f"Saved {len(rows)} unique observations.")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
