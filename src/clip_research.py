"""Bounded, metadata-only short video research across public platforms."""
import csv
import io
import json
import os
import logging
import re
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener

EXTRA_PLATFORMS = ("Instagram Reels", "Facebook Reels", "Twitch Clips", "Kick Clips", "Rumble")
IMPORT_NAME = "authorized-clip-observations.json"
IMPORT_LIMIT = 256_000
TARGET = 200
WINDOW = 12 * 60 * 60
SLOT_SECONDS = 2 * 60 * 60


def research_slot(now):
    """Six common UTC research slots per 12 hours: 33, 33, 34, 33, 33, 34."""
    slot = int(now) // SLOT_SECONDS
    phase = slot % (WINDOW // SLOT_SECONDS)
    budget = TARGET * (phase + 1) // 6 - TARGET * phase // 6
    return slot, budget, (slot + 1) * SLOT_SECONDS
RESET_POLL_SECONDS = 5


def _reset_path(path):
    return path.with_name("research-quota-reset.json")


def quota_reset_state(path):
    from picker_learning import read_json_local
    prefs = read_json_local(_reset_path(path), 4096)
    if not isinstance(prefs, dict):
        return 0, 0
    requested, claimed = prefs.get("requested"), prefs.get("claimed")
    if type(requested) is not int or type(claimed) is not int or not 0 <= claimed <= requested:
        return 0, 0
    return requested, claimed


def request_quota_reset(path, now):
    from filelock import FileLock, Timeout
    from pipeline import write_json
    target = _reset_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(target)+".lock", timeout=2):
            requested, claimed = quota_reset_state(path)
            if requested and now < requested + SLOT_SECONDS:
                return False
            # Last batch may have started this same second; don't count it in the new allowance.
            write_json(target, {"requested": int(now)+1, "claimed": claimed})
            return True
    except Timeout as exc:
        raise OSError("The researcher is busy; try again.") from exc


def claim_quota_reset(path, now):
    from filelock import FileLock, Timeout
    from pipeline import write_json
    requested, claimed = quota_reset_state(path)
    if not claimed < requested <= now < requested + WINDOW:
        return False
    target = _reset_path(path)
    try:
        with FileLock(str(target)+".lock", timeout=2):
            requested, claimed = quota_reset_state(path)
            if not claimed < requested <= now < requested + WINDOW:
                return False
            write_json(target, {"requested": requested, "claimed": requested})
            return True
    except Timeout:
        return False


def active_quota_reset(path, now):
    requested, _ = quota_reset_state(path)
    return requested if requested and requested <= now < requested + WINDOW else None


YT_EXTRA = ("Reuters", "CBSNews", "NBCNews", "NPR", "CNBC", "veritasium", "FirstWeFeast",
            "TODAY", "AssociatedPress", "PBSNewsHour", "NatGeo", "hubermanlab", "MOVIECLIPS",
            "FocusFeatures", "UniversalPictures", "WIRED", "SkyNews", "Vox", "TEDEd")


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get(endpoint, params, headers=None):
    # Fixed API endpoints only; block redirects, especially for authenticated requests.
    req = Request(endpoint + "?" + urlencode(params), headers={"Accept": "application/json", **(headers or {})})
    with build_opener(NoRedirects).open(req, timeout=7) as stream:
        data = stream.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("Public video listing is too large.")
    return json.loads(data)


def _count(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None


def _iso_stamp(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(dt.timestamp()) if dt.tzinfo else None
    except (AttributeError, TypeError, ValueError, OSError, OverflowError):
        return None


def _public_record(platform, key, channel, title, description, duration, stamp, views, likes, now, *, dislikes=None, comments=None):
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
            "published": stamp, "duration_seconds": round(duration, 1),
            "views": views if type(views) is int and views >= 0 else None,
            "likes": _count(likes), "dislikes": _count(dislikes), "comments": _count(comments),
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
            for item in batch if item][:60]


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
                                    row.get("likes"), now, dislikes=row.get("dislikes"))
            if record:
                samples.append(record)
    return samples[:50]


def twitch_config():
    client = os.getenv("EZPROP_TWITCH_CLIENT_ID", "").strip()
    token = os.getenv("EZPROP_TWITCH_APP_TOKEN", "").strip()
    channels = tuple(dict.fromkeys(os.getenv("EZPROP_TWITCH_BROADCASTER_IDS", "").replace(",", " ").split()))[:6]
    if (re.fullmatch(r"[a-zA-Z0-9_-]{8,128}", client)
            and re.fullmatch(r"[a-zA-Z0-9_.-]{8,256}", token)
            and channels and all(re.fullmatch(r"[0-9]{1,20}", channel) for channel in channels)):
        return client, token, channels
    return None


def twitch(now):
    config = twitch_config()
    if not config:
        return []
    client, token, channels = config
    headers = {"Client-Id": client, "Authorization": f"Bearer {token}"}
    start = datetime.fromtimestamp(now - 7 * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stop = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    samples = []
    for channel in channels:
        try:
            rows = _get("https://api.twitch.tv/helix/clips", {
                "broadcaster_id": channel, "first": 4, "started_at": start, "ended_at": stop,
            }, headers).get("data", [])
        except (OSError, ValueError, AttributeError):
            break
        if not isinstance(rows, list):
            continue
        for row in rows[:4]:
            if not isinstance(row, dict) or row.get("broadcaster_id") != channel:
                continue
            # Keep count and duration only. No clip text, chat, URL, footage, or creator display name.
            record = _public_record("Twitch Clips", row.get("id"), channel, "Clip", "",
                                    row.get("duration"), _iso_stamp(row.get("created_at")),
                                    row.get("view_count"), None, now)
            if record:
                record.update(source="twitch_api", title_words=0)
                samples.append(record)
    return samples[:24]


def parse_observations(raw, now):
    """Opt-in, local-only observations that the operator has permission to use."""
    if len(raw) > IMPORT_LIMIT:
        raise ValueError("Use a CSV under 250 KB.")
    required = {"platform", "id", "publisher", "published_at", "duration_seconds"}
    optional = ("views", "likes", "dislikes", "comments")
    def number(value):
        value = value.strip()
        return int(value) if re.fullmatch(r"[0-9]{1,12}", value) else None

    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        fields = reader.fieldnames or []
        if (not required.issubset(fields) or len(set(fields)) != len(fields)
                or set(fields) - required - set(optional)):
            raise ValueError("Use the observation CSV columns shown below.")
        result = {}
        for ix, row in enumerate(reader):
            if ix >= 500:
                raise ValueError("Use at most 500 observation rows.")
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"Observation row {ix + 2} has the wrong number of columns.")
            platform, ident, publisher = (row[key].strip() for key in ("platform", "id", "publisher"))
            if platform.casefold() == "kick":
                platform = "Kick Clips"
            if platform not in EXTRA_PLATFORMS or not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", ident):
                raise ValueError(f"Observation row {ix + 2} has an unsupported platform or post ID.")
            if not re.fullmatch(r"[\w. -]{1,80}", publisher):
                raise ValueError(f"Observation row {ix + 2} needs a publisher name or ID.")
            stamp = _iso_stamp(row["published_at"].strip())
            duration = row["duration_seconds"].strip()
            if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?", duration) or stamp is None:
                raise ValueError(f"Observation row {ix + 2} needs a duration and timezone-aware publication time.")
            counts = {key: number(row.get(key, "")) for key in optional}
            if any(row.get(key, "").strip() and counts[key] is None for key in optional):
                raise ValueError(f"Observation row {ix + 2} has an invalid count. Leave unavailable values blank.")
            record = _public_record(platform, ident, publisher, "Clip", "", float(duration), stamp,
                                    counts["views"], counts["likes"], now,
                                    dislikes=counts["dislikes"], comments=counts["comments"])
            if record:
                result[record["id"]] = {**record, "source": "local_import", "observed_at": now, "title_words": 0}
        if not result:
            raise ValueError("No eligible 8–180 second observations from the last 14 days.")
        return list(result.values())
    except (UnicodeError, csv.Error) as exc:
        raise ValueError("Use a valid UTF-8 CSV.") from exc


def import_path():
    from workspace import storage
    return storage() / IMPORT_NAME


def usable_twitch(item, now):
    stamp = item.get("observed_at")
    return (item.get("source") != "twitch_api"
            or (bool(twitch_config()) and type(stamp) is int and 0 <= now - stamp < WINDOW))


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
    supplemental = state.get("supplemental", ())
    metrics = {}
    for item in (*rows, *supplemental):
        if now - item.get("published", 0) > 14 * 86400:
            continue
        key = item["platform"]
        field = metrics.setdefault(key, Counter())
        for metric in ("views", "likes", "dislikes", "comments"):
            field[metric] += _count(item.get(metric)) is not None
    return {"total": len(rows), "platforms": dict(Counter(r["platform"] for r in rows)),
            "descriptions": sum(r.get("has_description", False) for r in rows),
            "with_hashtags": sum(bool(r.get("tags")) for r in rows),
            "target": TARGET, "imported": dict(Counter(r["platform"] for r in supplemental)),
            "metrics": metrics}


def _quota_context(state,now,reset_at):
    from social_suggestions import recent_posts
    history={p["id"]:p for p in recent_posts(state,now) if "id" in p and usable_twitch(p,now)}
    fresh={p["id"] for p in coverage(state,now) if p["id"] in history}
    for key in tuple(history):
        if key.startswith("YouTube:") and key.split(":",1)[1] in history:
            history.pop(key.split(":",1)[1])
    fresh.intersection_update(history)
    used=len(fresh) if reset_at is None else sum(history[key]["observed_at"]>=reset_at for key in fresh)
    return history,fresh,max(0,TARGET-used)


def manual_allowance(path,state,now):
    reset_at=active_quota_reset(path,now)
    _,fresh,remaining=_quota_context(state,now,reset_at)
    return len(fresh),remaining,reset_at


def quota_cycle(path, stop, now, sources=None, youtube=None, *, batch_limit=None, reset_at=None, extra=False,
                unlimited=False, on_saved=None):
    from pipeline import write_json
    from social_suggestions import CHANNELS, read_cache, scrape_public_shorts
    state = read_cache(path)
    history,fresh_ids,remaining=_quota_context(state,now,reset_at)
    cycle_ids = set()
    saved_ids = set()
    channels = tuple(dict.fromkeys((*CHANNELS, *YT_EXTRA)))
    start = state["next_group"] % len(channels)
    next_group = start
    initial = len(fresh_ids)
    cap = batch_limit if batch_limit is not None else TARGET
    ceiling = initial + (cap if unlimited else min(remaining,cap))
    if initial >= ceiling or stop.is_set():
        return initial
    alternate = batch_limit is not None and research_slot(now)[0] % 2 != 0
    # Leave some room for Shorts in both paced and full quota modes.
    reserve = min(10, max(0, ceiling - initial) // 3) if batch_limit is not None else (
        24 if not any(history[k].get("platform") == "YouTube Shorts" for k in fresh_ids if k in history) else 0)
    def record(rows, limit=TARGET):
        added = 0
        for item in rows:
            if added >= limit or len(fresh_ids) >= ceiling:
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
        write_json(path, {"posts": posts, "checked": state["checked"] if extra else now,
                          "next_group": next_group, "quota_version": 2 if batch_limit is not None else 1})
        if on_saved is not None:
            saved_ids.update(post["id"] for post in posts if post["id"] in cycle_ids)
            on_saved(len(saved_ids))
        try:
            from research_library import archive_posts, enabled
            if enabled():
                archive_posts((history[key] for key in cycle_ids), now,
                              path=path.with_name("public-research.sqlite3"))
        except (OSError, sqlite3.Error):
            logging.warning("Public clip research refreshed, but its archive could not be written.")

    def yt(channel):
        fn = youtube or scrape_public_shorts
        if youtube is None:
            rows = fn(channel,stop,now,limit=8,allowed=channels)
        else:
            rows = fn(channel,stop,now)
        return [{**row,"id":"YouTube:"+row["id"],"platform":"YouTube Shorts"} for row in rows]
    with ThreadPoolExecutor(max_workers=4) as pool:
        suppliers = (dailymotion, peertube) if sources is None else sources
        public = [pool.submit(provider, now) for provider in suppliers]
        # Give the opt-in source a small share without crowding out the default feeds.
        twitch_job = pool.submit(twitch, now) if sources is None and twitch_config() else None
        if twitch_job:
            record(twitch_job.result(), limit=min(4 if batch_limit is not None else 20, max(0, ceiling - reserve - len(fresh_ids))))
        # Save intermediate passes so progress is visible while the longer YouTube lookup runs.
        for job in (reversed(public) if alternate else public):
            if stop.is_set():
                return len(fresh_ids)
            # Leave room for at least some Shorts even where the open platforms are very active.
            record(job.result(), limit=max(0,ceiling-reserve-len(fresh_ids)))
        save()
        channel_budget = len(channels) if batch_limit is None else min(8, len(channels))
        for offset in range(0,channel_budget,4):
            if stop.is_set() or len(fresh_ids) >= ceiling:
                break
            group = [channels[(start+i)%len(channels)] for i in range(offset, min(channel_budget,offset+4))]
            for rows in pool.map(yt,group):
                record(rows)
            next_group = (start+offset+len(group))%len(channels)
            save()
        if batch_limit is not None and len(fresh_ids) < ceiling and not stop.is_set():
            for job in (reversed(public) if alternate else public):
                record(job.result())
            save()
    if batch_limit is not None and not stop.is_set():
        try:
            from research_library import submit_new_observations
            submit_new_observations((history[key] for key in cycle_ids), now)
        except (OSError, ValueError, sqlite3.Error):
            logging.warning("Public research was collected, but auto-share could not send the batch.")
    return len(fresh_ids)
