"""Small bounded cache that never waits on slow public requests in page renders."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from threading import Lock
from time import monotonic


@dataclass
class _Entry:
    value: object = None
    future: object = None
    version: int = 0
    updated: float | None = None
    dirty: bool = False
    error: bool = False


@dataclass(frozen=True)
class Snapshot:
    value: object = None
    loading: bool = False
    version: int = 0
    error: bool = False


class PageSnapshots:
    def __init__(self, load, *, ttl=1800, max_entries=8, workers=2, accept=None):
        self.load = load
        self.ttl = ttl
        self.max_entries = max_entries
        self.accept = accept
        self.lock = Lock()
        self.entries = OrderedDict()
        self.executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ezprop-page")

    def _read(self, entry):
        if entry.future is not None and entry.future.done():
            try:
                result = entry.future.result()
                if self.accept is None or self.accept(entry.value, result):
                    entry.value = result
                    entry.error = False
                else:
                    entry.error = True
            except Exception:
                entry.error = True
            entry.future = None
            entry.version += 1
            entry.updated = monotonic()
        return Snapshot(entry.value, entry.future is not None, entry.version, entry.error)

    def get(self, *key, grace=.06):
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                if len(self.entries) >= self.max_entries:
                    old = next((k for k, e in self.entries.items() if not self._read(e).loading), None)
                    if old is None:
                        return Snapshot(error=True)
                    del self.entries[old]
                entry = self.entries[key] = _Entry()
            self.entries.move_to_end(key)
            self._read(entry)
            now = monotonic()
            if (entry.future is None and
                    (entry.dirty or entry.updated is None or now - entry.updated >= self.ttl)):
                entry.dirty = False
                entry.future = self.executor.submit(self.load, *key)
            future = entry.future if entry.value is None else None
        if future is not None and grace:
            wait((future,), timeout=grace)
        return self.peek(*key)

    def peek(self, *key):
        with self.lock:
            entry = self.entries.get(key)
            return self._read(entry) if entry is not None else Snapshot()

    def invalidate(self):
        with self.lock:
            for entry in self.entries.values():
                entry.dirty = True
