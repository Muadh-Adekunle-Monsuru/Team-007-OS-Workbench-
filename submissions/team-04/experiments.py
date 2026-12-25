"""Measurements shared by the Test Center (T17-T25) and by e26.py."""
import statistics
import threading
import time

import psutil

from engine import COMPLETED

MB = 1024 * 1024


def benchmark(svc, workers, repeats=3, jobs=12, ms=250):
    """T17 protocol: preload, release, stop the clock at the last completion."""
    raw = []
    for r in range(1, repeats + 1):
        eng = svc.configure(workers=workers, capacity=100, policy="fcfs")
        eng.hold_dispatch()
        batch = [eng.submit("wait", {"ms": ms}) for _ in range(jobs)]
        released = eng.release_dispatch()
        if not eng.wait_idle(120):
            raise TimeoutError("benchmark did not finish")
        elapsed = (max(j.finished_ms for j in batch) - released) / 1000
        raw.append({"workers": workers, "run": r,
                    "completed": sum(j.state == COMPLETED for j in batch),
                    "elapsed_s": round(elapsed, 4),
                    "throughput_jobs_s": round(jobs / elapsed, 3),
                    "mean_wait_ms": round(statistics.mean(j.started_ms - released for j in batch), 2)})
    return raw


def medians(raw, keys, by=("workers",)):
    rows = []
    for group in dict.fromkeys(tuple(r[k] for k in by) for r in raw):
        same = [r for r in raw if tuple(r[k] for k in by) == group]
        rows.append({**dict(zip(by, group)), "runs": len(same),
                     **{k: round(statistics.median(r[k] for r in same), 4) for k in keys}})
    return rows


def race(eng, increments=100, locked=False):
    """T19. ISOLATED faulty code: two threads, private counter."""
    box = {"value": 0}
    lock, both = threading.Lock(), threading.Barrier(2)

    def unsafe(name):
        for i in range(increments):
            old = box["value"]                 # read
            both.wait(10)                      # both threads now hold the same old value
            box["value"] = old + 1             # write: one update is lost
            both.wait(10)
            if i < 3:
                eng.log("race_step", thread=name, step=i + 1, read=old, wrote=old + 1)

    def safe(name):
        both.wait(10)
        for _ in range(increments):
            with lock:
                box["value"] += 1

    ts = [threading.Thread(target=safe if locked else unsafe, args=(f"T{i}",)) for i in (1, 2)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    out = {"locked": locked, "expected": 2 * increments, "final": box["value"],
           "lost_updates": 2 * increments - box["value"]}
    eng.log("race_result", **out)
    return out


def deadlock(eng, timeout_ms=200, common_order=False):
    """T20. ISOLATED faulty code: private locks A and B, opposite orders."""
    locks = {"A": threading.Lock(), "B": threading.Lock()}
    both = threading.Barrier(2)
    out = {}

    def worker(name, order):
        first, second = order
        if common_order:
            both.wait(10)
        with locks[first]:
            eng.log("lock_acquired", thread=name, resource=first)
            if not common_order:
                both.wait(10)                  # each thread now owns what the other needs
            eng.log("lock_waiting", thread=name, holds=first, wants=second)
            start = time.perf_counter()
            got = locks[second].acquire(timeout=10 if common_order else timeout_ms / 1000)
            waited = round((time.perf_counter() - start) * 1000, 1)
            if got:
                eng.log("lock_acquired", thread=name, resource=second)
                time.sleep(0.02)
                locks[second].release()
            else:
                eng.log("lock_timeout", thread=name, wanted=second, waited_ms=waited)
            out[name] = {"order": first + second, "finished": got, "waited_ms": waited}
            eng.log("lock_released", thread=name, resource=first)

    t0 = time.perf_counter()
    ts = [threading.Thread(target=worker, args=("T1", "AB")),
          threading.Thread(target=worker, args=("T2", "AB" if common_order else "BA"))]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    return {"threads": out, "timeouts": sum(not v["finished"] for v in out.values()),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}


def cpu_vs_io(svc, kind, workers, repeats=3, cycles=12):
    raw = []
    for r in range(1, repeats + 1):
        eng = svc.configure(workers=workers, capacity=100, policy="fcfs")
        eng.hold_dispatch()
        batch = [eng.submit("cpu", {"increments": 10000}) if kind == "cpu" else
                 eng.submit("file", {"mode": "cycles", "cycles": cycles}) for _ in range(12)]
        cpu0 = time.process_time()             # CPU time of the whole process, all threads
        released = eng.release_dispatch()
        if not eng.wait_idle(120):
            raise TimeoutError("workload did not finish")
        cpu = time.process_time() - cpu0
        raw.append({"workload": kind, "workers": workers, "run": r,
                    "completed": sum(j.state == COMPLETED for j in batch),
                    "elapsed_ms": round(max(j.finished_ms for j in batch) - released, 2),
                    "process_cpu_ms": round(cpu * 1000, 2)})
    return raw


def memory_budget(svc, budget=8):
    eng = svc.configure(workers=3, capacity=100, budget=budget, budget_unit="MiB")
    first = eng.submit("wait", {"ms": 0}, units=6, tag="6 MiB", gate="hold-6")
    eng.wait_running(first)
    second = eng.submit("wait", {"ms": 50}, units=4, tag="4 MiB")
    time.sleep(0.3)                            # time for a wrong early dispatch to show up
    state_while_held = second.state
    return eng, first, second, state_while_held


def monitor(svc, increments=10000, jobs=90, workers=3, gap=0.05):
    """T25. CPU % = process CPU time / wall time; 100 % is one full core."""
    eng = svc.configure(workers=workers, capacity=100)
    proc, samples, phase, stop = psutil.Process(), [], ["before"], threading.Event()
    lock = threading.Lock()
    last = [time.process_time(), time.perf_counter()]

    def sample():
        with lock:
            c, w = time.process_time(), time.perf_counter()
            if w - last[1] < 0.005:
                return
            row = {"ms": eng.now(), "phase": phase[0],
                   "cpu_percent": round(100 * (c - last[0]) / (w - last[1]), 1),
                   "rss_mib": round(proc.memory_info().rss / MB, 2)}
            last[:] = [c, w]
            samples.append(row)
        eng.log("sample", **{k: v for k, v in row.items() if k != "ms"})

    def loop():
        while not stop.wait(gap):              # a sampler is periodic by design
            sample()

    t = threading.Thread(target=loop)
    t.start()
    time.sleep(0.5)
    eng.hold_dispatch()
    batch = [eng.submit("cpu", {"increments": increments}) for _ in range(jobs)]
    sample()
    phase[0] = "during"
    c0, released = time.process_time(), eng.release_dispatch()
    finished = eng.wait_idle(120)
    elapsed = eng.now() - released
    cpu = (time.process_time() - c0) * 1000
    sample()
    phase[0] = "after"
    time.sleep(0.5)
    stop.set()
    t.join()
    return {"finished": finished, "completed": sum(j.state == COMPLETED for j in batch),
            "counter": eng.counter, "elapsed_ms": round(elapsed, 1),
            "mean_cpu_percent_during": round(100 * cpu / elapsed, 1),
            "peak_rss_mib": max(s["rss_mib"] for s in samples), "samples": samples}
