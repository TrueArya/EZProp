"""Bounded, metadata-only short video research across public platforms."""
import json
import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import unescape
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener

TARGET = 100
WINDOW = 12 * 60 * 60
RETRY = 2 * 60 * 60
YT_EXTRA = ("Reuters", "CBSNews", "NBCNews", "NPR", "CNBC", "veritasium", "FirstWeFeast",
            "TODAY", "AssociatedPress", "PBSNewsHour", "NatGeo", "hubermanlab", "MOVIECLIPS",
            "FocusFeatures", "UniversalPictures", "WIRED", "SkyNews", "Vox", "TEDEd")


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get(endpoint, params):
    # Only call fixed, credential-free public API endpoints. Ignore redirects and cap the response.
    req = Request(endpoint + "?" + urlencode(params), headers={"Accept": "application/json"})
    with build_opener(NoRedirects).open(req, timeout=7) as stream:
        data = stream.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("Public video listing is too large.")
    return json.loads(data)


def _public_record(platform, key, channel, title, description, duration, stamp, views, likes, now):
    from social_suggestions import GENERIC, LOOKBACK_SECONDS, STOP_WORDS, TAG, WORDS
    if (not isinstance(key,str) or not re.fullmatch(r"[\w-]{3,64}",key,re.ASCII)
            or not isinstance(title,str) or not title.strip()
            or type(duration) not in (int,float) or not 8 <= duration <= 180
            or type(stamp) is not int or not now - LOOKBACK_SECONDS <= stamp <= now + 600):
        return None
    title = title[:300]
    description = unescape(re.sub(r"<[^>]*>", " ", description[:6000])) if isinstance(description,str) else ""
    visible = re.sub(r"https?://\S+", "", title + "\n" + description)
    tags = {}
    for match in TAG.finditer(visible):
        tag = match[1]
        name = tag.casefold().replace("_", "")
        if len(name) >= 3 and not name.isdecimal() and name not in GENERIC | STOP_WORDS:
            tags.setdefault(name, tag)
        if len(tags) >= 24:
            break
    return {"id": f"{platform}:{key}", "platform": platform, "channel": str(channel or "Unknown")[:80],
            "published": stamp, "views": views if type(views) is int and views >= 0 else None,
            "likes": likes if type(likes) is int and likes >= 0 else None,
            "tags": list(tags.values()), "title_words": len(WORDS.findall(TAG.sub("", title))),
            "has_description": bool(description.strip()),
            "description_words": len(WORDS.findall(TAG.sub("", description)))}


def dailymotion(now):
    fields = "id,title,description,duration,created_time,views_total,owner.username,owner.verified"
    samples = []
    for category in ("tech","sport","news"):
        try:
            rows = _get("https://api.dailymotion.com/videos",
                        {"fields": fields, "channel": category, "sort": "recent", "limit": 100}).get("list", [])
        except (OSError, URLError, ValueError, AttributeError):
            continue
        for row in rows[:100]:
            if not isinstance(row,dict) or row.get("owner.verified") is not True:
                continue
            item = _public_record("Dailymotion", row.get("id"), row.get("owner.username"), row.get("title"),
                                  row.get("description"), row.get("duration"), row.get("created_time"),
                                  row.get("views_total"), None, now)
            if item:
                samples.append(item)
    # Prefer a range of publishers instead of letting one active channel fill the report.
    buckets = {}
    for item in samples:
        buckets.setdefault(item["channel"], []).append(item)
    from itertools import zip_longest
    return [item for batch in zip_longest(*(v[:12] for v in buckets.values()))
            for item in batch if item][:40]


def peertube(now):
    samples = []
    for term in ("short film", "animation", "history"):
        try:
            rows = _get("https://sepiasearch.org/api/v1/search/videos",
                        {"search": term, "count": 45, "sort": "-publishedAt", "durationMax": 180,
                         "nsfw": "false"}).get("data", [])
        except (OSError, URLError, ValueError, AttributeError):
            continue
        for row in rows[:45]:
            if not isinstance(row,dict) or row.get("nsfw") is True:
                continue
            try:
                dt = datetime.fromisoformat(row["publishedAt"].replace("Z","+00:00"))
                if not dt.tzinfo:
                    continue
                stamp = int(dt.timestamp())
            except (KeyError, TypeError, AttributeError, OSError, OverflowError, ValueError):
                continue
            channel = row.get("channel") or {}
            if not isinstance(channel,dict):
                continue
            record = _public_record("PeerTube", row.get("uuid"), channel.get("displayName"), row.get("name"),
                                    row.get("description"), row.get("duration"), stamp, row.get("views"),
                                    row.get("likes"), now)
            if record:
                samples.append(record)
    return samples[:36]


def coverage(state, now):
    items = {}
    for p in state.get("posts", []):
        if not isinstance(p,dict) or not isinstance(p.get("platform"),str) or not p.get("id"):
            continue
        stamp = p.get("observed_at")
        if type(stamp) is int and 0 <= now - stamp < WINDOW:
            items[p["id"]] = p
    return list(items.values())


def report(state, now):
    rows = coverage(state, now)
    return {"total": len(rows), "platforms": dict(Counter(r["platform"] for r in rows)),
            "descriptions": sum(r.get("has_description", False) for r in rows),
            "with_hashtags": sum(bool(r.get("tags")) for r in rows),
            "target": TARGET}


def quota_cycle(path, stop, now, sources=None, youtube=None):
    from pipeline import write_json
    from social_suggestions import CHANNELS, read_cache, recent_posts, scrape_public_shorts
    state = read_cache(path)
    history = {p["id"]: p for p in recent_posts(state,now) if "id" in p}
    fresh_ids = {p["id"] for p in coverage(state,now)}
    cycle_ids = set()
    for key in tuple(history):
        if key.startswith("YouTube:") and key.split(":",1)[1] in history:
            history.pop(key.split(":",1)[1])
    channels = tuple(dict.fromkeys((*CHANNELS, *YT_EXTRA)))
    start = state["next_group"] % len(channels)
    next_group = start
    use_youtube = not any(history[k].get("platform") == "YouTube Shorts" for k in fresh_ids if k in history)
    def record(rows, limit=TARGET):
        added = 0
        for item in rows:
            if added >= limit or len(fresh_ids) >= TARGET:
                break
            key = item["id"]
            if key in cycle_ids or key in fresh_ids:
                continue
            cycle_ids.add(key)
            fresh_ids.add(key)
            legacy_key = key.split(":",1)[1] if key.startswith("YouTube:") else ""
            previous = history.get(key, {}) or history.pop(legacy_key, {})
            sample = {**item, "observed_at": now}
            when, before, after = previous.get("observed_at"), previous.get("views"), sample.get("views")
            if type(when) is int and now - when >= 6 * 3600 and type(before) is int and type(after) is int and after >= before:
                sample["added_views_per_day"] = (after - before) * 86400 / (now - when)
            history[key] = sample
            added += 1
        return added

    def save():
        if stop.is_set():
            return
        # Old posts remain useful for the established hashtag suggestions but never count as new work.
        posts = sorted(history.values(), key=lambda p: (p.get("observed_at",0), p["published"]),
                       reverse=True)[:700]
        write_json(path, {"posts":posts,"checked":now,"next_group":next_group,"quota_version":1})

    def yt(channel):
        fn = youtube or scrape_public_shorts
        if youtube is None:
            rows = fn(channel,stop,now,limit=6,allowed=channels)
        else:
            rows = fn(channel,stop,now)
        return [{**row,"id":"YouTube:"+row["id"],"platform":"YouTube Shorts"} for row in rows]
    with ThreadPoolExecutor(max_workers=4) as pool:
        suppliers = (dailymotion, peertube) if sources is None else sources
        public = [pool.submit(provider, now) for provider in suppliers]
        # Save intermediate passes so progress is visible while the longer YouTube lookup runs.
        for job in public:
            if stop.is_set():
                return len(fresh_ids)
            # Leave room for at least some Shorts even where the open platforms are very active.
            record(job.result(), limit=max(0,(TARGET-24 if use_youtube else TARGET)-len(fresh_ids)))
        save()
        for offset in range(0,len(channels),4):
            if stop.is_set() or len(fresh_ids) >= TARGET:
                break
            group = [channels[(start+i)%len(channels)] for i in range(offset, min(len(channels),offset+4))]
            for rows in pool.map(yt,group):
                record(rows)
            next_group = (start+offset+len(group))%len(channels)
            save()
    return len(fresh_ids)
