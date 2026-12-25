"""Deliberately broken code for T19 and T20.

Nothing in the service imports this module except those two experiments. The
threads and locks here are created per call and shared with nothing else.
"""
from __future__ import annotations

import threading


def _run_threads(*targets):
    threads = [threading.Thread(target=t, daemon=True) for t in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    if any(t.is_alive() for t in threads):
        raise TimeoutError("an experiment thread did not finish")


def race(trace, locked, rounds=100):
    """Two threads each add 1 to a counter `rounds` times. Returns the final value.

    Unlocked: a barrier makes both threads read before either writes, so each
    round writes the same new value twice and loses one update.
    Locked: read and write are one critical section. The barriers are gone,
    because a thread inside the lock would wait for one that can't get in.
    """
    counter = {"value": 0}
    lock = threading.Lock()
    both_ready, both_read = threading.Barrier(2, timeout=10), threading.Barrier(2, timeout=10)
    seen = [None, None]

    def unlocked_worker(me):
        for n in range(1, rounds + 1):
            both_ready.wait()
            seen[me] = counter["value"]
            both_read.wait()
            counter["value"] = seen[me] + 1
            if me == 0:
                trace.emit("race.round", round=n, read_by_t1=seen[0], read_by_t2=seen[1], both_write=seen[0] + 1)

    def locked_worker(me):
        for _ in range(rounds):
            with lock:
                old = counter["value"]
                counter["value"] = old + 1

    worker = locked_worker if locked else unlocked_worker
    trace.emit("race.started", locked=locked, threads=2, increments_each=rounds, counter=0)
    _run_threads(lambda: worker(0), lambda: worker(1))
    trace.emit("race.finished", locked=locked, counter=counter["value"], expected=2 * rounds)
    return counter["value"]


def two_locks(trace, common_order, timeout_s=0.2, work_s=0.05):
    """Two jobs that both need A and B. Returns {"T1": outcome, "T2": outcome}.

    Opposite order: both take their first lock, meet at a barrier, then ask for
    the lock the other one holds. That is a circular wait. The timeout breaks it.
    """
    locks = {"A": threading.Lock(), "B": threading.Lock()}
    plans = {"T1": "AB", "T2": "AB" if common_order else "BA"}
    started = threading.Barrier(2, timeout=10)
    first_taken = threading.Barrier(2, timeout=10)
    outcome = {}

    def job(name):
        first, second = plans[name]
        started.wait()
        trace.emit("lock.requested", worker_id=name, resource=first)
        with locks[first]:
            trace.emit("lock.acquired", worker_id=name, resource=first)
            if not common_order:
                first_taken.wait()
            trace.emit("lock.requested", worker_id=name, resource=second, holding=first)
            if locks[second].acquire(timeout=-1 if common_order else timeout_s):
                trace.emit("lock.acquired", worker_id=name, resource=second)
                threading.Event().wait(work_s)
                outcome[name] = "finished"
                trace.emit("lock.released", worker_id=name, resource=second)
                locks[second].release()
            else:
                outcome[name] = "timed out"
                trace.emit("lock.timeout", worker_id=name, resource=second, holding=first,
                           timeout_ms=timeout_s * 1000)
            trace.emit("lock.released", worker_id=name, resource=first)
        trace.emit("experiment.job_ended", worker_id=name, outcome=outcome[name])

    trace.emit("experiment.started", order=plans, common_order=common_order)
    _run_threads(lambda: job("T1"), lambda: job("T2"))
    return outcome
