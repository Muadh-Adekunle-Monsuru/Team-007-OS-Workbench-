"""ISOLATED, INTENTIONALLY FAULTY CODE for T19 and T20.

These job types exist only while their own test runs (Engine.experiment). The
public API cannot submit them, and the normal job code never uses them.
"""
import threading
from contextlib import contextmanager

from ..engine import JobError

_current = None


@contextmanager
def use(shared):
    global _current
    _current = shared
    try:
        yield
    finally:
        _current = None


class Box:
    """Plain counter for T19, with a barrier for two threads."""

    def __init__(self):
        self.value = 0
        self.lock = threading.Lock()
        self.barrier = threading.Barrier(2, timeout=10)


class Meet:
    """Meeting point for T20: both jobs hold their first lock before going on."""

    def __init__(self):
        self.barrier = threading.Barrier(2, timeout=10)


def _race(ctx, p):
    box = _current
    for _ in range(p["times"]):
        if p["locked"]:
            with box.lock:
                box.value += 1
        else:
            old = box.value          # both threads read ...
            box.barrier.wait()       # ... the same old value ...
            box.value = old + 1      # ... so one of the two updates is lost
            box.barrier.wait()       # both have written before the next read
    ctx.note("race_done", locked=p["locked"], value=box.value)
    return {"times": p["times"], "locked": p["locked"]}


def _opposite(ctx, p):
    first, second = p["order"]
    ctx.lock(first)
    try:
        _current.barrier.wait()      # now each job holds what the other one needs
        limit = p.get("timeout_ms", 200)  # T20 uses 200 ms; E26-1 changes only this value
        if not ctx.lock(second, timeout=limit / 1000):
            raise JobError(f"gave up on lock {second} after {limit} ms while holding {first}")
        ctx.unlock(second)
        return {"lock_order": p["order"]}
    finally:
        ctx.unlock(first)


RACE = {"race": (dict, _race)}
DEADLOCK = {"opposite": (dict, _opposite)}
