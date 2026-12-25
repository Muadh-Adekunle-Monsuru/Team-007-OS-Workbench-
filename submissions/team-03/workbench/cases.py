"""Test Center: T01-T25. Settings and inputs come from inputs/cases.json.

Each test starts fresh engines, submits real jobs and checks the result against
job records and the trace. A check that is not met is recorded as a failure.
"""
import json
import math
import os
import queue
import statistics
import threading
import time

import psutil

from .engine import COMPLETED, FAILED, Rejected
from .trace import now_ms, wall


class Context:
    """What a test needs: engines, checks, observations and tables for export."""

    def __init__(self, new_engine, case, trace):
        self.new_engine, self.case, self.trace = new_engine, case, trace
        self.settings, self.input = case["settings"], case["input"]
        self.checks, self.observed, self.tables = [], {}, {}

    def engine(self, label="", **override):
        run = self.case["id"] + (f"/{label}" if label else "")
        return Running(self.new_engine(self.trace, run, **{**self.settings, **override}))

    def check(self, name, ok):
        self.checks.append({"check": name, "ok": bool(ok)})
        self.trace.emit("CHECK", self.case["id"], ok=bool(ok), check=name)


class Running:
    """with-block around an engine: always opens the gates, drains and joins."""

    def __init__(self, engine):
        self.engine = engine

    def __enter__(self):
        return self.engine

    def __exit__(self, *exc):
        self.engine.release()
        self.engine.request_stop()
        if not self.engine.join():
            raise TimeoutError(f"{self.engine.run}: workers did not stop before the join deadline")


def reject_reason(engine, *args, **kwargs):
    """Submit a job that should be refused. Return the reason, or None if it was accepted."""
    try:
        engine.submit(*args, **kwargs)
        return None
    except Rejected as e:
        return str(e)


def submit(engine, job, **kwargs):
    return engine.submit(job["type"], job["params"], **kwargs)


def peak_overlap(jobs):
    """Largest number of execution intervals open at the same time."""
    edges = sorted([(j.started, 1) for j in jobs] + [(j.finished, -1) for j in jobs])
    peak = now = 0
    for _, step in edges:
        now += step
        peak = max(peak, now)
    return peak


def start_order(jobs):
    return [j.tag for j in sorted(jobs, key=lambda j: j.started)]


def all_completed(jobs):
    return all(j.state == COMPLETED for j in jobs)


# ---- T01-T10: queue and scheduling --------------------------------------------

def t01(c):
    with c.engine() as e:
        job = submit(e, c.input["submit"][0])
        e.wait_done()
    states = [ev["event"] for ev in c.trace.select("JOB_QUEUED", "JOB_RUNNING", "JOB_COMPLETED")
              if ev["job"] == job.id]
    c.observed = {"job": job.id, "states": states, "waited_ms": round(job.started - job.submitted, 1),
                  "ran_ms": round(job.finished - job.started, 1)}
    c.check("states are Queued, Running, Completed",
            states == ["JOB_QUEUED", "JOB_RUNNING", "JOB_COMPLETED"])
    c.check("timestamps are ordered", job.submitted <= job.started < job.finished)
    c.check("it ran for at least the requested wait",
            job.finished - job.started >= job.params["ms"] - 1)


def t02(c):
    bad, good = c.input["submit"]
    with c.engine() as e:
        reason = reject_reason(e, bad["type"], bad["params"])
        job = submit(e, good)
        e.wait_done()
    c.observed = {"rejection": reason, "accepted": [j.id for j in e.history], "state": job.state}
    c.check("negative wait rejected with a reason", reason and "ms" in reason)
    c.check("only the valid job entered the queue", len(c.trace.select("JOB_QUEUED")) == 1)
    c.check("the valid job completed", job.state == COMPLETED)


def t03(c):
    n = c.input["count"]
    with c.engine() as e:
        jobs = [submit(e, c.input["job"]) for _ in range(n)]
        e.wait_done()
    ends = [ev["job"] for ev in c.trace.select("JOB_COMPLETED", "JOB_FAILED")]
    c.observed = {"accepted": len(jobs), "distinct_ids": len({j.id for j in jobs}),
                  "terminal_records": len(ends)}
    c.check(f"{n} distinct IDs", len({j.id for j in jobs}) == n)
    c.check("one terminal record per ID", sorted(ends) == sorted(j.id for j in jobs))


def six_jobs(c, peak):
    with c.engine() as e:
        jobs = [submit(e, c.input["job"]) for _ in range(c.input["count"])]
        e.wait_done()
    c.observed = {"completed": sum(j.state == COMPLETED for j in jobs),
                  "peak_running": e.peak_running, "peak_overlap_from_timestamps": peak_overlap(jobs),
                  "elapsed_ms": round(max(j.finished for j in jobs) - jobs[0].started),
                  "worker_of_each_job": {j.id: j.worker for j in jobs}}
    c.check("all six completed", all_completed(jobs))
    c.check(f"peak running count is {peak}", e.peak_running == peak)
    c.check(f"timestamps agree: at most {peak} at once", peak_overlap(jobs) == peak)


def t04(c):
    six_jobs(c, 1)


def t05(c):
    six_jobs(c, 3)


def t06(c):
    with c.engine() as e:
        held = submit(e, c.input["hold"], hold=True)
        e.wait_until(lambda: held.state == "Running")
        accepted, reasons = [held], []
        for job in c.input["then"]:
            try:
                accepted.append(submit(e, job))
            except Rejected as r:
                reasons.append(str(r))
        waiting = len(e.queue)
        e.release(held.id)
        e.wait_done()
    c.observed = {"waiting_while_held": waiting, "rejections": reasons,
                  "completed": [j.id for j in accepted if j.state == COMPLETED]}
    c.check("two jobs queued behind the held job", waiting == 2)
    c.check("the third was rejected: queue full", len(reasons) == 1 and "queue full" in reasons[0])
    c.check("all three accepted jobs finished", len(accepted) == 3 and all_completed(accepted))


def t07(c):
    with c.engine() as e:
        if not e.wait_until(lambda: e.worker_state["W1"]["state"] == "idle"):
            raise TimeoutError("worker did not become idle")
        time.sleep(c.input["idle_ms"] / 1000)
        job = submit(e, c.input["then"])
        e.wait_done()
    events = c.trace.select("WORKER_BLOCK", "JOB_QUEUED", "WORKER_WAKE", "JOB_RUNNING", run=e.run)
    # Only the first idle interval can explain this arrival. Shutdown wakes the worker again.
    interval = events[:4]
    c.observed = {"events": [ev["event"] for ev in interval],
                  "trace_lines": [ev["n"] for ev in interval]}
    blocked = c.observed["events"] == ["WORKER_BLOCK", "JOB_QUEUED", "WORKER_WAKE", "JOB_RUNNING"]
    if blocked:
        block, arrival, wake_event, running = interval
        blocked = (block["detail"]["reason"] == "queue empty"
                   and block["worker"] == wake_event["worker"] == running["worker"] == job.worker
                   and arrival["job"] == running["job"] == job.id)
    c.check("the idle worker blocked, then woke on this job's arrival", blocked)
    c.check("the job completed", job.state == COMPLETED)
    if not blocked:
        return
    wake = wake_event["detail"]
    c.observed.update(wake, worker=job.worker, reason=block["detail"]["reason"],
                      arrival_to_start_ms=round(job.started - job.submitted, 3))
    c.check("the worker slept through the idle period", wake["slept_ms"] >= c.input["idle_ms"] - 5)
    c.check("it woke once, on arrival (no polling)", wake["wakeups"] == 1)
    c.check("it used under 5 ms of CPU while waiting", wake["cpu_ms"] < 5)


def t08(c):
    clients, each = c.input["clients"], c.input["jobs_per_client"]
    start = threading.Barrier(clients, timeout=5)
    cancelled = threading.Event()
    rejections = queue.SimpleQueue()
    failures = queue.SimpleQueue()

    def client(name):
        try:
            start.wait()
            for i in range(each):
                if cancelled.is_set():
                    return
                try:
                    submit(e, c.input["job"], tag=f"{name}-{i:02}")
                except Rejected as r:
                    rejections.put(str(r))
        except Exception as exc:
            failures.put((name, exc))
            cancelled.set()
            start.abort()

    with c.engine() as e:
        threads = []
        deadline = time.monotonic() + 10
        try:
            for k in range(clients):
                name = f"client{k + 1}"
                thread = threading.Thread(target=client, args=(name,), name=name, daemon=True)
                thread.start()
                threads.append(thread)
            for thread in threads:
                thread.join(max(0, deadline - time.monotonic()))
            pending = [thread.name for thread in threads if thread.is_alive()]
            if pending:
                raise TimeoutError(f"clients did not finish: {pending}")
        finally:
            cancelled.set()
            start.abort()
            for thread in threads:
                if thread.is_alive():
                    thread.join(1)
        if not failures.empty():
            name, exc = failures.get_nowait()
            raise RuntimeError(f"{name} failed: {type(exc).__name__}: {exc}") from exc
        if not e.wait_done():
            raise TimeoutError("client jobs did not finish")
    arrivals = [ev["detail"]["tag"].split("-")[0] for ev in c.trace.select("JOB_QUEUED")]
    done = [j.tag for j in e.history if j.state == COMPLETED]
    runs = [ev["job"] for ev in c.trace.select("JOB_RUNNING")]
    want = {f"client{k + 1}-{i:02}" for k in range(clients) for i in range(each)}
    c.observed = {"completions": len(done), "distinct_tags": len(set(done)), "rejected": rejections.qsize(),
                  "executions": len(runs),
                  "client_switches_in_arrival_order": sum(a != b for a, b in zip(arrivals, arrivals[1:]))}
    c.check("no submissions were rejected", rejections.empty())
    c.check("every tag has exactly one completion", len(done) == len(want) and set(done) == want)
    c.check("no job ran twice", len(runs) == len(set(runs)) == len(want))


def t09(c):
    with c.engine(hold_dispatch=True) as e:
        jobs = [submit(e, c.input["job"], tag=tag, priority=p) for tag, p in c.input["jobs"]]
        e.release_dispatch()
        e.wait_done()
    c.observed = {"start_order": start_order(jobs), "priorities": {j.tag: j.priority for j in jobs}}
    c.check("started A, B, C", start_order(jobs) == ["A", "B", "C"])


def t10(c):
    with c.engine() as e:
        tag, p = c.input["held_job"]
        a = submit(e, c.input["job"], tag=tag, priority=p, hold=True)
        e.wait_until(lambda: a.state == "Running")
        rest = [submit(e, c.input["job"], tag=t, priority=q) for t, q in c.input["jobs"]]
        e.release(a.id)
        e.wait_done()
    c.observed = {"start_order": start_order([a] + rest),
                  "priorities": {j.tag: j.priority for j in [a] + rest}}
    c.check("A finished before any other job started", a.finished <= min(j.started for j in rest))
    c.check("then C, D, B", start_order(rest) == ["C", "D", "B"])


# ---- T11-T18: concurrency, resources, shutdown ----------------------------------

def hold_first(engine, submit_one, count):
    """Submit count jobs. Hold one per worker first, so every worker takes part."""
    n = min(engine.n_workers, count)
    first = [submit_one(True) for _ in range(n)]
    engine.wait_until(lambda: len(engine.running) == n)
    rest = [submit_one(False) for _ in range(count - n)]
    engine.release()
    engine.wait_done()
    return first + rest


def t11(c):
    totals, workers = [], []
    for r in range(1, c.input["runs"] + 1):
        with c.engine(f"run{r}") as e:
            start = e.counter
            jobs = hold_first(e, lambda h: e.submit(
                "cpu", {"increments": c.input["increments"]}, hold=h), c.input["jobs"])
        totals.append(e.counter)
        workers.append(len({j.worker for j in jobs}))
        c.check(f"run {r}: started at 0, all jobs completed", start == 0 and all_completed(jobs))
    want = c.input["jobs"] * c.input["increments"]
    c.observed = {"final_values": totals, "workers_used": workers,
                  "protection": "counter_lock (threading.Lock) around read-add-write"}
    c.check(f"every run ends at {want}", all(t == want for t in totals))
    c.check("at least two workers took part", min(workers) >= 2)


def t12(c):
    with c.engine() as e:
        jobs = hold_first(e, lambda h: e.submit("file", {"text": c.input["text"]}, hold=h),
                          c.input["jobs"])
        lines = e.records_path.read_text(encoding="utf-8").splitlines()
    good, broken = [], 0
    for line in lines:
        try:
            record = json.loads(line)
            good.append(record["id"])
            broken += record != {"id": record["id"], "text": c.input["text"]}
        except (ValueError, KeyError, TypeError):
            broken += 1
    workers = len({j.worker for j in jobs})
    c.observed = {"lines": len(lines), "invalid_lines": broken, "distinct_ids": len(set(good)),
                  "workers_used": workers}
    c.check("every line is a valid record", broken == 0)
    c.check("records match the accepted IDs exactly", sorted(good) == sorted(j.id for j in jobs))
    c.check("at least two workers took part", workers >= 2)


def lock_events(c, run, jobs):
    """Require a complete, ordered lock lifecycle for each expected job."""
    events = {job.id: [] for job in jobs}
    for ev in c.trace.select("LOCK_ACQUIRED", "LOCK_RELEASED", run=run):
        if ev["job"] in events:
            events[ev["job"]].append((ev["event"], ev["detail"]["lock"]))
    return events


def ordered_locks(events):
    expected = [("LOCK_ACQUIRED", "A"), ("LOCK_ACQUIRED", "B"),
                ("LOCK_RELEASED", "B"), ("LOCK_RELEASED", "A")]
    return len(events) == 2 and all(sequence == expected for sequence in events.values())


def t13(c):
    times, workers, rounds = [], set(), []
    releases = 0
    with c.engine() as e:
        for number in range(1, c.input["rounds"] + 1):
            e.hold_dispatch()
            jobs = [e.submit("locks", {"request": r, "hold_ms": c.input["hold_ms"]})
                    for r in c.input["requests"]]
            start = e.release_dispatch()
            drained = e.wait_done(c.input["limit_ms"] / 1000)
            elapsed = now_ms() - start
            times.append(round(elapsed, 1))
            workers.update(j.worker for j in jobs if j.worker is not None)
            events = lock_events(c, e.run, jobs)
            releases += sum(kind == "LOCK_RELEASED" for seq in events.values() for kind, _ in seq)
            rounds.append({"round": number, "jobs": events, "finished": drained and all_completed(jobs),
                           "within_limit": elapsed < c.input["limit_ms"], "ordered": ordered_locks(events)})
            if not drained:
                break
    complete = len(rounds) == c.input["rounds"]
    ordered = complete and all(r["ordered"] for r in rounds)
    c.observed = {"round_ms": times, "jobs": sum(len(r["jobs"]) for r in rounds),
                  "all_took_A_before_B": ordered, "rounds": rounds,
                  "releases": releases, "workers_used": len(workers)}
    c.check("both jobs finished in every round", complete and all(r["finished"] for r in rounds))
    c.check("each job acquired A then B and released B then A in every round", ordered)
    c.check("each round took under 5 s", complete and all(r["within_limit"] for r in rounds))
    c.check("at least two workers took part", len(workers) >= 2)


def t14(c):
    with c.engine() as e:
        job = e.submit("child", dict(c.input))
        e.wait_done()
    r = c.observed = job.result or {"error": job.error}
    c.check("parent and child PIDs differ", r.get("parent_pid") == os.getpid() != r.get("child_pid"))
    c.check("reply is 12", r.get("reply") == 12)
    c.check("exit code 0 was collected", r.get("exit_code") == 0)


def t15(c):
    with c.engine() as e:
        bad = e.submit("child", c.input["first"], units=1)
        e.wait_done()
        used_after = e.used
        good = e.submit("child", c.input["second"], units=1)
        e.wait_done()
        alive = all(t.is_alive() for t in e.threads)
    c.observed = {"first": {"state": bad.state, "error": bad.error, **(bad.result or {})},
                  "second": {"state": good.state, **(good.result or {})},
                  "units_in_use_after_failure": used_after}
    c.check("the first job failed with exit code 2",
            bad.state == FAILED and (bad.result or {}).get("exit_code") == 2)
    c.check("its resources were released", used_after == 0)
    c.check("the second job returned 12", good.state == COMPLETED and good.result["reply"] == 12)
    c.check("same service, all workers alive", alive)


def budget_case(c, hold, fits, too_big):
    with c.engine() as e:
        first = submit(e, c.input["job"], units=hold, hold=True, tag="first")
        e.wait_until(lambda: first.state == "Running")
        second = submit(e, c.input["job"], units=fits, tag="second")
        waited = e.wait_until(lambda: second.waiting_for_budget, 5) and second.state == "Queued"
        reason = reject_reason(e, c.input["job"]["type"], c.input["job"]["params"], units=too_big)
        e.release(first.id)
        e.wait_done()
    unit = c.settings.get("unit", "units")
    c.observed = {"second_job_waited": waited, "rejection": reason, f"peak_{unit}": e.peak_used,
                  f"lowest_{unit}": e.min_used, f"final_{unit}": e.used,
                  "second_job_started_after_release": second.started >= first.finished}
    c.check(f"the {fits}-{unit} job waited while {hold} were in use", waited)
    c.check("it ran after the release", second.state == COMPLETED and second.started >= first.finished)
    c.check(f"the {too_big}-{unit} request was rejected as impossible", reason and "impossible" in reason)
    c.check("usage stayed within the budget and returned to 0",
            0 <= e.min_used and e.peak_used <= e.budget and e.used == 0)


def t16(c):
    budget_case(c, c.input["hold_units"], *c.input["then_units"])


def t23(c):
    budget_case(c, c.input["hold_mib"], *c.input["then_mib"])


def timed_run(c, label, workers, jobs):
    """Preload jobs, release dispatch, measure until the last completion."""
    if len(jobs) != 12:
        raise ValueError(f"{label}: expected 12 jobs, got {len(jobs)}")
    with c.engine(label, workers=workers, hold_dispatch=True) as e:
        accepted = [submit(e, job) for job in jobs]
        cpu_start = time.process_time()
        start = e.release_dispatch()
        drained = e.wait_done()
        cpu = time.process_time() - cpu_start
        completed = sum(j.state == COMPLETED for j in accepted)
        if not drained or completed != len(jobs):
            raise RuntimeError(f"{e.run}: incomplete trial ({completed}/12 completed, drained={drained})")
    elapsed = (max(j.finished for j in accepted) - start) / 1000
    if elapsed <= 0 or cpu < 0 or any(j.started < start or j.finished < j.started for j in accepted):
        raise ValueError(f"{e.run}: invalid benchmark timestamps")
    return {"workers": workers, "jobs_completed": completed,
            "elapsed_s": elapsed, "throughput_jobs_s": completed / elapsed,
            "mean_queue_wait_ms": statistics.mean(j.started - start for j in accepted),
            "process_cpu_s": cpu}


METRICS = ("elapsed_s", "throughput_jobs_s", "mean_queue_wait_ms", "process_cpu_s")


def medians(rows):
    if len(rows) != 3 or any(r["jobs_completed"] != 12 for r in rows):
        raise ValueError("expected three complete trials of 12 jobs each")
    return {m: statistics.median(r[m] for r in rows) for m in METRICS}


def benchmark(c):
    runs, summary = [], []
    jobs = [c.input["job"]] * c.input["jobs"]
    for w in c.settings["workers"]:
        rows = []
        for trial in range(1, c.input["trials"] + 1):
            label = f"w{w}r{trial}"
            rows.append({"trial": trial, "trace_run": f"{c.case['id']}/{label}",
                         **timed_run(c, label, w, jobs)})
        runs += rows
        summary.append({"workers": w, "trials": len(rows), **medians(rows)})
    base = summary[0]["elapsed_s"]
    for row in summary:
        row["speedup"] = base / row["elapsed_s"]
    c.tables = {"runs": runs, "summary": summary}
    expected_runs = 9 if c.case["id"] == "T17" else 12
    c.check(f"{expected_runs} raw runs, each completed the same 12 jobs",
            len(runs) == expected_runs and all(r["jobs_completed"] == 12 for r in runs))
    c.check("one summary row per setting", len(summary) == len(c.settings["workers"]))
    return summary


def t17(c):
    s = benchmark(c)
    c.observed = {"median_elapsed_s": {r["workers"]: r["elapsed_s"] for r in s},
                  "more_workers_finished_sooner": s[0]["elapsed_s"] > s[1]["elapsed_s"] > s[2]["elapsed_s"],
                  "finding": f"Median elapsed time was {s[0]['elapsed_s']:.2f} s with one worker "
                             f"and {s[-1]['elapsed_s']:.2f} s with four ({s[-1]['speedup']:.2f}x). "
                             "Four workers can overlap the waits in three batches of four."}


def t21(c):
    s = benchmark(c)
    last = s[-1]
    c.observed = {"median_elapsed_s": {r["workers"]: r["elapsed_s"] for r in s},
                  "speedup": {r["workers"]: r["speedup"] for r in s},
                  "eight_worker_speedup_between_1_and_8": 1 < last["speedup"] < 8,
                  "finding": f"Eight workers measured {last['speedup']:.2f}x speedup. "
                             "Twelve equal waits need two batches (8, then 4), giving an ideal "
                             "12/2 = 6x speedup. Four workers are idle in the second batch."}


def t18(c):
    with c.engine() as e:
        first = submit(e, c.input["hold"], hold=True)
        e.wait_until(lambda: first.state == "Running")
        jobs = [first] + [submit(e, j) for j in c.input["queue"]]
        e.request_stop()
        reason = reject_reason(e, c.input["after_stop"]["type"], c.input["after_stop"]["params"])
        e.release(first.id)
        joined = e.join()
    end = c.trace.select("ENGINE_STOPPED")[-1]["detail"]
    c.observed = {"rejection": reason, "completed": [j.id for j in jobs if j.state == COMPLETED], **end}
    c.check("the late job was rejected", reason and "shutting down" in reason)
    c.check("all three accepted jobs completed", len(jobs) == 3 and all_completed(jobs))
    c.check("workers joined and files closed", joined and end["files_closed"])
    c.check("final log shows 0 waiting, 0 running", end["waiting"] == 0 == end["running"])


# ---- T19-T25: experiments ---------------------------------------------------------

def race_run(c, label, rounds, locked):
    with c.engine(label, experimental=True) as e:
        jobs = [e.submit("race", {"rounds": rounds, "locked": locked}) for _ in range(2)]
        if not e.wait_done():
            raise TimeoutError("race workload did not finish")
    return e.counter, all_completed(jobs)


def t19(c):
    n = c.input["rounds"]
    want = c.input["threads"] * n
    unlocked, ok1 = race_run(c, "unlocked", n, False)
    locked, ok2 = race_run(c, "locked", n, True)
    c.observed = {"expected": want, "unlocked": unlocked, "lost_updates": want - unlocked,
                  "locked": locked}
    c.check("both runs finished", ok1 and ok2)
    c.check("the unlocked run lost updates", unlocked < want)
    c.check(f"the locked run gives {want}", locked == want)


def deadlock_run(c, label, timeout_ms):
    with c.engine(label, experimental=True) as e:
        jobs = [e.submit("deadlock", {"request": r, "timeout_ms": timeout_ms})
                for r in c.input["requests"]]
        if not e.wait_done():
            raise TimeoutError("deadlock workload did not finish")
    return jobs


def t20(c):
    timeout = c.input["timeout_ms"]
    bad = deadlock_run(c, "opposite", timeout)
    with c.engine("ordered") as e:
        good = [e.submit("locks", {"request": r, "hold_ms": 50}) for r in c.input["requests"]]
        e.wait_done()
    waits = [(j.result or {}).get("waited_ms") for j in bad]
    events = lock_events(c, e.run, good)
    c.observed = {"opposite_order": [j.error for j in bad], "waited_ms": waits,
                  "common_order": [j.state for j in good], "ordered_locks": events}
    c.check("opposite order: both jobs hit the timeout",
            all(j.state == FAILED and "circular wait" in j.error for j in bad))
    c.check("both waited about the configured timeout",
            all(w is not None and w >= timeout - 5 for w in waits))
    c.check("common order: both jobs finished", all_completed(good))
    c.check("common order: both jobs acquired A then B and released B then A", ordered_locks(events))


def t22(c):
    runs, summary = [], []
    for kind in ("cpu", "fileio"):
        jobs = [{"type": kind, "params": c.input[kind]}] * c.input["jobs"]
        for w in c.settings["workers"]:
            rows = []
            for trial in range(1, c.input["trials"] + 1):
                label = f"{kind}-w{w}r{trial}"
                rows.append({"workload": kind, "trial": trial, "trace_run": f"T22/{label}",
                             **timed_run(c, label, w, jobs)})
            runs += rows
            summary.append({"workload": kind, "workers": w, "trials": len(rows), **medians(rows)})
    c.tables = {"runs": runs, "summary": summary}
    row = {(r["workload"], r["workers"]): r for r in summary}
    lo, hi = c.settings["workers"]
    ratio = {k: row[k, lo]["elapsed_s"] / row[k, hi]["elapsed_s"] for k in ("cpu", "fileio")}
    c.observed = {"median_elapsed_ms": {f"{k} w{w}": r["elapsed_s"] * 1000
                                        for (k, w), r in row.items()},
                  "median_cpu_ms": {f"{k} w{w}": r["process_cpu_s"] * 1000
                                    for (k, w), r in row.items()},
                  f"speedup_{lo}_to_{hi}_workers": ratio}
    c.check("12 runs, all jobs completed",
            len(runs) == 12 and all(r["jobs_completed"] == c.input["jobs"] for r in runs))
    c.check("elapsed and CPU time recorded for every run",
            all(r["elapsed_s"] > 0 and r["process_cpu_s"] >= 0 for r in runs))


def t24(c):
    a, b = c.input["a"], c.input["b"]
    with c.engine() as e:
        jobs = [e.submit("child", {"a": a, "b": b, "exit_code": code}, units=c.input["units"])
                for _ in range(c.input["repeat"]) for code in c.input["pattern"]]
        e.wait_done()
        used = e.used
    sums = [j.result["reply"] for j in jobs if j.state == COMPLETED]
    codes = [(j.result or {}).get("exit_code") for j in jobs if j.state == FAILED]
    c.observed = {"states": [j.state for j in jobs], "sums": sums, "failed_exit_codes": codes,
                  "final_units": used}
    c.check("four sums of 12", sums == [12] * 4)
    c.check("two exits with code 2", codes == [2, 2])
    c.check("resource usage returned to 0", used == 0)


PHASES = ("before", "during", "after")


class Monitor:
    """Samples this process: CPU % since the previous sample and resident memory."""

    def __init__(self, engine, period_ms):
        if period_ms <= 0:
            raise ValueError("sample period must be positive")
        self.engine, self.period, self.rows = engine, period_ms / 1000, []
        self.phase, self._stop, self._lock = "before", threading.Event(), threading.Lock()
        self._process = psutil.Process()
        self._failure = None
        self._thread = threading.Thread(target=self._loop, name="resource-monitor", daemon=True)

    def __enter__(self):
        self._last = (now_ms(), time.process_time())
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.stop()
        if exc[0] is None:
            self.sample()  # Include the final partial interval of the after phase.

    def _check_failure(self):
        if self._failure is not None:
            raise RuntimeError(f"resource sampler failed: {self._failure}") from self._failure

    def _sample(self):
        """Caller holds the lock. The interval ends at the next interval's start."""
        start_ms, start_cpu = self._last
        t_ms, cpu = now_ms(), time.process_time()
        elapsed = (t_ms - start_ms) / 1000
        cpu_used = cpu - start_cpu
        if elapsed <= 0 or cpu_used < 0:
            raise ValueError(f"invalid {self.phase} resource interval")
        row = {"wall": wall(), "start_ms": start_ms, "t_ms": t_ms, "phase": self.phase,
               "elapsed_s": elapsed, "process_cpu_s": cpu_used,
               "cpu_percent": 100 * cpu_used / elapsed,
               "rss_mib": self._process.memory_info().rss / 2 ** 20,
               "jobs_done": len(self.engine.history)}
        self._last = (t_ms, cpu)
        self.rows.append(row)
        self.engine._emit("RESOURCE_SAMPLE", **{k: v for k, v in row.items() if k != "wall"})

    def sample(self):
        with self._lock:
            self._sample()

    def _loop(self):
        try:
            while not self._stop.wait(self.period):
                self.sample()
        except Exception as exc:
            self._failure = exc
            self._stop.set()

    def idle(self, duration_ms):
        if self._stop.wait(duration_ms / 1000):
            self._check_failure()

    def switch(self, phase):
        if not self._lock.acquire(timeout=5):
            raise TimeoutError("resource sampler blocked the phase transition")
        try:
            self._check_failure()
            self._sample()
            self.phase = phase
        finally:
            self._lock.release()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=5)
        if self._thread.is_alive():
            raise TimeoutError("resource sampler did not stop within 5 seconds")
        self._check_failure()


def monitored_run(c, label, jobs, increments, workers=None):
    with c.engine(label, **({"workers": workers} if workers else {})) as e:
        with Monitor(e, c.input["sample_ms"]) as m:
            m.idle(c.input["idle_ms"])
            m.switch("during")
            accepted = [e.submit("cpu", {"increments": increments}) for _ in range(jobs)]
            if not e.wait_done():
                raise TimeoutError("monitored workload did not finish")
            m.switch("after")
            m.idle(c.input["idle_ms"])
    return m.rows, accepted, e


def phase_summary(rows):
    """Aggregate complete, contiguous intervals in chronological phase order."""
    groups = {phase: [] for phase in PHASES}
    fields = ("start_ms", "t_ms", "elapsed_s", "process_cpu_s", "cpu_percent", "rss_mib")
    previous = None
    for row in rows:
        phase = row.get("phase")
        if phase not in groups or (previous and PHASES.index(phase) < PHASES.index(previous["phase"])):
            raise ValueError(f"unexpected resource phase: {phase}")
        if not row.get("wall") or any(not isinstance(row.get(k), (int, float))
                                      or not math.isfinite(row[k]) for k in fields):
            raise ValueError(f"incomplete {phase} resource sample")
        if (row["elapsed_s"] <= 0 or row["process_cpu_s"] < 0 or row["rss_mib"] <= 0
                or row["elapsed_s"] != (row["t_ms"] - row["start_ms"]) / 1000
                or row["cpu_percent"] != 100 * row["process_cpu_s"] / row["elapsed_s"]
                or (previous and row["start_ms"] != previous["t_ms"])):
            raise ValueError(f"invalid or discontinuous {phase} resource sample")
        groups[phase].append(row)
        previous = row
    out = []
    for phase, part in groups.items():
        if not part:
            raise ValueError(f"missing {phase} resource samples")
        elapsed = math.fsum(r["elapsed_s"] for r in part)
        cpu = math.fsum(r["process_cpu_s"] for r in part)
        out.append({"phase": phase, "samples": len(part),
                    "elapsed_s": elapsed, "process_cpu_s": cpu,
                    "mean_cpu_percent": 100 * cpu / elapsed,
                    "max_cpu_percent": max(r["cpu_percent"] for r in part),
                    "max_rss_mib": max(r["rss_mib"] for r in part)})
    return out


def t25(c):
    rows, jobs, e = monitored_run(c, "", c.input["jobs"], c.input["increments"])
    summary = phase_summary(rows)
    c.tables = {"samples": rows, "summary": summary}
    c.observed = {"completed": sum(j.state == COMPLETED for j in jobs), "counter": e.counter,
                  "phases": summary,
                  "cpu_higher_during": summary[1]["mean_cpu_percent"] > max(
                      summary[0]["mean_cpu_percent"], summary[2]["mean_cpu_percent"])}
    c.check("all 90 jobs completed", len(jobs) == 90 and all_completed(jobs))
    c.check("900,000 increments recorded", e.counter == 900000)
    c.check("timestamped CPU and RSS samples exist before, during and after",
            all(p["samples"] > 0 for p in summary))


TESTS = {name.upper(): fn for name, fn in list(globals().items())
         if len(name) == 3 and name[0] == "t" and name[1:].isdigit()}
