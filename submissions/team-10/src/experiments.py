"""E26: run one T19-T25 experiment with one changed factor.

Owner: each member runs one experiment and writes a private personal note.
Responsibility: take one measurement for one value of the factor. Everything else
stays fixed. Results go to run/e26/, which is not committed.
Tests served: E26.
"""

from __future__ import annotations

from pathlib import Path

from . import testcases as cases
from .testcenter import CaseContext


def _t23(c: CaseContext, budget: int) -> dict:
    p = c.platform(workers=3, capacity=100, budget=budget)
    cases.wait_job(p, 0, units=6, gate="hold")
    cases.held(p, "hold")
    job = cases.wait_job(p, 100, units=4)
    cases.time.sleep(0.5)
    p.ctx.gates.release("hold")
    cases.finish(p)
    got = next(e for e in cases.events(p, "budget_acquired") if e["job"] == job.id)
    return {"budget_wait_ms": round((got["t"] - job.started_at) * 1000, 1)}


def _t24(c: CaseContext, faults: int) -> dict:
    p = c.platform(workers=3, capacity=100)
    result = cases.fault_mix(p, ["fail"] * faults + ["child"] * (6 - faults))
    return {key: result[key] for key in ("exits_with_2", "sums_of_12", "elapsed_ms")}


def _t19(c: CaseContext, increments: int) -> dict:
    final = cases.race(c.platform(), increments, locked=False)
    return {"final_count": final, "lost_updates": 2 * increments - final}


# id: (factor, lowest value, highest value, fixed conditions, function)
EXPERIMENTS = {
    "T19": ("increments per thread", 1, 5000, "2 threads, no lock", _t19),
    "T20": ("lock timeout in ms", 1, 5000, "2 threads, opposite lock order",
            lambda c, v: cases.deadlock(c.platform(), v)),
    "T21": ("workers", 1, 64, "12 x W(250), FCFS, one trial",
            lambda c, v: {k: x for k, x in cases.bench_run(c, v, 1).items()
                          if k in ("elapsed_s", "throughput_jobs_s", "mean_queue_wait_ms")}),
    "T22": ("workers", 1, 64, "12 file_io jobs, 12 cycles of 4 KiB, one trial",
            lambda c, v: {k: x for k, x in cases.workload_run(c, "file_io", v, 1).items()
                          if k in ("elapsed_s", "process_cpu_s")}),
    "T23": ("budget in MiB", 6, 1024, "6 MiB held for 500 ms, 4 MiB job arrives", _t23),
    "T24": ("failing jobs out of 6", 0, 6, "6 child processes, 3 workers", _t24),
    "T25": ("workers", 1, 64, "90 jobs x 10,000 increments",
            lambda c, v: cases.monitored_run(c.platform(workers=v, capacity=100))[1]),
}


def run(test_id: str, value: int, out_dir: Path) -> dict:
    if test_id not in EXPERIMENTS:
        raise ValueError("choose an experiment from T19 to T25")
    factor, low, high, fixed, measure = EXPERIMENTS[test_id]
    if not low <= value <= high:
        raise ValueError(f"{factor} must be from {low} to {high}")
    out_dir.mkdir(parents=True, exist_ok=True)
    case = CaseContext(f"{test_id}-value-{value}", out_dir)
    try:
        measured = measure(case, value)
    finally:
        case.close()
    return {"experiment": test_id, "factor": factor, "value": value, "fixed": fixed,
            "measured": measured, "trace": [f"run/e26/{name}" for name in case.traces]}
