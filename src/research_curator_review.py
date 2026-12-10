"""Manual curator review on the enrolled Windows PC. Only totals leave the vault."""
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
from urllib import error, request

from filelock import FileLock

import research_cloud as cloud
import research_counts as counts
import research_brain as brain
from research_curator import MAX_INBOX, SUBMISSION
from research_library import MAX_BYTES, PLATFORMS, today


def vault():
    return Path(os.environ["LOCALAPPDATA"]) / "EZProp" / "Research" / "CuratorReview"


def enrollment():
    from workspace import local_mode
    if os.name != "nt" or not os.environ.get("LOCALAPPDATA") or not local_mode():
        return None
    path = vault() / "owner.dpapi"
    if not path.is_file() or path.is_symlink():
        return None
    try:
        with path.open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            return None
        value = json.loads(cloud._windows_crypt(raw))
        if (not isinstance(value, dict) or set(value) != {"origin", "owner"}
                or not cloud.ORIGIN_RE.fullmatch(value["origin"])
                or not cloud.KEY_RE.fullmatch(value["owner"])):
            return None
        return value["origin"], value["owner"]
    except (TypeError, ValueError, OSError):
        return None


@dataclass(frozen=True)
class Preview:
    name: str
    digest: str
    observed: str
    platforms: tuple
    eligible: int
    new: int
    rows: tuple = field(repr=False)
    valid: bool = True
    signals: tuple = field(default=(), repr=False)


class Curator:
    def __init__(self, origin, owner, folder):
        if not cloud.ORIGIN_RE.fullmatch(origin) or not cloud.KEY_RE.fullmatch(owner):
            raise ValueError("Invalid curator enrollment.")
        self.origin, self.owner = origin, owner
        self.path = Path(folder) / (sha256(origin.encode()).hexdigest()[:20] + ".sqlite3")

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=3)) as db:
            db.execute("BEGIN IMMEDIATE")
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK (id=1), salt BLOB, published INTEGER)")
                db.execute("INSERT OR IGNORE INTO meta VALUES (1, ?, 0)", (secrets.token_bytes(32),))
                db.execute("CREATE TABLE IF NOT EXISTS seen (key BLOB PRIMARY KEY) WITHOUT ROWID")
                db.execute("CREATE TABLE IF NOT EXISTS decision (name TEXT PRIMARY KEY, status TEXT)")
                db.execute("""CREATE TABLE IF NOT EXISTS learning (
                    key BLOB PRIMARY KEY, platform TEXT, cohort BLOB, observed INTEGER, age INTEGER,
                    band INTEGER, known INTEGER, yes INTEGER) WITHOUT ROWID""")
                db.execute("""CREATE TABLE IF NOT EXISTS result_outbox (
                    name TEXT PRIMARY KEY, payload TEXT NOT NULL) WITHOUT ROWID""")
                yield db

    def http(self, path, *, limit, payload=None, reader=None, submission=None):
        if not path.startswith("/v1/"):
            raise ValueError("Invalid research route.")
        headers = {"Authorization": "Bearer " + (reader or self.owner), "User-Agent": "EZProp-Research/1.0"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if submission:
            headers["X-EZProp-Bundle"] = submission
        try:
            opener = request.build_opener(cloud._NoRedirect())
            with opener.open(request.Request(self.origin + path, headers=headers, data=payload,
                                             method="PUT" if payload is not None else "GET"), timeout=6) as r:
                if r.status != (204 if payload is not None else 200):
                    raise OSError("Unexpected research gateway reply.")
                data = r.read(limit + 1)
        except error.HTTPError as exc:
            if exc.code == 404 and path == "/v1/curator/contribution-result":
                raise FileNotFoundError("This submission has no active private receipt.") from None
            if exc.code == 403:
                raise OSError("The gateway rejected this curator or reader enrollment.") from None
            if exc.code == 409 and path == "/v1/curator/inbox":
                raise OSError("The cloud inbox is full. The operator must archive reviewed files before refreshing.") from None
            raise OSError(f"The research gateway could not complete this request (HTTP {exc.code}).") from None
        except (error.URLError, TimeoutError):
            raise OSError("Could not reach the private research gateway.") from None
        if len(data) > limit:
            raise ValueError("The research gateway reply was too large.")
        return data

    def inbox(self):
        names = json.loads(self.http("/v1/curator/inbox", limit=8192))
        if (not isinstance(names, list) or len(names) > MAX_INBOX
                or not all(isinstance(n, str) and SUBMISSION.fullmatch(n) for n in names)):
            raise ValueError("Invalid cloud inbox list.")
        with self.db() as db:
            decided = {r[0] for r in db.execute("SELECT name FROM decision")}
        return tuple(sorted(set(names) - decided))

    def get(self, name):
        if not SUBMISSION.fullmatch(name):
            raise ValueError("Invalid research submission.")
        return self.http("/v1/curator/inbox/" + name, limit=MAX_BYTES)

    @staticmethod
    def identities(db, rows):
        salt = db.execute("SELECT salt FROM meta WHERE id=1").fetchone()[0]
        return [hmac.digest(salt, (row[0] + ":" + row[1]).encode("ascii"), "sha256") for row in rows]

    @staticmethod
    def new_keys(db, keys):
        found = set()
        for i in range(0, len(keys), 500):
            chunk = keys[i:i+500]
            placeholders = ",".join("?" * len(chunk))
            found.update(r[0] for r in db.execute("SELECT key FROM seen WHERE key IN (" + placeholders + ")", chunk))
        return [key for key in keys if key not in found]

    def preview(self, name):
        raw = self.get(name)
        try:
            rows, signals = brain.decode_submission(raw)
        except ValueError:
            return Preview(name, sha256(raw).hexdigest(), "", (), 0, 0, (), False)
        breakdown = Counter(r[0] for r in rows)
        day = max((r[3] for r in rows), default=None)
        observed = date.fromordinal(date(1970, 1, 1).toordinal() + day).isoformat() if day is not None else ""
        with self.db() as db:
            new = len(self.new_keys(db, self.identities(db, rows)))
        return Preview(name, sha256(raw).hexdigest(), observed, tuple(sorted(breakdown.items())), len(rows), new, rows, signals=signals)

    def decide(self, name, digest, allow=None):
        # Fetch and validate the exact bytes again. A review cannot silently apply to new data.
        item = self.preview(name)
        if item.digest != digest:
            raise ValueError("The submission changed. Load it again before deciding.")
        return self._decide(item, allow)

    def _decide(self, item, allow):
        with self.db() as db:
            if db.execute("SELECT 1 FROM decision WHERE name=?", (item.name,)).fetchone():
                raise ValueError("This submission has already been reviewed on this PC.")
            added,accepted = [],0
            if allow is not None:
                if not item.valid or not item.rows:
                    raise ValueError("This submission has no eligible clips to approve.")
                chosen = set(allow)
                if not chosen or not chosen <= set(PLATFORMS) or not chosen <= dict(item.platforms).keys():
                    raise ValueError("Select the platforms you have permission to approve.")
                rows = [r for r in item.rows if r[0] in chosen]
                accepted=len(rows)
                added = self.new_keys(db, self.identities(db, rows))
                total = db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
                counts.encode(total + len(added))
                db.executemany("INSERT INTO seen VALUES (?)", ((key,) for key in added))
                salt=db.execute("SELECT salt FROM meta WHERE id=1").fetchone()[0]
                key_for=dict(zip((r[:2] for r in rows),self.identities(db,rows)))
                day=today()
                db.execute("DELETE FROM learning WHERE observed < ?",(day-28,))
                for ident,obs,age,band,cohort,known,yes in item.signals:
                    if ident not in key_for or obs < day-28:
                        continue
                    group=hmac.digest(salt,cohort.encode(),"sha256")
                    key=key_for[ident]
                    # Keep the more informative measurement. On equal evidence prefer newer observation.
                    prior=db.execute("SELECT known, observed FROM learning WHERE key=?",(key,)).fetchone()
                    if prior and (prior[0].bit_count(),prior[1])>=(known.bit_count(),obs):
                        continue
                    db.execute("INSERT OR REPLACE INTO learning VALUES (?,?,?,?,?,?,?,?)",
                               (key,ident[0],group,obs,age,band,known,yes))
            status="rejected" if allow is None else "approved"
            db.execute("INSERT INTO decision VALUES (?, ?)", (item.name,status))
            db.execute("INSERT INTO result_outbox VALUES (?,?)",
                       (item.name,json.dumps({"status":status,"accepted":accepted,"added":len(added)})))
        return len(added)

    def pending_receipts(self):
        with self.db() as db:
            return db.execute("SELECT COUNT(*) FROM result_outbox").fetchone()[0]

    def send_receipts(self, *, limit=8, only=None):
        with self.db() as db:
            if only:
                todo=list(db.execute("SELECT name,payload FROM result_outbox WHERE name=?",(only,)))
            else:
                todo=list(db.execute("SELECT name,payload FROM result_outbox ORDER BY name LIMIT ?",(limit,)))
        sent=0
        for name,payload in todo:
            try:
                self.http("/v1/curator/contribution-result",limit=0,payload=payload.encode(),submission=name)
                sent+=1
            except FileNotFoundError:
                # The gateway supports receipts; old submissions did not carry one.
                pass
            except (OSError,ValueError):
                continue
            with self.db() as db:
                db.execute("DELETE FROM result_outbox WHERE name=? AND payload=?",(name,payload))
        return sent

    def totals(self):
        with self.db() as db:
            total = db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
            sent = db.execute("SELECT published FROM meta WHERE id=1").fetchone()[0]
        return total, sent

    def publish(self, reader, expected_total):
        if not reader or reader == self.owner or not cloud.KEY_RE.fullmatch(reader):
            raise ValueError("Connect a separate reader key before publishing.")
        with FileLock(str(self.path) + ".publish.lock", timeout=2), self.db() as db:
            total = db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
            last = db.execute("SELECT published FROM meta WHERE id=1").fetchone()[0]
            if total != expected_total or total <= last:
                raise ValueError("The approved total changed. Refresh and confirm again.")
            raw = self.http("/v1/approved", limit=counts.MAX_METADATA_BYTES, reader=reader)
            if raw == b'{"version":1,"rows":[]}':
                raise ValueError("Publishing is paused until the count-only Cloudflare gateway is deployed.")
            current = counts.decode(raw)
            if current == last:
                self.http("/v1/curator/approved", limit=0, payload=counts.encode(total))
                if counts.decode(self.http("/v1/approved", limit=counts.MAX_METADATA_BYTES, reader=reader)) != total:
                    raise OSError("Publication could not be verified. Refresh before trying again.")
            elif current != total:
                raise ValueError("The cloud total differs from this PC's ledger. No total was overwritten.")
            db.execute("UPDATE meta SET published=? WHERE id=1", (total,))
        cloud._fetch.cache_clear()
        return total

    @staticmethod
    def _metadata(db):
        total=db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
        stored=db.execute("SELECT hex(key),platform,hex(cohort),age,band,known,yes FROM learning WHERE observed>=?",
                          (today()-28,))
        return brain.pack(total,brain.compile_rows(stored))

    def learning_metadata(self):
        with self.db() as db:
            return self._metadata(db)

    def publish_learning(self, reader, expected_payload):
        if not reader or reader == self.owner or not cloud.KEY_RE.fullmatch(reader):
            raise ValueError("Connect a separate reader key before publishing.")
        with FileLock(str(self.path)+".publish.lock",timeout=2), self.db() as db:
            payload=self._metadata(db)
            if expected_payload != payload:
                raise ValueError("The approved metadata changed. Refresh and confirm again.")
            total,_=brain.unpack(payload)
            last=db.execute("SELECT published FROM meta WHERE id=1").fetchone()[0]
            endpoint="/v1/approved/learning"
            current=self.http(endpoint,limit=brain.MAX_BRAIN_BYTES,reader=reader)
            current_total,current_rows=brain.unpack(current)
            if current_total not in {total,last} or current_total > total:
                raise ValueError("The cloud total differs from this PC's ledger. Nothing was overwritten.")
            if brain.pack(current_total,current_rows)!=payload:
                self.http("/v1/curator/learning",limit=0,payload=payload)
                if brain.pack(*brain.unpack(self.http(endpoint,limit=brain.MAX_BRAIN_BYTES,reader=reader)))!=payload:
                    raise OSError("Learning metadata could not be verified after publication.")
            db.execute("UPDATE meta SET published=? WHERE id=1",(total,))
        cloud._fetch.cache_clear()
        brain.invalidate()
        return total
