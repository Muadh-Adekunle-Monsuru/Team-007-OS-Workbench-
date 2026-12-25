"""The 25 published cases, T01-T25, run against the real modules.

Owner: every role implements and explains its own cases (see README.md).
Responsibility: reproduce each case from the brief, and decide pass or fail from
recorded events and job records only.
Tests served: T01-T25.
"""

from __future__ import annotations

import json
import statistics
import threading
import time

from .jobs_model import Job, JobState, clock
from .monitor import Monitor
from .platform import Platform
from .scheduler import QueueFullError, SchedulerStoppedError, ValidationError
from .testcenter import CaseContext, TestCenter

CASES = {}
LIMIT = 120  # Seconds before a stuck run counts as failed.


def case(test_id: str):
    def add(fn):
        CASES[test_id] = fn
        return fn
    return add


def register_all(center: TestCenter) -> TestCenter:
    for test_id in sorted(CASES):
        center.register(test_id, CASES[test_id])
    return center


# Helpers


def outcome(settings, given, expected, observed, passed) -> dict:
    return {"settings": settings, "input": given, "expected": expected,
            "observed": observed, "passed": passed}


def config(workers=1, capacity=20, policy="fcfs", **extra) -> dict:
    return {"workers": workers, "capacity": capacity, "policy": policy, **extra}


def wait_job(p: Platform, ms: int = 100, tag: str | None = None, priority: int = 0, **extra) -> Job:
    return p.scheduler.submit("wait", {"ms": ms, **extra}, priority, tag)


def finish(p: Platform) -> None:
    if not p.scheduler.wait_idle(LIMIT):
        raise TimeoutError("jobs did not finish in time")


def held(p: Platform, gate: str, count: int = 1) -> None:
    if not p.ctx.gates.wait_until_held(gate, count):
        raise TimeoutError(f"no job is held at gate {gate}")


def until(p: Platform, event: str, **match) -> dict:
    """Block until a matching event is in the log, and return it."""
    seq, deadline = 0, clock() + 10
    while clock() < deadline:
        for item in p.log.read_after(seq, 0.5):
            seq = item["seq"]
            if item["event"] == event and all(item.get(k) == v for k, v in match.items()):
                return item
    raise TimeoutError(f"event {event} was not logged")


def events(p: Platform, *names: str) -> list[dict]:
    return [item for item in p.log.read_all() if item["event"] in names]


def peak_running(p: Platform) -> int:
    return max((item["running"] for item in events(p, "dispatched")), default=0)


def all_completed(jobs: list[Job]) -> bool:
    return all(job.state is JobState.COMPLETED for job in jobs)


def dispatch_order(p: Platform) -> list[str]:
    return [item["client_tag"] for item in events(p, "dispatched")]


# T01-T10: queue and scheduling


@case("T01")
def t01(c: CaseContext) -> dict:
    p = c.platform()
    job = wait_job(p, 250)
    finish(p)
    states = [e["event"] for e in p.log.read_all() if e.get("job") == job.id]
    ran = (job.finished_at - job.started_at) * 1000
    ordered = job.submitted_at <= job.started_at <= job.finished_at
    return outcome(config(), "W(250)",
                   "One ID passes Queued, Running, Completed with ordered timestamps",
                   {"id": job.id, "events": states, "ordered": ordered, "run_ms": round(ran, 1)},
                   states == ["queued", "dispatched", "completed"] and ordered and ran >= 240)


@case("T02")
def t02(c: CaseContext) -> dict:
    p = c.platform()
    reason = None
    try:
        wait_job(p, -1)
    except ValidationError as error:
        reason = str(error)
    job = wait_job(p, 100)
    finish(p)
    queued = [e["job"] for e in events(p, "queued")]
    return outcome(config(), "W(-1), then W(100)",
                   "Negative value rejected with a reason; only the valid job runs",
                   {"rejection": reason, "queued": queued, "valid_job": job.state.value},
                   bool(reason) and queued == [job.id] and all_completed([job])
                   and len(p.scheduler.snapshot()["rejections"]) == 1)


@case("T03")
def t03(c: CaseContext) -> dict:
    p = c.platform()
    jobs = [wait_job(p, 50) for _ in range(20)]
    finish(p)
    ids = {job.id for job in jobs}
    terminal = [e["job"] for e in events(p, "completed", "failed")]
    return outcome(config(), "20 x W(50)", "20 distinct IDs, one terminal record each",
                   {"distinct_ids": len(ids), "terminal_records": len(terminal)},
                   len(ids) == 20 and sorted(terminal) == sorted(ids) and all_completed(jobs))


@case("T04")
def t04(c: CaseContext) -> dict:
    p = c.platform()
    jobs = [wait_job(p, 300) for _ in range(6)]
    finish(p)
    spans = sorted((job.started_at, job.finished_at) for job in jobs)
    overlaps = sum(later[0] < earlier[1] for earlier, later in zip(spans, spans[1:]))
    return outcome(config(), "6 x W(300)", "All finish, peak running 1, no overlap",
                   {"completed": sum(j.state is JobState.COMPLETED for j in jobs),
                    "peak_running": peak_running(p), "overlaps": overlaps},
                   all_completed(jobs) and peak_running(p) == 1 and overlaps == 0)


@case("T05")
def t05(c: CaseContext) -> dict:
    p = c.platform(workers=3)
    jobs = [wait_job(p, 300) for _ in range(6)]
    finish(p)
    return outcome(config(3), "6 x W(300)", "All finish, peak running exactly 3",
                   {"completed": sum(j.state is JobState.COMPLETED for j in jobs),
                    "peak_running": peak_running(p)},
                   all_completed(jobs) and peak_running(p) == 3)


@case("T06")
def t06(c: CaseContext) -> dict:
    p = c.platform(capacity=2)
    jobs = [wait_job(p, gate="hold")]
    held(p, "hold")
    jobs += [wait_job(p), wait_job(p)]
    reason = None
    try:
        wait_job(p)
    except QueueFullError as error:
        reason = str(error)
    queued = len(p.scheduler.snapshot()["queued"])
    p.ctx.gates.release("hold")
    finish(p)
    return outcome(config(capacity=2), "1 held job, then 3 x W(100)",
                   "Two queue, the third is rejected as queue full, three accepted jobs finish",
                   {"queued": queued, "rejection": reason,
                    "completed": len(p.scheduler.snapshot()["completed"])},
                   queued == 2 and bool(reason) and len(jobs) == 3 and all_completed(jobs))


@case("T07")
def t07(c: CaseContext) -> dict:
    p = c.platform()
    blocked = until(p, "worker_blocked")
    time.sleep(3)
    job = wait_job(p, 100)
    finish(p)
    arrival = next(e for e in events(p, "queued") if e["job"] == job.id)
    woke = events(p, "worker_woke")
    early = [e for e in woke if e["seq"] < arrival["seq"]]
    delay = (woke[0]["t"] - arrival["t"]) * 1000 if woke else None
    return outcome(config(), "Idle 3 s, then W(100)",
                   "Worker blocks while idle and wakes on arrival, without polling",
                   {"blocked_s": round(arrival["t"] - blocked["t"], 3),
                    "wakeups_while_idle": len(early),
                    "wakeup_delay_ms": None if delay is None else round(delay, 3)},
                   all_completed([job]) and not early and delay is not None
                   and arrival["t"] - blocked["t"] >= 2.9)


@case("T08")
def t08(c: CaseContext) -> dict:
    p = c.platform(capacity=100)
    start = threading.Barrier(2)

    def client(name: str) -> None:
        start.wait()
        for number in range(50):
            wait_job(p, 10, f"{name}-{number:02d}")

    clients = [threading.Thread(target=client, args=(name,)) for name in ("alpha", "beta")]
    for thread in clients:
        thread.start()
    for thread in clients:
        thread.join()
    finish(p)
    sent = {f"{name}-{number:02d}" for name in ("alpha", "beta") for number in range(50)}
    ran = dispatch_order(p)
    done = [job["client_tag"] for job in p.scheduler.snapshot()["completed"]]
    return outcome(config(capacity=100), "2 concurrent clients, 50 x W(10) each",
                   "100 distinct tags match 100 completions, none lost or run twice",
                   {"distinct_tags": len(set(done)), "completions": len(done),
                    "dispatches": len(ran)},
                   sorted(done) == sorted(sent) == sorted(ran))


@case("T09")
def t09(c: CaseContext) -> dict:
    p = c.platform()
    p.scheduler.pause_dispatch()
    jobs = [wait_job(p, 100, tag, priority) for tag, priority in (("A", 3), ("B", 1), ("C", 2))]
    p.scheduler.resume_dispatch()
    finish(p)
    log = [f"{e['client_tag']} (priority {e['priority']})" for e in events(p, "dispatched")]
    return outcome(config(), "Dispatch held; A, B, C with priorities 3, 1, 2",
                   "FCFS starts A, B, C", {"dispatch_log": log},
                   dispatch_order(p) == ["A", "B", "C"] and all_completed(jobs))


@case("T10")
def t10(c: CaseContext) -> dict:
    p = c.platform(policy="priority")
    jobs = [wait_job(p, 100, "A", 3, gate="hold")]
    held(p, "hold")
    jobs += [wait_job(p, 100, tag, priority) for tag, priority in (("B", 2), ("C", 1), ("D", 1))]
    p.ctx.gates.release("hold")
    finish(p)
    log = [f"{e['client_tag']} (priority {e['priority']})" for e in events(p, "dispatched")]
    first = events(p, "completed")[0]["job"] == jobs[0].id
    return outcome(config(policy="priority"), "A held at 3; B, C, D at 2, 1, 1",
                   "A finishes first, then C, D, B", {"dispatch_log": log, "a_first": first},
                   dispatch_order(p) == ["A", "C", "D", "B"] and first and all_completed(jobs))


# T11-T18: concurrency, resources and shutdown


def _spread(p: Platform, type: str, params: dict, total: int) -> tuple[list[Job], int]:
    """Submit jobs and hold the first three, so that three workers take part."""
    gated = [p.scheduler.submit(type, {**params, "gate": "start"}) for _ in range(3)]
    held(p, "start", 3)
    jobs = gated + [p.scheduler.submit(type, params) for _ in range(total - 3)]
    p.ctx.gates.release("start")
    finish(p)
    return jobs, len({job.worker_id for job in jobs})


@case("T11")
def t11(c: CaseContext) -> dict:
    p = c.platform(workers=3, capacity=100)
    totals, workers, ok = [], [], True
    for number in range(1, 4):
        p.ctx.counter.reset()
        p.log.append("counter_reset", round=number, value=p.ctx.counter.value())
        jobs, used = _spread(p, "counter", {"increments": 10_000}, 10)
        totals.append(p.ctx.counter.value())
        workers.append(used)
        ok = ok and all_completed(jobs)
        p.log.append("counter_total", round=number, value=totals[-1])
    return outcome(config(3, 100), "3 rounds of 10 jobs x 10,000 increments",
                   "100,000 in every round, at least two workers",
                   {"totals": totals, "workers_used": workers,
                    "protected_by": "threading.Lock in SharedCounter.increment"},
                   ok and totals == [100_000] * 3 and min(workers) >= 2)


@case("T12")
def t12(c: CaseContext) -> dict:
    p = c.platform(workers=3, capacity=100)
    jobs, workers = _spread(p, "file", {"text": "OK"}, 30)
    lines = (p.data_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    match = sorted(r["id"] for r in records) == sorted(job.id for job in jobs)
    p.log.append("file_checked", lines=len(lines), ids_match=match)
    return outcome(config(3, 100), "30 file jobs, text OK",
                   "Exactly 30 valid records that match the accepted IDs",
                   {"records": len(records), "ids_match": match, "workers_used": workers},
                   len(records) == 30 and match and workers >= 2 and all_completed(jobs)
                   and all(set(r) == {"id", "text"} and r["text"] == "OK" for r in records))


def _ordered_pair(p: Platform, ms: int = 50) -> tuple[list[Job], float]:
    p.scheduler.pause_dispatch()
    jobs = [wait_job(p, ms, "A then B", locks=["A", "B"]),
            wait_job(p, ms, "B then A", locks=["B", "A"])]
    began = clock()
    p.scheduler.resume_dispatch()
    if not p.scheduler.wait_idle(5):
        raise TimeoutError("round took more than 5 s")
    return jobs, clock() - began


@case("T13")
def t13(c: CaseContext) -> dict:
    p = c.platform(workers=3, capacity=100)
    jobs, times, two_workers = [], [], True
    for _ in range(10):
        pair, elapsed = _ordered_pair(p)
        jobs += pair
        times.append(elapsed)
        two_workers = two_workers and pair[0].worker_id != pair[1].worker_id
    order = {tuple(e["lock"] for e in events(p, "lock_acquired") if e["job"] == job.id)
             for job in jobs}
    released = len(events(p, "lock_released"))
    return outcome(config(3, 100), "10 rounds: A then B against B then A, held 50 ms",
                   "Same global lock order; both jobs finish within 5 s in every round",
                   {"rounds": 10, "acquisition_orders": sorted("".join(o) for o in order),
                    "locks_released": released, "slowest_round_s": round(max(times), 3),
                    "two_workers_each_round": two_workers},
                   all_completed(jobs) and order == {("A", "B")} and released == 40
                   and max(times) < 5 and two_workers)


@case("T14")
def t14(c: CaseContext) -> dict:
    p = c.platform(workers=3, capacity=100)
    job = p.scheduler.submit("child", {"a": 7, "b": 5})
    finish(p)
    started, ended = events(p, "child_started")[0], events(p, "child_exited")[0]
    return outcome(config(3, 100), "Child job with 7 and 5",
                   "Distinct PIDs, reply 12, exit code 0",
                   {"parent_pid": started["parent_pid"], "child_pid": started["child_pid"],
                    "reply": job.result, "exit_code": ended["exit_code"], "ipc": started["ipc"]},
                   started["parent_pid"] != started["child_pid"] and job.result == 12
                   and ended["exit_code"] == 0)


@case("T15")
def t15(c: CaseContext) -> dict:
    p = c.platform(workers=3, capacity=100)
    bad = p.scheduler.submit("fail", {"units": 1})
    finish(p)
    usage = p.ctx.budget.usage()
    good = p.scheduler.submit("child", {"a": 7, "b": 5, "units": 1})
    finish(p)
    exits = events(p, "child_exited")
    codes = [e["exit_code"] for e in exits]
    failure_stderr = next(e["stderr"] for e in exits if e["exit_code"] == 2)
    return outcome(config(3, 100, budget=4), "Failing helper, then child job with 7 and 5",
                   "Only the first job fails with code 2; the next returns 12",
                   {"exit_codes": codes, "first": bad.state.value, "first_error": bad.error,
                    "failure_stderr": failure_stderr, "usage_after_failure": usage,
                    "second": good.state.value,
                    "second_reply": good.result},
                   codes == [2, 0] and bool(failure_stderr)
                   and bad.state is JobState.FAILED and usage == 0
                   and good.result == 12 and p.ctx.budget.usage() == 0)


def _budget_case(c: CaseContext, total: int, first: int, second: int, impossible: int,
                 hold_s: float = 0.0) -> tuple[dict, bool, Platform]:
    p = c.platform(workers=3, capacity=100, budget=total)
    one = wait_job(p, 100, "first", units=first, gate="hold")
    held(p, "hold")
    two = wait_job(p, 100, "second", units=second)
    if first + second > total:
        until(p, "budget_wait", job=two.id)
    reason = None
    try:
        wait_job(p, 100, "impossible", units=impossible)
    except ValidationError as error:
        reason = str(error)
    time.sleep(hold_s)
    p.ctx.gates.release("hold")
    finish(p)
    usage = [e["usage"] for e in events(p, "budget_acquired", "budget_wait", "budget_released")]
    order = [e["job"] for e in events(p, "budget_acquired")]
    waited = [e["job"] for e in events(p, "budget_wait")]
    observed = {"second_job_waited": waited == [two.id], "rejection": reason,
                "usage_min": min(usage), "usage_max": max(usage),
                "usage_final": p.ctx.budget.usage()}
    passed = (waited == [two.id] and bool(reason) and order == [one.id, two.id]
              and min(usage) >= 0 and max(usage) <= total and p.ctx.budget.usage() == 0
              and all_completed([one, two]))
    return observed, passed, p


@case("T16")
def t16(c: CaseContext) -> dict:
    observed, passed, _ = _budget_case(c, 4, 3, 2, 5)
    return outcome(config(3, 100, budget_units=4), "3 units held, then 2 units and 5 units",
                   "2 units wait then run; 5 units rejected; usage 0 to 4, back to 0",
                   observed, passed)


def bench_run(c: CaseContext, workers: int, trial: int) -> dict:
    """One T17 run: preload 12 x W(250), release, measure to the last completion."""
    p = c.platform(workers=workers)
    p.scheduler.pause_dispatch()
    jobs = [wait_job(p, 250) for _ in range(12)]
    p.scheduler.resume_dispatch()
    finish(p)
    release = events(p, "dispatch_released")[0]["t"]
    elapsed = max(job.finished_at for job in jobs) - release
    waits = [(job.started_at - release) * 1000 for job in jobs]
    return {"workers": workers, "trial": trial,
            "completed": sum(job.state is JobState.COMPLETED for job in jobs),
            "elapsed_s": round(elapsed, 4), "throughput_jobs_s": round(12 / elapsed, 3),
            "mean_queue_wait_ms": round(statistics.mean(waits), 2), "trace_ref": c.traces[-1]}


def medians(rows: list[dict], keys: list[str], metrics: list[str]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for row in rows:
        groups.setdefault(tuple(row[key] for key in keys), []).append(row)
    return [{**dict(zip(keys, group)), "trials": len(items),
             **{f"median_{m}": round(statistics.median(i[m] for i in items), 4) for m in metrics}}
            for group, items in groups.items()]


def _benchmark(c: CaseContext, settings: list[int]) -> tuple[list[dict], list[dict]]:
    rows = [bench_run(c, workers, trial) for workers in settings for trial in (1, 2, 3)]
    summary = medians(rows, ["workers"], ["elapsed_s", "throughput_jobs_s", "mean_queue_wait_ms"])
    c.table(f"{c.test_id.lower()}_runs.csv", rows)
    c.table(f"{c.test_id.lower()}_summary.csv", summary)
    return rows, summary


@case("T17")
def t17(c: CaseContext) -> dict:
    rows, summary = _benchmark(c, [1, 2, 4])
    one, two = summary[0], summary[1]
    text = (f"Median elapsed time fell from {one['median_elapsed_s']:.2f} s with 1 worker to "
            f"{two['median_elapsed_s']:.2f} s with 2, because two waits overlap and 12 "
            "sequential waits become 6 waves. This shows overlapping waits, not CPU speedup.")
    return outcome({"workers": [1, 2, 4], "capacity": 20, "policy": "fcfs", "trials": 3},
                   "12 x W(250), preloaded", "Nine raw runs, three summary rows, 12 jobs each",
                   {"raw_runs": len(rows), "summary": summary, "explanation": text},
                   len(rows) == 9 and len(summary) == 3 and all(r["completed"] == 12 for r in rows))


@case("T18")
def t18(c: CaseContext) -> dict:
    p = c.platform()
    jobs = [wait_job(p, gate="hold")]
    held(p, "hold")
    jobs += [wait_job(p), wait_job(p)]
    stopper = threading.Thread(target=p.scheduler.graceful_stop)
    stopper.start()
    until(p, "stop_requested")
    reason = None
    try:
        wait_job(p)
    except SchedulerStoppedError as error:
        reason = str(error)
    p.ctx.gates.release("hold")
    stopper.join(LIMIT)
    last = p.log.read_all()[-1]
    alive = sum(t.is_alive() for t in p.scheduler._threads)
    return outcome(config(), "1 held, 2 queued, graceful stop, 1 more job, release",
                   "New job rejected; 3 jobs drain; workers joined; files closed; 0 left",
                   {"rejection": reason, "completed": sum(j.state is JobState.COMPLETED for j in jobs),
                    "workers_alive": alive, "log_closed": p.log.closed, "final_event": last["event"],
                    "final_queued": last["queued"], "final_running": last["running"]},
                   bool(reason) and all_completed(jobs) and alive == 0 and p.log.closed
                   and last["event"] == "stopped" and last["queued"] == last["running"] == 0)


# T19-T25: experiments. The faulty code in T19 and T20 exists only here.


def race(p: Platform, increments: int, locked: bool) -> int:
    """Two threads increment one counter. Unlocked, barriers force a stale read."""
    counter, lock, together = [0], threading.Lock(), threading.Barrier(2)

    def worker(name: int) -> None:
        for step in range(increments):
            if locked:
                with lock:
                    counter[0] += 1
                continue
            together.wait()
            old = counter[0]
            together.wait()  # Both threads now hold the same old value.
            counter[0] = old + 1
            p.log.append("race_write", thread=name, step=step + 1, read=old, wrote=old + 1)

    threads = [threading.Thread(target=worker, args=(n,)) for n in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    p.log.append("race_result", locked=locked, final=counter[0], expected=2 * increments)
    return counter[0]


@case("T19")
def t19(c: CaseContext) -> dict:
    p = c.platform()
    unlocked, locked = race(p, 100, False), race(p, 100, True)
    return outcome({"threads": 2, "increments": 100}, "Unlocked with barriers, then locked",
                   "Unlocked run loses updates; locked run gives 200",
                   {"unlocked": unlocked, "lost_updates": 200 - unlocked, "locked": locked},
                   unlocked < 200 and locked == 200)


def deadlock(p: Platform, timeout_ms: int) -> dict:
    """Opposite lock orders with a timeout on the second lock."""
    locks = {"A": threading.Lock(), "B": threading.Lock()}
    both_hold_one = threading.Barrier(2)
    timeouts: list[str] = []

    def worker(first: str, second: str) -> None:
        name = f"{first} then {second}"
        with locks[first]:
            p.log.append("unordered_acquired", thread=name, lock=first)
            both_hold_one.wait()
            if locks[second].acquire(timeout=timeout_ms / 1000):
                p.log.append("unordered_acquired", thread=name, lock=second)
                locks[second].release()
            else:
                timeouts.append(name)
                p.log.append("unordered_timeout", thread=name, lock=second, timeout_ms=timeout_ms)
        p.log.append("unordered_released", thread=name, lock=first)

    began = clock()
    threads = [threading.Thread(target=worker, args=pair) for pair in (("A", "B"), ("B", "A"))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return {"timeouts": len(timeouts), "blocked_ms": round((clock() - began) * 1000, 1)}


@case("T20")
def t20(c: CaseContext) -> dict:
    p = c.platform(workers=2)
    broken = deadlock(p, 200)
    jobs, elapsed = _ordered_pair(p)
    return outcome({"timeout_ms": 200, "workers": 2}, "A then B against B then A",
                   "Timeout breaks the circular wait; common order lets both jobs finish",
                   {**broken, "ordered_jobs_completed": sum(
                       j.state is JobState.COMPLETED for j in jobs),
                    "ordered_ms": round(elapsed * 1000, 1)},
                   broken["timeouts"] >= 1 and all_completed(jobs))


@case("T21")
def t21(c: CaseContext) -> dict:
    rows, summary = _benchmark(c, [1, 2, 4, 8])
    speedup = summary[0]["median_elapsed_s"] / summary[3]["median_elapsed_s"]
    text = (f"Eight workers gave a {speedup:.2f}x speedup. Twelve jobs on eight workers need two "
            "waves (8 + 4), so the ideal is 12 / 2 = 6x, not 8x; four workers are idle in the "
            "second wave, and dispatch adds a small overhead.")
    return outcome({"workers": [1, 2, 4, 8], "capacity": 20, "policy": "fcfs", "trials": 3},
                   "12 x W(250), preloaded", "12 raw runs and four median rows",
                   {"raw_runs": len(rows), "summary": summary, "explanation": text},
                   len(rows) == 12 and len(summary) == 4 and all(r["completed"] == 12 for r in rows))


WORKLOADS = {"cpu": ("counter", {"increments": 10_000}),
             "file_io": ("file_io", {"cycles": 12, "bytes": 4096})}


def workload_run(c: CaseContext, name: str, workers: int, trial: int) -> dict:
    p = c.platform(workers=workers)
    type, params = WORKLOADS[name]
    p.scheduler.pause_dispatch()
    jobs = [p.scheduler.submit(type, params) for _ in range(12)]
    cpu = time.process_time()
    p.scheduler.resume_dispatch()
    finish(p)
    cpu = time.process_time() - cpu
    elapsed = max(j.finished_at for j in jobs) - events(p, "dispatch_released")[0]["t"]
    return {"workload": name, "workers": workers, "trial": trial,
            "completed": sum(j.state is JobState.COMPLETED for j in jobs),
            "elapsed_s": round(elapsed, 4), "process_cpu_s": round(cpu, 4),
            "trace_ref": c.traces[-1]}


@case("T22")
def t22(c: CaseContext) -> dict:
    rows = [workload_run(c, name, workers, trial)
            for name in WORKLOADS for workers in (1, 4) for trial in (1, 2, 3)]
    summary = medians(rows, ["workload", "workers"], ["elapsed_s", "process_cpu_s"])
    c.table("t22_runs.csv", rows)
    c.table("t22_summary.csv", summary)
    return outcome({"workers": [1, 4], "trials": 3, "jobs": 12},
                   "10,000 locked increments against 12 write-sync-read cycles of 4 KiB",
                   "Elapsed and process CPU time for both workloads, 12 raw runs",
                   {"raw_runs": len(rows), "summary": summary,
                    "note": "The process CPU clock advances in steps of about 16 ms on Windows."},
                   len(rows) == 12 and all(r["completed"] == 12 for r in rows))


@case("T23")
def t23(c: CaseContext) -> dict:
    observed, passed, _ = _budget_case(c, 8, 6, 4, 9)
    return outcome(config(3, 100, budget_mib=8), "6 MiB held, then 4 MiB and 9 MiB (simulated)",
                   "4 MiB waits then completes; 9 MiB rejected; usage returns to 0",
                   observed, passed)


def fault_mix(p: Platform, types: list[str]) -> dict:
    jobs = [p.scheduler.submit(t, {"units": 1, **({"a": 7, "b": 5} if t == "child" else {})})
            for t in types]
    began = clock()
    finish(p)
    exits = events(p, "child_exited")
    codes = [e["exit_code"] for e in exits]
    return {"sums_of_12": sum(j.result == 12 for j in jobs), "exits_with_2": codes.count(2),
            "failure_diagnostics": [e["stderr"] for e in exits if e["exit_code"] == 2],
            "states": [j.state.value for j in jobs], "usage_final": p.ctx.budget.usage(),
            "elapsed_ms": round((clock() - began) * 1000, 1)}


@case("T24")
def t24(c: CaseContext) -> dict:
    p = c.platform(workers=3, capacity=100)
    observed = fault_mix(p, ["child", "fail", "child"] * 2)
    return outcome(config(3, 100, budget=4), "Success, error, success, twice",
                   "Four sums of 12, two exits with code 2, usage back to 0", observed,
                   observed["states"] == ["completed", "failed", "completed"] * 2
                   and observed["sums_of_12"] == 4 and observed["exits_with_2"] == 2
                   and len(observed["failure_diagnostics"]) == 2
                   and all(observed["failure_diagnostics"])
                   and observed["usage_final"] == 0)


def monitored_run(p: Platform, jobs: int = 90) -> tuple[list[dict], dict]:
    monitor = Monitor()
    time.sleep(0.5)
    p.scheduler.pause_dispatch()
    submitted = [p.scheduler.submit("counter", {"increments": 10_000}) for _ in range(jobs)]
    monitor.enter("during")
    p.scheduler.resume_dispatch()
    finish(p)
    monitor.enter("after")
    time.sleep(0.5)
    samples = monitor.stop()
    for sample in samples:
        p.log.append("resource_sample", **sample)
    result = {"completed": sum(j.state is JobState.COMPLETED for j in submitted)}
    for phase in ("before", "during", "after"):
        rows = [s for s in samples if s["phase"] == phase]
        result[phase] = {"samples": len(rows)}
        if rows:
            result[phase]["mean_cpu_percent"] = round(
                statistics.mean(s["cpu_percent"] for s in rows), 1)
            result[phase]["max_rss_mib"] = max(s["rss_mib"] for s in rows)
    result["elapsed_s"] = round(max(j.finished_at for j in submitted)
                                - min(j.started_at for j in submitted), 4)
    return samples, result


@case("T25")
def t25(c: CaseContext) -> dict:
    p = c.platform(workers=3, capacity=100)
    samples, observed = monitored_run(p)
    c.table("t25_samples.csv", samples)
    observed["note"] = "100 % CPU means one fully used core."
    return outcome(config(3, 100, sample_interval_ms=100), "90 jobs x 10,000 increments",
                   "Timestamped CPU % and RSS samples before, during and after",
                   observed, observed["completed"] == 90
                   and all(observed[phase]["samples"] for phase in ("before", "during", "after")))
