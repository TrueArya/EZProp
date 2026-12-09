"""Shared Faster Whisper engine for video and local voice imports."""
import math
import os
from pathlib import Path


def normalize_timed_words(words, duration):
    """Drop impossible timings and coalesce identical, strongly overlapping tokens."""
    cleaned = []
    for start, end, text in words:
        text = text.strip()
        if not text or not math.isfinite(start) or not math.isfinite(end):
            continue
        start, end = max(0.0, start), min(duration, end)
        if end <= start:
            continue
        if cleaned:
            previous_start, previous_end, previous_text = cleaned[-1]
            overlap = min(end, previous_end) - max(start, previous_start)
            shortest = min(end - start, previous_end - previous_start)
            if (text.casefold() == previous_text.casefold() and overlap >= shortest * .65
                    and abs(start - previous_start) <= .12):
                cleaned[-1] = [min(start, previous_start), max(end, previous_end), previous_text]
                continue
        cleaned.append([start, end, text])
    return sorted(cleaned, key=lambda word: word[0])


def transcribe_samples(samples, duration, report, root, *, local_only=False):
    import numpy as np
    from faster_whisper import WhisperModel

    model_name = os.getenv("WHISPER_MODEL")
    pinned = os.getenv("EZPROP_PINNED_WHISPER")
    if not model_name and pinned:
        from setup_first_run import valid

        if not valid(Path(pinned)):
            raise RuntimeError("The prepared speech model failed verification. Follow the README to repair it.")
        model_name = pinned
    model_name = model_name or "base"
    if (root / model_name).is_dir():
        model_name = str(root / model_name)
    try:
        model = WhisperModel(
            model_name, device="cpu", compute_type="int8",
            cpu_threads=min(8, os.cpu_count() or 1), local_files_only=local_only,
        )
    except (OSError,ValueError,RuntimeError) as exc:
        if local_only:
            raise ValueError("The local speech model is unavailable. Run EZProp setup before generating captions.") from exc
        raise
    report("Transcribing audio")
    segments, _ = model.transcribe(
        np.frombuffer(samples, dtype="<f4"), beam_size=3,
        word_timestamps=True, vad_filter=True,
    )
    words = []
    last_update = -1
    for segment in segments:
        words.extend([word.start, word.end, word.word.strip()] for word in segment.words)
        if int(segment.end // 60) > last_update:
            last_update = int(segment.end // 60)
            report(f"Transcribing · {segment.end:.0f} / {duration:.0f} seconds")
    return normalize_timed_words(words, duration)
