"""Run the EZProp smoke and regression tests from a development environment."""
import ipaddress
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
def block_nonlocal_network(event, args):
    if event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
        host = args[0]
    elif event in {"socket.connect", "socket.sendto"}:
        address = args[1]
        if not isinstance(address, tuple):
            return
        host = address[0]
    else:
        return
    if host in (None, "", "localhost", b"localhost"):
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise OSError("EZProp tests allow loopback network traffic only.")


if __name__ == "__main__":
    # Do this before importing any app code. Test fixtures can still configure
    # temporary, mocked integrations without using the installation's settings.
    for key in tuple(os.environ):
        if key.startswith(("EZPROP_", "BUFFER_", "OPENAI_", "CLOUDFLARE_", "WHISPER_")):
            os.environ.pop(key, None)
    sys.addaudithook(block_nonlocal_network)
    sys.path.insert(0, str(ROOT / "tests"))
    with tempfile.TemporaryDirectory(prefix="ezprop-tests-") as folder:
        work = Path(folder)
        os.environ.update(PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1",
                          EZPROP_DATA=str(work / "data"), EZPROP_STORAGE=str(work / "private"),
                          EZPROP_SHORTS_RESEARCH="0")
        names = sys.argv[1:]
        suite = (unittest.defaultTestLoader.loadTestsFromNames(names) if names else
                 unittest.defaultTestLoader.discover(str(ROOT / "tests")))
        raise SystemExit(not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful())
