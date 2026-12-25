"""Append-only event log.

Owner: NUCLEO (interface), RECURSOS (persistence).
Responsibility: write one JSON line per event, with a monotonic sequence number
and a monotonic timestamp, and let readers wait for new events.
Tests served: T01-T25 (trace evidence), in particular T07, T09, T10, T13 and T18.
"""

from __future__ import annotations

import json
import threading

from .jobs_model import clock


class EventLog:
    """One log per run. An existing file at the same path is replaced."""

    def __init__(self, path: str):
        self._file = open(path, "w", encoding="utf-8", newline="\n")
        self._events: list[dict] = []
        self._changed = threading.Condition()
        self._closed = False

    def append(self, event: str, **fields) -> None:
        """Write one JSON line with monotonic seq and monotonic timestamp."""
        with self._changed:
            if self._closed:
                raise ValueError("event log is closed")
            record = {"seq": len(self._events) + 1, "t": round(clock(), 6), "event": event}
            record.update(fields)
            self._file.write(json.dumps(record) + "\n")
            self._file.flush()
            self._events.append(record)
            self._changed.notify_all()

    def read_all(self) -> list[dict]:
        """Return every event in the order it was written."""
        with self._changed:
            return list(self._events)

    def read_after(self, seq: int, timeout: float) -> list[dict]:
        """Block until events newer than seq exist, or return [] on timeout."""
        with self._changed:
            self._changed.wait_for(lambda: len(self._events) > seq, timeout)
            return self._events[seq:]

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """Flush and close the file. Recorded events stay readable."""
        with self._changed:
            if not self._closed:
                self._closed = True
                self._file.close()
