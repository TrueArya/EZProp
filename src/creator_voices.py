"""Optional offline narrator; isolated from the main EZProp Python environment."""
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import wave

WINDOWS = "windows"
VOICES = {
    WINDOWS: "Windows default",
    "af_heart": "Heart · Female · Warm",
    "af_sarah": "Sarah · Female · Conversational",
    "am_michael": "Michael · Male · Steady",
    "am_fenrir": "Fenrir · Male · Bright",
}
DELIVERY = {"Natural": 1.0, "Calm": .90, "Upbeat": 1.10}
SAMPLE_LINES = ("Take a closer look. The smallest details often tell the biggest story.",
                "What will you notice next?")
ASSETS = {
    "kokoro-v1.0.int8.onnx": (92361271, "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"),
    "voices-v1.0.bin": (28214398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
}


def pack_root():
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / "AppData" / "Local") / "EZProp" / "NaturalVoices-v1"


def runtime(root):
    return root / "runtime" / "Scripts" / "python.exe"


def ready():
    root = pack_root()
    try:
        return (os.name == "nt" and (root / "ready").read_text(encoding="ascii") == "v1"
                and runtime(root).is_file()
                and all((root / name).stat().st_size == size for name, (size, _) in ASSETS.items()))
    except (OSError, UnicodeError):
        return False


def validate(profile, delivery):
    if profile not in VOICES or delivery not in DELIVERY or profile == WINDOWS and delivery != "Natural":
        raise ValueError("Choose an available narration voice and delivery.")


def neural_speak(lines, work, profile, delivery, *, checking=False):
    validate(profile, delivery)
    if profile == WINDOWS or (not checking and not ready()):
        raise ValueError("Natural voices aren't installed. Use EZProp Optional Tools or select Windows default.")
    root = pack_root()
    try:
        result = subprocess.run(
            [str(runtime(root)), "-I", "-B", str(Path(__file__).resolve()), str(root.resolve())],
            input=json.dumps([profile, delivery, lines]).encode("utf-8"), cwd=work,
            capture_output=True, timeout=75, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Natural narration could not start. Retry or select Windows default.") from exc
    if result.returncode:
        logging.warning("Natural voice process failed (exit %s)", result.returncode)
        raise ValueError("Natural narration could not render. Check the voice pack in EZProp Optional Tools or select Windows default.")


def sample(profile, delivery, windows_speak):
    import tempfile

    validate(profile, delivery)
    with tempfile.TemporaryDirectory(prefix="ezprop-voice-preview-") as folder:
        work = Path(folder)
        if profile == WINDOWS:
            windows_speak([" ".join(SAMPLE_LINES)], work)
        else:
            neural_speak([" ".join(SAMPLE_LINES)], work, profile, delivery)
        return (work / "spoken-0.wav").read_bytes()


def _worker(root):
    import numpy as np
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    profile, delivery, lines = json.load(sys.stdin)
    validate(profile, delivery)
    if profile == WINDOWS or not isinstance(lines, list) or not 1 <= len(lines) <= 32:
        raise ValueError("Invalid narration request")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(root / "kokoro-v1.0.int8.onnx"), options,
                                   providers=["CPUExecutionProvider"])
    engine = Kokoro.from_session(session, str(root / "voices-v1.0.bin"))
    for i, line in enumerate(lines):
        if not isinstance(line, str) or not 1 <= len(line) <= 340:
            raise ValueError("Invalid narration text")
        audio, rate = engine.create(line, voice=profile, speed=DELIVERY[delivery], lang="en-us")
        if rate != 24000 or audio.ndim != 1 or not 0 < len(audio) <= rate * 30 or not np.isfinite(audio).all():
            raise ValueError("Unexpected narration audio format")
        with wave.open(f"spoken-{i}.wav", "wb") as output:
            output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            output.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


if __name__ == "__main__":
    _worker(Path(sys.argv[1]))
