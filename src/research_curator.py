"""Owner-only UTC approval. Run on a single curator; desktop clients never call this."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

from filelock import FileLock, Timeout

import research_counts

from research_library import (MAX_SHARED_ROWS, PLATFORMS, _finish_rows, _merge_into,
                              _review_input, encode, today, write_bundle)

DAY = 86400
HOLD = 2 * DAY
SUBMISSION = re.compile(r"ezprop-contribution-[0-9a-f]{32}[.]json")
MAX_INBOX = 100


def tick(inbox, output, ledger, platforms, *, now=None):
    now = int(time.time() if now is None else now)
    boundary = now // DAY * DAY
    allow = set(platforms)
    if not allow or not allow <= set(PLATFORMS):
        raise ValueError("Explicitly allow only platforms with confirmed redistribution permission.")
    inbox, output, ledger = map(Path, (inbox, output, ledger))
    if any(path.is_symlink() for path in (inbox, output, ledger)):
        raise ValueError("Curator paths must not be symbolic links.")
    inbox, output, ledger = (path.resolve() for path in (inbox, output, ledger))
    if (not inbox.is_dir() or not output.parent.is_dir() or not ledger.parent.is_dir()
            or output.suffix.lower() != ".json" or ledger.suffix.lower() != ".sqlite3"
            or output.is_relative_to(inbox) or ledger.is_relative_to(inbox)
            or ledger.parent.is_relative_to(output.parent)
            or inbox.is_relative_to(output.parent)):
        raise ValueError("Use separate incoming, curator-only ledger, and approved-reader folders.")
    with FileLock(str(output) + ".compile.lock", timeout=2):
        names = []
        for item in inbox.iterdir():
            if SUBMISSION.fullmatch(item.name):
                names.append(item)
                if len(names) > MAX_INBOX:
                    raise ValueError("Curator inbox has more than 100 submissions; archive processed files.")
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS receipt (
                name TEXT PRIMARY KEY, sha TEXT NOT NULL, seen INTEGER NOT NULL, approved INTEGER NOT NULL
            )""")
            missing = {row[0] for row in db.execute("SELECT name FROM receipt")} - {p.name for p in names}
            db.executemany("DELETE FROM receipt WHERE name = ?", ((name,) for name in missing))
            base, before = _review_input(output, now, snapshot=True) if output.exists() else ((), b"")
            rows = {row[:2]: row for row in base}
            day = today(now)
            waiting = approved = rejected = 0
            for path in sorted(names):
                try:
                    incoming, raw = _review_input(path, now)
                except (OSError, ValueError):
                    incoming = ()
                if not incoming or any(row[0] not in allow for row in incoming):
                    db.execute("DELETE FROM receipt WHERE name = ?", (path.name,))
                    rejected += 1
                    continue
                sha = hashlib.sha256(raw).hexdigest()
                item = db.execute("SELECT sha, seen, approved FROM receipt WHERE name = ?", (path.name,)).fetchone()
                if item is None or item[0] != sha:
                    db.execute("INSERT OR REPLACE INTO receipt VALUES (?,?,?,0)", (path.name, sha, now))
                    waiting += 1
                elif item[2]:
                    continue
                elif item[1] + HOLD > boundary:
                    waiting += 1
                else:
                    _merge_into(rows, incoming, day)
                    db.execute("UPDATE receipt SET approved = ? WHERE name = ?", (boundary, path.name))
                    approved += 1
            result = _finish_rows(rows, MAX_SHARED_ROWS) if approved else base
            if (approved or before) and encode(result) != before:
                write_bundle(output, result)
            return {"pending": waiting, "approved": approved, "excluded": rejected,
                    "shared_clips": len(result), "utc_boundary": boundary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("inbox", "output", "ledger"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--metadata-output", type=Path, help="Export only the approved grand total.")
    parser.add_argument("--allow-platform", action="append", required=True, choices=PLATFORMS)
    args = parser.parse_args()
    try:
        if args.metadata_output is not None:
            target = args.metadata_output.resolve()
            protected = [args.output.resolve(), args.ledger.resolve(), args.inbox.resolve()]
            if target.suffix.lower() != ".json" or target in protected or target.is_relative_to(protected[2]):
                raise ValueError("Use a separate metadata JSON output outside the inbox.")
        result = tick(args.inbox, args.output, args.ledger, args.allow_platform)
        if args.metadata_output is not None:
            from tempfile import NamedTemporaryFile
            import os
            with NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                temp = Path(stream.name)
                stream.write(research_counts.encode(result["shared_clips"]))
            try:
                os.replace(temp,target)
            finally:
                temp.unlink(missing_ok=True)
        print(json.dumps(result))
    except (OSError, ValueError, sqlite3.Error, Timeout) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
