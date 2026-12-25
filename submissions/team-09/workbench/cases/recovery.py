"""T11-T18: shared state, child processes, budgets and shutdown."""
from __future__ import annotations

import json
import os
import time

from .. import analysis as an
from .base import benchmark, case

GROUP = "Resources and recovery"


@case("T11", "Shared counter", GROUP, 3,
      "Run 10 CPU jobs. Each increments the same shared counter 10,000 times. Repeat the run three times.",
      "Start at zero each time. The final value is 100,000 in all three runs. Identify the atomic operation or lock "
      "protecting the update.",
      "3 runs of 10 x CPU(10,000)", workers=3, capacity=100)
def t11(ctx):
    rows = []
    for run in (1, 2, 3):
        engine = ctx.engine()
        first = engine.counter.value
        engine.start_together(3)
        for _ in range(10):
            ctx.submit(engine, "cpu", increments=10_000)
        engine.wait_idle()
        events = engine.trace.events()
        rows.append({"run": run, "start": first, "final": engine.counter.value,
                     "completed": len(an.named(events, "job.completed")),
                     "workers": " ".join(an.workers_used(events)), "trace": engine.trace.ref()})
    ctx.check("The counter starts at 0 each time", all(r["start"] == 0 for r in rows), [r["start"] for r in rows])
    ctx.check("The final value is 100,000 in all three runs", all(r["final"] == 100_000 for r in rows),
              [r["final"] for r in rows])
    ctx.check("At least two workers took part", all(len(r["workers"].split()) >= 2 for r in rows),
              [r["workers"] for r in rows])
    ctx.tables["runs"] = rows
    ctx.observed = {"final_values": [r["final"] for r in rows],
                    "protected_by": "threading.Lock in SharedCounter.add (workbench/resources.py)"}


@case("T12", "Shared file", GROUP, 3,
      "Submit 30 file jobs. Each appends one JSON line containing its ID and the text \"OK\" to the same file.",
      "Parse the file after completion. Exactly 30 valid records match the accepted IDs, with no missing, duplicated "
      "or mixed lines.",
      "30 x file job", workers=3, capacity=100)
def t12(ctx):
    engine = ctx.engine()
    ctx.check("The file does not exist before the run", not engine.sink.path.exists(), engine.sink.path.name)
    engine.start_together(3)
    ids = [ctx.submit(engine, "file", text="OK").id for _ in range(30)]
    engine.wait_idle()
    lines = engine.sink.path.read_text(encoding="utf-8").splitlines()
    valid, broken = [], 0
    for line in lines:
        try:
            record = json.loads(line)
            assert set(record) == {"id", "text"} and record["text"] == "OK"
            valid.append(record["id"])
        except (ValueError, TypeError, AssertionError):
            broken += 1
    used = an.workers_used(engine.trace.events())
    ctx.check("Exactly 30 lines, all valid JSON", len(lines) == 30 and not broken, f"{len(lines)} lines, {broken} broken")
    ctx.check("The records match the accepted IDs once each", sorted(valid) == sorted(ids),
              f"{len(set(valid) & set(ids))} of 30 matched")
    ctx.check("At least two workers took part", len(used) >= 2, " ".join(used))
    ctx.observed = {"lines": len(lines), "broken_lines": broken, "distinct_ids": len(set(valid)), "workers": used}


@case("T13", "Two resources, one order", GROUP, 3,
      "Launch two jobs together. One requests resources A then B, the other B then A. Hold both for 50 ms. "
      "Repeat 10 times.",
      "Always acquire locks in the same global order. Log acquisition and release. Both jobs finish in every round "
      "within 5 seconds per round.",
      "10 rounds of locks(AB, 50 ms) + locks(BA, 50 ms)", workers=3, capacity=100)
def t13(ctx):
    engine = ctx.engine()
    rows = []
    for number in range(1, 11):
        engine.set_dispatch(False)
        engine.start_together(2)
        jobs = [ctx.submit(engine, "locks", f"r{number:02d}-{order}", order=order, hold_ms=50).id
                for order in ("AB", "BA")]
        engine.set_dispatch(True)
        engine.wait_idle(10)
        events = [e for e in engine.trace.events() if e["job_id"] in jobs]
        acquired = {j: "".join(e["data"]["resource"] for e in an.named(events, "lock.acquired") if e["job_id"] == j)
                    for j in jobs}
        released = len(an.named(events, "lock.released"))
        begin = min(e["t_ms"] for e in an.named(events, "job.running"))
        end = max(e["t_ms"] for e in events)
        rows.append({"round": number, "acquired_by_AB_job": acquired[jobs[0]], "acquired_by_BA_job": acquired[jobs[1]],
                     "completed": len(an.named(events, "job.completed")), "releases": released,
                     "round_ms": round(end - begin, 1),
                     "trace": engine.trace.ref(events[0]["seq"], events[-1]["seq"])})
    owner, clashes = {}, 0
    for e in an.named(engine.trace.events(), "lock.acquired", "lock.released"):
        name = e["data"]["resource"]
        if e["event"] == "lock.acquired":
            clashes += name in owner
            owner[name] = e["job_id"]
        else:
            owner.pop(name, None)
    ctx.check("Both jobs always locked A before B",
              all(r["acquired_by_AB_job"] == r["acquired_by_BA_job"] == "AB" for r in rows), "20 acquisitions of AB")
    ctx.check("Both jobs finished in every round", all(r["completed"] == 2 for r in rows), f"{len(rows)} rounds")
    ctx.check("Every round took less than 5 s", all(r["round_ms"] < 5000 for r in rows),
              f"slowest {max(r['round_ms'] for r in rows)} ms")
    ctx.check("No lock ever had two owners, and all were released", not clashes and not owner, f"{clashes} clashes")
    ctx.tables["rounds"] = rows
    ctx.observed = {"rounds": len(rows), "acquisition_order": "A then B in every job",
                    "slowest_round_ms": max(r["round_ms"] for r in rows)}


def _child_events(events, job):
    mine = [e for e in events if e["job_id"] == job.id]
    return (next(iter(an.named(mine, "child.started")), None), next(iter(an.named(mine, "child.exited")), None))


@case("T14", "Child process", GROUP, 3, "Send the integers 7 and 5 to a child process and read its sum over IPC.",
      "Show distinct parent and child PIDs, reply 12 and exit code 0. The parent collects the child's status.",
      "child([7, 5], exit 0)", workers=3, capacity=100)
def t14(ctx):
    engine = ctx.engine()
    job = ctx.submit_input(engine, "child_success")
    engine.wait_idle()
    started, exited = _child_events(engine.trace.events(), job)
    result = job.result or {}
    ctx.check("Parent and child PIDs differ", started and started["data"]["child_pid"] != os.getpid(),
              f"parent {os.getpid()}, child {started and started['data']['child_pid']}")
    ctx.check("The child itself reports the same PID", result.get("pid_reported_by_child") == result.get("child_pid"),
              result.get("pid_reported_by_child"))
    ctx.check("The reply is 12", result.get("sum") == 12, result.get("sum"))
    ctx.check("The parent collected exit code 0", exited and exited["data"]["exit_code"] == 0,
              exited and exited["data"]["exit_code"])
    ctx.observed = {**result, "ipc": started["data"]["ipc"] if started else None}


@case("T15", "Child failure and recovery", GROUP, 3, "Make the helper exit with code 2. Then run the T14 request again.",
      "Only the first job fails. Record its exit code, release its resources and return 12 for the next job without "
      "restarting the service.",
      "child([7, 5], exit 2), then child([7, 5], exit 0); 1 budget unit each", workers=3, capacity=100)
def t15(ctx):
    engine = ctx.engine()
    bad = ctx.submit_input(engine, "child_error", "fails")
    engine.wait_idle()
    used_after_failure = engine.snapshot()["budget_used"]
    good = ctx.submit_input(engine, "child_success", "succeeds")
    engine.wait_idle()
    events = engine.trace.events()
    failed = [e["data"]["tag"] for e in an.named(events, "job.failed")]
    ctx.check("Only the first job failed", failed == ["fails"], failed)
    ctx.check("Its exit code 2 is recorded", (bad.result or {}).get("exit_code") == 2, bad.error)
    ctx.check("Its budget unit was released", used_after_failure == 0, f"{used_after_failure} units in use")
    ctx.check("The next job returned 12 in the same run", (good.result or {}).get("sum") == 12 and
              len(an.named(events, "engine.started")) == 1, (good.result or {}).get("sum"))
    ctx.observed = {"first": bad.error, "first_exit_code": (bad.result or {}).get("exit_code"),
                    "units_after_failure": used_after_failure, "second_sum": (good.result or {}).get("sum")}


def budget_scenario(ctx, first, second, impossible):
    """T16 and T23: a held job, one that must wait for budget and one that can never fit."""
    unit = ctx.settings.budget_unit
    engine = ctx.engine()
    held = ctx.submit(engine, "wait", "first", units=first, hold=True, ms=100)
    ctx.wait_held(engine, held)
    waiter = ctx.submit(engine, "wait", "waits", units=second, ms=100)
    status, rejection = engine.submit(ctx.request("wait", "impossible", units=impossible, ms=100))
    time.sleep(0.2)                                  # long enough to see that it really stays queued
    during = engine.snapshot()
    engine.release(held.id)
    engine.wait_idle()
    events = engine.trace.events()
    levels = an.budget_levels(events)
    released = next(e for e in an.named(events, "budget.released") if e["job_id"] == held.id)
    started = next((e for e in an.named(events, "job.running") if e["job_id"] == waiter.id), None)
    limit = ctx.settings.budget
    ctx.check(f"The {second}-{unit} job stayed queued while workers were free",
              during["waiting"] == [waiter.id] and len(during["running"]) < ctx.settings.workers,
              f"{len(during['running'])} of {ctx.settings.workers} workers busy")
    ctx.check("It ran after the first job released its share", started and started["seq"] > released["seq"],
              f"released at #{released['seq']}, started at #{started and started['seq']}")
    ctx.check(f"The {impossible}-{unit} request was rejected as impossible",
              status == "rejected" and rejection["code"] == "impossible", rejection["reason"] if status == "rejected" else status)
    ctx.check(f"Usage stayed between 0 and {limit}", all(0 <= x <= limit for x in levels), levels)
    ctx.check("Usage returned to 0", levels[-1] == 0, levels[-1])
    ctx.observed = {"usage_over_time": levels, "limit": limit, "unit": unit,
                    "rejection": rejection["reason"] if status == "rejected" else None,
                    "completed": len(an.named(events, "job.completed"))}


@case("T16", "Budget of four units", GROUP, 3,
      "Set a budget of 4 logical units. Hold a 3-unit job. Submit a 2-unit job and a 5-unit job. Release the first job.",
      "The 2-unit job waits, then runs. Reject the 5-unit request as impossible. Usage stays between 0 and 4 and "
      "returns to 0.",
      "W(100) with 3 units held, then 2 units and 5 units", workers=3, capacity=100, budget=4)
def t16(ctx):
    budget_scenario(ctx, 3, 2, 5)


def benchmark_checks(ctx, raw, summary, counts):
    ctx.check(f"{len(counts) * 3} raw runs and {len(counts)} median rows",
              len(raw) == len(counts) * 3 and len(summary) == len(counts), f"{len(raw)} and {len(summary)}")
    ctx.check("Every run completed the same 12 jobs", all(r["jobs_completed"] == 12 for r in raw),
              [r["jobs_completed"] for r in raw])
    ctx.check("Every run used all its workers", all(r["peak_running"] == r["workers"] for r in raw),
              [r["peak_running"] for r in raw])
    ctx.check("No run is faster than its ideal waves", all(r["elapsed_s"] >= r["ideal_elapsed_s"] - 0.001 for r in raw),
              "a faster run would mean the timing is wrong")
    ctx.tables["raw_runs"], ctx.tables["summary"] = raw, summary


@case("T17", "Benchmark", GROUP, 6, "Run the published benchmark with 1, 2 and 4 workers. Repeat each setting three times.",
      "Export nine raw runs and one summary row per setting. Each run completes the same 12 jobs. Explain one measured "
      "difference.",
      "12 x W(250), preloaded, 3 trials per setting", workers=1, capacity=100, policy="fcfs")
def t17(ctx):
    raw, summary = benchmark(ctx, (1, 2, 4))
    benchmark_checks(ctx, raw, summary, (1, 2, 4))
    one, two, four = summary
    ctx.interpretation = (
        f"Going from 1 to 4 workers cut the median elapsed time from {one['median_elapsed_s']:.3f} s to "
        f"{four['median_elapsed_s']:.3f} s ({one['median_elapsed_s'] / four['median_elapsed_s']:.2f} times faster), "
        f"because 12 jobs run in 3 waves of 4 instead of 12 waves of 1. The mean queue wait fell from "
        f"{one['median_mean_wait_ms']:.0f} ms to {four['median_mean_wait_ms']:.0f} ms. The jobs only wait, so this "
        f"shows overlapping waits and says nothing about CPU speedup.")
    ctx.observed = {f"{r['workers']}_workers": f"{r['median_elapsed_s']} s, {r['median_throughput_jobs_per_s']} jobs/s, "
                                               f"{r['median_mean_wait_ms']} ms wait" for r in summary}


@case("T18", "Graceful stop", GROUP, 2,
      "With one worker, hold one job running and queue two. Request graceful stop, submit another job, then release.",
      "Reject the new job. Drain all three accepted jobs, join workers and close files. Show zero waiting and running "
      "jobs in the final log.",
      "A = held W(100), B = W(100), C = file job; then stop; then D = W(100)", workers=1, capacity=100)
def t18(ctx):
    engine = ctx.engine()
    held = ctx.submit(engine, "wait", "A", hold=True, ms=100)
    ctx.wait_held(engine, held)
    ctx.submit(engine, "wait", "B", ms=100)
    ctx.submit(engine, "file", "C", text="OK")        # opens the shared file, so there is one to close
    engine.request_stop()
    status, rejection = engine.submit(ctx.request("wait", "D", ms=100))
    engine.release(held.id)
    engine.wait_stopped()
    events = engine.trace.events()
    done = [e["data"]["tag"] for e in an.named(events, "job.completed")]
    closed = an.named(events, "files.closed")
    last = events[-1]
    ctx.check("The new job was rejected", status == "rejected" and rejection["code"] == "stopping",
              rejection["reason"] if status == "rejected" else status)
    ctx.check("All three accepted jobs were drained", done == ["A", "B", "C"], ", ".join(done))
    ctx.check("The worker was joined", len(an.named(events, "worker.joined")) == 1, "W1")
    ctx.check("The open file was closed", closed and closed[0]["data"]["closed"] == 1, engine.sink.path.name)
    ctx.check("The final log shows 0 waiting and 0 running",
              last["event"] == "engine.stopped" and last["data"]["waiting"] == last["data"]["running"] == 0,
              f"#{last['seq']} {last['event']} {last['data']}")
    ctx.observed = {"rejection": rejection["reason"] if status == "rejected" else None, "drained": done,
                    "final_event": last["event"], "waiting": last["data"].get("waiting"),
                    "running": last["data"].get("running")}
