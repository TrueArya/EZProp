"""Read-only, bounded audio-track checks for supported public video links."""
import json
import os
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

from health_media import health_download
from youtube import YOUTUBE_HOSTS, video_id, youtube_url

DIRECT_MEDIA_HOSTS = frozenset({
    "www.fda.gov", "www.cdc.gov", "stacks.cdc.gov", "ftp.cdc.gov",
    "images-assets.nasa.gov", "svs.gsfc.nasa.gov", "upload.wikimedia.org",
})
DIRECT_VIDEO_SUFFIXES = (".mp4", ".m4v", ".mov", ".webm", ".ogv")
UNKNOWN_CODECS = {"", "unknown", "null", "n/a"}


def _json_command(args):
    try:
        result = subprocess.run(args, capture_output=True, timeout=7, check=True, encoding="utf-8",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(result.stdout)
        return data if isinstance(data, dict) else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def youtube_audio(data):
    formats = data.get("formats")
    rows = [row for row in formats if isinstance(row, dict)] if isinstance(formats, list) else [data]
    if data.get("_type") in {"playlist", "multi_video"}:
        return None
    rows = [row for row in rows if row.get("protocol") != "mhtml" and
            any(isinstance(row.get(k), str) and row[k].lower() not in UNKNOWN_CODECS | {"none"}
                for k in ("vcodec", "acodec"))]
    if any(isinstance(row.get("acodec"), str) and row["acodec"].lower() not in UNKNOWN_CODECS | {"none"}
           for row in rows):
        return True
    if rows and all(row.get("acodec") == "none" for row in rows):
        return False
    return None


def probe_link_audio(url):
    """True = audio track, False = video only, None = not confirmed."""
    if health_download(url):
        return False
    try:
        parts = urlsplit(url)
        if (len(url) > 1800 or parts.scheme != "https" or not parts.hostname or parts.port is not None
                or parts.username is not None or chr(92) in url or any(ch.isspace() for ch in url)):
            return None
    except (TypeError, ValueError):
        return None
    if parts.hostname in YOUTUBE_HOSTS | {"youtu.be"}:
        try:
            source = youtube_url(video_id(url))
        except ValueError:
            return None
        runtime = ["--js-runtimes", "node"] if shutil.which("node") and not shutil.which("deno") else []
        return youtube_audio(_json_command([
            sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--skip-download",
            "--dump-single-json", "--no-warnings", "--socket-timeout", "4",
            "--retries", "0", "--extractor-retries", "0", *runtime, source,
        ]))
    if (not parts.query and parts.hostname in DIRECT_MEDIA_HOSTS and
            parts.path.lower().endswith(DIRECT_VIDEO_SUFFIXES)):
        data = _json_command([
            os.getenv("FFPROBE", "ffprobe"), "-v", "error", "-rw_timeout", "3500000",
            "-protocol_whitelist", "https,tls,tcp", "-analyzeduration", "1500000",
            "-probesize", "1048576", "-show_entries", "stream=codec_type", "-of", "json",
            parts._replace(fragment="").geturl(),
        ])
        streams = data.get("streams")
        kinds = {s.get("codec_type") for s in streams if isinstance(s, dict)} if isinstance(streams, list) else set()
        if "video" in kinds:
            return "audio" in kinds
    return None
