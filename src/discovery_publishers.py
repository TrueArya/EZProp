"""Find public YouTube publishers and save explicit follows for the local profile."""
import json
import re
import tempfile
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from itertools import chain, islice, zip_longest
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import monotonic

from publisher_articles import article_feed_url

CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}\Z")
FOLLOW_LIMIT = 20
SEARCH_LIMIT = 12
SUPERHERO = re.compile(
    r"\b(?:superheroes?|marvel|mcu|avengers|spider man|spiderman|batman|superman|"
    r"wonder woman|justice league|x men|black panther|iron man|deadpool)\b"
)
_LIST_LOCK = threading.Lock()


@dataclass(frozen=True)
class Publisher:
    channel_id: str
    name: str
    topic: str = "Other"
    article_feed: str = ""
    sample_views: int | None = None
    sample_video: str = ""
    sample_likes: int | None = None
    sample_date: str = ""

    @property
    def url(self):
        if not CHANNEL_ID.fullmatch(self.channel_id):
            raise ValueError("Invalid YouTube channel ID.")
        return f"https://www.youtube.com/channel/{self.channel_id}"


def display_name(value):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if not unicodedata.category(c).startswith("C") else " " for c in value).split())[:100]


def publisher_key(name):
    return "".join(c for c in unicodedata.normalize("NFKC", name).casefold() if c.isalnum())


def _topic(query):
    query = query.strip()
    if not 1 <= len(query) <= 120:
        raise ValueError("Enter a topic or publisher name, up to 120 characters.")
    return query


def _lookup(query, limit):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    options = {"extract_flat": "in_playlist", "quiet": True, "no_warnings": True,
               "socket_timeout": 8, "retries": 0, "extractor_retries": 0,
               "playlistend": limit, "cachedir": False}
    try:
        with YoutubeDL(options) as downloader:
            result = downloader.extract_info(f"ytsearch{limit}:{query}", download=False) or {}
            return tuple(islice(result.get("entries") or (), limit))
    except DownloadError as error:
        raise RuntimeError("Publisher search is temporarily unavailable. Try again.") from error


def _pick(entries, limit, *, excluded_names=(), excluded_ids=(), excluded_handles=()):
    from youtube import VIDEO_ID, unavailable_reason, video_id, video_post_date, youtube_url

    names = {publisher_key(name) for name in excluded_names}
    ids = set(excluded_ids)
    handles = {handle.casefold() for handle in excluded_handles if handle.startswith("@")}
    results = []
    views, samples = {}, {}
    for item in entries:
        if not isinstance(item, dict) or unavailable_reason(item):
            continue
        channel_id = item.get("channel_id") or ""
        if not isinstance(channel_id, str) or not CHANNEL_ID.fullmatch(channel_id):
            continue
        name = display_name(item.get("channel") or item.get("uploader"))
        handle = str(item.get("uploader_id") or "").casefold()
        if not name or publisher_key(name) in names or handle in handles:
            continue
        count = item.get("view_count")
        if type(count) is int and count >= 0:
            views[channel_id] = max(count, views.get(channel_id, 0))
        weight = count if type(count) is int and count >= 0 else -1
        if weight > samples.get(channel_id, (-2,))[0]:
            try:
                ident = item.get("id")
                url = youtube_url(ident if isinstance(ident, str) and VIDEO_ID.fullmatch(ident)
                                  else video_id(item.get("url") or ""))
            except (TypeError, ValueError):
                url = ""
            likes = item.get("like_count")
            samples[channel_id] = (weight, url, likes if type(likes) is int and likes >= 0 else None,
                                   video_post_date(item) or "")
        if channel_id not in ids and len(results) < limit:
            ids.add(channel_id)
            results.append(Publisher(channel_id, name))
    return [replace(item, sample_views=views.get(item.channel_id), sample_video=samples[item.channel_id][1],
                    sample_likes=samples[item.channel_id][2], sample_date=samples[item.channel_id][3])
            for item in results]


def discover_publishers(query, **exclusions):
    return _pick(_lookup(_topic(query), 30), SEARCH_LIMIT, **exclusions)


@dataclass(frozen=True)
class DeepPublisherResults:
    publishers: tuple[Publisher, ...]
    searches: int
    failures: int


def deep_discover_publishers(query, **exclusions):
    query = _topic(query)
    terms = query.casefold().split()
    variants = (query, *(f"{query} {suffix}" for suffix in
                         ("interviews", "documentaries", "analysis", "news")
                         if suffix not in terms))

    def lookup(variant):
        try:
            return _lookup(variant, 45)
        except RuntimeError:
            return None

    batches = []
    failures = 0
    # Interleave the ranked results so a dominant channel or one variant doesn't
    # fill the list before the other searches get represented.
    with ThreadPoolExecutor(max_workers=3) as pool:
        for batch in pool.map(lookup, variants):
            if batch is None:
                failures += 1
            else:
                batches.append(batch)
    if failures == len(variants):
        raise RuntimeError("YouTube couldn't complete any searches. Try again.")
    entries = chain.from_iterable(zip_longest(*batches))
    return DeepPublisherResults(tuple(_pick(entries, 40, **exclusions)), len(variants), failures)


def themed_discover_publishers(kind, query="", **exclusions):
    """Broaden source discovery without changing the user's followed list."""
    profiles = {
        "movie": ("official movie clips studio", "classic western movie clips", "war film scenes",
                  "historical epic mythology film clips", "movie distributor archival film scenes",
                  "international cinema official scenes"),
        "video": ("documentary video channels", "history and archaeology explainers", "science and culture videos",
                  "interview archives", "global news video publishers", "independent short documentaries"),
    }
    if kind not in profiles:
        raise ValueError("Choose movie or video publishers.")
    topic = _topic(query) if query.strip() else ""
    variants = tuple(f"{topic} {term}".strip() for term in profiles[kind])

    def lookup(variant):
        try:
            entries = _lookup(variant, 45 if kind == "movie" else 30)
            if kind == "movie":
                from movie_discovery import EXCLUDE, SCENE, normalize
                return tuple(item for item in entries if isinstance(item, dict)
                             and (text := normalize(str(item.get("title") or "")))
                             and SCENE.search(text) and not EXCLUDE.search(text)
                             and (topic or not SUPERHERO.search(normalize(
                                 text + " " + display_name(item.get("channel") or item.get("uploader"))
                             ))))
            return entries
        except RuntimeError:
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lookup, variants))
    batches = [batch for batch in results if batch is not None]
    failures = len(results) - len(batches)
    if not batches:
        raise RuntimeError("YouTube couldn't complete these searches. Try again.")
    candidates = _pick(chain.from_iterable(zip_longest(*batches)), 60, **exclusions)
    return DeepPublisherResults(tuple(candidates), len(results), failures)


def ranked_publishers(*groups):
    """Rank channels by their highest-viewed matching upload, not lifetime views."""
    channels = {}
    for item in chain.from_iterable(groups):
        current = channels.get(item.channel_id)
        if (current is None or
                (item.sample_views is not None and
                 (current.sample_views is None or item.sample_views > current.sample_views))):
            channels[item.channel_id] = item
    return tuple(sorted(channels.values(), key=lambda item: (
        item.sample_views is None, -(item.sample_views or 0), item.name.casefold(), item.channel_id,
    )))


def auto_discover_publishers():
    channels, failed = [], 0
    for kind in ("movie", "video"):
        try:
            result = themed_discover_publishers(kind)
        except RuntimeError:
            failed += 1
        else:
            channels.extend(result.publishers)
            failed += bool(result.failures)
    return ranked_publishers(channels), failed


class PublisherDirectory:
    """Refresh automatically without blocking the Discover page."""
    def __init__(self, ttl=1800):
        self.ttl = ttl
        self.updated = None
        self.result = (), 0
        self.future = None
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ezprop-publishers")

    def get(self, refresh=False):
        with self.lock:
            if self.future is not None and self.future.done():
                try:
                    channels, failed = self.future.result()
                except Exception:
                    channels, failed = (), 2
                if failed and self.result[0]:
                    channels = ranked_publishers(channels, self.result[0])[:240]
                self.result = channels, failed
                self.updated = monotonic()
                self.future = None
            if self.future is None and (refresh or self.updated is None or
                                        monotonic() - self.updated >= self.ttl):
                self.future = self.pool.submit(auto_discover_publishers)
            return *self.result, self.future is not None


def load_publishers(path):
    try:
        with Path(path).open(encoding="utf-8") as stream:
            text = stream.read(65_537)
    except FileNotFoundError:
        return ()
    if len(text) > 65_536:
        raise ValueError("The followed-publishers list is too large.")
    rows = json.loads(text)
    if not isinstance(rows, list) or len(rows) > FOLLOW_LIMIT:
        raise ValueError("The followed-publishers list is invalid.")
    results = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) not in ({"channel_id", "name", "topic"},
                                                          {"channel_id", "name", "topic", "article_feed"}):
            raise ValueError("The followed-publishers list is invalid.")
        item = Publisher(**row)
        if (not isinstance(item.channel_id, str) or not CHANNEL_ID.fullmatch(item.channel_id)
                or not display_name(item.name) or not isinstance(item.topic, str)
                or len(item.topic) > 70 or item.channel_id in seen):
            raise ValueError("The followed-publishers list is invalid.")
        seen.add(item.channel_id)
        results.append(Publisher(item.channel_id, display_name(item.name), item.topic, article_feed_url(item.article_feed)))
    return tuple(results)


def update_publishers(path, *, follow=None, remove=None, articles=None):
    path = Path(path)
    with _LIST_LOCK:
        items = load_publishers(path)
        if follow is not None:
            follow.url  # Never persist a channel that can't produce a valid canonical URL.
            if not display_name(follow.name) or not isinstance(follow.topic, str) or len(follow.topic) > 70:
                raise ValueError("This publisher is missing a valid name or topic.")
            if any(item.channel_id == follow.channel_id for item in items):
                return items
            if len(items) >= FOLLOW_LIMIT:
                raise ValueError("You already follow 20 publishers. Unfollow one to add another.")
            items = (*items, replace(follow, article_feed=article_feed_url(follow.article_feed), sample_views=None))
        elif remove is not None:
            items = tuple(item for item in items if item.channel_id != remove)
        elif articles is not None:
            channel_id, feed = articles
            if not any(item.channel_id == channel_id for item in items):
                raise ValueError("Follow the publisher before adding its article feed.")
            url = article_feed_url(feed)
            items = tuple(replace(item, article_feed=url) if item.channel_id == channel_id else item
                          for item in items)
        else:
            return items
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as output:
            temp = Path(output.name)
            json.dump([{key: value for key, value in asdict(item).items() if key in {"channel_id", "name", "topic", "article_feed"}}
                       for item in items], output, ensure_ascii=False)
        try:
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
        return items
