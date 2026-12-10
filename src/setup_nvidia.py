"""Install local, pinned NVIDIA speaker-caption assets. No network or installer."""
import argparse
import hashlib
import re
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_SHA = "18b422adc6866fcc0778c6505a5ea0bd5d4e10e4916cde6b8687b63ac25ae3c8"
MODEL_SHA = "08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1"
BUNDLE = "nemo-speech-0.3.1-windows-x86_64-cpu"
MODEL = "Nemotron-3-Diarization.q8_0.gguf"

def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()

def prepare(archive, model, dest):
    if sha(archive)!=ARCHIVE_SHA or sha(model)!=MODEL_SHA:
        raise RuntimeError("NVIDIA setup refused a file with a mismatched SHA-256.")
    if dest.exists():
        raise RuntimeError(f"NVIDIA target already exists: {dest}. Nothing overwritten.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        import shutil
        candidate=Path(tmp)/"verified"
        (candidate/"bin").mkdir(parents=True)
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                parts=info.filename.split("/")
                if not parts or parts[0]!=BUNDLE or info.is_dir() or not all(re.fullmatch(r"[\w.-]+",p) and p not in (".","..") for p in parts):
                    continue
                if len(parts)==3 and parts[1]=="bin" and parts[2].lower().endswith((".exe",".dll")):
                    out=candidate/"bin"/parts[2]
                elif len(parts)>=5 and parts[1:4]==["share","licenses","nemo-speech"]:
                    out=candidate/"licenses"/Path(*parts[4:])
                else:
                    continue
                out.parent.mkdir(parents=True,exist_ok=True)
                with out.open("xb") as f:
                    f.write(bundle.read(info))
        if not (candidate/"bin/nemo-speech.exe").is_file():
            raise RuntimeError("NVIDIA setup did not find the expected executable.")
        shutil.copy2(model,candidate/MODEL)
        (candidate/"licenses/NEMOTRON-MODEL-NOTICE.txt").write_text("NVIDIA Nemotron-3-Diarization q8_0. Copyright NVIDIA and its affiliates. OpenMDW 1.1: https://openmdw.ai/license/1-1/. Origin: https://huggingface.co/nvidia/Nemotron-3-Diarization/tree/f667ed73aee57d40cc39428eb768b4fd87a0a29e. Retain the full OpenMDW license and all applicable upstream notices if distributing the model. Do not bundle the Windows runtime until its separate Microsoft terms have been reviewed.\n",encoding="utf-8")
        candidate.rename(dest)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("model",type=Path)
    args=parser.parse_args()
    prepare(args.archive,args.model,ROOT/"data/models/nvidia")
    print("NVIDIA assets verified and installed locally.")
