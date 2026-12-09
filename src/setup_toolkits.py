"""Consent-based Windows setup for the EZProp ZIP. No app installer."""
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from setup_first_run import FILES, install as install_speech

ROOT = Path(__file__).resolve().parents[1]
LOCAL = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
SHARED = LOCAL / "EZProp-Toolkits"
LOCK = ROOT / "requirements/windows-lock.txt"
MODEL = SHARED / "models" / "whisper-base-v1"
TOOL_VERSIONS = {
    "ffmpeg": ("Gyan.FFmpeg", "9.1"),
    "runtime": ("Microsoft.VCRedist.2015+.x64", None),
}


def exe(name):
    found = shutil.which(name + ".exe")
    if found:
        return found
    for folder in (LOCAL / "Microsoft/WinGet/Links", LOCAL / "Microsoft/WindowsApps",
                   LOCAL / "Programs/Ollama"):
        path = folder / (name + ".exe")
        if path.is_file():
            return str(path)
    if name in ("ffmpeg", "ffprobe"):
        packages = LOCAL / "Microsoft/WinGet/Packages"
        for path in sorted(packages.glob("Gyan.FFmpeg_Microsoft.Winget.Source_*/ffmpeg-*-full_build/bin/" + name + ".exe"), reverse=True):
            if path.is_file():
                return str(path)
    return None


def run(args, **kwargs):
    return subprocess.run([str(i) for i in args], check=True, **kwargs)


def winget(key):
    program = exe("winget")
    if not program:
        raise RuntimeError("WinGet is missing. Install Microsoft's App Installer and retry, or see README.md for manual setup.")
    product, version = TOOL_VERSIONS[key]
    args = [program, "install", "--id", product, "--exact", "--source", "winget",
            "--accept-source-agreements", "--accept-package-agreements"]
    if version:
        args += ["--version", version]
    run(args)


def vc_present():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as handle:
            return winreg.QueryValueEx(handle, "Installed")[0] == 1
    except FileNotFoundError:
        return False


def ff_present():
    ffmpeg, ffprobe = exe("ffmpeg"), exe("ffprobe")
    if not (ffmpeg and ffprobe):
        return False
    try:
        for command, capability in (("-encoders", "libx264"), ("-filters", " subtitles ")):
            if capability not in run([ffmpeg, "-hide_banner", command], capture_output=True,
                                     text=True, errors="replace", timeout=10).stdout:
                return False
        run([ffprobe, "-version"], capture_output=True, timeout=10)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def missing_tools():
    return [key for key, okay in (("runtime", vc_present()), ("ffmpeg", ff_present())) if not okay]


def model_present():
    try:
        return all((MODEL / name).is_file() and not (MODEL / name).is_symlink()
                   and (MODEL / name).stat().st_size == size for name, (size, _) in FILES.items())
    except OSError:
        return False


def env_info():
    fingerprint = hashlib.sha256(LOCK.read_bytes()).hexdigest()[:20]
    shared = SHARED / "envs" / fingerprint
    shared_python = shared / "Scripts/python.exe"
    marker = shared / ".ready"
    # Preserve a user-managed project environment and never upgrade it here.
    project_python = ROOT / ".venv/Scripts/python.exe"
    if project_python.is_file():
        try:
            run([project_python, "-I", "-c",
                 "import sys,struct,streamlit,faster_whisper,cv2,yt_dlp; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8"],
                capture_output=True, timeout=25)
            return project_python, shared, marker
        except (OSError, subprocess.SubprocessError):
            pass
    if shared_python.is_file() and marker.is_file() and marker.read_text(encoding="ascii").strip() == fingerprint:
        return shared_python, shared, marker
    return None, shared, marker


def ready_env(shared, marker):
    # A failed setup can be resumed, without deleting any existing environment.
    shared.mkdir(parents=True, exist_ok=True)
    run([sys.executable, "-m", "venv", shared])
    python = shared / "Scripts/python.exe"
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PIP_")}
    # Do not use private pip indexes, shell config, or sdist build scripts.
    env["PIP_CONFIG_FILE"] = os.devnull
    run([python, "-m", "pip", "--disable-pip-version-check", "install", "--index-url",
         "https://pypi.org/simple", "--only-binary=:all:", "-r", LOCK], env=env)
    run([python, "-m", "pip", "check"], env=env)
    run([python, "-I", "-c", "import streamlit,faster_whisper,cv2,yt_dlp,huggingface_hub"])
    marker.write_text(shared.name, encoding="ascii")
    return python


def consent():
    try:
        return input("Continue? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def default_ranker():
    try:
        mode = (SHARED / "ranking-mode").read_text(encoding="ascii").strip()
    except FileNotFoundError:
        mode = None
    return mode if mode in ("ollama", "basic") else "basic"


def launch_env():
    env = os.environ.copy()
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env["EZPROP_PINNED_WHISPER"] = str(MODEL)
    env["EZPROP_SHARED_NVIDIA"] = str(SHARED / "models/nvidia")
    env.setdefault("EZPROP_DEFAULT_RANKING_PROVIDER", default_ranker())
    # A newly installed WinGet executable may not be on the launching shell's PATH.
    locations = [str(LOCAL / "Microsoft/WinGet/Links"), str(LOCAL / "Programs/Ollama")]
    locations += [str(Path(p).parent) for name in ("ffmpeg", "ffprobe", "deno") if (p := exe(name))]
    env["PATH"] = os.pathsep.join([*dict.fromkeys(locations), env.get("PATH", "")])
    return env


def install_core(python, shared, marker, need):
    for key in need:
        winget(key)
    if missing_tools():
        raise RuntimeError("A required tool is missing or FFmpeg lacks libx264/libass. Check README.md for manual setup.")
    if python is None:
        python = ready_env(shared, marker)
    if not model_present():
        run([python, ROOT / "src/setup_first_run.py", "install", MODEL], cwd=ROOT, env=launch_env())
    return python


def main():
    import struct

    if "--extras" in sys.argv[1:]:
        print("EZProp setup does not install optional toolkits. Run Start EzProp.cmd for core setup.")
        return 2
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        raise RuntimeError("One-time setup requires 64-bit Python 3.12 on Windows.")
    python, shared, marker = env_info()
    need = missing_tools()
    required = [TOOL_VERSIONS[key][0] for key in need]
    if python is None:
        required.append("version-pinned Python packages from PyPI")
    if not model_present():
        required.append("verified local speech model from Hugging Face (up to 141 MiB)")
    if "--check" in sys.argv[1:]:
        print("Needs: " + ", ".join(required) if required else "Core setup is ready.")
        return 4 if required else 0
    if required:
        print("One-time setup needs: " + ", ".join(required) + ".")
        print("WinGet may display license or Windows prompts. Your clips and settings are not changed.")
        if "--approved-core" not in sys.argv[1:] and not consent():
            print("Setup canceled. No downloads were started.")
            return 0
        python = install_core(python, shared, marker, need)
    if "--setup-only" in sys.argv[1:]:
        print("Core setup is ready.")
        return 0
    return subprocess.call([str(python), str(ROOT / "src/launch_ezprop.py")], cwd=ROOT, env=launch_env())


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, EOFError):
        print("\nEZProp setup canceled.")
        raise SystemExit(1)
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"EZProp setup could not finish: {error}")
        print("You can retry or follow the manual setup in README.md.")
        raise SystemExit(1)
