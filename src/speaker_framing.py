import hashlib
import math
import os
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
from pathlib import Path

import numpy as np
import requests


SAMPLE_FPS = 15
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"
def center_crop(width, height):
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=increase:"
        f"force_divisible_by=2:reset_sar=1,crop={width}:{height},setsar=1,fps=30"
    )


def fit_full_source(width, height):
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
        f"force_divisible_by=2:reset_sar=1,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps=30"
    )


def crop_needs_wide(observations, aspect, output_aspect, cuts, faces=(), band=(0, 1), fraction=1):
    """A sustained missing, clipped, or wide group shot beats a confident guess."""
    if aspect <= float(output_aspect) * 1.025:
        return False
    limit = round(0.65 * SAMPLE_FPS)
    unsafe = group = active = 0
    crop_width = min(1, fraction * float(output_aspect) / aspect)
    top, bottom = band
    for index, detected in enumerate(observations):
        if active + 1 < len(cuts) and index >= cuts[active + 1][0]:
            active += 1
        if faces:
            target = faces[cuts[active][1]]
            left = min(1 - crop_width, max(0, target.x - crop_width / 2))
            upper = min(bottom - fraction, max(top, target.y - 0.36 * fraction))
        else:
            left, upper = (1 - crop_width) / 2, top
        def visible(face):
            # Require facial room, not merely a center point touching the crop.
            margin = max(0.008, face.height * 0.28 / aspect)
            return (left + margin <= face.x <= left + crop_width - margin
                    and upper + face.height * 0.45 <= face.y <= upper + fraction - face.height * 0.55)
        unsafe = 0 if any(map(visible, detected)) else unsafe + 1
        spread = max((f.x for f in detected), default=0) - min((f.x for f in detected), default=0)
        wide_shot = (len(detected) >= 3 and not all(map(visible, detected))) or (
            len(detected) >= 2 and spread >= max(0.24, crop_width)
            and max(f.height for f in detected) <= 0.16
        )
        group = group + 1 if wide_shot else 0
        if unsafe >= limit or group >= limit:
            return True
    return False


@dataclass(frozen=True)
class Face:
    x: float
    y: float
    height: float
    mouth: float


@dataclass(frozen=True)
class Framing:
    video_filter: str
    changes: tuple[float, ...] = ()
    model_unavailable: bool = False


def model_path(directory):
    path = directory / "face_landmarker.task"
    if not path.exists():
        response = requests.get(MODEL_URL, timeout=30)
        response.raise_for_status()
        if hashlib.sha256(response.content).hexdigest() != MODEL_SHA256:
            raise ValueError("The speaker framing model download failed its checksum.")
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            partial = Path(temp) / path.name
            partial.write_bytes(response.content)
            os.replace(partial, path)
    return path


def face_measurements(landmarks, blendshapes, aspect):
    def distance(a, b):
        return math.hypot((landmarks[a].x - landmarks[b].x) * aspect,
                          landmarks[a].y - landmarks[b].y)

    eyes = distance(33, 263)
    height = landmarks[152].y - landmarks[10].y
    if eyes <= 0 or height < 0.025:
        return None
    jaw_open = next(shape.score for shape in blendshapes if shape.category_name == "jawOpen")
    return Face(
        (landmarks[234].x + landmarks[454].x) / 2,
        landmarks[10].y + 0.45 * height,
        height,
        0.8 * distance(13, 14) / eyes + 0.2 * jaw_open,
    )


def face_tracks(observations):
    """Associate nearby faces across frames in fixed or split-screen shots."""
    tracks = []
    last_seen = []
    for index, faces in enumerate(observations):
        matches = []
        for track_id, (last_index, previous) in enumerate(last_seen):
            for face_id, face in enumerate(faces):
                distance = math.hypot(face.x - previous.x, face.y - previous.y)
                # Reacquire a face in the same seat even after a long miss.
                threshold = 0.10 if index - last_index <= SAMPLE_FPS else 0.055
                if distance < threshold:
                    matches.append((distance, track_id, face_id))
        used_tracks = set()
        used_faces = set()
        for _, track_id, face_id in sorted(matches):
            if track_id in used_tracks or face_id in used_faces:
                continue
            face = faces[face_id]
            last_seen[track_id] = (index, face)
            tracks[track_id][index] = face
            used_tracks.add(track_id)
            used_faces.add(face_id)
        for face_id, face in enumerate(faces):
            if face_id not in used_faces:
                tracks.append({index: face})
                last_seen.append((index, face))
    return tracks


def mouth_motion(tracks, frame_count, speech, window_size, min_samples):
    scores = []
    window = np.ones(window_size)
    for track in tracks:
        differences = np.zeros(frame_count)
        present = np.zeros(frame_count)
        for index, face in track.items():
            previous = track.get(index - 1)
            if previous is not None and speech[index]:
                differences[index] = min(abs(face.mouth - previous.mouth), 0.18)
                present[index] = 1
        motion = np.convolve(differences, window, mode="same")
        count = np.convolve(present, window, mode="same")
        scores.append(np.where(count >= min_samples, motion / np.maximum(count, 1), np.nan))
    return np.array(scores).T


def clear_lead(winner, runner_up):
    return winner >= max(0.020, runner_up * 1.5, runner_up + 0.008)


def speaker_cuts(tracks, frame_count, speech):
    """Return (sample, track index) cuts after a sustained lead in lip motion."""
    scores = np.nan_to_num(mouth_motion(tracks, frame_count, speech, SAMPLE_FPS, 5))

    cuts = []
    active = pending = None
    pending_since = 0
    for index, row in enumerate(scores):
        winner = int(np.argmax(row))
        lead = sorted(row)[-2]
        if winner == active or not clear_lead(row[winner], lead):
            pending = None
            continue
        if winner != pending:
            pending, pending_since = winner, index
        if index - pending_since < 9:
            continue
        if cuts and index - cuts[-1][0] < SAMPLE_FPS:
            continue
        cut_at = max(pending_since, cuts[-1][0] + SAMPLE_FPS) if cuts else 0
        if not cuts or frame_count - cut_at >= SAMPLE_FPS // 2:
            cuts.append((cut_at, winner))
            active, pending = winner, None
    return cuts


def picture_band(row_coverage, top_y, bottom_y, min_height):
    # Black bars may contain logos or chat. Require picture across the row,
    # then find the uninterrupted band that contains the participants.
    picture = np.median(row_coverage, axis=0) > 0.42
    height = len(picture)
    top = int(top_y * height)
    bottom = int(bottom_y * height)
    if not all(picture[top:bottom + 1]):
        return 0, 1
    while top > 0 and picture[top - 1]:
        top -= 1
    while bottom < height - 1 and picture[bottom + 1]:
        bottom += 1
    # A narrow, dark scene can also look like a band. Require substantial room
    # around the participants before treating the edges as layout boundaries.
    if (bottom - top) / height < min_height:
        return 0, 1
    return top / height, (bottom + 1) / height


def detect_faces(mp, landmarker, rgb, regions):
    height, width = rgb.shape[:2]
    faces = []
    for left, top, right, bottom in regions:
        tile = np.ascontiguousarray(rgb[top:bottom, left:right])
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=tile)
        result = landmarker.detect(image)
        for points, blendshapes in zip(result.face_landmarks, result.face_blendshapes):
            face = face_measurements(points, blendshapes, (right - left) / (bottom - top))
            if face is None:
                continue
            face = Face(
                (left + face.x * (right - left)) / width,
                (top + face.y * (bottom - top)) / height,
                face.height * (bottom - top) / height,
                face.mouth,
            )
            if 0 < face.x < 1 and 0 < face.y < 1 and all(
                math.hypot(face.x - found.x, face.y - found.y) > 0.06 for found in faces
            ):
                faces.append(face)
    return faces


class LastFrameFaces:
    """Reuse IMAGE-mode inference only for an exactly identical adjacent frame."""

    def __init__(self, detect):
        self.detect = detect
        self.rgb = None
        self.faces = None

    def __call__(self, rgb):
        if self.rgb is None or not np.array_equal(self.rgb, rgb):
            self.faces = self.detect(rgb)
            self.rgb = rgb
        return self.faces


def plan_framing(run, source, start, end, words, models, size=(720, 1280)):
    import mediapipe as mp

    output_width, output_height = size
    output_aspect = Fraction(output_width, output_height)
    centered = Framing(center_crop(output_width, output_height))
    full = Framing(fit_full_source(output_width, output_height))
    # FFmpeg applies the same rotation and display aspect ratio in both passes.
    width = 640
    aspect_filter = "scale=trunc(iw*sar/2)*2:ih,setsar=1"
    pixels = run(
        "ffmpeg", "-v", "error", "-ss", f"{start:.9f}",
        "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0",
        "-i", source, "-t", f"{end - start:.9f}",
        "-map", "0:v:0", "-an", "-vf",
        f"{aspect_filter},fps={SAMPLE_FPS},scale='min({width},iw)':-2,setsar=1",
        "-pix_fmt", "yuvj420p", "-q:v", "3", "-c:v", "mjpeg", "-f", "nut", "pipe:1",
    )
    if not pixels:
        return full

    # Decode the analysis frames with PyAV, already installed by Faster Whisper.
    # The streamed images carry the actual dimensions after rotation/SAR handling.
    import av

    try:
        model = model_path(models)
    except requests.RequestException:
        # A missing optional model must not stop local editing offline.
        return Framing(full.video_filter, model_unavailable=True)
    options = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(model)),
        num_faces=2,
        min_face_detection_confidence=0.35,
        min_face_presence_confidence=0.40,
        output_face_blendshapes=True,
    )
    observations = []
    row_coverage = []
    regions = None
    with av.open(BytesIO(pixels), format="nut") as video:
        with mp.tasks.vision.FaceLandmarker.create_from_options(options) as landmarker:
            scan_faces = LastFrameFaces(lambda rgb: detect_faces(mp, landmarker, rgb, regions))
            for index, frame in enumerate(video.decode(video=0)):
                rgb = frame.to_ndarray(format="rgb24")
                aspect = frame.width / frame.height
                if index % SAMPLE_FPS == 0:
                    row_coverage.append(np.mean(np.max(rgb, axis=2) > 24, axis=1))
                if regions is None:
                    top, bottom = picture_band(row_coverage, 0.5, 0.5, 0.33)
                    y0, y1 = round(top * frame.height), round(bottom * frame.height)
                    # A full landscape frame makes split-screen faces too small
                    # for the model's detector. Analyze overlapping halves.
                    regions = [(0, y0, frame.width, y1)]
                    if aspect >= 1.3:
                        regions = [
                            (0, y0, round(frame.width * 0.58), y1),
                            (round(frame.width * 0.42), y0, frame.width, y1),
                        ]
                observations.append(scan_faces(rgb))

    frame_count = len(observations)
    if frame_count < SAMPLE_FPS:
        return full
    tracks = sorted(
        (track for track in face_tracks(observations) if len(track) >= SAMPLE_FPS),
        key=len, reverse=True,
    )
    if not tracks or len(set().union(*tracks)) < 0.60 * frame_count:
        return full
    faces = [Face(*np.median([(f.x, f.y, f.height) for f in track.values()], axis=0), mouth=0)
             for track in tracks]
    # Use speaker cuts if separated participants share the frame. A steady
    # face lost to the center crop also gets a close-up if only one is tracked.
    participant_pairs = [
        (index, other_index)
        for index, face in enumerate(faces)
        for other_index, other in enumerate(faces[:index])
        if max(abs(face.x - other.x) * aspect, abs(face.y - other.y)) >= 0.38
        and len(tracks[index].keys() & tracks[other_index].keys()) >= SAMPLE_FPS
    ]
    cuts = [(0, 0)]
    if participant_pairs:
        times = start + np.arange(frame_count) / SAMPLE_FPS
        speech = np.zeros(frame_count, dtype=bool)
        for word_start, word_end, _ in words:
            if word_end >= start and word_start <= end:
                first = times.searchsorted(word_start - 0.10)
                last = times.searchsorted(word_end + 0.10, side="right")
                speech[first:last] = True
        detected_cuts = speaker_cuts(tracks, frame_count, speech)
        cuts = detected_cuts or cuts
    elif len(tracks[0]) < frame_count * 0.60 or abs(faces[0].x - 0.5) * aspect < output_aspect / 2:
        return full if crop_needs_wide(observations, aspect, output_aspect, ()) else centered
    else:
        faces = faces[:1]

    top, bottom = picture_band(row_coverage, min(f.y for f in faces), max(f.y for f in faces),
                               2.3 * max(f.height for f in faces))
    crop_fraction = min(bottom - top, max(0.34, 3.5 * max(face.height for face in faces)))
    if crop_needs_wide(observations, aspect, output_aspect, cuts, faces, (top, bottom), crop_fraction):
        return full
    numerator, denominator = output_aspect.as_integer_ratio()
    step = 2 * denominator
    crop_height = f"max({step},trunc(min(ih*{crop_fraction:.6f},iw*{denominator}/{numerator})/{step})*{step})"

    def position_at_frame(axis):
        position = f"{getattr(faces[cuts[-1][1]], axis):.6f}"
        for (_, track_index), (next_sample, _) in reversed(list(zip(cuts, cuts[1:]))):
            coordinate = getattr(faces[track_index], axis)
            position = f"if(lt(n,{2 * next_sample}),{coordinate:.6f},{position})"
        return position

    x = f"iw*({position_at_frame('x')})-ow/2"
    y = f"clip(ih*({position_at_frame('y')})-oh*0.36,ih*{top:.6f},ih*{bottom:.6f}-oh)"
    return Framing(
        f"{aspect_filter},fps=30,crop=w=oh*{numerator}/{denominator}:h='{crop_height}'"
        f":x='{x}':y='{y}',scale={output_width}:{output_height},setsar=1",
        tuple(sample / SAMPLE_FPS for sample, _ in cuts[1:]),
    )
