"""Append-only event log.

Every state change is emitted here. The dashboard, dispatch logs and export
"trace references" all read from this single source of truth. Events carry a
global monotonic sequence number that never resets within a server session,
so trace references stay stable across test runs.
"""
from __future__ import annotations

import json
import queue as _queue
import threading
import time
from pathlib import Path
from typing import Optional


class EventLog:
    def __init__(self, path: Optional[str] = None):
        self._lock = threading.Lock()
        self._seq = 0
        self._events: list[dict] = []
        self._path = path
        self._subscribers: list[_queue.Queue] = []
        if path:
            try:
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

    def emit(self, type: str, job_id: Optional[str] = None,
             worker_id: Optional[str] = None, detail: Optional[dict] = None) -> int:
        with self._lock:
            self._seq += 1
            event = {
                "seq": self._seq,
                "type": type,
                "job_id": job_id,
                "worker_id": worker_id,
                "detail": detail or {},
                "ts_wall": time.time(),
                "ts_mono": time.perf_counter(),
            }
            self._events.append(event)
            if self._path:
                try:
                    with open(self._path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(event) + "\n")
                except OSError:
                    pass
            for q in list(self._subscribers):
                try:
                    q.put_nowait(event)
                except Exception:
                    pass
            return self._seq

    def events(self, after_seq: int = 0) -> list[dict]:
        with self._lock:
            return [e for e in self._events if e["seq"] > after_seq]

    def all(self) -> list[dict]:
        with self._lock:
            return list(self._events)

    def current_seq(self) -> int:
        with self._lock:
            return self._seq

    def clear(self):
        with self._lock:
            self._events.clear()
            # seq counter is intentionally NOT reset: trace refs stay stable.
            if self._path:
                try:
                    Path(self._path).write_text("", encoding="utf-8")
                except OSError:
                    pass

    def subscribe(self) -> _queue.Queue:
        q: _queue.Queue = _queue.Queue()
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: _queue.Queue):
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)