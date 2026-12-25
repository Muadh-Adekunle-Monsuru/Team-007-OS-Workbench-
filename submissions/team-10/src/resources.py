"""Shared resources: counter, logical budget, ordered locks and test gates.

Owner: RECURSOS.
Responsibility: protect the shared counter, limit logical units in use, acquire
named locks in one global order so that circular wait cannot occur, and hold jobs
at a named gate until a test releases them.
Tests served: T06, T10, T11, T13, T15, T16, T18, T20, T23, T24.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import ContextManager

from .eventlog import EventLog


class ImpossibleRequestError(Exception):
    """The request exceeds the total budget and could never be granted."""


class SharedCounter:
    """Counter whose read-modify-write is protected by one lock."""

    def __init__(self):
        self._lock = threading.Lock()
        self._value = 0

    def increment(self) -> None:
        with self._lock:
            self._value += 1

    def value(self) -> int:
        with self._lock:
            return self._value

    def reset(self) -> None:
        with self._lock:
            self._value = 0


class UnitBudget:
    def __init__(self, total: int, log: EventLog | None = None):
        self.total = total
        self._used = 0
        self._log = log
        self._freed = threading.Condition()

    def _event(self, event: str, units: int, owner: str | None) -> None:
        if self._log:
            self._log.append(event, job=owner, units=units, usage=self._used, total=self.total)

    def check(self, units: int) -> None:
        """Raise ImpossibleRequestError if units can never be granted."""
        if units > self.total:
            raise ImpossibleRequestError(
                f"impossible request: {units} units exceed the budget of {self.total}")

    def acquire(self, units: int, timeout: float | None = None, owner: str | None = None) -> bool:
        """Wait for units. Return False on timeout.

        Raises ImpossibleRequestError if units > total.
        """
        self.check(units)
        if units < 1:
            raise ValueError("units must be positive")
        with self._freed:
            if self._used + units > self.total:
                self._event("budget_wait", units, owner)
                if not self._freed.wait_for(lambda: self._used + units <= self.total, timeout):
                    return False
            self._used += units
            self._event("budget_acquired", units, owner)
            return True

    def release(self, units: int, owner: str | None = None) -> None:
        with self._freed:
            if not 0 < units <= self._used:
                raise ValueError("cannot release more units than are in use")
            self._used -= units
            self._event("budget_released", units, owner)
            self._freed.notify_all()

    def usage(self) -> int:
        """Return the units in use, always between 0 and total."""
        with self._freed:
            return self._used


class OrderedLocks:
    def __init__(self, names: list[str], log: EventLog | None = None):
        self._locks = {name: threading.Lock() for name in names}
        self._log = log

    @property
    def names(self) -> list[str]:
        return sorted(self._locks)

    def _event(self, event: str, **fields) -> None:
        if self._log:
            self._log.append(event, **fields)

    @contextmanager
    def _hold(self, names: list[str], owner: str | None):
        held: list[str] = []
        self._event("locks_requested", job=owner, requested=list(names))
        try:
            for name in sorted(set(names)):
                self._locks[name].acquire()
                held.append(name)
                self._event("lock_acquired", job=owner, lock=name)
            yield
        finally:
            for name in reversed(held):
                # Logged before the release, so traced intervals never overlap.
                self._event("lock_released", job=owner, lock=name)
                self._locks[name].release()

    def hold(self, names: list[str], owner: str | None = None) -> ContextManager:
        """Hold the named locks, always acquired in sorted order.

        Logs the requested order, each acquisition and each release.
        """
        return self._hold(names, owner)


class Gates:
    """Named gates. A job blocks at its gate until the gate is released."""

    def __init__(self):
        self._changed = threading.Condition()
        self._waiting: dict[str, int] = {}
        self._round: dict[str, int] = {}
        self._open = False

    def wait(self, name: str) -> None:
        with self._changed:
            this_round = self._round.get(name, 0)
            self._waiting[name] = self._waiting.get(name, 0) + 1
            self._changed.notify_all()
            self._changed.wait_for(
                lambda: self._open or self._round.get(name, 0) != this_round)
            self._waiting[name] -= 1

    def wait_until_held(self, name: str, count: int = 1, timeout: float = 10) -> bool:
        """Block until count jobs are held at the gate."""
        with self._changed:
            return self._changed.wait_for(lambda: self._waiting.get(name, 0) >= count, timeout)

    def held(self) -> int:
        with self._changed:
            return sum(self._waiting.values())

    def release(self, name: str) -> None:
        """Release the jobs held now. Later jobs are held again."""
        with self._changed:
            self._round[name] = self._round.get(name, 0) + 1
            self._changed.notify_all()

    def open_all(self) -> None:
        """Release every job, now and in the future. Used at shutdown."""
        with self._changed:
            self._open = True
            self._changed.notify_all()
