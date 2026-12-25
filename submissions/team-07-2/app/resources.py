"""Shared state primitives used by the job executors and the experiments.

- SharedCounter: a counter protected by a lock, plus an unsafe variant for the
  race-condition experiment (T19).
- ResourcePair: two locks A and B with acquire/release logging and optional
  timeout (T13, T20).
- Budget: a logical capacity used by both the resource-unit budget (T16) and
  the simulated memory budget (T23). Rejection of impossible requests happens
  at submission time; waiting happens at acquisition time.
- FileAppender: lock-protected atomic JSON-line appends (T12, T22).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Optional


class SharedCounter:
    """A counter protected by a lock. The unsafe variant exposes a lost-update
    window for the race-condition experiment."""

    def __init__(self):
        self._lock = threading.Lock()
        self._value = 0

    @property
    def value(self) -> int:
        with self._lock:
            return self._value

    def increment(self) -> int:
        with self._lock:
            self._value += 1
            return self._value

    def reset(self):
        with self._lock:
            self._value = 0

    # Unsafe read-modify-write. A tiny sleep widens the race window so lost
    # updates are observable without a lock (T19).
    def increment_unsafe(self) -> int:
        v = self._value
        time.sleep(0)
        self._value = v + 1
        return self._value


class ResourcePair:
    """Two locks (A, B) with logging. The test/experiment code drives the
    acquisition order, optional timeout, and post-first-lock synchronisation."""

    def __init__(self):
        self.lock_A = threading.Lock()
        self.lock_B = threading.Lock()
        self._log_lock = threading.Lock()
        self.log: list[dict] = []

    def _log(self, action: str, name: str, detail: Optional[dict] = None):
        with self._log_lock:
            self.log.append({
                "action": action,
                "lock": name,
                "thread": threading.current_thread().name,
                "ts_mono": time.perf_counter(),
                "ts_wall": time.time(),
                "detail": detail or {},
            })

    def locks(self) -> dict:
        return {"A": self.lock_A, "B": self.lock_B}

    def acquire(self, name: str):
        self.locks()[name].acquire()
        self._log("acquire", name)

    def try_acquire(self, name: str, timeout: float) -> bool:
        ok = self.locks()[name].acquire(timeout=timeout)
        self._log("acquire" if ok else "timeout", name, {"timeout": timeout})
        return ok

    def release(self, name: str, detail: Optional[dict] = None):
        self.locks()[name].release()
        self._log("release", name, detail)

    def clear_log(self):
        with self._log_lock:
            self.log.clear()

    def snapshot_log(self) -> list[dict]:
        with self._log_lock:
            return list(self.log)


class Budget:
    """A logical capacity (units or MiB). acquire() blocks until enough room;
    can_accept() is used at submission time to reject impossible requests."""

    def __init__(self, total: int):
        self.total = total
        self.used = 0
        self._cond = threading.Condition()

    def can_accept(self, n: int) -> bool:
        return n <= self.total

    def acquire(self, n: int):
        with self._cond:
            while self.used + n > self.total:
                self._cond.wait()
            self.used += n

    def release(self, n: int):
        with self._cond:
            self.used -= n
            self._cond.notify_all()

    def reset(self):
        with self._cond:
            self.used = 0
            self._cond.notify_all()

    def snapshot(self) -> dict:
        with self._cond:
            return {"total": self.total, "used": self.used, "free": self.total - self.used}


class FileAppender:
    """Lock-protected JSON-line appender. Each append writes exactly one line
    and flushes, so concurrent jobs never produce missing, duplicated or mixed
    lines."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("", encoding="utf-8")

    def append(self, record: dict):
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()

    def read_all(self) -> list[dict]:
        out: list[dict] = []
        with self._lock:
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        out.append(json.loads(line))
        return out

    def clear(self):
        with self._lock:
            Path(self.path).write_text("", encoding="utf-8")

    def close(self):
        pass