"""Independent E26 variations. No running web server required."""
import argparse
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from .benchmark import measure
from .experiments import require
from .pool import Pool


def scaling(workers):
    trials = []
    for number in range(1, 4):
        pool = Pool(workers, 100, paused=True)
        try:
            trials.append(measure(pool, number))
        finally:
            pool.close()
    return median(t["elapsed_s"] for t in trials), trials


def file_io(kib):
    block = bytes(range(256)) * (4*kib)

    def job(index):
        with tempfile.TemporaryFile() as stream:
            for _ in range(12):
                stream.seek(0)
                stream.write(block)
                stream.flush()
                os.fsync(stream.fileno())
                stream.seek(0)
                require(stream.read() == block, "File verification failed")
        return dict(job=index, verified_cycles=12)

    trials = []
    for number in range(1, 4):
        start = time.monotonic_ns()
        with ThreadPoolExecutor(1) as executor:
            jobs = list(executor.map(job, range(12)))
        trials.append(dict(trial=number, elapsed_ms=(time.monotonic_ns()-start)/1e6, jobs=jobs))
    return median(t["elapsed_ms"] for t in trials), trials


def budget(limit):
    pool = Pool(2, 100, budget=limit)
    try:
        pool.gate.clear()
        pool.submit(100, units=6)
        with pool.cv:
            require(pool.cv.wait_for(lambda: pool.used == 6, 3), "First job did not start")
        pool.submit(100, units=4)
        time.sleep(0.25)
        with pool.cv:
            pool.log("Gate released", used=pool.used)
            pool.release()
            require(pool.cv.wait_for(lambda: not pool.queue and not pool.active, 3), "Drain timeout")
        trace = pool.snapshot()
        first, second = trace["jobs"]
        require(all(j["state"] == "Completed" for j in trace["jobs"]) and not trace["used"],
                "Budget cleanup failed")
        require((second["start"] < first["finish"]) == (limit >= 10), "Unexpected overlap")
        return second["start"] - second["submitted"], trace
    finally:
        pool.close()


def failures(count):
    pool = Pool(1, 100)
    try:
        for index in range(6):
            fail = index in range(0, 2*count, 2)
            pool.submit(kind="Child", fail=fail, units=1)
            with pool.cv:
                require(pool.cv.wait_for(lambda: not pool.active and not pool.queue, 8), "Child timeout")
            job = pool.jobs[-1]
            ipc = next(e for e in pool.events if e["event"] == "IPC" and e["id"] == job["id"])
            require(pool.used == 0 and ipc["exit"] == (2 if fail else 0), "Child cleanup failed")
            require(job["state"] == "Failed" if fail else job["result"] == 12, "Unexpected reply")
        return sum(j["result"] == 12 for j in pool.jobs), pool.snapshot()
    finally:
        pool.close()


CASES = {
    "T21": (scaling, "workers", (3, 6), "s"),
    "T22": (file_io, "block_KiB", (4, 64), "ms"),
    "T23": (budget, "budget_MiB", (8, 10), "ms"),
    "T24": (failures, "injected_errors", (1, 3), "successful replies out of six"),
}


def run(case):
    experiment, factor, levels, unit = CASES[case]
    directory = Path(__file__).resolve().parents[1] / "private" / "e26"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = directory / f"{case}-{stamp}.json"
    rows = []
    for level in levels:
        value, trace = experiment(level)
        rows.append(dict(setting=level, value=value, trace=trace))
        print(f"{case} {factor}={level}  {value:.4f} {unit}", flush=True)
    with path.open("x") as output:
        json.dump(dict(case=case, factor=factor, unit=unit, measurements=rows), output, indent=2)
    path.with_suffix(".md").write_text(
        f"# E26 · {case} · [name]\n\nContribution — [describe]\n\n"
        "Prediction — [copy your prediction recorded before the run]\n\n"
        "Controlled conditions — [describe the setup and constants]\n\n"
        + "".join(f"- {factor} = {r['setting']} → {r['value']:.4f} {unit}\n" for r in rows)
        + f"\nTrace — [{path.name}]({path.name}), measurements[0] and measurements[1]\n\n"
        "Interpretation — [explain why the values differ]\n\nLimitation — [give one]\n")
    print(path)
    return dict(file=path.stem, unit=unit, values=[row["value"] for row in rows])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=[*CASES, "all"])
    selected = parser.parse_args().case
    for case in CASES if selected == "all" else [selected]:
        run(case)
