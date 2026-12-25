"""Bounded job queue with blocking waits (no polling).

Capacity counts waiting jobs only. Workers block on a shared Condition until a
job is available; they never spin. Two scheduling policies are supported:

- FCFS: first-come, first-served by arrival order.
- PRIORITY: non-preemptive, lowest priority number first; ties broken by
  arrival order.
"""
from __future__ import annotations

import threading
from typing import Optional

from .models import Job, Policy


class JobQueue:
    def __init__(self, capacity: int, cond: threading.Condition):
        self.capacity = capacity
        self.cond = cond
        self._jobs: list[Job] = []

    def is_full(self) -> bool:
        return len(self._jobs) >= self.capacity

    def is_empty(self) -> bool:
        return len(self._jobs) == 0

    def size(self) -> int:
        return len(self._jobs)

    def enqueue(self, job: Job) -> bool:
        """Caller must hold cond. Returns False if the queue is full."""
        if self.is_full():
            return False
        self._jobs.append(job)
        self.cond.notify()
        return True

    def select_next(self, policy: Policy) -> Optional[Job]:
        """Caller must hold cond. Removes and returns the next job to run."""
        if not self._jobs:
            return None
        if policy == Policy.PRIORITY:
            best = min(self._jobs, key=lambda j: (j.priority, j.arrival_seq))
            self._jobs.remove(best)
            return best
        return self._jobs.pop(0)

    def peek_all(self) -> list[Job]:
        return list(self._jobs)

    def clear(self):
        self._jobs.clear()

    def set_capacity(self, capacity: int):
        self.capacity = capacity