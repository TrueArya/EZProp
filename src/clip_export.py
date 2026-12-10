import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from html import escape
from uuid import uuid4
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from pipeline import ASPECT_RATIOS, FPS, caption_cues, clip_file, encode_clip, output_size, project_settings, read_json, render_is_current
from publishing import REVIEW_LOCK, read_review
from subtitle_edits import effective_words, revision as subtitle_revision
from update_control import protect_work


CAPTION_MODES = ("Burned in", "Separate SRT", "None")
SAFE_ZONES = ("Off", "Social overlays", "Title safe")


def safe_insets(aspect, guide):
    """Preview-only estimates, ordered top, right, bottom, left (percent)."""
    if guide == "Off":
        return None
    if guide == "Title safe":
        return (10, 10, 10, 10)
    if guide == "Social overlays":
        return {
            "Vertical (9:16)": (12, 20, 26, 8),
            "Square (1:1)": (10, 12, 21, 8),
            "Landscape (16:9)": (8, 10, 15, 8),
            "Portrait (4:5)": (10, 12, 21, 8),
            "Classic (4:3)": (8, 10, 15, 8),
        }[aspect]
    raise ValueError("Choose a valid safe-zone guide.")


FOLDER_DIALOG = """
import sys
import tkinter as tk
from tkinter import filedialog

root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
try:
    folder = filedialog.askdirectory(parent=root, initialdir=sys.argv[1], mustexist=True)
    if folder:
        sys.stdout.buffer.write(folder.encode("utf-8"))
finally:
    root.destroy()
"""


def choose_folder(initial):
    result = subprocess.run(
        [sys.executable, "-c", FOLDER_DIALOG, str(initial)],
        capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return Path(result.stdout.decode("utf-8")) if result.stdout else None


def srt_timestamp(milliseconds):
    seconds, fraction = divmod(milliseconds, 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{fraction:03}"


def render_srt(cues):
    """Serialize (start_ms, end_ms, text) cues in their existing order."""
    return "\n\n".join(
        f"{i}\n{srt_timestamp(start)} --> {srt_timestamp(end)}\n{escape(text, quote=False)}"
        for i, (start, end, text) in enumerate(cues, 1)
    ) + "\n"


def srt_captions(words, start, end):
    groups = [group for _, group in caption_cues(words, start, end)]
    cues = []
    for index, group in enumerate(groups):
        next_start = groups[index + 1][0][0] if index + 1 < len(groups) else end
        left = round((max(start, group[0][0]) - start) * 1000)
        right = round((min(end, next_start, group[-1][1]) - start) * 1000)
        text = " ".join(filter(None, (" ".join(word[2].split()) for word in group)))
        if right > left and text:
            cues.append((left, right, text))
    if not cues:
        raise ValueError("This clip has no timed captions.")
    return render_srt(cues)


@protect_work
def prepare_export(project, clip, work, aspect, caption_mode, framing, margin, *, panels=None, resolution=None):
    """Render a copy without changing review state or the project's original media."""
    source = project / "source.mp4"
    transcript = project / "transcript.json"
    if not source.is_file():
        raise ValueError("The original recording is missing.")
    if caption_mode != "None" and not transcript.is_file():
        raise ValueError("Timed captions are unavailable. Choose None to export without captions.")
    words = read_json(transcript) if transcript.is_file() else []
    if caption_mode != "None":
        words = effective_words(project, clip, words)
    settings = replace(project_settings(project)[1], framing=framing,
                       captions=caption_mode == "Burned in", bottom_margin=margin)
    size = output_size(aspect, settings.resolution if resolution is None else resolution)
    if caption_mode == "Separate SRT":
        (work / "clip.srt").write_text(
            srt_captions(words, clip["start"] / FPS, clip["end"] / FPS), encoding="utf-8",
        )
    encode_clip(source, clip, words, work, settings, size=size, panels=panels)


def export_stem(source_title, clip_id, start, aspect, resolution=None):
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", source_title)
    title = " ".join(title.split()).strip(". ")[:70].rstrip(". ") or "EZProp"
    width, height = ASPECT_RATIOS[aspect] if resolution is None else output_size(aspect, resolution)
    seconds = start // FPS
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{title} - Clip {clip_id} - {hours:02}-{minutes:02}-{seconds:02} - {width}x{height}"


@protect_work
def save_export(project, clip_id, work, folder, stem, *, expected_subtitles=None):
    video = work / "clip.mp4"
    subtitles = work / "clip.srt"
    files = (video, subtitles) if subtitles.is_file() else (video,)
    if not folder.is_dir():
        raise ValueError("Choose an export folder that exists.")

    with REVIEW_LOCK:
        if read_review(project)["clips"].get(str(clip_id), {}).get("decision") != "Approved":
            raise ValueError("Approve this clip before exporting.")
        if expected_subtitles is not None and (subtitle_revision(project, clip_id),) != expected_subtitles:
            raise ValueError("Subtitles changed since the preview. Generate a fresh preview.")
        count = 1
        while True:
            name = stem if count == 1 else f"{stem} ({count})"
            paths = [folder / f"{name}{source.suffix}" for source in files]
            if any((folder / f"{name}{suffix}").exists() for suffix in (".mp4", ".srt")):
                count += 1
                continue
            reserved = []
            try:
                with ExitStack() as stack:
                    targets = []
                    for path in paths:
                        targets.append(stack.enter_context(path.open("xb")))
                        reserved.append(path)
                    for source, target in zip(files, targets):
                        with source.open("rb") as content:
                            shutil.copyfileobj(content, target)
            except BaseException as error:
                for path in reserved:
                    path.unlink(missing_ok=True)
                if isinstance(error, FileExistsError):
                    count += 1
                    continue
                raise
            return paths



@protect_work
def save_approved_batch(rows, folder, *, include_srt=True):
    """Copy checked renders and saved post copy into one new local folder."""
    if not 1 <= len(rows) <= 50:
        raise ValueError("Select between 1 and 50 approved clips.")
    if not folder.is_dir():
        raise ValueError("Choose an export folder that exists.")
    target = folder / ("EZProp approved " + datetime.now().strftime("%Y-%m-%d %H-%M-%S")
                       + " " + uuid4().hex[:8])
    notes = []
    missing_srt = []
    transcripts = {}
    revisions = {}
    with tempfile.TemporaryDirectory(prefix=".ezprop-batch-", dir=folder) as temp:
        work = Path(temp) / "ready"
        work.mkdir()
        for number, (project, source, clip) in enumerate(rows, 1):
            clip_id = clip["id"]
            video = clip_file(project, clip_id)
            # Don't expose unapproved or outdated media, even if review changed after selection.
            with REVIEW_LOCK:
                saved = read_review(project)["clips"].get(str(clip_id), {})
                if saved.get("decision") != "Approved":
                    raise ValueError(f"{source}, clip {clip_id}, is no longer approved. No batch was saved.")
                if video.is_symlink() or not render_is_current(project, clip_id):
                    raise ValueError(f"{source}, clip {clip_id}, needs an up-to-date render. Export it individually or re-render it first.")
                revisions[project, clip_id] = subtitle_revision(project, clip_id)
                safe_source = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", source)
                stem = f"{number:02} - {' '.join(safe_source.split())[:64].rstrip('. ') or 'EZProp'} - Clip {clip_id}"
                shutil.copyfile(video, work / f"{stem}.mp4")
                for key, label in (("title", "Title"), ("copy", "Caption"), ("hashtags", "Hashtags")):
                    if key == "title":
                        notes.append(f"{stem}.mp4")
                    notes.append(f"{label}: {saved.get(key, '')}")
                notes.append("")
            if include_srt:
                try:
                    if project not in transcripts:
                        transcript = project / "transcript.json"
                        transcripts[project] = read_json(transcript) if transcript.is_file() else []
                    words = effective_words(project, clip, transcripts[project])
                    srt = srt_captions(words, clip["start"] / FPS, clip["end"] / FPS)
                except (FileNotFoundError, ValueError):
                    missing_srt.append(stem)
                else:
                    (work / f"{stem}.srt").write_text(srt, encoding="utf-8")
        (work / "Post copy.txt").write_text("\n".join(notes), encoding="utf-8")
        with REVIEW_LOCK:
            if any(read_review(project)["clips"].get(str(clip["id"]), {}).get("decision") != "Approved"
                   for project, _, clip in rows):
                raise ValueError("The approved selection changed. No batch was saved.")
            if any(subtitle_revision(project, clip["id"]) != revisions[project, clip["id"]]
                   or not render_is_current(project, clip["id"]) for project, _, clip in rows):
                raise ValueError("A selected render changed. No batch was saved; refresh and try again.")
            if target.exists():
                raise OSError("The export folder already exists.")
            work.rename(target)
    return target, missing_srt
