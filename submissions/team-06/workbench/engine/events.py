"""Event bus: the single record of what the engine really did.

Every event gets an increasing sequence number. The Live page, the event log
and the test traces are all built from these events.
"""
import threading
import time
from collections import deque

from .clock import now_ms


class Subscriber:
    """Mailbox of one connected browser. The reader blocks until events arrive."""

    LIMIT = 5000

    def __init__(self):
        self._cond = threading.Condition()
        self._items = deque()
        self._lagged = False
        self._closed = False

    def push(self, event):
        with self._cond:
            if len(self._items) >= self.LIMIT:
                # Too slow: drop the backlog, the reader will ask for a snapshot.
                self._items.clear()
                self._lagged = True
            self._items.append(event)
            self._cond.notify()

    def close(self):
        with self._cond:
            self._closed = True
            self._cond.notify()

    @property
    def closed(self):
        return self._closed

    def take(self, timeout):
        """Return (events, lagged). Blocks for at most `timeout` seconds."""
        with self._cond:
            if not self._items and not self._closed:
                self._cond.wait(timeout)
            items, lagged = list(self._items), self._lagged
            self._items.clear()
            self._lagged = False
            return items, lagged


class EventBus:
    def __init__(self, keep=60000):
        self._lock = threading.Lock()  # last in the lock order: takes no other engine lock
        self._seq = 0
        self._events = deque(maxlen=keep)
        self._subs = set()

    def publish(self, type_, *, run=0, job=None, worker=None, data=None, view=None, store=True):
        """Record an event. `view` is extra state for the dashboard, not part of the trace."""
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "run": run, "t": round(now_ms(), 3), "wall": time.time(),
                     "type": type_, "job": job, "worker": worker, "data": data or {}}
            if store:
                self._events.append(event)
            out = {**event, "view": view} if view else event
            for sub in self._subs:
                sub.push(out)
            return event

    @property
    def seq(self):
        with self._lock:
            return self._seq

    def since(self, seq, until=None):
        with self._lock:
            return [e for e in self._events if e["seq"] > seq and (until is None or e["seq"] <= until)]

    def tail(self, n, run=None):
        with self._lock:
            out = []
            for e in reversed(self._events):
                if run is not None and e["run"] != run:
                    continue
                out.append(e)
                if len(out) >= n:
                    break
            return out[::-1]

    def subscribe(self):
        sub = Subscriber()
        with self._lock:
            self._subs.add(sub)
        return sub

    def unsubscribe(self, sub):
        with self._lock:
            self._subs.discard(sub)
        sub.close()

    def close_all(self):
        with self._lock:
            subs, self._subs = list(self._subs), set()
        for s in subs:
            s.close()
