"""Local, bounded research on public Shorts metadata; never send user clip text."""
import logging
import math
import os
import re
import statistics
import sqlite3
import time
from datetime import date
from itertools import islice

from filelock import FileLock, Timeout

CHANNELS = ("BBCNews", "SkyNews", "Vox", "NASA", "CBCNews", "WIRED",
            "ChrisWillx", "ColinandSamir", "TEDEd")
LOOKBACK_SECONDS = 14 * 24 * 60 * 60
CACHE_NAME = "shorts-trends.json"
TAG = re.compile(r"(?<![\w#])#([^\W_][\w]{1,39})", re.UNICODE)
WORDS = re.compile(r"[^\W_]+", re.UNICODE)
GENERIC = {"shorts", "youtubeshorts", "viral", "viralvideo", "trending", "fyp",
           "foryou", "foryoupage", "explore", "explorepage", "reels", "tiktok", "news",
           "shortvideo", "video", "edit", "love", "fun", "trend", "clips", "official"}
STOP_WORDS = {"the", "and", "you", "this", "that", "with", "what", "where", "why",
              "how", "have", "from", "your", "they", "when", "then", "for", "are", "was"}


def active():
    from workspace import local_mode
    return local_mode() and os.getenv("EZPROP_SHORTS_RESEARCH", "1").lower() not in {"0", "false", "off"}


def cache_path():
    from workspace import storage
    return storage() / CACHE_NAME


def read_cache(path):
    import json
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("posts"), list):
            return {
                "posts": data["posts"],
                "checked": data.get("checked", 0) if type(data.get("checked")) is int else 0,
                "next_group": data.get("next_group", 0) if type(data.get("next_group")) is int else 0,
                "quota_version": data.get("quota_version", 0),
            }
    except (OSError, ValueError):
        pass
    return {"checked": 0, "next_group": 0, "posts": []}


def local_cache():
    if not active():
        return {"posts": []}
    from clip_research import import_path, usable_twitch
    from picker_learning import read_json_local
    now = time.time()
    state = read_cache(cache_path())
    state["posts"] = [p for p in state["posts"] if isinstance(p, dict) and usable_twitch(p, now)]
    observations = read_json_local(import_path(), 1_000_000)
    state["supplemental"] = recent_posts({"posts": observations if isinstance(observations, list) else []}, now)
    return state


def metadata_sample(info, channel, now):
    from youtube import VIDEO_ID, unavailable_reason, video_post_date
    identifier = info.get("id", "")
    if (not isinstance(identifier, str) or not VIDEO_ID.fullmatch(identifier)
            or info.get("availability") not in {None, "public"} or unavailable_reason(info)):
        return None
    duration = info.get("duration")
    posted = video_post_date(info)
    if type(duration) not in {int, float} or not 0 < duration <= 180 or not posted:
        return None
    day = (date.fromisoformat(posted) - date(1970, 1, 1)).days
    published = day * 86400
    if not now - LOOKBACK_SECONDS <= published <= now + 86400:
        return None
    title = (info.get("title") or "")[:300]
    description = (info.get("description") or "")[:6000]
    visible = re.sub(r"https?://\S+", "", title + "\n" + description)
    tags = {}
    for match in TAG.finditer(visible):
        tag = match[1]
        clean = tag.replace("_", "").casefold()
        if clean not in GENERIC and clean not in STOP_WORDS and len(clean) >= 3 and not clean.isdecimal():
            tags.setdefault(clean, tag)
        if len(tags) == 24:
            break
    views, likes = (info.get(k) for k in ("view_count", "like_count"))
    return {"id": identifier, "channel": channel, "published": published,
            "duration_seconds": round(duration, 1),
            "views": views if type(views) is int and views >= 0 else None,
            "likes": likes if type(likes) is int and likes >= 0 else None,
            "tags": list(tags.values()), "title_words": len(WORDS.findall(TAG.sub("", title))),
            "has_description": bool(description.strip()),
            "description_words": len(WORDS.findall(TAG.sub("", description)))}


def scrape_public_shorts(channel, stop, now, *, limit=3, allowed=CHANNELS):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError
    from youtube import VIDEO_ID

    if channel not in allowed:
        return []
    limit = max(1, min(8, limit))
    if not re.fullmatch(r"[A-Za-z0-9_.-]{2,64}", channel):
        return []
    options = {"quiet": True, "no_warnings": True, "noprogress": True, "skip_download": True,
               "ignoreerrors": True, "ignore_no_formats_error": True, "socket_timeout": 5,
               "cachedir": False, "retries": 0, "extractor_retries": 0, "fragment_retries": 0}
    try:
        with YoutubeDL(dict(options, extract_flat="in_playlist", playlistend=limit)) as ydl:
            listing = ydl.extract_info(f"https://www.youtube.com/@{channel}/shorts", download=False) or {}
            ids = [item["id"] for item in islice(listing.get("entries") or (), limit) if item
                   and isinstance(item.get("id"), str) and VIDEO_ID.fullmatch(item["id"])]
    except (DownloadError, OSError):
        return []
    samples = []
    with YoutubeDL(dict(options, noplaylist=True)) as ydl:
        for identifier in ids:
            if stop.is_set():
                break
            try:
                info = ydl.extract_info(f"https://www.youtube.com/shorts/{identifier}", download=False) or {}
                if item := metadata_sample(info, channel, now):
                    samples.append(item)
            except (DownloadError, OSError):
                continue
    return samples


def recent_posts(cache, now):
    return [p for p in cache.get("posts", ()) if isinstance(p, dict)
            and type(p.get("published")) is int
            and now - LOOKBACK_SECONDS <= p["published"] <= now + 86400]


def research_cycle(path, stop, now, collect=scrape_public_shorts):
    from pipeline import write_json

    old = read_cache(path)
    start = int(old.get("next_group", 0)) % len(CHANNELS)
    records = {p["id"]: p for p in recent_posts(old, now) if "id" in p}
    observed = 0
    for i in range(3):
        if stop.is_set():
            return 0
        for sample in collect(CHANNELS[(start + i) % len(CHANNELS)], stop, now):
            previous = records.get(sample["id"], {})
            sample = {**sample, "observed_at": now}
            previous_time = previous.get("observed_at")
            previous_views, views = previous.get("views"), sample.get("views")
            if (type(previous_time) is int and now - previous_time >= 6 * 3600
                    and type(views) is int and type(previous_views) is int and views >= previous_views):
                sample["added_views_per_day"] = (views - previous_views) * 86400 / (now - previous_time)
            records[sample["id"]] = sample
            observed += 1
    if not stop.is_set():
        posts = sorted(records.values(), key=lambda p: p["published"], reverse=True)[:240]
        write_json(path, {"checked": now if observed else old["checked"],
                          "next_group": (start + 3) % len(CHANNELS), "posts": posts})
    return observed


def research_worker(stop):
    from clip_research import (RESET_POLL_SECONDS, SLOT_SECONDS, claim_quota_reset,
                               manual_allowance, quota_cycle, research_slot)
    from pipeline import write_json
    from research_library import archive_posts, enabled
    from clip_study import watch_research_batch
    import research_runs

    path = cache_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with FileLock(str(path.with_suffix(".lock"))).acquire(timeout=0):
            research_runs.recover(path)
            while not stop.is_set():
                now = int(time.time())
                if active() and (manual := research_runs.claim(path,now)):
                    try:
                        research_runs.run_batch(path,stop,manual,now)
                    except Exception:
                        logging.exception("Manual public clip research failed")
                    continue
                slot, budget, next_check = research_slot(now)
                state = read_cache(path)
                if enabled() and not path.with_name("public-research.sqlite3").exists():
                    try:
                        archive_posts(state["posts"], now, path=path.with_name("public-research.sqlite3"))
                    except (OSError, sqlite3.Error):
                        logging.warning("Could not initialize the public clip research archive.")
                # Persist the attempt before any network work. A reopen in this UTC slot
                # does not retry it; missed slots are never backfilled.
                due = state.get("quota_version") != 2 or state["checked"] // SLOT_SECONDS != slot
                reset = claim_quota_reset(path, now) if active() else False
                if due or reset:
                    try:
                        if due:
                            write_json(path, {**state, "quota_version": 2, "checked": now})
                        options = {}
                        _, remaining, since = manual_allowance(path, state, now)
                        if since is not None:
                            options["reset_at"] = since
                        if reset and not due:
                            options["extra"] = True
                        if remaining:
                            quota_cycle(path, stop, now, batch_limit=budget, **options)
                    except Exception:
                        logging.exception("Public clip research could not refresh")
                    if not stop.is_set() and active() and manual_allowance(path, read_cache(path), now)[1]:
                        try:
                            watch_research_batch(stop, slot)
                        except (OSError, ValueError, sqlite3.Error):
                            logging.warning("Background clip study could not refresh.")
                stop.wait(max(1, min(RESET_POLL_SECONDS, next_check - time.time())))
            research_runs.stop(path)
    except Timeout:
        return
    except OSError:
        logging.warning("Public Shorts research cache is unavailable")


def typical_title_words(cache, now=None):
    lengths = [post["title_words"] for post in recent_posts(cache, time.time() if now is None else now)
               if type(post.get("title_words")) is int and post["title_words"] > 0]
    return max(6, min(12, round(statistics.median(lengths)))) if len(lengths) >= 5 else 9


def short_title(text, word_limit=9):
    text = " ".join((text or "").split())
    first = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text, maxsplit=1)[0]
    words = first.split()
    if len(words) <= word_limit and len(first) <= 100:
        return first
    shortened = " ".join(words[:word_limit])
    if len(shortened) > 99:
        shortened = shortened[:99].rsplit(" ", 1)[0] if " " in shortened[:99] else shortened[:99]
    return shortened.rstrip(".,;:!?") + "\u2026"


def topic_hashtags(text, cache, now=None):
    """Rank only clip-relevant tags observed with public reach, not invented or platform-wide trends."""
    now = time.time() if now is None else now
    terms = WORDS.findall(text.casefold()[:7000])
    phrases = {"".join(terms[i:i + size]) for i in range(len(terms))
               for size in range(1, min(5, len(terms) - i) + 1)}
    evidence = {}
    seen = set()
    for p in recent_posts(cache, now):
        vid = p.get("id")
        if not vid or vid in seen or type(p.get("views")) is not int or p["views"] <= 0:
            continue
        seen.add(vid)
        days = max(1.0, (now - p["published"]) / 86400)
        activity = math.log1p(p["views"] / days) / math.sqrt(days)
        growth = p.get("added_views_per_day")
        if type(growth) in (float, int) and 0 <= growth <= p["views"] * 4:
            activity += 0.5 * math.log1p(growth)
        likes = p.get("likes")
        if type(likes) is int and 0 <= likes <= p["views"]:
            activity += 0.5 * math.log1p(likes / days) / math.sqrt(days)
        for tag in set(p.get("tags", [])):
            clean = tag.replace("_", "").casefold()
            if clean in phrases and len(clean) >= 4 and clean not in GENERIC and clean not in STOP_WORDS:
                row = evidence.setdefault(clean, {"tag": "#" + tag, "posts": 0, "channels": set(), "score": 0.0})
                row["posts"] += 1
                row["channels"].add(p["channel"])
                row["score"] += activity
    ranked = sorted(evidence.values(), key=lambda row: (
        -len(row["channels"]), -row["posts"], -row["score"], row["tag"].casefold(),
    ))
    return [row["tag"] for row in ranked[:3]]
