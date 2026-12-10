"""Matched view comparisons from public metadata and locally measured, authorized footage."""
from collections import defaultdict
from contextlib import closing
import csv
import hashlib
import io
import json
import math
import re
import sqlite3
from pathlib import Path

SPECS = {
    "short": ("30 seconds or less", "Metadata only"),
    "description": ("Has a description", "Metadata only"),
    "tag": ("Has a tracked hashtag", "Metadata only"),
    "early_speech": ("Speech starts in the first second", "Video and audio analyzed"),
    "early_cut": ("Likely scene cut in the first 3 seconds", "Video and audio analyzed"),
    "early_sound": ("Audible sound in the first second", "Video and audio analyzed"),
}
PLATFORMS = ("YouTube Shorts", "Dailymotion", "PeerTube", "TikTok", "Instagram Reels",
             "Facebook Reels", "Twitch Clips", "Kick Clips", "Rumble", "Wikimedia Commons")
MEDIA_METRICS = ("early_speech", "early_cut", "early_sound")
LOCAL_MIN, SHARE_MIN, SHARE_CREATORS = 5, 20, 3
MAX_PAYLOAD = 2048
MAX_MEDIA_ROWS = 1000
MAX_GROUP_COUNT = 100_000


def metadata_rows(posts):
    for p in posts:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        stamp, measured = p.get("published"), p.get("observed_at")
        if type(stamp) is not int or type(measured) is not int or not 0 <= measured-stamp < 14*86400:
            continue
        duration = p.get("duration_seconds")
        desc, tags = p.get("has_description"), p.get("tags")
        yield dict(id=p["id"], platform=p.get("platform"), creator=p.get("channel"),
                   age=(measured-stamp)//86400, views=p.get("views"),
                   facts={"short": duration <= 30 if type(duration) in (int,float) and 0 < duration <= 180 else None,
                          "description": desc if type(desc) is bool else None,
                          "tag": bool(tags) if isinstance(tags,list) else None})


def age_bucket(age):
    return 0 if age < 3 else 1 if age < 8 else 2


def compare(records, *, shared=False):
    """Pair higher/lower views within the same platform, creator, and age bracket."""
    groups, seen = defaultdict(list), set()
    for r in records:
        id_, p, creator, age, views = (r.get(k) for k in ("id","platform","creator","age","views"))
        if (not isinstance(id_,str) or not isinstance(p,str) or not p or not isinstance(creator,str) or
                creator.strip().casefold() in ("","unknown") or type(age) is not int or not 0 <= age < 14 or
                type(views) is not int or views < 0 or (p,id_) in seen):
            continue
        seen.add((p,id_))
        groups[p,creator.strip().casefold(),age_bucket(age)].append((views,id_,r["facts"]))
    totals = defaultdict(lambda: [0,0,0,set()])
    for (p,creator,_), group in groups.items():
        if len(group) < 4:
            continue
        for metric in SPECS:
            # Rank only clips with known evidence for this metric; missing is not False.
            known = sorted((v,i,f[metric]) for v,i,f in group if type(f.get(metric)) is bool)
            if len(known) < 4:
                continue
            mid = len(known)//2
            lo_edge, hi_edge = known[mid-1][0], known[-mid][0]
            if lo_edge == hi_edge:
                below = [x for x in known if x[0] < lo_edge]
                above = [x for x in known if x[0] > hi_edge]
            else:
                below, above = known[:mid], known[-mid:]
            n = min(len(below),len(above))
            if not n:
                continue
            t = totals[metric]
            t[0] += sum(x[2] for x in above[-n:])
            t[1] += sum(x[2] for x in below[:n])
            t[2] += n
            t[3].add((p,creator))
    threshold = SHARE_MIN if shared else LOCAL_MIN
    return [(k,h,n,l,n,len(creators)) for k,(h,l,n,creators) in totals.items()
            if n >= threshold and (not shared or len(creators) >= SHARE_CREATORS)]


def checked_payload(rows):
    if not isinstance(rows,list) or not 1 <= len(rows) <= len(SPECS):
        raise ValueError("A comparison report needs at least one publishable pattern.")
    used = set()
    for r in rows:
        if (not isinstance(r,(list,tuple)) or len(r) != 6 or not isinstance(r[0],str)
                or r[0] not in SPECS or r[0] in used or not all(type(x) is int for x in r[1:])):
            raise ValueError("The comparison report contains fields other than approved pattern totals.")
        key,h,hn,l,ln,c = r
        if not (SHARE_MIN <= hn == ln <= MAX_GROUP_COUNT and 0 <= h <= hn and 0 <= l <= ln
                and SHARE_CREATORS <= c <= hn):
            raise ValueError("A shared comparison needs balanced samples from enough creators.")
        used.add(key)
    return sorted(rows, key=lambda r:r[0])


def pack(rows):
    return json.dumps({"v":1,"rows":checked_payload(rows)},separators=(",",":")).encode("ascii")


def unpack(raw):
    if len(raw)>MAX_PAYLOAD:
        raise ValueError("The comparison report is too large.")
    try:
        v = json.loads(raw)
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise ValueError("The comparison report is not valid JSON.") from exc
    if not isinstance(v,dict) or set(v) != {"v","rows"} or type(v["v"]) is not int or v["v"] != 1:
        raise ValueError("Only aggregate comparison reports are supported.")
    return checked_payload(v["rows"])


def read_manifest(raw):
    if len(raw) > 64_000:
        raise ValueError("The CSV is too large.")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if reader.fieldnames not in (["filename","platform","creator","age_days","views"],
                                  ["filename","platform","creator","age_days","views","public_id"]):
        raise ValueError("Use the CSV template and keep its five column names.")
    result = {}
    for n,r in enumerate(reader,start=2):
        name,p,c,age,views = (r.get(k) or "" for k in reader.fieldnames[:5])
        public_id=(r.get("public_id") or "").strip()
        if public_id and not re.fullmatch(r"[A-Za-z0-9_-]{3,64}",public_id):
            raise ValueError(f"Check the optional public clip ID on row {n}.")
        if (n>9 or None in r or not name or name in result or Path(name).name != name
                or "/" in name or "\\" in name or p not in PLATFORMS or not re.fullmatch(r"[\w .@-]{1,80}",c)
                or c.strip().casefold() in ("","unknown") or not re.fullmatch(r"\d{1,2}",age)
                or int(age) >= 14 or not re.fullmatch(r"\d{1,12}",views)):
            raise ValueError(f"Check CSV row {n}: exact filename, known platform and creator, age 0–13, and recorded views.")
        result[name] = {"platform":p,"creator":c,"age":int(age),"views":int(views),"public_id":public_id}
    if not result:
        raise ValueError("The CSV has no clip rows.")
    return result


def media_facts(notes):
    duration = notes.get("seconds",0)
    speech = notes.get("speech")
    first_speech = notes.get("first_speech")
    speech_known = (type(first_speech) in (float,int) and math.isfinite(first_speech)) or speech == "No clear speech" or notes.get("audio") == "no track"
    cut, sound = notes.get("first_cut"), notes.get("first_sound")
    return {"early_speech": type(first_speech) in (float,int) and first_speech <= 1 if duration >= 1 and speech_known else None,
            "early_cut": cut is not None and cut <= 3 if duration >= 3 else None,
            "early_sound": sound is not None and sound <= 1 if duration >= 1 else None}


def _path():
    from workspace import storage
    return storage() / "private-clip-comparisons.sqlite3"


def save_pairs(files, info, *, make_measure=None):
    from clip_study import MAX_BYTES, measure, speech_reader
    if not files or set(files) != set(info) or len(files) > 8:
        raise ValueError("Choose exactly the 1–8 video files listed in your CSV.")
    if sum(len(b) for b in files.values()) > 96*1024*1024:
        raise ValueError("Choose fewer videos; the combined 96 MB batch limit was exceeded.")
    run = make_measure or measure
    speech = speech_reader("") if make_measure is None else None
    results, chosen = {}, {}
    for name,data in files.items():
        if not 0 < len(data) <= MAX_BYTES:
            raise ValueError("Each clip must be nonempty and at most 32 MB.")
        ident = hashlib.sha256(data).hexdigest()
        if ident in chosen:
            if chosen[ident] != info[name]:
                raise ValueError("The same video appears twice with conflicting metrics.")
            continue
        chosen[ident] = info[name]
        notes = run(data,suffix=Path(name).suffix.lower(),deep=True,speech=speech)
        results[ident] = dict(id=ident,**info[name],facts=media_facts(notes))
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS paired (digest TEXT PRIMARY KEY, record TEXT NOT NULL)")
        db.executemany("INSERT INTO paired VALUES (?,?) ON CONFLICT(digest) DO UPDATE SET record=excluded.record",
                       ((k,json.dumps(v)) for k,v in results.items()))
        db.execute("DELETE FROM paired WHERE rowid IN (SELECT rowid FROM paired ORDER BY rowid DESC LIMIT -1 OFFSET ?)",(MAX_MEDIA_ROWS,))
    return len(results)


def media_rows():
    path = _path()
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
        return [json.loads(r[0]) for r in db.execute("SELECT record FROM paired ORDER BY rowid DESC LIMIT ?",(MAX_MEDIA_ROWS,))]
