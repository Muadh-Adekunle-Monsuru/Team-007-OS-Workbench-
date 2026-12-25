"""T19-T25: experiments."""
from __future__ import annotations

import time

from .. import analysis as an
from .. import faulty
from ..monitor import ResourceMonitor
from .base import benchmark, case, median_rows, preloaded_run
from .recovery import benchmark_checks, budget_scenario

GROUP = "Experiments"


@case("T19", "Race condition", GROUP, 4,
      "Two threads increment a counter 100 times each. Use barriers to force both to read the same old value in the "
      "unlocked run. Repeat with a lock.",
      "Show lost updates in the unlocked run. Obtain 200 with the lock.",
      "2 threads x 100 increments, without and with a lock", workers=2)
def t19(ctx):
    unlocked_trace = ctx.experiment()
    unlocked = faulty.race(unlocked_trace, locked=False)
    locked = faulty.race(ctx.experiment(), locked=True)
    rounds = an.named(unlocked_trace.events(), "race.round")
    same = sum(e["data"]["read_by_t1"] == e["data"]["read_by_t2"] for e in rounds)
    ctx.check("Both threads read the same old value in every round", same == len(rounds) == 100, f"{same} of 100")
    ctx.check("The unlocked run lost updates", unlocked < 200, f"final value {unlocked}, {200 - unlocked} lost")
    ctx.check("The locked run reached 200", locked == 200, locked)
    ctx.tables["runs"] = [
        {"run": "unlocked", "expected": 200, "final": unlocked, "lost_updates": 200 - unlocked, "trace": ctx.traces[0].ref()},
        {"run": "locked", "expected": 200, "final": locked, "lost_updates": 200 - locked, "trace": ctx.traces[1].ref()}]
    ctx.observed = {"unlocked_final": unlocked, "lost_updates": 200 - unlocked, "locked_final": locked}
    ctx.interpretation = ("The barrier makes both threads read the same value before either one writes. Both then write "
                          "that value plus one, so every round counts once instead of twice.")


@case("T20", "Deadlock", GROUP, 4,
      "Request A and B in opposite orders. Synchronize after the first lock, then use a 200 ms timeout on the second to "
      "break circular wait. Repeat with a common lock order.",
      "Show the circular wait and the timeout. Show both jobs finishing under a common lock order.",
      "T1 = A then B, T2 = B then A; afterwards both A then B", workers=2)
def t20(ctx):
    opposite_trace = ctx.experiment()
    opposite = faulty.two_locks(opposite_trace, common_order=False)
    common_trace = ctx.experiment()
    common = faulty.two_locks(common_trace, common_order=True)
    events = opposite_trace.events()
    wants = {e["worker_id"]: (e["data"]["holding"], e["data"]["resource"])
             for e in an.named(events, "lock.requested") if "holding" in e["data"]}
    timeouts = an.named(events, "lock.timeout")
    ctx.check("Each job held the lock the other one wanted", wants == {"T1": ("A", "B"), "T2": ("B", "A")}, wants)
    ctx.check("A timeout broke the circular wait", len(timeouts) >= 1,
              ", ".join(f"{e['worker_id']} gave up on {e['data']['resource']}" for e in timeouts))
    ctx.check("With a common order both jobs finished, with no timeout",
              common == {"T1": "finished", "T2": "finished"} and not an.named(common_trace.events(), "lock.timeout"), common)
    ctx.tables["runs"] = [
        {"order": name, "T1": result["T1"], "T2": result["T2"], "timeouts": len(an.named(trace.events(), "lock.timeout")),
         "elapsed_ms": round(trace.events()[-1]["t_ms"] - trace.events()[0]["t_ms"], 1), "trace": trace.ref()}
        for name, result, trace in (("opposite", opposite, opposite_trace), ("common", common, common_trace))]
    ctx.observed = {"opposite_order": opposite, "timeouts": len(timeouts), "common_order": common}
    ctx.interpretation = ("With opposite orders each job holds what the other needs, and only the timeout ends it. With "
                          "one global order the second job waits before it holds anything, so no circle can form.")


@case("T21", "Scaling to eight workers", GROUP, 4, "Repeat T17 with 1, 2, 4 and 8 workers.",
      "Show 12 raw runs and four median rows. Explain why eight workers may yield less than eightfold speedup.",
      "12 x W(250), preloaded, 3 trials per setting", workers=1, capacity=100, policy="fcfs")
def t21(ctx):
    raw, summary = benchmark(ctx, (1, 2, 4, 8))
    benchmark_checks(ctx, raw, summary, (1, 2, 4, 8))
    base = summary[0]["median_elapsed_s"]
    for row in summary:
        row["speedup"] = round(base / row["median_elapsed_s"], 2)
    ctx.observed = {f"{r['workers']}_workers": f"{r['median_elapsed_s']} s, speedup {r['speedup']}" for r in summary}
    ctx.interpretation = (
        f"Eight workers were {summary[-1]['speedup']} times faster than one, not 8 times. The main reason is the job "
        f"count: 12 jobs need two waves on 8 workers (8 jobs, then 4), so half the pool is idle in the second wave and "
        f"the best possible speedup is 6. Dispatch and thread wake-ups add a few milliseconds on top.")


@case("T22", "CPU work and file I/O", GROUP, 4,
      "Use 12 jobs, 1 and 4 workers, three trials each. Compare 10,000 locked increments per job with 12 cycles of "
      "writing, syncing and reading back 4 KiB per job.",
      "Report elapsed and process CPU time.",
      "12 x CPU(10,000) and 12 x file I/O (12 cycles of 4 KiB)", workers=1, capacity=20)
def t22(ctx):
    workloads = {"cpu": {"kind": "cpu", "increments": 10_000}, "file_io": {"kind": "fileio", "cycles": 12, "size": 4096}}
    raw = []
    for trial in (1, 2, 3):                          # alternate, so slow drift hits every setting equally
        for name, request in workloads.items():
            for workers in (1, 4):
                cpu_before = time.process_time()
                engine, m = preloaded_run(ctx, [request] * 12, workers=workers)
                raw.append({"workload": name, "workers": workers, "trial": trial, "jobs_completed": m["completed"],
                            "elapsed_ms": round(m["elapsed_s"] * 1000, 2),
                            "process_cpu_ms": round((time.process_time() - cpu_before) * 1000, 2),
                            "trace": engine.trace.ref()})
    summary = sorted(median_rows(raw, ["workload", "workers"], ["elapsed_ms", "process_cpu_ms"]),
                     key=lambda r: (r["workload"], r["workers"]))
    value = {(r["workload"], r["workers"]): r for r in summary}
    ctx.check("12 raw runs and 4 median rows", len(raw) == 12 and len(summary) == 4, f"{len(raw)} and {len(summary)}")
    ctx.check("Every run completed 12 jobs", all(r["jobs_completed"] == 12 for r in raw), [r["jobs_completed"] for r in raw])
    ctx.check("Elapsed and CPU time were recorded for every run",
              all(r["elapsed_ms"] > 0 and r["process_cpu_ms"] >= 0 for r in raw), "see raw_runs")
    ctx.tables["raw_runs"], ctx.tables["summary"] = raw, summary
    ratio = {n: value[n, 1]["median_elapsed_ms"] / value[n, 4]["median_elapsed_ms"] for n in workloads}
    ctx.observed = {f"{r['workload']}_{r['workers']}w": f"{r['median_elapsed_ms']} ms elapsed, "
                                                        f"{r['median_process_cpu_ms']} ms CPU" for r in summary}
    ctx.interpretation = (
        f"With 4 workers the file jobs were {ratio['file_io']:.2f} times as fast and the CPU jobs {ratio['cpu']:.2f} times. "
        f"File jobs spend most of their time waiting for the disk, and those waits overlap. "
        + ("A gain above 4 can't come from overlap alone; the drive probably handles several pending syncs together. "
           if ratio["file_io"] > 4 else "")
        + "The increments all go through one lock, so only one thread can make progress at a time. Standard Python also "
        f"runs one thread of Python code at a time, so removing the lock would not make them parallel. Limitation: the operating system may count "
        f"CPU time in coarse steps (about 15.6 ms on Windows), which is large compared with the CPU workload.")


@case("T23", "Memory budget", GROUP, 4,
      "Hold 6 MiB of an 8 MiB simulated budget. A 4 MiB job waits and a 9 MiB request is rejected. Release the first job.",
      "The waiting job completes and usage returns to zero.",
      "W(100) with 6 MiB held, then 4 MiB and 9 MiB", workers=3, capacity=100, budget=8, budget_unit="MiB")
def t23(ctx):
    budget_scenario(ctx, 6, 4, 9)
    ctx.interpretation = "This is a logical limit kept by the scheduler. It doesn't allocate or restrict real memory."


@case("T24", "Fault injection", GROUP, 4, "Submit success, error, success twice.",
      "Verify four sums of 12 and two exits with code 2. Resource usage returns to zero.",
      "child exit 0, 2, 0, 0, 2, 0; 1 budget unit each", workers=3, capacity=100, budget=4)
def t24(ctx):
    engine = ctx.engine()
    plan = [0, 2, 0, 0, 2, 0]
    names = ["error" if code else "success" for code in plan]
    jobs = [ctx.submit_input(engine, f"child_{name}", f"{n}-{name}") for n, name in enumerate(names, 1)]
    engine.wait_idle()
    events = engine.trace.events()
    rows = [{"job": j.tag, "state": j.state, "exit_code": (j.result or {}).get("exit_code"),
             "sum": (j.result or {}).get("sum"), "child_pid": (j.result or {}).get("child_pid")} for j in jobs]
    levels = an.budget_levels(events)
    ctx.check("Four sums of 12", [r["sum"] for r in rows].count(12) == 4, [r["sum"] for r in rows])
    ctx.check("Two exits with code 2", [r["exit_code"] for r in rows].count(2) == 2, [r["exit_code"] for r in rows])
    ctx.check("Exactly the planned jobs failed", [r["state"] == "Failed" for r in rows] == [c == 2 for c in plan],
              [r["state"] for r in rows])
    ctx.check("Usage returned to zero", levels[-1] == 0, levels)
    ctx.tables["requests"] = rows
    ctx.observed = {"sums_of_12": [r["sum"] for r in rows].count(12),
                    "exits_with_code_2": [r["exit_code"] for r in rows].count(2), "usage_over_time": levels}
    ctx.interpretation = "Units are given back in a finally block, so a failed child can't leak its share of the budget."


def monitored_cpu_run(ctx, workers=3, jobs=90, settle_s=1.0):
    """Sample CPU and memory before, during and after a CPU workload."""
    engine = ctx.engine(workers=workers)
    with ResourceMonitor(engine.trace.now_ms) as monitor:
        time.sleep(settle_s)
        engine.set_dispatch(False)
        engine.start_together(workers)
        for _ in range(jobs):
            ctx.submit(engine, "cpu", increments=10_000)
        engine.set_dispatch(True)
        engine.wait_idle(60)
        time.sleep(settle_s)
    events = engine.trace.events()
    begin = an.named(events, "gate.opened")[-1]["t_ms"]
    end = max(e["t_ms"] for e in an.named(events, "job.completed"))
    samples = [{"phase": "before" if s["t_ms"] < begin else "during" if s["t_ms"] <= end else "after", **s}
               for s in monitor.samples]
    phases = []
    for name in ("before", "during", "after"):
        rows = [s for s in samples if s["phase"] == name]
        phases.append({"phase": name, "samples": len(rows),
                       "mean_cpu_percent": round(sum(s["cpu_percent"] for s in rows) / len(rows), 1) if rows else None,
                       "peak_cpu_percent": max((s["cpu_percent"] for s in rows), default=None),
                       "mean_rss_mib": round(sum(s["rss_mib"] for s in rows) / len(rows), 2) if rows else None,
                       "peak_rss_mib": max((s["rss_mib"] for s in rows), default=None)})
    return engine, samples, phases, end - begin


@case("T25", "Resource monitor", GROUP, 4,
      "Run 90 CPU jobs of 10,000 increments with three workers. Sample process CPU percentage and resident memory (RSS) "
      "in MiB before, during and after the workload.",
      "Include timestamps.",
      "90 x CPU(10,000), sampled every 50 ms", workers=3, capacity=100)
def t25(ctx):
    engine, samples, phases, busy_ms = monitored_cpu_run(ctx)
    done = len(an.named(engine.trace.events(), "job.completed"))
    times = [s["t_ms"] for s in samples]
    ctx.check("90 jobs completed and the counter is 900,000", done == 90 and engine.counter.value == 900_000,
              f"{done} jobs, counter {engine.counter.value}")
    ctx.check("There are samples before, during and after", all(p["samples"] >= 2 for p in phases),
              {p["phase"]: p["samples"] for p in phases})
    ctx.check("Every sample has an ordered timestamp, CPU and memory",
              times == sorted(times) and all(s["utc"] and s["rss_mib"] > 0 and s["cpu_percent"] >= 0 for s in samples),
              f"{len(samples)} samples")
    ctx.check("CPU use rose during the workload",
              phases[1]["samples"] and phases[1]["mean_cpu_percent"] > phases[0]["mean_cpu_percent"],
              " / ".join(f"{p['mean_cpu_percent']}%" for p in phases))
    ctx.tables["samples"], ctx.tables["summary"] = samples, phases
    ctx.observed = {"workload_ms": round(busy_ms, 1),
                    **{p["phase"]: f"{p['mean_cpu_percent']}% CPU, {p['mean_rss_mib']} MiB" for p in phases}}
    ctx.interpretation = (
        f"The workload lasted {busy_ms:.0f} ms and used about {phases[1]['mean_cpu_percent']:.0f}% of one logical CPU, "
        f"although three workers were busy, because the increments run one at a time: they share one lock, and standard "
        f"Python runs one thread of Python code at a time anyway. Memory stayed "
        f"near {phases[1]['mean_rss_mib']:.0f} MiB: the jobs only change one number.")
