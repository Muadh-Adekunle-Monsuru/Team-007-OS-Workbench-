"""Append-only event log.

The dashboard's live view and most test checks are derived from these events.
Times come from a monotonic clock, so they never jump when the system clock does.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone


class Hub:
    """Hands the events of the current run to the browsers that are watching.

    Lock order is always engine -> trace -> hub. The hub never calls outwards,
    so it can never be part of a circular wait.
    """

    def __init__(self):
        self.cv = threading.Condition()
        self.epoch = 0          # increases when a new run becomes the current one
        self.meta = {}
        self.events = []
        self.tests_version = 0  # increases when Test Center results change

    def begin_run(self, meta):
        with self.cv:
            self.epoch += 1
            self.meta = meta
            self.events = []
            self.cv.notify_all()

    def publish(self, run_id, event):
        with self.cv:
            if self.meta.get("run_id") == run_id:
                self.events.append(event)
                self.cv.notify_all()

    def tests_changed(self):
        with self.cv:
            self.tests_version += 1
            self.cv.notify_all()


class Trace:
    """The events of one run, numbered from 1."""

    def __init__(self, run_id, test_id=None, hub=None):
        self.run_id = run_id
        self.test_id = test_id
        self.started_utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        self._t0 = time.perf_counter_ns()
        self._cv = threading.Condition()
        self._events = []
        self._hub = hub

    def now_ms(self):
        return round((time.perf_counter_ns() - self._t0) / 1e6, 3)

    def emit(self, event, job_id=None, worker_id=None, **data):
        with self._cv:
            record = {
                "seq": len(self._events) + 1,
                "t_ms": self.now_ms(),
                "run_id": self.run_id,
                "test_id": self.test_id,
                "event": event,
                "job_id": job_id,
                "worker_id": worker_id,
                "data": data,
            }
            self._events.append(record)
            self._cv.notify_all()
            if self._hub:
                self._hub.publish(self.run_id, record)
        return record

    def events(self):
        with self._cv:
            return list(self._events)

    def wait_for(self, match, timeout=15.0):
        """Block until an event satisfies match(event) and return that event.

        Tests use this instead of fixed sleeps, so they react to what happened
        rather than to how long it usually takes.
        """
        deadline = time.monotonic() + timeout
        index = 0
        with self._cv:
            while True:
                while index < len(self._events):
                    if match(self._events[index]):
                        return self._events[index]
                    index += 1
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not self._cv.wait(remaining):
                    if index >= len(self._events):
                        raise TimeoutError(f"no matching event in run {self.run_id} within {timeout} s")

    def ref(self, first=None, last=None):
        """A trace reference such as 'T13-0042#12-58'."""
        with self._cv:
            return f"{self.run_id}#{first or 1}-{last or len(self._events)}"
