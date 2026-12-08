import hashlib
import json
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
INSTANCE = hashlib.sha256(str(ROOT).encode()).hexdigest()
PORT = 5000
ALREADY_OPEN = 2
HTTP = build_opener(ProxyHandler({}))


def url(port):
    return f"http://localhost:{port}"


def is_running(port):
    try:
        with HTTP.open(f"http://127.0.0.1:{port}/ezprop-launch", timeout=.4) as response:
            return json.loads(response.read(512)) == {"local_instance": INSTANCE}
    except (OSError, URLError, ValueError):
        return False


def is_available(port):
    with socket.socket() as listener:
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def open_browser(port):
    print(f"EZProp is ready at {url(port)}")
    if not webbrowser.open(url(port)):
        print("Copy the address above into your browser.")
        return 1
    return 0


def main():
    port = PORT
    if not is_available(port):
        print("error: ezprop already open")
        print(f"Error code: {ALREADY_OPEN}")
        return ALREADY_OPEN
    log_path = ROOT / "data" / "ezprop-startup.log"
    try:
        log_path.parent.mkdir(exist_ok=True)
        with log_path.open("ab") as log:
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "src/server.py"), "--local", "--port", str(port)],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except OSError as error:
        print(f"EZProp couldn't start. {error}")
        return 1
    print("Starting EZProp…", flush=True)
    for _ in range(100):
        if is_running(port):
            return open_browser(port)
        if process.poll() is not None:
            break
        time.sleep(.25)
    print(f"EZProp didn't finish starting. To see why, open {log_path}.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
