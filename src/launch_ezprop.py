import hashlib
import json
import os
import socket
import tempfile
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



FALLBACK_PORTS = range(5001, 5006)
PORT_ERROR = "Error: Port full find another"
PORT_MIN, PORT_MAX = 1024, 65535


def port_number(raw):
    text = str(raw).strip()
    if text.isascii() and text.isdecimal() and len(text) <= 5:
        number = int(text)
        if PORT_MIN <= number <= PORT_MAX:
            return number
    return None


def read_port(path):
    try:
        with path.open("rb") as file:
            return port_number(file.read(8).decode("ascii"))
    except (OSError, UnicodeError):
        return None


def write_port(path, port):
    from tempfile import NamedTemporaryFile
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        file.write(f"{port}\n".encode("ascii"))
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def preferred_port():
    return read_port(ROOT / "data" / "launcher-port.txt") or PORT


def active_port_path():
    return Path(tempfile.gettempdir()) / f"ezprop-instance-{INSTANCE}.port"


def instance_lock_path():
    return active_port_path().with_suffix(".lock")


def running_port():
    candidates = dict.fromkeys((read_port(active_port_path()), preferred_port(), PORT))
    return next((port for port in candidates if port is not None and is_running(port)), None)


def fallback_port():
    return next((port for port in FALLBACK_PORTS if is_available(port)), None)


def checked_manual_port(raw):
    port = port_number(raw)
    if port is None:
        return None, f"Enter a port number from {PORT_MIN} to {PORT_MAX}."
    if not is_available(port):
        return None, f"Port {port} is in use. Try another number."
    return port, ""


def choose_replacement(blocked):
    # This is a startup dialog, before there is a web server to show a button.
    try:
        import tkinter as tk
        from tkinter import ttk

        window = tk.Tk()
        window.title("EZProp | Choose a port")
        window.resizable(False, False)
        window.attributes("-topmost", True)
        pane = ttk.Frame(window, padding=20)
        pane.pack(fill="both", expand=True)
        ttk.Label(pane, text=PORT_ERROR, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        message = tk.StringVar(value=f"Port {blocked} is in use. Find an available port from 5001 to 5005.")
        ttk.Label(pane, textvariable=message, wraplength=370).pack(anchor="w", pady=(8, 12))
        supplied = tk.StringVar()
        entry = ttk.Entry(pane, textvariable=supplied, width=13)
        result = None
        manual = False

        def find():
            nonlocal result, manual
            if manual:
                result, error = checked_manual_port(supplied.get())
                if result is None:
                    message.set(error)
                    entry.focus_set()
                    return
            else:
                result = fallback_port()
                if result is None:
                    manual = True
                    message.set("Ports 5001 through 5005 are in use. Enter a port number from 1024 to 65535.")
                    button.configure(text="Use this port")
                    entry.pack(before=actions, anchor="w", pady=(0, 12))
                    entry.focus_set()
                    return
            window.destroy()

        actions = ttk.Frame(pane)
        actions.pack(anchor="e")
        ttk.Button(actions, text="Cancel", command=window.destroy).pack(side="left", padx=(0, 8))
        button = ttk.Button(actions, text="Find another port", command=find)
        button.pack(side="left")
        window.bind("<Return>", lambda event: find())
        window.bind("<Escape>", lambda event: window.destroy())
        button.focus_set()
        window.mainloop()
        return result
    except (ImportError, RuntimeError, OSError):
        pass
    except Exception as exc:
        if exc.__class__.__name__ != "TclError":
            raise
    # A Windows installation without Tk can still complete through the launcher console.
    if sys.stdin is not None and sys.stdin.isatty():
        if input("Find another port (5001-5005)? [y/N] ").strip().lower() != "y":
            return None
        if port := fallback_port():
            return port
        while value := input("All five are busy. Enter a port number, or press Enter to cancel: ").strip():
            port, error = checked_manual_port(value)
            if port is not None:
                return port
            print(error)
    return None


def report_busy():
    print(PORT_ERROR)
    print(f"Error code: {ALREADY_OPEN}")
    return ALREADY_OPEN


def select_port(*, fixed=None):
    if fixed is not None:
        return fixed if is_available(fixed) else None
    port = preferred_port()
    if is_available(port):
        return port
    print(PORT_ERROR)
    return choose_replacement(port)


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
    if existing := running_port():
        return open_browser(existing)
    fixed = port_number(os.environ.get("EZPROP_LAUNCH_PORT"))
    port = select_port(fixed=fixed)
    if port is None:
        return report_busy()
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
            try:
                if port != preferred_port():
                    write_port(ROOT / "data" / "launcher-port.txt", port)
            except OSError:
                print("EZProp started but could not remember the chosen port.")
            return open_browser(port)
        if process.poll() is not None:
            break
        time.sleep(.25)
    print(f"EZProp didn't finish starting. To see why, open {log_path}.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
