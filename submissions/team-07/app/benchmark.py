"""T17 measurements. All trace times are monotonic milliseconds."""
from statistics import fmean, median

WORKERS = (1, 2, 4)
METRICS = ("elapsed_s", "jobs_per_s", "mean_wait_ms")


def measure(pool, trial):
    for _ in range(12):
        if "id" not in pool.submit(250):
            raise RuntimeError("Benchmark preload rejected")
    with pool.cv:
        if not pool.paused or len(pool.queue) != 12:
            raise RuntimeError("Expected 12 waiting jobs before release")
        release = pool.log("Dispatch released")
        pool.release()
        if not pool.cv.wait_for(lambda: not pool.queue and not pool.active, 15):
            raise TimeoutError("Benchmark deadline exceeded")
    trace = pool.snapshot()
    jobs = trace["jobs"]
    if len(jobs) != 12 or any(j["state"] != "Completed" for j in jobs):
        raise RuntimeError("Expected 12 completions")
    elapsed = (max(j["finish"] for j in jobs) - release) / 1000
    return dict(workers=pool.settings["workers"], trial=trial, elapsed_s=elapsed,
                jobs_per_s=12 / elapsed, mean_wait_ms=fmean(j["start"] - release for j in jobs),
                release_ms=release, trace=trace)


def summarize(rows, counts=WORKERS):
    summary = []
    for workers in counts:
        group = [row for row in rows if row["workers"] == workers]
        if sorted(row["trial"] for row in group) != [1, 2, 3]:
            raise ValueError("Incomplete benchmark group")
        summary.append(dict(workers=workers, **{
            metric: median(row[metric] for row in group) for metric in METRICS}))
    return summary
