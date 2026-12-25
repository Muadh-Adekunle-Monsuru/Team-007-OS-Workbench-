"""Run only in a disposable interpreter with a parent-side timeout."""
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor


def race(locked):
    barrier = threading.Barrier(2, timeout=2)
    lock = threading.Lock()
    value = 0

    def increment(_):
        nonlocal value
        barrier.wait()
        for _ in range(100):
            if locked:
                with lock:
                    value += 1
            else:
                old = value
                barrier.wait()
                value = old + 1
                barrier.wait()

    with ThreadPoolExecutor(2) as workers:
        list(workers.map(increment, range(2)))
    return dict(mode="locked" if locked else "unlocked", counter=value, lost=200-value)


def circular(ordered):
    barrier = threading.Barrier(2, timeout=2)
    locks = {k: threading.Lock() for k in "AB"}
    start = time.monotonic()
    events = []

    def task(request):
        first, second = sorted(request) if ordered else request

        def log(action, key):
            events.append(dict(ms=(time.monotonic()-start)*1000, request=request,
                               action=action, resource=key))

        with locks[first]:
            log("acquired", first)
            if not ordered:
                barrier.wait()
            log("waiting", second)
            if not locks[second].acquire(timeout=0.2):
                log("timeout", second)
                return False
            log("acquired", second)
            locks[second].release()
        return True

    with ThreadPoolExecutor(2) as workers:
        completed = sum(workers.map(task, ["AB", "BA"]))
    return dict(mode="ordered" if ordered else "opposite", completed=completed,
                timeouts=2-completed, events=events)


if __name__ == "__main__":
    experiment = race if sys.argv[1] == "19" else circular
    print(json.dumps([experiment(False), experiment(True)]))
