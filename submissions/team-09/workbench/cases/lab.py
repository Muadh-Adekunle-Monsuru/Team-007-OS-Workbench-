"""E26: one experiment per student. Change one factor, take two measurements.

The lab only measures. The prediction has to be typed in before it will run, and
the interpretation and the limitation are left for the student to write.
"""
from __future__ import annotations

from statistics import median

from .. import analysis as an
from .. import faulty
from .base import preloaded_run
from .experiments import monitored_cpu_run


def _race(ctx, locked):
    trace = ctx.experiment()
    return faulty.race(trace, locked), trace.ref()


def _deadlock(ctx, common):
    trace = ctx.experiment()
    faulty.two_locks(trace, common)
    events = trace.events()
    return round(events[-1]["t_ms"] - events[0]["t_ms"], 1), trace.ref()


def _median_of_three(ctx, requests, metric, scale=1, **changes):
    values, refs = [], []
    for _ in range(3):
        engine, m = preloaded_run(ctx, requests, **changes)
        values.append(m[metric] * scale)
        refs.append(engine.trace.ref())
    return round(median(values), 2), "; ".join(refs)


def _scaling(ctx, jobs):
    return _median_of_three(ctx, [{"kind": "wait", "ms": 250}] * jobs, "elapsed_s", 1000, workers=8)


def _file_io(ctx, workers):
    return _median_of_three(ctx, [{"kind": "fileio", "cycles": 12, "size": 4096}] * 12, "elapsed_s", 1000, workers=workers)


def _budget(ctx, size):
    engine = ctx.engine(workers=3, budget=8, budget_unit="MiB")
    ctx.submit(engine, "wait", "first", units=6, ms=300)
    engine.trace.wait_for(lambda e: e["event"] == "job.running")
    second = ctx.submit(engine, "wait", "second", units=size, ms=100)
    engine.wait_idle()
    return round(second.started_ms - second.submitted_ms, 1), engine.trace.ref()


def _faults(ctx, workers):
    requests = [{"kind": "child", "numbers": [7, 5], "exit_code": code, "units": 1} for code in (0, 2, 0, 0, 2, 0)]
    return _median_of_three(ctx, requests, "elapsed_s", 1000, workers=workers)


def _monitor(ctx, workers):
    engine, _, phases, _ = monitored_cpu_run(ctx, workers=workers)
    return phases[1]["mean_cpu_percent"], engine.trace.ref()


# test: (question, factor, two settings, metric, unit, controlled conditions, function)
LAB = {
    "T19": ("What does removing the lock cost?", "Locking", (("without lock", False), ("with lock", True)),
            "final counter value", "increments", "2 threads, 100 increments each, counter starts at 0", _race),
    "T20": ("What does the lock order change?", "Lock order", (("opposite order", False), ("common order", True)),
            "time until both jobs ended", "ms", "2 jobs, 2 locks, 50 ms of work, 200 ms timeout", _deadlock),
    "T21": ("Is eight workers' poor speedup caused by the job count?", "Number of jobs", (("12 jobs", 12), ("16 jobs", 16)),
            "median elapsed time of 3 runs", "ms", "8 workers, W(250) jobs, preloaded queue, FCFS", _scaling),
    "T22": ("How much do extra workers help file I/O?", "Worker count", (("1 worker", 1), ("4 workers", 4)),
            "median elapsed time of 3 runs", "ms", "12 jobs, each 12 cycles of write, sync, read back 4 KiB", _file_io),
    "T23": ("When does a job have to wait for memory budget?", "Size of the second job", (("4 MiB", 4), ("2 MiB", 2)),
            "queue wait of the second job", "ms", "8 MiB budget, 3 workers, first job holds 6 MiB for 300 ms", _budget),
    "T24": ("Do more workers shorten a mixed child workload?", "Worker count", (("1 worker", 1), ("3 workers", 3)),
            "median elapsed time of 3 runs", "ms", "6 child requests: success, error, success, twice", _faults),
    "T25": ("Do more workers use more CPU?", "Worker count", (("1 worker", 1), ("3 workers", 3)),
            "mean process CPU during the workload", "% of one CPU", "90 jobs of 10,000 locked increments, sampled every 50 ms",
            _monitor),
}


def options():
    return [{"test_id": t, "question": q, "factor": f, "settings": [name for name, _ in s], "metric": m, "unit": u,
             "conditions": c} for t, (q, f, s, m, u, c, _) in LAB.items()]


def measure(ctx, test_id):
    _, _, settings, _, _, _, function = LAB[test_id]
    rows = []
    for name, value in settings:
        measured, trace = function(ctx, value)
        rows.append({"setting": name, "value": measured, "trace": trace})
    return rows
