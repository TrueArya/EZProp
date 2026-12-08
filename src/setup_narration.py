"""Install the explicitly requested, version-pinned Windows natural voice pack."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler

from creator_voices import ASSETS, neural_speak, pack_root, ready, runtime

BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
LOCK = Path(__file__).resolve().parents[1] / "requirements" / "narration-windows-lock.txt"


def allowed(url):
    target = urlsplit(url)
    return target.scheme == "https" and target.netloc in HOSTS


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise ValueError("Unexpected narration download host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def valid(path, size, expected):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def download(dest, size, expected):
    if valid(dest, size, expected):
        return
    opener = build_opener(HTTPSHandler(), _Redirect())
    with tempfile.TemporaryDirectory(prefix="download-", dir=dest.parent) as stage:
        pending = Path(stage) / dest.name
        count = 0
        with opener.open(BASE + dest.name, timeout=45) as response, pending.open("wb") as output:
            while block := response.read(1024 * 1024):
                count += len(block)
                if count > size:
                    raise ValueError("Narration download exceeds expected size")
                output.write(block)
        if not valid(pending, size, expected):
            raise ValueError(f"Checksum did not match for {dest.name}")
        os.replace(pending, dest)


def install():
    root = pack_root()
    if ready() and all(valid(root / n, *spec) for n, spec in ASSETS.items()):
        print("Natural voices are installed. Reopen Create video and select a Narrator.")
        return
    root.mkdir(parents=True, exist_ok=True)
    (root / "ready").unlink(missing_ok=True)
    for name, (size, digest) in ASSETS.items():
        print(f"Checking {name} ...", flush=True)
        download(root / name, size, digest)
    if not runtime(root).is_file():
        subprocess.run([sys.executable, "-I", "-m", "venv", str(root / "runtime")], check=True, timeout=120)
    subprocess.run([str(runtime(root)), "-I", "-m", "pip", "--isolated", "install",
                    "--index-url", "https://pypi.org/simple", "--disable-pip-version-check", "--require-hashes",
                    "--only-binary=:all:", "--no-deps", "-r", str(LOCK)],
                   check=True, timeout=300)
    subprocess.run([str(runtime(root)), "-I", "-m", "pip", "check"], check=True, timeout=30)
    with tempfile.TemporaryDirectory(prefix="ezprop-voice-check-") as folder:
        neural_speak(["Your natural narration voices are ready."], Path(folder), "af_heart", "Natural", checking=True)
    (root / "ready").write_text("v1", encoding="ascii")
    print("Natural voices are ready. Reopen Create video and select a Narrator.")
