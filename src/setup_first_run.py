"""First-run local speech model and no-account sample check."""
import argparse
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

MODEL = "Systran/faster-whisper-base"
REVISION = "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
FILES = {
    "config.json": (2309, "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a"),
    "model.bin": (145217532, "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9"),
    "tokenizer.json": (2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
    "vocabulary.txt": (459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
}


def valid(model):
    try:
        for name, (size, digest) in FILES.items():
            path = model / name
            if path.is_symlink() or path.stat().st_size != size:
                return False
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    return False
    except OSError:
        return False
    return True


def install(model, offline):
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    if valid(model):
        return
    if model.exists():
        raise RuntimeError("Existing speech model failed verification; use Setup & updates to repair it.")
    args = dict(repo_id=MODEL, revision=REVISION, allow_patterns=list(FILES), token=False,
                max_workers=2)
    try:
        snapshot = Path(snapshot_download(**args, local_files_only=True))
        if not all((snapshot / name).is_file() for name in FILES):
            raise LocalEntryNotFoundError("The selected model files are not all cached.")
    except LocalEntryNotFoundError:
        if offline:
            raise
        snapshot = Path(snapshot_download(**args))
    model.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=model.parent, prefix="whisper-stage-") as temp:
        checked = Path(temp) / "checked"
        checked.mkdir()
        for name in FILES:
            shutil.copyfile(snapshot / name, checked / name)
        if not valid(checked):
            raise RuntimeError("A downloaded speech model file did not match the pinned checksum.")
        checked.rename(model)


def sample(model):
    if not valid(model):
        raise RuntimeError("Set up local clipping before running the sample.")
    os.environ.update(WHISPER_MODEL=str(model), TRANSCRIPTION_PROVIDER="local",
                      HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    # No source is imported into the user's library.
    import pipeline
    with tempfile.TemporaryDirectory(prefix="ezprop-sample-") as temp:
        project = Path(temp)
        source = project / "source.mp4"
        shutil.copyfile((Path(__file__).resolve().parents[1] / "assets/samples/sample.mp4"), source)
        duration = float(pipeline.probe(source)["format"]["duration"])
        words = pipeline.transcribe(project, duration, lambda _message: None)
        if len(words) < 10:
            raise RuntimeError("The sample did not yield its expected speech.")
        clip = pipeline.render(project, {"id": 1, "start": 0, "end": 12 * pipeline.FPS},
                               words, settings=pipeline.ExportSettings(framing="Fit full source"))
        info = pipeline.probe(clip)
        if not 11.5 <= float(info["format"]["duration"]) <= 12.5:
            raise RuntimeError("The sample clip did not render at the expected length.")
        if not {"video", "audio"} <= {s["codec_type"] for s in info["streams"]}:
            raise RuntimeError("The sample did not contain both video and audio.")
        return len(words)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("install", "sample", "verify"))
    parser.add_argument("model", type=Path)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    if args.action == "install":
        install(args.model, args.offline)
    elif args.action == "verify":
        if not valid(args.model):
            raise SystemExit(42)
    else:
        print(f"Sample passed: {sample(args.model)} transcript words and a 12-second MP4.")


if __name__ == "__main__":
    main()
