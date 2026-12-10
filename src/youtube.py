import os
from datetime import datetime, timezone
from contextlib import nullcontext
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pipeline import DATA, import_source, read_json, write_json

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
ENGAGEMENT_FIELDS = ("view_count", "like_count", "dislike_count")
VIDEO_ID = re.compile(r"[\w-]{11}", flags=re.ASCII)
MAX_LINK_DOWNLOAD_BYTES = 1024 ** 3
_LINK_LIMIT_MESSAGE = "Video link downloads are limited to 1 GiB. Choose a shorter video."


class LinkDownloadLimit(ValueError):
    pass


def _check_link_size(size):
    if type(size) is int and size > MAX_LINK_DOWNLOAD_BYTES:
        raise LinkDownloadLimit(_LINK_LIMIT_MESSAGE)


def _link_progress_limit():
    component_bytes = {}

    def check(status):
        if status.get("status") not in {"downloading", "finished"}:
            return
        size = status.get("downloaded_bytes")
        if type(size) is int and size >= 0:
            name = status.get("filename") or status.get("tmpfilename") or ""
            component_bytes[name] = max(component_bytes.get(name, 0), size)
            _check_link_size(sum(component_bytes.values()))

    return check


def video_post_date(entry):
    """Use upload/publication metadata only, never the time we fetched it."""
    for field in ("upload_date", "release_date"):
        value = entry.get(field)
        if isinstance(value, str) and re.fullmatch(r"[0-9]{8}", value):
            try:
                return datetime.strptime(value, "%Y%m%d").date().isoformat()
            except ValueError:
                pass
    for field in ("release_timestamp", "timestamp"):
        value = entry.get(field)
        if type(value) in {int, float} and value > 0:
            try:
                return datetime.fromtimestamp(value, timezone.utc).date().isoformat()
            except (OverflowError, OSError, ValueError):
                pass
    return None


def youtube_url(identifier):
    return f"https://www.youtube.com/watch?v={identifier}"


def video_id(url):
    error = "Enter a YouTube video link, such as https://www.youtube.com/watch?v=VIDEO_ID."
    try:
        parts = urlsplit(url.strip())
        if parts.scheme not in {"http", "https"} or parts.port or parts.username is not None:
            raise ValueError(error)
    except ValueError as problem:
        raise ValueError(error) from problem
    path = parts.path.rstrip("/")
    if parts.hostname == "youtu.be":
        identifier = path.removeprefix("/")
    elif parts.hostname in YOUTUBE_HOSTS:
        if path == "/watch":
            identifier = parse_qs(parts.query).get("v", [""])[0]
        elif path.startswith(("/shorts/", "/live/", "/embed/")):
            identifier = path.split("/")[-1] if path.count("/") == 2 else ""
        else:
            identifier = ""
    else:
        identifier = ""
    if not VIDEO_ID.fullmatch(identifier):
        raise ValueError(error)
    return identifier


def unavailable_reason(info, *, incomplete=False):
    if info.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
        return "Choose an available recording after the stream has finished processing."
    if info.get("availability") in {"private", "needs_auth", "premium_only", "subscriber_only"}:
        return "Choose a video that is accessible without signing in."
    if (info.get("age_limit") or 0) >= 18:
        return "Choose a video that is accessible without age verification."
    return None


def search_youtube(query):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    query = query.strip()
    if not query:
        return []
    options = {"extract_flat": "in_playlist", "quiet": True, "socket_timeout": 8,
               "retries": 0, "extractor_retries": 0}
    try:
        with YoutubeDL(options) as downloader:
            result = downloader.extract_info(f"ytsearch10:{query}", download=False)
    except DownloadError as error:
        raise RuntimeError("YouTube search is unavailable right now. Try again or use a video link.") from error
    videos = []
    seen = set()
    for entry in result.get("entries", ()):
        if not entry or unavailable_reason(entry) or not entry.get("title"):
            continue
        identifier = entry.get("id") or ""
        if not VIDEO_ID.fullmatch(identifier) or identifier in seen:
            continue
        seen.add(identifier)
        videos.append({
            "url": youtube_url(identifier),
            "title": entry["title"], "channel": entry.get("channel") or entry.get("uploader"),
            "channel_id": entry.get("channel_id"), "uploader_id": entry.get("uploader_id"),
            "duration": entry.get("duration"),
            "post_date": video_post_date(entry),
            **{field: entry[field] for field in ENGAGEMENT_FIELDS if entry.get(field) is not None},
        })
    if videos:
        with ThreadPoolExecutor(max_workers=4) as pool:
            videos = list(pool.map(add_engagement_counts, videos))
    return videos


def add_engagement_counts(video):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    options = {
        "quiet": True, "no_warnings": True, "socket_timeout": 5,
        "retries": 0, "extractor_retries": 0, "noplaylist": True,
        "ignore_no_formats_error": True,
        "extractor_args": {"youtube": {"skip": ["hls", "dash"]}},
    }
    try:
        with YoutubeDL(options) as downloader:
            details = downloader.extract_info(video["url"], download=False) or {}
    except DownloadError:
        return video
    return {
        **video,
        "post_date": video_post_date(details) or video.get("post_date"),
        **{field: details[field] for field in ENGAGEMENT_FIELDS if details.get(field) is not None},
    }


def link_thumbnail(url, identifier=None):
    if identifier and re.fullmatch(r"[\w-]{11}", identifier, flags=re.ASCII):
        return f"https://i.ytimg.com/vi/{identifier}/mqdefault.jpg"
    try:
        parts = urlsplit(url or "")
        if parts.scheme == "https" and parts.hostname and parts.username is None:
            return url
    except ValueError:
        pass
    return None


def import_video_link(url, *, projects=None, measure=nullcontext, ideology="", on_details=None):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError, sanitize_filename

    class SingleVideoDownloader(YoutubeDL):
        def process_ie_result(self, ie_result, download=True, extra_info=None):
            if ie_result.get("_type") in {"playlist", "multi_video"}:
                raise ValueError("Enter a link to one video.")
            return super().process_ie_result(ie_result, download, extra_info)

        def process_info(self, info_dict):
            parts = info_dict.get("requested_formats") or [info_dict]
            _check_link_size(sum(part["filesize"] for part in parts
                                 if type(part.get("filesize")) is int and part["filesize"] > 0))
            if on_details is not None:
                on_details(info_dict.get("title"), link_thumbnail(info_dict.get("thumbnail"), identifier))
            return super().process_info(info_dict)

    url = url.strip()
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if parts.scheme not in {"http", "https"} or not host or parts.username is not None:
            raise ValueError
        _ = parts.port
    except ValueError as error:
        raise ValueError("Enter a video link that starts with https:// or http://.") from error

    identifier = video_id(url) if host in YOUTUBE_HOSTS or host == "youtu.be" else None
    canonical = youtube_url(identifier) if identifier else parts._replace(fragment="").geturl()
    projects = DATA if projects is None else projects
    cached_source = None
    for source in projects.glob("*/source.json"):
        metadata = read_json(source)
        matches = (
            metadata.get("youtube_id") == identifier if identifier
            else metadata.get("link_host") == host
        )
        recording = source.with_name("source.mp4")
        if (matches and metadata.get("url") == canonical and recording.is_file()
                and not metadata.get("settings_variant")):
            if metadata.get("ideology", "") == ideology:
                if on_details is not None:
                    on_details(Path(metadata["name"]).stem, link_thumbnail(metadata.get("thumbnail"), identifier))
                return source.parent
            cached_source = (recording, metadata["name"])
    if cached_source:
        with measure("import"):
            return import_source(
                *cached_source, canonical, projects=projects, youtube_id=identifier,
                link_host=None if identifier else host, ideology=ideology,
            )

    js_runtimes = {
        runtime: {"path": binary}
        for runtime in ("deno", "node")
        if (binary := shutil.which(runtime))
    }
    if identifier and not js_runtimes:
        raise ValueError("YouTube link import needs an existing JavaScript runtime. This beta does not install one. Use an authorized MP4 upload instead.")
    ffmpeg = shutil.which(os.getenv("FFMPEG", "ffmpeg"))
    if not ffmpeg:
        raise ValueError("FFmpeg must be on PATH or set in .env to import video links.")
    projects.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=projects, prefix=".download-") as temporary:
        folder = Path(temporary)
        options = {
            "outtmpl": str(folder / "video.%(ext)s"),
            "noplaylist": True,
            "format": (
                "bv[ext=mp4][height<=?1080]+ba[ext=m4a]/b[ext=mp4][height<=?1080]"
                "/bv[height<=?1080]+ba/b[height<=?1080]"
            ),
            "merge_output_format": "mp4",
            "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
            "ffmpeg_location": ffmpeg,
            "match_filter": unavailable_reason,
            "js_runtimes": js_runtimes,
            "socket_timeout": 20,
            "retries": 2,
            "fragment_retries": 2,
            "concurrent_fragment_downloads": 4,
            "progress_hooks": [_link_progress_limit()],
            "quiet": True,
            "noprogress": True,
        }
        try:
            with measure("download"), SingleVideoDownloader(options) as downloader:
                info = downloader.extract_info(canonical, download=True)
        except DownloadError as error:
            raise RuntimeError(f"Video link import failed. {error}") from error
        video = folder / "video.mp4"
        if not video.is_file():
            reason = unavailable_reason(info or {})
            raise ValueError(reason or "This link did not provide an accessible video file.")
        _check_link_size(video.stat().st_size)
        fallback = identifier or host
        if on_details is not None:
            on_details((info or {}).get("title"), link_thumbnail((info or {}).get("thumbnail"), identifier))
        title = sanitize_filename((info or {}).get("title") or fallback)[:150].strip(" .")
        with measure("import"):
            project = import_source(
                video, f"{title or fallback}.mp4", canonical, projects=projects,
                youtube_id=identifier, link_host=None if identifier else host, ideology=ideology,
            )
        if thumbnail := link_thumbnail((info or {}).get("thumbnail"), identifier):
            metadata = read_json(project / "source.json")
            metadata["thumbnail"] = thumbnail
            write_json(project / "source.json", metadata)
        return project
