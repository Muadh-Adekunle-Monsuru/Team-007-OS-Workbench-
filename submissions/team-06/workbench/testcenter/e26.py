"""E26: individual experiments. Each changes ONE factor of a published test.

Each value is the median of five runs. Runs alternate between the two settings,
so a slow change in the computer's condition affects both equally. The checks
say whether the measurement is valid, not whether a prediction was right.
"""
from . import experiments
from .cases import SHARED, Case, median

TRIALS = 5
GROUP = "E26 individual experiments"


def two_values(t, factor, unit, settings, measure):
    """Measure both settings and store five raw runs and one median for each."""
    raw = []
    for trial in range(1, TRIALS + 1):
        for value in settings:
            raw.append({factor: value, "trial": trial, unit: round(measure(value), 3)})
    summary = [{factor: v, "trials": TRIALS, f"median_{unit}": median(r[unit] for r in raw if r[factor] == v)} for v in settings]
    t.metrics.update(raw=raw, summary=summary)
    a, b = (row[f"median_{unit}"] for row in summary)
    return a, b


def lock_timeout(t):
    valid = []

    def measure(timeout_ms):
        t.clean(workers=2)
        with experiments.use(experiments.Meet()):
            ids = [t.submit("opposite", {"order": o, "timeout_ms": timeout_ms}) for o in (["A", "B"], ["B", "A"])]
            t.finish(10)
        first_lock = {e["job"]: e["data"]["lock"] for e in reversed(t.events("lock_acquired"))}
        # The second request of each job is the one that gets stuck.
        stuck = [[e for e in t.events("lock_requested") if e["job"] == i][1]["t"] for i in ids]
        timeouts = t.events("lock_timeout")
        valid.append([first_lock[i] for i in ids] == ["A", "B"] and timeouts and all(e["data"]["timeout_ms"] == timeout_ms for e in timeouts)
                     and not any(lock.locked() for lock in t.engine.shared.locks.values()))
        return timeouts[0]["t"] - min(stuck)

    a, b = two_values(t, "timeout_ms", "deadlock_ms", (200, 500), measure)
    t.check("A deadlock formed and was broken in every run", len(valid) == 2 * TRIALS and all(valid), f"{sum(map(bool, valid))} of {2 * TRIALS} runs")
    t.check("Timeout 200 ms", True, f"deadlock lasted {a:.1f} ms (median of {TRIALS})")
    t.check("Timeout 500 ms", True, f"deadlock lasted {b:.1f} ms (median of {TRIALS})")


def block_size(t):
    valid = []

    def measure(kib):
        t.clean(workers=1)
        t.engine.hold_dispatch()
        ids = [t.submit("file", {"operation": "cycle", "cycles": 12, "bytes": kib * 1024}) for _ in range(12)]
        released = t.engine.release_dispatch()
        t.finish()
        jobs = t.jobs(ids)
        valid.append(all(j["state"] == "Completed" and j["result"]["verified"] for j in jobs))
        return max(j["finished"] for j in jobs) - released

    measure(4)  # warm-up, not recorded
    valid.clear()
    a, b = two_values(t, "block_kib", "elapsed_ms", (4, 64), measure)
    t.metrics["note"] = "One unrecorded warm-up run."
    t.check("12 jobs completed and read back correctly in every run", len(valid) == 2 * TRIALS and all(valid), f"{sum(valid)} of {2 * TRIALS} runs")
    t.check("Block size 4 KiB", True, f"{a:.1f} ms elapsed (median of {TRIALS})")
    t.check("Block size 64 KiB", True, f"{b:.1f} ms elapsed (median of {TRIALS}), {b / a:.2f} times as long")


E26 = {
    "E26-1": Case("From T20: lock timeout 200 ms or 500 ms", GROUP,
                  "Repeat the T20 deadlock. Change only the timeout on the second lock: 200 ms, then 500 ms. Five runs each.",
                  "Two valid measurements: how long the deadlock lasted, in ms, for each timeout.", SHARED, lock_timeout, experiments.DEADLOCK),
    "E26-2": Case("From T22: file block 4 KiB or 64 KiB", GROUP,
                  "Repeat the T22 file workload with one worker. Change only the block size: 4 KiB, then 64 KiB. Five runs each.",
                  "Two valid measurements: elapsed time in ms for 12 jobs at each block size.", SHARED, block_size),
}
