"""Event log. Every state change in the system becomes one event.

An event goes to two places: a JSONL trace file (the evidence) and the Hub,
which feeds the browser and the terminal. Nobody polls: readers sleep on a
condition variable until an event arrives.
"""
import json
import threading
import time
from datetime import datetime, timezone

_T0 = time.perf_counter()  # monotonic clock, high resolution on every OS


def now_ms():
    """Monotonic milliseconds since the process started."""
    return (time.perf_counter() - _T0) * 1000.0


def wall():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Hub:
    """Keeps the latest events and wakes up everyone who is following them."""

    def __init__(self, keep=5000):
        self.cv = threading.Condition()
        self.events = []
        self.keep = keep
        self.seq = 0

    def publish(self, event):
        with self.cv:
            self.seq += 1
            self.events.append((self.seq, event))
            if len(self.events) > 2 * self.keep:
                del self.events[:-self.keep]
            self.cv.notify_all()

    def poke(self):
        """Wake the readers without adding an event (settings changed etc.)."""
        with self.cv:
            # A reader may be between waits. Keep this update visible to its next wait.
            self.seq += 1
            self.cv.notify_all()

    def wait_after(self, seq, timeout):
        """Return (last_seq, events newer than seq); block until there is news."""
        with self.cv:
            if self.seq <= seq:
                self.cv.wait(timeout)
            return self.seq, [e for s, e in self.events if s > seq]


class Trace:
    """One JSONL file. Line n of the file is event n, so "file#L12" is a reference."""

    def __init__(self, hub, path, name):
        self.hub, self.path, self.name = hub, path, name
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(path, "w", encoding="utf-8", newline="\n")
        self._lock = threading.Lock()
        self.events = []

    def emit(self, kind, run="", job=None, worker=None, **detail):
        with self._lock:
            event = {"n": len(self.events) + 1, "t_ms": round(now_ms(), 3), "wall": wall(),
                     "run": run, "event": kind, "job": job, "worker": worker, "detail": detail}
            self.events.append(event)
            if not self._file.closed:
                self._file.write(json.dumps(event) + "\n")
                self._file.flush()
            self.hub.publish(event)
        return event

    def select(self, *kinds, run=None):
        with self._lock:
            return [e for e in self.events
                    if e["event"] in kinds and (run is None or e["run"] == run)]

    def close(self):
        with self._lock:
            self._file.close()


def format_event(e):
    detail = "  ".join(f"{k}={v}" for k, v in e["detail"].items())
    return (f"{e['t_ms']:10.0f} ms  {e['run']:<12} {e['worker'] or '-':<4} "
            f"{e['job'] or '-':<9} {e['event']:<17} {detail}")
