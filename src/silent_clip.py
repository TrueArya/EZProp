"""Bounded, local visual picks and optional narration for silent MP4 clips."""
import math
import tempfile
from pathlib import Path

from pipeline import FPS, MP4_INPUT, probe
from video_creator import _scene_voice, ff, speak

_WIDTH, _HEIGHT = 48, 27
_PIXELS = _WIDTH * _HEIGHT
_SAMPLES_PER_SECOND = 2
_MAX_SCAN_SECONDS = 240


def _scan_ranges(duration, target):
    if duration <= _MAX_SCAN_SECONDS:
        return [(0.0, duration)]
    span = min(_MAX_SCAN_SECONDS, max(40, target + 2))
    count = max(1, int(_MAX_SCAN_SECONDS / span))
    if count == 1:
        return [((duration - span) / 2, span)]
    return [((duration - span) * i / (count - 1), span) for i in range(count)]


def _sample_frames(source, start, seconds):
    source = source.resolve()
    raw = ff([
        "-ss", f"{start:.6f}", *MP4_INPUT, "-i", source, "-t", f"{seconds:.6f}",
        "-map", "0:v:0", "-an", "-sn", "-dn",
        "-vf", ("tpad=stop_mode=clone:stop_duration=0.5,"
                f"fps={_SAMPLES_PER_SECOND},scale={_WIDTH}:{_HEIGHT}:flags=area,format=gray"),
        "-frames:v", math.ceil(seconds * _SAMPLES_PER_SECOND), "-c:v", "rawvideo",
        "-threads:v", 1, "-f", "rawvideo", "pipe:1",
    ], source.parent, timeout=45)
    return [raw[i:i + _PIXELS] for i in range(0, len(raw) - _PIXELS + 1, _PIXELS)]


def rank_visual_clips(source, duration, settings, *, can_voiceover=False, sample=None):
    """Rank nonoverlapping windows by visual activity, not by invented script."""
    sample = sample or _sample_frames
    source_frames = math.floor(duration * FPS)
    if source_frames < 1 or settings.count < 1:
        return []
    minimum = max(1, min(source_frames, settings.minimum * FPS))
    maximum = max(minimum, min(source_frames, settings.maximum * FPS))
    preferred = min(maximum, minimum + max(FPS * 3, (maximum - minimum) // 2))
    candidates = []
    spacing = max(FPS, preferred // 3)
    for offset, seconds in _scan_ranges(duration, preferred / FPS):
        frames = sample(source, offset, seconds)
        if not frames:
            continue
        movement = [0.0]
        movement.extend(min(35.0, sum(abs(x - y) for x, y in zip(a, b)) / _PIXELS)
                        for a, b in zip(frames, frames[1:]))
        # Exclude all-black runs; still artwork or a steady shot remain eligible.
        visible = [max(frame) > 21 for frame in frames]
        left_edge = round(offset * FPS)
        right_edge = min(source_frames, round((offset + seconds) * FPS))
        span = min(right_edge - left_edge, preferred)
        if span < minimum:
            continue
        last = right_edge - span
        for left in [*range(left_edge, last, spacing), last]:
            i = min(len(frames) - 1, max(0, round((left - left_edge) * _SAMPLES_PER_SECOND / FPS)))
            j = max(i + 1, min(len(frames), math.ceil((left + span - left_edge) * _SAMPLES_PER_SECOND / FPS)))
            coverage = sum(visible[i:j]) / (j - i)
            if coverage < 0.50:
                continue
            # Cap any single-frame change so a flash doesn't dominate the score.
            score = sum(movement[i + 1:j]) / max(1, j - i - 1) + coverage
            candidates.append((score, left, left + span))

    picks = []
    for _, start, end in sorted(candidates, key=lambda item: (-item[0], item[1])):
        if any(start < cut["end"] and end > cut["start"] for cut in picks):
            continue
        number = len(picks) + 1
        picks.append({
            "id": number, "start": start, "end": end,
            "title": f"Visual highlight {number}", "copy": "Visual highlight from the source footage.",
            "excerpt": "", "required_context": [], "presentation": {},
            "reason": "Visual draft selected from sampled frames; no speech was transcribed. Review the footage before sharing.",
            "visual_only": True, "can_voiceover": can_voiceover,
        })
        if number >= settings.count:
            break
    return picks


def render_voiceover(source, script, *, synthesize=None):
    """Return an MP4 derivative with local, user-authored narration."""
    source = Path(source).resolve()
    script = script.strip()
    if not script:
        raise ValueError("Type a narration script first.")
    source_info = probe(source)
    if any(stream["codec_type"] == "audio" for stream in source_info["streams"]):
        raise ValueError("Voiceover is only available for clips without an audio track.")
    duration = float(source_info["format"]["duration"])
    if not math.isfinite(duration) or not 0 < duration <= 180:
        raise ValueError("Choose a silent clip no longer than three minutes.")
    with tempfile.TemporaryDirectory(prefix="ezprop-silent-voice-") as temp:
        work = Path(temp)
        frames, _ = _scene_voice(script, work, synthesize or speak)
        if frames > math.floor(duration * FPS):
            raise ValueError("This script is too long for the clip. Shorten it and try again.")
        output = work / "voiceover.mp4"
        ff([
            *MP4_INPUT, "-i", source, "-f", "wav", "-i", work / "scene.wav",
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
            "-b:a", "128k", "-af", "apad", "-t", f"{duration:.9f}",
            "-movflags", "+faststart", output,
        ], work)
        info = probe(output)
        if (not any(stream["codec_type"] == "audio" for stream in info["streams"])
                or abs(float(info["format"]["duration"]) - duration) > 1 / FPS):
            raise ValueError("The narrated export didn't preserve the original clip duration.")
        return output.read_bytes()
