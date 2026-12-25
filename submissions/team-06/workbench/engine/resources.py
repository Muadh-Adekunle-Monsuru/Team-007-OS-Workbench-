"""Shared data and the locks that protect it.

GLOBAL LOCK ORDER (always acquire from left to right, release in reverse):

    A -> B -> result_file -> counter -> engine lock -> event bus lock

Because every thread follows the same order, a circular wait cannot form.
"""
import fcntl
import json
import os
import threading
from pathlib import Path

NAMED_LOCKS = ("A", "B")


def full_sync(fd):
    """Force data to the drive. On macOS plain fsync() can return before that."""
    if hasattr(fcntl, "F_FULLFSYNC"):
        fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
    else:
        os.fsync(fd)


class SharedCounter:
    """Read-modify-write is protected by one lock, so no update can be lost."""

    def __init__(self):
        self._lock = threading.Lock()
        self._value = 0

    def add_many(self, times):
        lock = self._lock
        for _ in range(times):
            with lock:
                self._value += 1

    @property
    def value(self):
        with self._lock:
            return self._value


class ResultFile:
    """One shared JSON Lines file. The lock keeps each record on its own line."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._fh = open(path, "w", encoding="utf-8")

    def append(self, record):
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self._lock:
            self._fh.write(line)
            self._fh.flush()

    def close(self):
        with self._lock:
            if not self._fh.closed:
                self._fh.flush()
                self._fh.close()

    @property
    def closed(self):
        return self._fh.closed


class Budget:
    """Logical limit on units or MiB. Used only while holding the engine lock."""

    def __init__(self, name, limit):
        self.name, self.limit = name, limit
        self.used = self.low = self.high = 0

    def fits(self, amount):
        return self.used + amount <= self.limit

    def reserve(self, amount):
        if not self.fits(amount):
            raise RuntimeError(f"{self.name} budget exceeded")
        self._set(self.used + amount)

    def release(self, amount):
        self._set(self.used - amount)

    def _set(self, value):
        self.used = value
        self.low, self.high = min(self.low, value), max(self.high, value)

    def view(self):
        return {"used": self.used, "limit": self.limit, "low": self.low, "high": self.high}


class RunResources:
    """Everything shared by the jobs of one run. Created fresh for each run."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.io_folder = folder / "io"
        self.io_folder.mkdir(parents=True, exist_ok=True)
        for old in self.io_folder.glob("*.bin"):
            old.unlink()
        self.counter = SharedCounter()
        self.results = ResultFile(folder / "results.jsonl")
        self.locks = {name: threading.Lock() for name in NAMED_LOCKS}

    def close(self):
        self.results.close()

    def file_cycle(self, job_id, cycles, size):
        """Write, sync and read back `size` bytes, `cycles` times, in the job's own file."""
        path = self.io_folder / f"{job_id}.bin"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            for i in range(cycles):
                block = bytes([i % 256]) * size
                if os.pwrite(fd, block, 0) != size:
                    raise OSError("short write")
                full_sync(fd)
                if os.pread(fd, size, 0) != block:
                    raise OSError("read-back mismatch")
        finally:
            os.close(fd)
            path.unlink(missing_ok=True)
