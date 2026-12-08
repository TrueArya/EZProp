import re
import shutil
import subprocess
import sys
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from pipeline import FPS, caption_cues, encode_clip, project_settings, read_json
from publishing import REVIEW_LOCK, read_review


ASPECT_RATIOS = {
    "Vertical (9:16)": (9, 16),
    "Landscape (16:9)": (16, 9),
    "Square (1:1)": (1, 1),
}
CAPTION_MODES = ("Burned in", "Separate SRT", "None")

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


def srt_captions(words, start, end):
    groups = [group for _, group in caption_cues(words, start, end)]
    cues = []
    for index, group in enumerate(groups):
        next_start = groups[index + 1][0][0] if index + 1 < len(groups) else end
        left = round((max(start, group[0][0]) - start) * 1000)
        right = round((min(end, next_start, group[-1][1]) - start) * 1000)
        if right > left:
            text = " ".join(" ".join(word[2].split()) for word in group)
            cues.append(f"{len(cues) + 1}\n{srt_timestamp(left)} --> {srt_timestamp(right)}\n{text}\n")
    if not cues:
        raise ValueError("This clip has no timed captions.")
    return "\n".join(cues)


def prepare_export(project, clip, work, aspect, caption_mode, framing, margin):
    source = project / "source.mp4"
    transcript = project / "transcript.json"
    if not source.is_file():
        raise ValueError("The original recording is missing.")
    if caption_mode != "None" and not transcript.is_file():
        raise ValueError("Timed captions are unavailable. Choose None to export without captions.")
    words = read_json(transcript) if transcript.is_file() else []
    settings = replace(project_settings(project)[1], framing=framing,
                       captions=caption_mode == "Burned in", bottom_margin=margin)
    unit_x, unit_y = ASPECT_RATIOS[aspect]
    scale = min(settings.size) // min(unit_x, unit_y)
    size = unit_x * scale, unit_y * scale
    if caption_mode == "Separate SRT":
        (work / "clip.srt").write_text(
            srt_captions(words, clip["start"] / FPS, clip["end"] / FPS), encoding="utf-8",
        )
    encode_clip(source, clip, words, work, settings, size=size)


def export_stem(source_title, clip_id, start, aspect):
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", source_title)
    title = " ".join(title.split()).strip(". ")[:70].rstrip(". ") or "EZProp"
    width, height = ASPECT_RATIOS[aspect]
    seconds = start // FPS
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{title} - Clip {clip_id} - {hours:02}-{minutes:02}-{seconds:02} - {width}x{height}"


def save_export(project, clip_id, work, folder, stem):
    video = work / "clip.mp4"
    subtitles = work / "clip.srt"
    files = (video, subtitles) if subtitles.is_file() else (video,)
    if not folder.is_dir():
        raise ValueError("Choose an export folder that exists.")

    with REVIEW_LOCK:
        if read_review(project)["clips"].get(str(clip_id), {}).get("decision") != "Approved":
            raise ValueError("Approve this clip before exporting.")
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

