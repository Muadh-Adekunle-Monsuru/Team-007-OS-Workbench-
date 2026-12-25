import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CASES = {
    19: "Race condition · forced lost updates versus locked total 200",
    20: "Circular wait · timeout then two ordered completions",
    21: "Scaling · twelve runs and four medians",
    22: "CPU and synced file I/O · compare elapsed and process CPU time",
    23: "8 MiB budget · hold 6, defer 4, reject 9",
    24: "Fault injection · four sums of 12 and two exits with code 2",
    25: "Process CPU and RSS before, during and after 90 CPU jobs",
}
INPUTS = {
    19: dict(threads=2, increments=100, barriers="after read and write"),
    20: dict(requests=["AB", "BA"], timeout_ms=200),
    22: dict(workers=[1, 4], trials=3, jobs=12, increments=10000, cycles=12, bytes=4096),
    23: dict(budget_MiB=8, requests_MiB=[6, 4, 9]),
    24: dict(sequence=["success", "error", "success"]*2, operands=[7, 5]),
    25: dict(workers=3, jobs=90, increments=10000, sample_interval_ms=10),
}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def compare(pool, rows):
    block = bytes(range(256))*16
    for kind in ("CPU", "File"):
        for workers in (1, 4):
            for trial in range(1, 4):
                pool.resources.counter = 0

                def task(index):
                    if kind == "CPU":
                        pool.resources.execute({"type": "CPU"}, None)
                    else:
                        with tempfile.TemporaryFile(dir=pool.resources.directory.name) as f:
                            for _ in range(12):
                                f.seek(0)
                                f.write(block)
                                f.flush()
                                os.fsync(f.fileno())
                                f.seek(0)
                                require(f.read(4096) == block, "Read-back mismatch")
                    return index

                start = time.monotonic()
                cpu = time.process_time()
                with ThreadPoolExecutor(workers) as executor:
                    completed = list(executor.map(task, range(12)))
                rows.append(dict(kind=kind, workers=workers, trial=trial,
                                 elapsed_s=time.monotonic()-start, cpu_s=time.process_time()-cpu,
                                 jobs=len(completed)))
                require(len(completed) == 12 and (kind != "CPU" or pool.resources.counter == 120000),
                        "Incomplete workload")


def monitor(pool, rows):
    previous = time.monotonic(), time.process_time()

    def sample(phase):
        nonlocal previous
        time.sleep(0.01)
        now, cpu = time.monotonic(), time.process_time()
        rss = int(Path("/proc/self/statm").read_text().split()[1])*os.sysconf("SC_PAGE_SIZE")
        rows.append(dict(phase=phase, timestamp_s=time.time(),
                         ms=(time.monotonic_ns()-pool.origin)/1e6,
                         cpu_percent=100*(cpu-previous[1])/(now-previous[0]), rss_MiB=rss/2**20))
        previous = now, cpu

    sample("before")
    for _ in range(90):
        require("id" in pool.submit(kind="CPU"), "CPU submission failed")
    pool.release()
    deadline = time.monotonic()+15
    while True:
        sample("during")
        with pool.cv:
            if not pool.active and not pool.queue:
                break
        require(time.monotonic() < deadline, "Monitor deadline exceeded")
    first = min(j["start"] for j in pool.jobs)
    last = max(j["finish"] for j in pool.jobs)
    for row in rows:
        row["phase"] = "before" if row["ms"] < first else "after" if row["ms"] > last else "during"
    sample("after")
    require(pool.resources.counter == 900000 and any(r["phase"] == "during" for r in rows),
            "Missing workload or in-flight sample")


def run(n, pool, rows):
    def wait(predicate):
        with pool.cv:
            require(pool.cv.wait_for(predicate, 8), "Worker deadline exceeded")

    def drain():
        wait(lambda: not pool.active and not pool.queue)

    if n in (19, 20):
        output = subprocess.check_output(
            [sys.executable, str(Path(__file__).with_name("isolated.py")), str(n)],
            timeout=6, text=True)
        rows.extend(json.loads(output))
        if n == 19:
            require([r["counter"] for r in rows] == [100, 200], "Unexpected counter")
        else:
            require(rows[0]["timeouts"] >= 1 and rows[1]["completed"] == 2, "Lock experiment")
    elif n == 22:
        compare(pool, rows)
    elif n == 23:
        pool.gate.clear()
        pool.submit(units=6)
        wait(lambda: pool.used == 6)
        pool.submit(units=4)
        rejection = pool.submit(units=9)
        rows.append(dict(used_MiB=pool.used, waiting=len(pool.queue), rejection=rejection.get("error")))
        require(len(pool.queue) == 1 and pool.used == 6 and
                rejection.get("error") == "Impossible resource demand", "Budget admission")
        pool.release()
        drain()
        rows.append(dict(used_MiB=pool.used, waiting=len(pool.queue), rejection=None))
        require(pool.used == 0 and pool.jobs[1]["start"] >= pool.jobs[0]["finish"] and
                all(j["state"] == "Completed" for j in pool.jobs), "Budget cleanup")
    elif n == 24:
        for action in INPUTS[n]["sequence"]:
            pool.submit(kind="Child", units=1, fail=action == "error")
            drain()
            ipc = [e for e in pool.events if e["event"] == "IPC"][-1]
            job = pool.jobs[-1]
            rows.append(dict(action=action, result=job["result"], exit=ipc["exit"], used=pool.used))
            require(pool.used == 0 and ipc["id"] == job["id"] and
                    (job["state"] == "Failed" and ipc["exit"] == 2 if action == "error"
                     else job["result"] == 12 and ipc["exit"] == 0), "Unexpected child outcome")
    elif n == 25:
        monitor(pool, rows)
