"""Compact opt-in research signals, private deduplication and trusted aggregate hints."""
import hashlib
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic

import research_patterns as patterns

FIELDS = tuple(patterns.SPECS)
SIGNAL_LIMIT = 3000
MAX_BRAIN_BYTES = 2304
HASH = re.compile(r"[a-f0-9]{32}\Z")
_pulls = {}
_pull_lock = Lock()
_pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix="ezprop-learning")


def build_submission(rows, posts, *, now=None, media=()):
    from research_library import encode, public_row, today
    day = today(now)
    eligible = {tuple(r):r for r in rows}
    output = {}
    clips = {(m["platform"], m.get("public_id")):m for m in media if m.get("public_id")}
    for post in posts:
        row = public_row(post,day)
        if not row or row not in eligible or row[5] is None or not 0 <= row[3]-row[2] < 14:
            continue
        creator = post.get("channel")
        if not isinstance(creator,str) or creator.strip().casefold() in ("","unknown"):
            continue
        platform, ident = row[:2]
        channel = " ".join(creator.casefold().split()).removeprefix("@")
        cohort = hashlib.sha256((platform+"\0"+channel).encode()).hexdigest()[:32]
        facts = {"short": post["duration_seconds"] <= 30, "description":post.get("has_description"),
                 "tag": bool(post["tags"]) if isinstance(post.get("tags"),list) else None}
        pubid = post["id"].removeprefix(("YouTube" if platform=="YouTube Shorts" else platform)+":")
        match = clips.get((platform,pubid))
        if (match and match["views"] == post.get("views") and
                match["age"] == (post["observed_at"]-post["published"])//86400 and
                " ".join(match["creator"].casefold().split()).removeprefix("@") == channel):
            facts.update({k:v for k,v in match["facts"].items() if k in patterns.MEDIA_METRICS})
        yes = sum(1<<i for i,k in enumerate(FIELDS) if facts.get(k) is True)
        known = sum(1<<i for i,k in enumerate(FIELDS) if type(facts.get(k)) is bool)
        output[(platform,ident)] = (platform,ident,cohort,known,yes)
        if len(output) >= SIGNAL_LIMIT:
            break
    if not output:
        return encode(rows)
    return json.dumps({"version":2,"rows":rows,"signals":list(output.values())},separators=(",",":")).encode("ascii")


def decode_submission(raw, now=None):
    from research_library import MAX_BYTES, MAX_ROWS, check_row, merge_rows, read_bundle, today
    if len(raw)>MAX_BYTES:
        raise ValueError("Submission exceeds its size limit.")
    try:
        data = json.loads(raw)
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise ValueError("Invalid research submission.") from exc
    if isinstance(data,dict) and data.get("version")==1:
        return read_bundle(raw,now=now), ()
    day = today(now)
    if (not isinstance(data,dict) or set(data)!={"version","rows","signals"} or type(data["version"]) is not int
            or data["version"]!=2 or not isinstance(data["rows"],list) or not 0<len(data["rows"])<=MAX_ROWS
            or not all(check_row(r,day) for r in data["rows"])
            or not isinstance(data["signals"],list) or not 0<len(data["signals"])<=SIGNAL_LIMIT):
        raise ValueError("Invalid learning contribution.")
    rows=merge_rows(data["rows"],now=now)
    allowed={tuple(row[:2]):row for row in data["rows"]}
    if len(allowed) != len(data["rows"]):
        raise ValueError("Repeated clips in a learning contribution.")
    selected={tuple(row[:2]) for row in rows}
    signals, used = [], set()
    for s in data["signals"]:
        if (not isinstance(s,list) or len(s)!=5 or not all(isinstance(x,str) for x in s[:3])
                or not HASH.fullmatch(s[2]) or not all(type(x) is int for x in s[3:])
                or not 0 < s[3] < 1<<len(FIELDS) or s[4]<0 or s[4]&~s[3]):
            raise ValueError("Invalid learning signal.")
        identity=tuple(s[:2])
        r=allowed.get(identity)
        if identity in used or not r or r[5] is None or not 0<=r[3]-r[2]<14:
            raise ValueError("A learning signal must match one eligible public observation.")
        used.add(identity)
        if identity in selected:
            signals.append((identity,r[3],r[3]-r[2],r[5],s[2],s[3],s[4]))
    return rows,tuple(signals)


def compile_rows(records):
    return patterns.compare((dict(id=identity,platform=platform,creator=cohort,age=age,views=band,
               facts={k:bool(yes&(1<<i)) for i,k in enumerate(FIELDS) if known&(1<<i)})
               for identity,platform,cohort,age,band,known,yes in records),shared=True)


def pack(total, rows):
    from research_counts import encode
    encode(total)
    out=patterns.checked_payload(rows) if rows else []
    if any(2*r[2]>total for r in out):
        raise ValueError("Pattern sample exceeds the approved unique clip total.")
    return json.dumps({"v":3,"n":total,"rows":out},separators=(",",":")).encode("ascii")


def unpack(raw):
    if len(raw)>MAX_BRAIN_BYTES:
        raise ValueError("Learning metadata too large.")
    try:
        obj=json.loads(raw)
        if not isinstance(obj,dict) or set(obj)!={"v","n","rows"} or type(obj["v"]) is not int or obj["v"]!=3 or not isinstance(obj["rows"],list):
            raise ValueError
        return obj["n"],json.loads(pack(obj["n"],obj["rows"]))["rows"]
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise ValueError("Invalid approved learning metadata.") from exc


def _fetch(origin, reader):
    import research_cloud as cloud
    if cloud.origin()!=origin or cloud.role_key("READER")!=reader:
        return ()
    try:
        return tuple(tuple(row) for row in unpack(cloud._call(
            origin,"READER","/v1/approved/learning",max_size=MAX_BRAIN_BYTES,timeout=2,key=reader))[1])
    except (OSError,ValueError):
        return ()


def active_rows(projects=None):
    from workspace import local_mode
    from research_library import read_shared_enabled
    import research_cloud as cloud
    if not local_mode() or not read_shared_enabled(projects):
        return ()
    origin, reader = cloud.origin(), cloud.role_key("READER")
    if not origin or not reader:
        return ()
    tag=hashlib.sha256(reader.encode()).digest()
    tick=int(monotonic())//600
    key=origin,tag
    with _pull_lock:
        previous,future=_pulls.get(key,(None,None))
        if previous!=tick:
            # Do not use a stale aggregate while refreshing after a permission change.
            if len(_pulls)>=4 and key not in _pulls:
                del _pulls[next(iter(_pulls))]
            future=_pool.submit(_fetch,origin,reader)
            _pulls[key]=(tick,future)
        return future.result() if future.done() else ()


def invalidate():
    with _pull_lock:
        _pulls.clear()


def strong(rows):
    """Conservative gate for small preferences, not a causal or calibrated confidence claim."""
    result={}
    for key,h,nh,l,nl,c in rows:
        if min(nh,nl)<60 or c<5:
            continue
        a,b=(h+.5)/(nh+1),(l+.5)/(nl+1)
        gap=a-b
        noise=math.sqrt(a*(1-a)/nh + b*(1-b)/nl)
        if abs(gap)>=.12 and abs(gap)>2*noise:
            result[key]=gap
    return result


def creation_tip(rows):
    flags=strong(rows)
    for key,tip in (("early_speech","try getting to your first spoken line within a second"),
                    ("early_cut","test a purposeful visual change in the first three seconds")):
        if flags.get(key,0)>0:
            return f"Optional editing idea from shared comparisons: {tip}. Keep any necessary context."
    return ""


def discovery_bias(stories, posts, rows, identify):
    flags=strong(rows)
    if not any(k in flags for k in ("short","description","tag")):
        return {}
    from time import time
    now=time()
    byid={r["id"].split(":",1)[-1]:r["facts"]
          for r in patterns.metadata_rows(p for p in posts if isinstance(p,dict) and p.get("platform")=="YouTube Shorts"
              and type(p.get("observed_at")) is int and 0<=now-p["observed_at"]<14*86400)}
    bias={}
    for story in stories:
        if not story.recording:
            continue
        try:
            known=byid.get(identify(story.recording))
        except ValueError:
            continue
        if known:
            bias[story.recording]=min(.12,sum(abs(gap)*.12 for key,gap in flags.items()
                              if type(known.get(key)) is bool and known[key]==(gap>0)))
    return bias
