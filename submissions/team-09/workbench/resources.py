"""Shared state used by jobs. Each class owns the lock that protects it."""
from __future__ import annotations

import json
import threading


class SharedCounter:
    """A counter that several workers increment at the same time.

    `value += 1` is a read, an add and a write. The lock makes those three steps
    one critical section, so no worker can act on a value another is replacing.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._value = 0

    def add(self, times):
        for _ in range(times):
            with self._lock:
                self._value += 1

    @property
    def value(self):
        with self._lock:
            return self._value


class FileSink:
    """One file that all file jobs append to, one JSON record per line."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._handle = None

    def append(self, record):
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self._lock:                       # a whole line at a time, never half of one
            if self._handle is None:
                self._handle = open(self.path, "w", encoding="utf-8", newline="\n")
            self._handle.write(line)
            self._handle.flush()

    def close(self):
        with self._lock:
            was_open = self._handle is not None
            if was_open:
                self._handle.close()
                self._handle = None
            return was_open


class OrderedLocks:
    """Two resources, A and B, always locked in the same global order.

    A deadlock needs a circular wait. If everybody takes A before B, nobody can
    hold B while waiting for A, so the circle can't form.
    """

    ORDER = ("A", "B")

    def __init__(self):
        self._locks = {name: threading.Lock() for name in self.ORDER}

    def acquire(self, requested, on_event):
        for name in sorted(requested, key=self.ORDER.index):
            on_event("lock.requested", resource=name)
            self._locks[name].acquire()
            on_event("lock.acquired", resource=name)

    def release(self, requested, on_event):
        for name in sorted(requested, key=self.ORDER.index, reverse=True):
            # Logged just before the release, so the log can never show the next
            # owner acquiring a lock that still appears to be held.
            on_event("lock.released", resource=name)
            self._locks[name].release()
