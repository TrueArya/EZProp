"""Bounded, local-only audiovisual observations for the Research library."""
from contextlib import closing
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from statistics import median
from threading import Lock
from time import monotonic

from pipeline import MP4_INPUT
from workspace import storage

MAX_BYTES = 32 * 1024 * 1024
MAX_BATCH = 8
MAX_ROWS = 200
WINDOW = 30
INPUTS = {".mp4": MP4_INPUT, ".webm": ("-protocol_whitelist", "file", "-f", "matroska"),
          ".ogv": ("-protocol_whitelist", "file", "-f", "ogg")}
_TIMESTAMP = re.compile(r"\bpts_time:([0-9.]+)\b")
_AUDIO_START = re.compile(r"\bsilence_start: ([0-9.]+)")
_AUDIO_END = re.compile(r"\bsilence_end: ([0-9.]+)")


def _run(tool, *args):
    try:
        return subprocess.run([os.getenv(tool.upper(), tool), *map(str, args)],
                              capture_output=True, check=True, timeout=20,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Could not study this video. Check that FFmpeg is set up and try a smaller clip.") from None


def measure(data, *, suffix=".mp4", deep=False, speech=None):
    """Decode actual video/audio. The result stores no images, sound, or words."""
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Choose a nonempty MP4 up to 32 MB.")
    if suffix not in INPUTS:
        raise ValueError("Unsupported video format.")
    input_args = INPUTS[suffix]
    with tempfile.TemporaryDirectory(prefix="ezprop-clip-study-") as directory:
        clip = Path(directory) / ("clip" + suffix)
        clip.write_bytes(data)
        result = _run("ffprobe", "-v", "error", "-show_entries",
                      "stream=codec_type,width,height:stream_disposition=attached_pic:format=duration",
                      "-of", "json", *input_args, clip)
        try:
            info = json.loads(result.stdout)
            video = next(s for s in info["streams"] if s["codec_type"] == "video"
                         and not s.get("disposition", {}).get("attached_pic"))
            duration = float(info["format"]["duration"])
            width, height = int(video["width"]), int(video["height"])
            if not 0 < duration <= 180 or not (0 < width <= 4096 and 0 < height <= 4096):
                raise ValueError
        except (KeyError, ValueError, TypeError, StopIteration):
            raise ValueError("Use a file with video, no longer than 3 minutes and up to 4096 pixels per side.") from None

        # Work on a low-resolution sample at 4 fps. Scene scores flag likely cuts, not transitions by type.
        window = duration if deep else min(duration, WINDOW)
        args = ("-nostdin", "-hide_banner", "-loglevel", "info", "-max_alloc", "67108864", "-filter_threads", "1",
                "-threads", "2", "-t", window, *input_args, "-i", clip)
        visual = _run("ffmpeg", *args, "-map", "0:V:0", "-an",
                      "-vf", "fps=4,scale=160:-2,select='gt(scene,0.35)',showinfo",
                      "-f", "null", "-").stderr.decode(errors="replace")
        cuts = [round(float(t), 2) for t in _TIMESTAMP.findall(visual) if float(t) < window]
        audio = any(s["codec_type"] == "audio" for s in info["streams"])
        audio_status, sound = "no track", None
        if audio:
            trace = _run("ffmpeg", *args, "-map", "0:a:0", "-vn",
                         "-af", "silencedetect=noise=-35dB:d=0.25",
                         "-f", "null", "-").stderr.decode(errors="replace")
            start = _AUDIO_START.search(trace)
            end = _AUDIO_END.search(trace)
            sound = (round(float(end[1]), 2) if end else None) if start and float(start[1]) < .05 else 0.0
            if sound is not None and sound >= window - .05:
                sound = None
            audio_status = "quiet window" if sound is None else "audible"
        notes = {"seconds": round(window, 2), "cuts": len(cuts), "first_cut": cuts[0] if cuts else None,
                 "audio": audio_status, "first_sound": sound}
        if deep:
            notes.update(cut_rate=round(60 * len(cuts) / window, 1), speech="Speech not checked")
            if audio and sound is not None and sound < 16 and speech:
                try:
                    pcm = _run("ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-t", 16, *input_args,
                               "-i", clip, "-map", "0:a:0", "-vn", "-af", "aresample=async=1:first_pts=0", "-ac", 1,
                               "-ar", 16000, "-f", "f32le", "pipe:1").stdout
                    notes.update(speech(pcm))
                except (OSError, ValueError, RuntimeError):
                    pass
        return notes


def _db():
    folder = storage()
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "local-clip-study.sqlite3", timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS study (id INTEGER PRIMARY KEY, digest TEXT UNIQUE, summary TEXT)")
    return db


def observe(data, *, permission=False, suffix=".mp4", deep=False, speech=None):
    if permission is not True:
        raise ValueError("Confirm you have permission to analyze these clips.")
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Choose a nonempty MP4 up to 32 MB.")
    ident = hashlib.sha256(data).hexdigest()
    with closing(_db()) as db:
        prior = db.execute("SELECT summary FROM study WHERE digest=?", (ident,)).fetchone()
        if prior and not deep:
            return json.loads(prior[0]), False
    notes = measure(data, suffix=suffix, deep=deep, speech=speech)
    stored = {key: value for key, value in notes.items() if key != "topic_match"}
    with closing(_db()) as db, db:
        inserted = db.execute("INSERT OR IGNORE INTO study(digest, summary) VALUES (?,?)",
                              (ident, json.dumps(stored))).rowcount
        if deep and not inserted:
            db.execute("UPDATE study SET summary=? WHERE digest=?", (json.dumps(stored), ident))
        db.execute("DELETE FROM study WHERE id IN (SELECT id FROM study ORDER BY id DESC LIMIT -1 OFFSET ?)",
                   (MAX_ROWS,))
    return notes, bool(inserted)


def history():
    if not (storage() / "local-clip-study.sqlite3").is_file():
        return []
    with closing(_db()) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT summary FROM study ORDER BY id DESC LIMIT ?", (MAX_ROWS,))]


def clear():
    with closing(_db()) as db, db:
        db.execute("DELETE FROM study")
        _watch_table(db)
        db.execute("DELETE FROM watched_sources")


def findings(rows):
    n = len(rows)
    eligible = [r for r in rows if r["seconds"] >= 3]
    cuts = sum(r["first_cut"] is not None and r["first_cut"] <= 3 for r in eligible)
    sounds = [r["first_sound"] for r in rows if r["first_sound"] is not None]
    return n, len(eligible), cuts, round(median(sounds), 2) if sounds else None

BATCH_SIZES = (20, 35, 50)
DEFAULT_QUERIES = ("interview", "demonstration", "performance", "short film", "sports", "dance",
                   "animation", "how to", "music performance", "science experiment", "ocean waves")
_STOP_WORDS = frozenset("a an and for in is it of on or the to with what how".split())
_BATCH_LOCK = Lock()


def _words(value):
    return {word.casefold() for word in re.findall(r"[^\W\d_]{3,}", value) if word.casefold() not in _STOP_WORDS}


def speech_reader(topic):
    """Reuse only a verified model already installed on disk. Never send speech or load from the web."""
    try:
        from setup_first_run import valid
        from setup_toolkits import MODEL
        configured = os.getenv("EZPROP_PINNED_WHISPER") or os.getenv("WHISPER_MODEL")
        paths = ([Path(configured)] if configured and Path(configured).is_absolute() else []) + [MODEL]
        pinned = next((p for p in paths if p.is_dir() and valid(p)), None)
        if pinned is None:
            return None
        import numpy as np
        from faster_whisper import WhisperModel

        model = WhisperModel(str(Path(pinned).resolve()), device="cpu", compute_type="int8",
                             cpu_threads=min(2, os.cpu_count() or 1), local_files_only=True)
    except (ImportError, OSError, RuntimeError, ValueError):
        return None

    tokens = _words(topic)
    def read(pcm):
        segments, _ = model.transcribe(np.frombuffer(pcm, dtype="<f4"), beam_size=1,
                                       vad_filter=True, condition_on_previous_text=False)
        lines = [(float(segment.start), segment.text.strip()) for segment in segments
                 if segment.no_speech_prob < .6 and segment.text.strip()]
        if not lines:
            return {"speech": "No clear speech", "topic_match": None}
        start, first = lines[0]
        words = _words(" ".join(line for _, line in lines))
        return {"speech": "Opening question" if start <= 5 and first.endswith("?") else "Speech detected",
                "first_speech": round(start, 2), "topic_match": bool(words & tokens) if tokens else None}
    return read


def search_and_study(query, *, target=20, progress=None, stop=None, slot=None):
    """Bounded Commons file sampling; never pull media from a social playback page."""
    from creator_stock import fetch_asset, iter_search

    if target not in BATCH_SIZES:
        raise ValueError("Choose a batch of 20, 35, or 50 clips.")
    query = " ".join(query.split())
    if query and not 2 <= len(query) <= 100:
        raise ValueError("Enter a search from 2 to 100 characters.")
    if not _BATCH_LOCK.acquire(blocking=False):
        raise ValueError("A clip study is already running. Let it finish before starting another.")
    try:
        seen, hashes, results, failed = set(), set(), [], 0
        topics = (query,) if query else DEFAULT_QUERIES
        known = set()
        if slot is not None:
            index = slot % len(topics)
            topics = topics[index:] + topics[:index]
            known = studied_sources()
        sources = [iter(iter_search(q, "Videos", page_limit=4 if query else 2, study=True)) for q in topics]
        deadline = monotonic() + 300
        reader = speech_reader(query) if stop is None or not stop.is_set() else None
        while (sources and len(results) < target and len(seen) < target + 25 and monotonic() < deadline
               and (stop is None or not stop.is_set())):
            source = sources.pop(0)
            try:
                item = next(source)
            except StopIteration:
                continue
            except ValueError:
                if not results and not sources and not seen:
                    raise
                continue
            sources.append(source)
            if item.download_url in seen or item.suffix not in INPUTS:
                continue
            source_key = hashlib.sha256(item.download_url.encode("utf-8")).hexdigest()
            if source_key in known:
                continue
            if stop is not None and stop.is_set():
                break
            seen.add(item.download_url)
            try:
                media = fetch_asset(item)
                digest = hashlib.sha256(media.data).hexdigest()
                if digest in hashes or (slot is not None and measured_digest(digest)):
                    if slot is not None:
                        remember_source(source_key)
                    continue
                row, new = observe(media.data, permission=True, suffix=item.suffix, deep=True, speech=reader)
                hashes.add(digest)
                results.append((item, row, new))
                if slot is not None:
                    remember_source(source_key)
            except (OSError, ValueError, sqlite3.Error):
                failed += 1
            if progress:
                progress(len(results), len(seen), failed)
        return results, failed
    finally:
        _BATCH_LOCK.release()


def _watch_table(db):
    db.execute("CREATE TABLE IF NOT EXISTS watched_sources (id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE)")


def studied_sources():
    with closing(_db()) as db:
        _watch_table(db)
        return {row[0] for row in db.execute("SELECT fingerprint FROM watched_sources")}


def measured_digest(digest):
    with closing(_db()) as db:
        row = db.execute("SELECT summary FROM study WHERE digest=?", (digest,)).fetchone()
        return bool(row and "cut_rate" in json.loads(row[0]))


def remember_source(fingerprint):
    with closing(_db()) as db, db:
        _watch_table(db)
        db.execute("INSERT OR IGNORE INTO watched_sources(fingerprint) VALUES (?)", (fingerprint,))
        db.execute("DELETE FROM watched_sources WHERE id IN (SELECT id FROM watched_sources ORDER BY id DESC LIMIT -1 OFFSET ?)",
                   (3 * MAX_ROWS,))


def watch_research_batch(stop, slot):
    """Run in the existing UTC slot, privately and without the upload/sharing path."""
    if not stop.is_set():
        return search_and_study("", target=20, stop=stop, slot=slot)
    return [], 0


def batch_summary(rows):
    if not rows:
        return []
    total, eligible, early, sound = findings(rows)
    stats = []
    if eligible:
        stats.append(f"{early} of {eligible} clips had a likely cut in the first 3 seconds.")
    paced = [r["cut_rate"] for r in rows if "cut_rate" in r and r["seconds"] >= 5]
    if paced:
        stats.append(f"Median pace: {median(paced):g} likely cuts per minute ({len(paced)} clips at least 5 seconds long).")
    if sound is not None:
        stats.append(f"Median time to audible sound: {sound:g} seconds among clips with audible sound.")
    speech = [r for r in rows if r.get("speech") not in (None, "Speech not checked")]
    if speech:
        questions = sum(r["speech"] == "Opening question" for r in speech)
        stats.append(f"{questions} of {len(speech)} speech-checked clips opened with a likely spoken question.")
    matched = [r["topic_match"] for r in speech if r.get("topic_match") is not None]
    if matched:
        stats.append(f"Speech in {sum(matched)} of {len(matched)} clips with clear speech used at least one topic word.")
    if total >= 5 and eligible >= 5:
        stats.append("Editing test: try an earlier purposeful cut or spoken hook on one version, then compare watch time "
                     "with the original. These clips show editing choices, not which choices held viewers.")
    return stats
