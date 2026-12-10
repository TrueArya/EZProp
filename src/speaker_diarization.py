import hashlib
import math
import os
import re
import subprocess
import wave
from collections import Counter
from csv import reader
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np

SAMPLE_RATE = 16000
MODEL_NAME = "Nemotron-3-Diarization.q8_0.gguf"
MODEL_HASH = "08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1"
LIMIT = 128 * 1024

def exclusive_turns(segments):
    boundaries = []
    for segment in segments:
        if segment.end > segment.start:
            boundaries.extend(((segment.start, segment.speaker, 1), (segment.end, segment.speaker, -1)))
    active = Counter()
    turns = []
    previous = None
    for stamp, changes in groupby(sorted(boundaries), key=itemgetter(0)):
        for _, speaker, delta in changes:
            active[speaker] += delta
            if active[speaker] == 0:
                del active[speaker]
        speaker = next(iter(active)) if len(active) == 1 else None
        if speaker != previous:
            turns.append((stamp, speaker))
            previous = speaker
    return tuple(turns)

def checked_file(path, expected):
    if not path.is_file() or path.is_symlink():
        raise RuntimeError(f"NVIDIA speaker detection is missing its verified {path.name}.")
    with path.open("rb") as data:
        actual = hashlib.file_digest(data, "sha256").hexdigest()
    if actual != expected:
        raise RuntimeError(f"NVIDIA speaker detection checksum mismatch: {path.name}.")

def read_turns(text, duration):
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 10 or fields[0] != "SPEAKER" or not re.fullmatch(r"speaker_[1-8]", fields[7]):
            raise RuntimeError("NVIDIA returned invalid speaker labels.")
        try:
            start, length = map(float, fields[3:5])
        except ValueError as error:
            raise RuntimeError("NVIDIA returned invalid speaker times.") from error
        end = start + length
        if not math.isfinite(end) or not 0 <= start < end <= duration + 0.25 or start >= duration:
            raise RuntimeError("NVIDIA returned out-of-range speaker times.")
        rows.append(SimpleNamespace(start=start, end=min(end, duration), speaker=fields[7]))
    return exclusive_turns(rows)

# NVIDIA signature verified; the digest is fixed and never downloaded by the app.
WSL_TEST_IMAGE = (
    "nvcr.io/nvidia/nemo-speech.cpp@sha256:"
    "6f7b99b4feb1f9f465e0e533dea39f9d46f18837bd176cfe7a50be253427f04a"
)

def wsl_test_path(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.drive.lower() != "c:" or any(c in str(path) for c in ",\r\n"):
        raise RuntimeError("NVIDIA WSL test inputs must be regular files on the local C: drive.")
    return "/mnt/c/" + "/".join(path.parts[1:])

def wsl_docker(seconds):
    wsl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wsl.exe"
    return [
        str(wsl), "--distribution", "Ubuntu", "--exec", "/usr/bin/timeout", "--kill-after=5s", f"{seconds}s",
        "/usr/bin/docker", "run", "--rm", "--network", "none", "--pull", "never",
        "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
    ]

def speaker_model_folder(models):
    folder = Path(models) / "nvidia"
    if not folder.exists() and (shared := os.getenv("EZPROP_SHARED_NVIDIA")):
        return Path(shared)
    return folder

def wsl_enabled(folder):
    return os.name == "nt" and ((folder / "use-wsl-runtime").is_file()
                               or os.getenv("EZPROP_NVIDIA_WSL_TEST") == "1")

def gpu_requested(folder):
    return (folder / "use-gpu").is_file()

def set_gpu_requested(folder, enabled):
    flag = folder / "use-gpu"
    if enabled:
        flag.touch(exist_ok=True)
    else:
        flag.unlink(missing_ok=True)

def write_pcm_wav(path, samples):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        wav.writeframes(np.clip(np.rint(samples*32768), -32768, 32767).astype("<i2").tobytes())

def run_wsl_test(model, audio, output, *, device="cpu", seconds=170):
    command = [
        *wsl_docker(seconds),
        # The CUDA-linked image needs the driver library to load, even in CPU mode.
        "--gpus", "all",
        "--mount", f"type=bind,source={wsl_test_path(model)},target=/input/model.gguf,readonly",
        "--mount", f"type=bind,source={wsl_test_path(audio)},target=/input/audio.wav,readonly",
        WSL_TEST_IMAGE, "diarize", "/input/audio.wav", "--model", "/input/model.gguf",
        "--device", device, "--offline", "--preset", "v3-offline", "--format", "rttm",
    ]
    with output.open("xb") as result:
        subprocess.run(command, stdin=subprocess.DEVNULL, stdout=result, stderr=subprocess.DEVNULL,
                       check=True, timeout=seconds + 10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

def gpu_compatibility(folder):
    if not wsl_enabled(folder):
        return False, "The NVIDIA WSL speaker runtime is not configured on this PC."
    try:
        result = subprocess.run(
            [*wsl_docker(15), "--gpus", "all", "--entrypoint", "/usr/bin/nvidia-smi", WSL_TEST_IMAGE,
             "--query-gpu=name,compute_cap", "--format=csv,noheader"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
            check=True, timeout=24, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        row = next(reader(result.stdout.splitlines()), [])
        if len(row) != 2 or not re.fullmatch(r"\d+\.\d+", row[1].strip()):
            return False, "Could not verify the first NVIDIA GPU’s architecture. CPU mode is still available."
        name, capability = (part.strip() for part in row)
        if tuple(map(int, capability.split("."))) < (8, 0):
            return False, f"{name} has compute capability {capability}. This image needs compute capability 8.0 or newer. CPU mode will stay on."
        model = folder / MODEL_NAME
        checked_file(model, MODEL_HASH)
        with TemporaryDirectory(prefix="ezprop-gpu-check-") as temp:
            probe, result_path = Path(temp) / "probe.wav", Path(temp) / "probe.rttm"
            # Fixed, synthetic audio exercises the model without reading anyone’s clips.
            t = np.arange(2 * SAMPLE_RATE) / SAMPLE_RATE
            write_pcm_wav(probe, 0.15 * np.sin(2 * np.pi * 260 * t))
            run_wsl_test(model, probe, result_path, device="cuda:0", seconds=30)
        return True, f"{name} passed the local speaker-model GPU check."
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return False, "The installed NVIDIA runtime could not run the speaker model on this GPU. CPU mode is still available."

def read_result(output_file, duration):
    try:
        with output_file.open("rb") as result:
            raw = result.read(LIMIT + 1)
        if len(raw) <= LIMIT:
            return read_turns(raw.decode("utf-8"), duration)
    except (OSError, UnicodeError) as error:
        raise RuntimeError("NVIDIA did not produce a valid speaker result.") from error
    raise RuntimeError("NVIDIA did not produce a valid speaker result.")

def detect_speaker_turns(pcm, models):
    if not pcm:
        return ()
    if len(pcm) % 4:
        raise RuntimeError("Audio for NVIDIA speaker detection is incomplete.")
    samples = np.frombuffer(pcm, dtype="<f4")
    if not np.isfinite(samples).all():
        raise RuntimeError("Audio for NVIDIA speaker detection is invalid.")
    folder = speaker_model_folder(models)
    model = folder / MODEL_NAME
    runtime = folder / "bin"
    exe = runtime / "nemo-speech.exe"
    checked_file(model, MODEL_HASH)
    use_wsl = wsl_enabled(folder)
    if not use_wsl:
        if not runtime.is_dir() or {p.name.lower() for p in runtime.iterdir()} != {n.lower() for n in RUNTIME_HASHES}:
            raise RuntimeError("The verified NVIDIA runtime is missing or contains unexpected files.")
        for name, digest in RUNTIME_HASHES.items():
            checked_file(runtime / name, digest)
    with TemporaryDirectory(prefix="ezprop-nvidia-") as temp:
        input_file, output_file = Path(temp)/"audio.wav", Path(temp)/"speakers.rttm"
        write_pcm_wav(input_file, samples)
        duration = len(samples)/SAMPLE_RATE
        try:
            if use_wsl:
                if gpu_requested(folder):
                    try:
                        run_wsl_test(model, input_file, output_file, device="cuda:0", seconds=45)
                        return read_result(output_file, duration)
                    except (OSError, RuntimeError, subprocess.SubprocessError):
                        output_file.unlink(missing_ok=True)
                run_wsl_test(model, input_file, output_file)
            else:
                subprocess.run([str(exe), "diarize", str(input_file), "--model", str(model),
                                "--device", "cpu", "--format", "rttm",
                                "--output", str(output_file)], cwd=temp, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError("NVIDIA speaker detection failed; no colored export was created.") from error
        return read_result(output_file, duration)

RUNTIME_HASHES = {'concrt140.dll': '2405355f0a58067b258f8df33c327e3a3d716eaac5a3a5aebb757842d85bd376', 'ggml-base.dll': 'a0148f7ed26b54a6eb20fa48a4e0b1939a6b59cf76fb652a7d58ce30fc244eeb', 'ggml-cpu.dll': 'dcde377816f025dd1155cfe3dedff2ae4ab890b85cd1ae0b7af985423d92e7db', 'ggml.dll': '9f0b76f470e38c7af386f3c92f6366863962d0977aab6f240a9d150c5c306e0c', 'llama-common.dll': 'e9ff073d5c6b632fd736364186330f056a4f4daa589e48b80528121529da08d6', 'llama.dll': 'e16170e05696b01de58fd48bfbc8842ba2b766ebe5c83aaf4fde0f034d8fe978', 'msvcp140.dll': '0f885b509a685d2bbfa652fed26b5fb31d88fbdab0a978c641d1c7b8aa460aa9', 'msvcp140_1.dll': 'bfad5aef4c63a669e3c140655cdfdf395b6c979b400a447bd5dcb65ed8826c3d', 'msvcp140_2.dll': '3ea06f0ee098b4823cb79599df3780e7f23cce52c19aac31d2a0d47efe33a5e9', 'msvcp140_atomic_wait.dll': '640b2aefced484d0368eea5bdd06addd0658a3a70a49256e560d6923b404a479', 'msvcp140_codecvt_ids.dll': 'f2069a52880ec885ee7f0511186100eb7fada0411a2b4948fafea7735b878a18', 'nemo-speech.exe': 'f8e5ec31b3a171ec99e62b8ef87ef4e6cefab7edd09f29ddf1ad2ba19aecd46e', 'nemo_speech_asr.dll': '784dee469ecc41005bdc2699fc26a204fd6c6eae482e198c929402cd3fccf3b3', 'nemo_speech_asr_c.dll': '35e6670c97f762ee53435f1d350cb8699f1ff3657301204fdfd445358e61f0b3', 'nemo_speech_nmt.dll': '13a5d2b32ca2ada43b1ec8c3e43e9384502757a5339a57365f18f5a2f606b080', 'nemo_speech_nmt_c.dll': '556714ec8d7cd8b9b53200ee867ba1552aa17baa46c945d2a4b7a6fc1072ab72', 'nemo_speech_speechlm.dll': 'cbfd4e0c99a5cb435c64ccd20a59c738c647862cb7e4f3c096e4719d598d800d', 'nemo_speech_tts.dll': 'ae97df4ee032eb085c9c597ce513649b1d9e2b69151c2e1af54105fc9217ea46', 'vcomp140.dll': '55aba23cdcd6484fbb06f4155b8ca75adfce7a881f10afd0c49457165e677164', 'vcruntime140.dll': 'd5e4d9a3e835fa679450145d6a7d94e36573a509317111904d9b3712c30d9066', 'vcruntime140_1.dll': '1f2d41c4aa5db0bc33ebf7b66d72943a817d7ce6cbe880502a9403823633093f'}
