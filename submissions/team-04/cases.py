"""T01-T25. Each case drives the real engine and checks what was OBSERVED.

A case receives (svc, c). It calls c.check(name, condition) for every pass
condition and stores evidence in c.observed. Nothing is hard-coded as passed.
"""
import json
import os
import threading
import time
from datetime import datetime, timezone

import experiments as ex
from engine import COMPLETED, FAILED, QUEUED, RUNNING, Rejected

CASES = {}


def case(id, title, settings, action, expected):
    def wrap(fn):
        CASES[id] = dict(id=id, title=title, settings=settings, input=action,
                         expected=expected, fn=fn)
        return fn
    return wrap


class Ctx:
    def __init__(self):
        self.checks, self.observed, self.tables = [], {}, {}

    def check(self, name, ok):
        self.checks.append({"check": name, "ok": bool(ok)})


def refused(eng, *a, **k):
    """Submit something that should be rejected; return the reason."""
    try:
        eng.submit(*a, **k)
    except Rejected as err:
        return str(err)
    return None


def events(eng, *names):
    return [e for e in eng.events if e["event"] in names]


def order(eng):
    return [{"tag": e["tag"], "priority": e["priority"]} for e in events(eng, "dispatch")]


def all_done(jobs):
    return all(j.state == COMPLETED for j in jobs)


def overlaps(jobs):
    s = sorted(jobs, key=lambda j: j.started_ms)
    return sum(b.started_ms < a.finished_ms for a, b in zip(s, s[1:]))


def workers_used(jobs):
    return sorted({j.worker for j in jobs})


ONE = "1 worker, 20 slots, FCFS"
THREE = "3 workers, 100 slots, FCFS"


# ------------------------------------------------------------ T01-T10
@case("T01", "Job lifecycle", ONE, "W(250)", "Queued, Running, Completed; ordered timestamps")
def t01(svc, c):
    eng = svc.configure(workers=1, capacity=20)
    j = eng.submit("wait", {"ms": 250})
    eng.wait_idle()
    c.observed = {"id": j.id, "history": j.history}
    c.check("states are Queued, Running, Completed", [h[0] for h in j.history] == [QUEUED, RUNNING, COMPLETED])
    c.check("timestamps ordered", j.submitted_ms <= j.started_ms < j.finished_ms)
    c.check("ran for at least 249 ms", j.finished_ms - j.started_ms >= 249)


@case("T02", "Input validation", ONE, "W(-1), then W(100)", "Negative rejected with reason; valid job completes")
def t02(svc, c):
    eng = svc.configure(workers=1, capacity=20)
    why = refused(eng, "wait", {"ms": -1})
    j = eng.submit("wait", {"ms": 100})
    eng.wait_idle()
    c.observed = {"rejection": why, "accepted": list(eng.jobs), "state": j.state}
    c.check("negative value rejected with a reason", why and "ms" in why)
    c.check("rejection stored separately", len(eng.rejections) == 1)
    c.check("only the valid job was accepted and completed", list(eng.jobs) == [j.id] and j.state == COMPLETED)


@case("T03", "Unique IDs", ONE, "20 x W(50)", "20 distinct IDs, one terminal record each")
def t03(svc, c):
    eng = svc.configure(workers=1, capacity=20)
    js = [eng.submit("wait", {"ms": 50}) for _ in range(20)]
    eng.wait_idle()
    ends = [e["job"] for e in events(eng, "completed", "failed")]
    c.observed = {"distinct_ids": len({j.id for j in js}), "terminal_records": len(ends)}
    c.check("20 distinct IDs", len({j.id for j in js}) == 20)
    c.check("one terminal record per ID", sorted(ends) == sorted(j.id for j in js))
    c.check("all completed", all_done(js))


@case("T04", "One worker is serial", ONE, "6 x W(300)", "Peak running 1, no overlap")
def t04(svc, c):
    eng = svc.configure(workers=1, capacity=20)
    js = [eng.submit("wait", {"ms": 300}) for _ in range(6)]
    eng.wait_idle()
    c.observed = {"peak_running": eng.peak_running, "overlapping_pairs": overlaps(js)}
    c.check("all six finish", all_done(js))
    c.check("peak running is 1", eng.peak_running == 1)
    c.check("no overlapping intervals", overlaps(js) == 0)


@case("T05", "Three workers overlap", "3 workers, 20 slots, FCFS", "6 x W(300)", "Peak running reaches 3, never more")
def t05(svc, c):
    eng = svc.configure(workers=3, capacity=20)
    js = [eng.submit("wait", {"ms": 300}) for _ in range(6)]
    eng.wait_idle()
    levels = [e["running"] for e in events(eng, "dispatch")]
    c.observed = {"peak_running": eng.peak_running, "running_at_each_dispatch": levels,
                  "workers": workers_used(js)}
    c.check("all six finish", all_done(js))
    c.check("peak is exactly 3", eng.peak_running == 3 and max(levels) == 3)


@case("T06", "Queue full", "1 worker, 2 slots, FCFS", "Hold 1 running W(100); submit 3 more",
      "Two queue, third rejected as queue full; three accepted jobs finish")
def t06(svc, c):
    eng = svc.configure(workers=1, capacity=2)
    a = eng.submit("wait", gate="g")
    eng.wait_running(a)
    b, d = eng.submit("wait"), eng.submit("wait")
    states = [a.state, b.state, d.state]
    why = refused(eng, "wait")
    eng.open_gate("g")
    eng.wait_idle()
    c.observed = {"states_while_held": states, "rejection": why, "completed": sum(j.state == COMPLETED for j in (a, b, d))}
    c.check("one running and two queued", states == [RUNNING, QUEUED, QUEUED])
    c.check("third rejected with queue-full reason", why and "queue full" in why)
    c.check("three accepted jobs finish", all_done([a, b, d]) and len(eng.jobs) == 3)


@case("T07", "Blocking wait when idle", ONE, "Idle 3 s, then W(100)", "Worker sleeps in one wait, wakes on arrival, no polling")
def t07(svc, c):
    eng = svc.configure(workers=1, capacity=20)
    time.sleep(3)
    waits, early = len(events(eng, "worker_wait")), len(events(eng, "worker_wake"))
    j = eng.submit("wait", {"ms": 100})
    eng.wait_idle()
    wake = events(eng, "worker_wake")[0]
    c.observed = {"wait_calls_in_3s": waits, "wakeups_in_3s": early, "slept_ms": wake["slept_ms"],
                  "worker_cpu_ms_while_idle": wake["cpu_ms"],
                  "arrival_to_start_ms": round(j.started_ms - j.submitted_ms, 3)}
    c.check("one blocking wait and no wake-ups while idle", waits == 1 and early == 0)
    c.check("slept about 3 s in a single call", wake["slept_ms"] >= 2900)
    c.check("used under 50 ms CPU while idle", wake["cpu_ms"] < 50)
    c.check("woke after the job arrived and completed it", wake["ms"] >= j.submitted_ms and j.state == COMPLETED)


@case("T08", "Two concurrent clients", "1 worker, 100 slots, FCFS", "2 clients x 50 tagged W(10)", "100 tags match 100 completions, none lost or run twice")
def t08(svc, c):
    eng = svc.configure(workers=1, capacity=100)
    start, errors = threading.Barrier(2), []

    def client(name):
        start.wait(10)
        for i in range(50):
            try:
                eng.submit("wait", {"ms": 10}, tag=f"{name}-{i:02d}")
            except Rejected as err:
                errors.append(str(err))

    ts = [threading.Thread(target=client, args=(n,)) for n in ("c1", "c2")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    eng.wait_idle()
    sent = sorted(f"{n}-{i:02d}" for n in ("c1", "c2") for i in range(50))
    started = sorted(e["tag"] for e in events(eng, "dispatch"))
    ended = sorted(e["tag"] for e in events(eng, "completed"))
    c.observed = {"sent": 100, "dispatched": len(started), "completed": len(ended),
                  "distinct_completed": len(set(ended)), "rejected": len(errors)}
    c.check("every tag completed exactly once", ended == sent)
    c.check("every tag dispatched exactly once", started == sent)


@case("T09", "FCFS order", ONE, "Hold dispatch; A, B, C at priority 3, 1, 2; release", "Dispatch order A, B, C")
def t09(svc, c):
    eng = svc.configure(workers=1, capacity=20, policy="fcfs")
    eng.hold_dispatch()
    js = [eng.submit("wait", priority=p, tag=t) for t, p in (("A", 3), ("B", 1), ("C", 2))]
    started_early = eng.running
    eng.release_dispatch()
    eng.wait_idle()
    c.observed = {"dispatch_log": order(eng)}
    c.check("nothing started while held", started_early == 0)
    c.check("order is A, B, C", [o["tag"] for o in order(eng)] == ["A", "B", "C"])
    c.check("all completed", all_done(js))


@case("T10", "Priority order", "1 worker, 20 slots, priority", "Hold A (3); B, C, D at 2, 1, 1; release A", "A finishes first, then C, D, B")
def t10(svc, c):
    eng = svc.configure(workers=1, capacity=20, policy="priority")
    a = eng.submit("wait", priority=3, tag="A", gate="g")
    eng.wait_running(a)
    rest = [eng.submit("wait", priority=p, tag=t) for t, p in (("B", 2), ("C", 1), ("D", 1))]
    eng.open_gate("g")
    eng.wait_idle()
    ends = [e["tag"] for e in events(eng, "completed")]
    c.observed = {"dispatch_log": order(eng), "finish_order": ends}
    c.check("A finishes first (not interrupted)", ends[0] == "A")
    c.check("then C, D, B", [o["tag"] for o in order(eng)] == ["A", "C", "D", "B"])
    c.check("all completed", all_done([a, *rest]))


# ------------------------------------------------------------ T11-T18
def start_together(eng, submit, n):
    """Queue n jobs, then release. The first two meet at a barrier, so at
    least two workers must take part (required for T11-T13)."""
    eng.hold_dispatch()
    js = [submit(i, "pair" if i < 2 else "") for i in range(n)]
    eng.release_dispatch()
    eng.wait_idle()
    return js


@case("T11", "Shared counter", THREE, "10 CPU jobs x 10,000 increments, 3 runs", "100,000 in every run")
def t11(svc, c):
    runs = []
    for r in range(3):
        eng = svc.configure(workers=3, capacity=100)
        zero = eng.counter
        js = start_together(eng, lambda i, m: eng.submit("cpu", {"increments": 10000}, meet=m), 10)
        runs.append({"run": r + 1, "start": zero, "final": eng.counter,
                     "completed": sum(j.state == COMPLETED for j in js), "workers": workers_used(js)})
    c.observed = {"runs": runs, "protected_by": "Engine.counter_lock (threading.Lock) in jobs.run_cpu"}
    c.check("starts at zero each time", all(r["start"] == 0 for r in runs))
    c.check("final value 100,000 in all runs", all(r["final"] == 100000 for r in runs))
    c.check("at least two workers took part", all(len(r["workers"]) >= 2 for r in runs))


@case("T12", "Concurrent file append", THREE, "30 file jobs appending one JSON line", "Exactly 30 valid lines matching the IDs")
def t12(svc, c):
    eng = svc.configure(workers=3, capacity=100)
    js = start_together(eng, lambda i, m: eng.submit("file", meet=m), 30)
    ids, bad = [], 0
    with open(eng.records_path, encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
                ids.append(rec["id"])
                bad += rec["text"] != "OK"
            except (ValueError, KeyError):
                bad += 1
    c.observed = {"valid_lines": len(ids), "bad_lines": bad, "workers": workers_used(js)}
    c.check("30 valid lines, no mixed ones", len(ids) == 30 and bad == 0)
    c.check("IDs match exactly", sorted(ids) == sorted(j.id for j in js))
    c.check("at least two workers took part", len(workers_used(js)) >= 2)


@case("T13", "Lock ordering", THREE, "Two jobs: A then B, B then A; hold 50 ms; 10 rounds", "Same global order; each round under 5 s")
def t13(svc, c):
    eng = svc.configure(workers=3, capacity=100)
    times, ok, two = [], True, True
    for r in range(10):
        t = time.perf_counter()
        js = [eng.submit("locks", {"order": o, "hold_ms": 50}, meet=f"round{r}", tag=f"r{r+1}")
              for o in (["A", "B"], ["B", "A"])]
        finished = eng.wait_idle(5)
        times.append(round((time.perf_counter() - t) * 1000, 1))
        ok &= finished and all_done(js)
        two &= len(workers_used(js)) == 2
        if not finished:
            break
    got = {}
    for e in events(eng, "lock_acquired"):
        got.setdefault(e["job"], []).append(e["resource"])
    c.observed = {"rounds": len(times), "round_ms": times,
                  "acquisitions": len(events(eng, "lock_acquired")), "releases": len(events(eng, "lock_released"))}
    c.check("both jobs finish in all 10 rounds within 5 s", ok and len(times) == 10 and max(times) < 5000)
    c.check("every job acquired A then B", len(got) == 20 and all(v == ["A", "B"] for v in got.values()))
    c.check("every acquisition was released", c.observed["acquisitions"] == c.observed["releases"] == 40)
    c.check("two workers in each round", two)


def child_ok(j):
    r = j.result or {}
    return j.state == COMPLETED and r.get("sum") == 12 and r.get("exit_code") == 0


@case("T14", "Child process over IPC", THREE, "Send 7 and 5 to the helper", "Different PIDs, reply 12, exit code 0")
def t14(svc, c):
    eng = svc.configure(workers=3, capacity=100)
    j = eng.submit("child", {"a": 7, "b": 5})
    eng.wait_idle()
    c.observed = {**(j.result or {}), "ipc": "stdin/stdout pipes", "error": j.error}
    c.check("reply 12 and exit code 0 collected", child_ok(j))
    c.check("parent and child PIDs differ", j.result["parent_pid"] != j.result["child_pid"])


@case("T15", "Helper failure and recovery", THREE, "Helper exits with 2; then 7 + 5", "Only the first fails; next returns 12, same engine")
def t15(svc, c):
    eng = svc.configure(workers=3, capacity=100)
    bad = eng.submit("child", {"fail": True}, units=1)
    eng.wait_idle()
    used = eng.used
    good = eng.submit("child", {"a": 7, "b": 5}, units=1)
    eng.wait_idle()
    c.observed = {"first": {"state": bad.state, "exit_code": (bad.result or {}).get("exit_code"), "error": bad.error},
                  "units_in_use_after_failure": used, "second": good.result,
                  "engine_starts": len(events(eng, "engine_started"))}
    c.check("first job failed with exit code 2", bad.state == FAILED and bad.result["exit_code"] == 2)
    c.check("its resources were released", used == 0)
    c.check("next job returns 12 without a restart", child_ok(good) and svc.engine is eng)


@case("T16", "Resource budget", THREE + ", budget 4 units", "Hold 3 units; submit 2 and 5; release", "2 waits then runs; 5 rejected; usage 0 to 4, ends at 0")
def t16(svc, c):
    eng = svc.configure(workers=3, capacity=100, budget=4)
    a = eng.submit("wait", units=3, tag="3u", gate="g")
    eng.wait_running(a)
    b = eng.submit("wait", units=2, tag="2u")
    why = refused(eng, "wait", units=5, tag="5u")
    time.sleep(0.3)                       # two idle workers exist: would a bug start it?
    held = b.state
    eng.open_gate("g")
    eng.wait_idle()
    c.observed = {"2u_while_held": held, "5u_rejection": why, "usage_sequence": eng.usage_seen}
    c.check("2-unit job waited, then ran after release", held == QUEUED and all_done([a, b]) and b.started_ms >= a.finished_ms)
    c.check("5-unit job rejected as impossible", why and "impossible" in why)
    c.check("usage stayed in 0..4 and returned to 0", min(eng.usage_seen) >= 0 and max(eng.usage_seen) <= 4 and eng.used == 0)


def scaling(svc, c, counts):
    raw = [r for w in counts for r in ex.benchmark(svc, w)]
    summary = ex.medians(raw, ["elapsed_s", "throughput_jobs_s", "mean_wait_ms"])
    base = summary[0]["elapsed_s"]
    for s in summary:
        s["speedup"] = round(base / s["elapsed_s"], 2)
    c.tables = {"raw": raw, "summary": summary}
    c.observed = {"summary": summary}
    c.check(f"{3 * len(counts)} raw runs, {len(counts)} summary rows", len(raw) == 3 * len(counts) and len(summary) == len(counts))
    c.check("every run completed the same 12 jobs", all(r["completed"] == 12 for r in raw))
    c.check("no run beats the ideal time", all(r["elapsed_s"] >= -(-12 // r["workers"]) * 0.249 for r in raw))
    return summary


@case("T17", "Worker benchmark", "1, 2, 4 workers, 100 slots, FCFS", "12 x W(250), 3 runs each", "Nine raw runs, three median rows")
def t17(svc, c):
    s = scaling(svc, c, (1, 2, 4))
    c.observed["explanation"] = (
        f"Median elapsed fell from {s[0]['elapsed_s']} s (1 worker) to {s[2]['elapsed_s']} s (4 workers): "
        "12 waits need 12 waves with 1 worker but only 3 with 4. The jobs sleep, so this shows overlapping waits, not CPU speedup.")


@case("T18", "Graceful shutdown", "1 worker, 20 slots, FCFS", "Hold 1, queue 2, stop, submit another, release", "New job rejected; three drain; workers joined, files closed")
def t18(svc, c):
    eng = svc.configure(workers=1, capacity=20)
    a = eng.submit("wait", gate="g")
    eng.wait_running(a)
    js = [a, eng.submit("wait"), eng.submit("wait")]
    eng.request_stop()
    why = refused(eng, "wait")
    eng.open_gate("g")
    joined = eng.finish_stop()
    last = eng.events[-1]
    c.observed = {"rejection": why, "completed": sum(j.state == COMPLETED for j in js), "final_log": last}
    c.check("new job rejected", why and "stopping" in why)
    c.check("three accepted jobs drained", all_done(js))
    c.check("workers joined and files closed", joined and last.get("workers_alive") == 0 and last.get("files_closed"))
    c.check("final log shows zero waiting and running", last["event"] == "engine_stopped" and last["waiting"] == last["running"] == 0)


# ------------------------------------------------------------ T19-T25
@case("T19", "Race condition", "Isolated: 2 threads, private counter", "100 increments each, without then with a lock", "Unlocked loses updates; locked gives 200")
def t19(svc, c):
    eng = svc.configure(workers=1)
    a, b = ex.race(eng, 100, False), ex.race(eng, 100, True)
    c.observed = {"unlocked": a, "locked": b}
    c.check("unlocked run lost updates", a["lost_updates"] > 0)
    c.check("locked run gives 200", b["final"] == 200)


@case("T20", "Deadlock", "Isolated: 2 threads, private locks, 200 ms timeout", "Opposite orders, then a common order", "Timeout breaks circular wait; common order finishes")
def t20(svc, c):
    eng = svc.configure(workers=1)
    a = ex.deadlock(eng, 200, False)
    b = ex.deadlock(eng, 200, True)
    waits = [(e["holds"], e["wants"]) for e in events(eng, "lock_waiting")][:2]
    c.observed = {"opposite_order": a, "circular_wait": waits, "common_order": b}
    c.check("circular wait observed", sorted(waits) == [("A", "B"), ("B", "A")])
    c.check("a timeout of about 200 ms broke it", a["timeouts"] >= 1 and all(
        v["waited_ms"] >= 190 for v in a["threads"].values() if not v["finished"]))
    c.check("both finish under a common order", b["timeouts"] == 0 and len(b["threads"]) == 2)


@case("T21", "Scaling to 8 workers", "1, 2, 4, 8 workers, 100 slots, FCFS", "12 x W(250), 3 runs each", "Twelve raw runs, four median rows")
def t21(svc, c):
    s = scaling(svc, c, (1, 2, 4, 8))
    c.observed["explanation"] = (
        f"Measured speedup with 8 workers: {s[3]['speedup']}x. 12 jobs do not divide by 8: they need 2 waves "
        "(8 then 4), so half the pool idles in wave two and the ideal is 12/2 = 6x. Dispatch overhead lowers it further.")


@case("T22", "CPU vs file I/O", "1 and 4 workers, 100 slots, FCFS", "12 jobs: 10,000 locked increments, or 12 write/sync/read cycles of 4 KiB; 3 trials", "Elapsed and process CPU time for both")
def t22(svc, c):
    raw = [r for k in ("cpu", "file") for w in (1, 4) for r in ex.cpu_vs_io(svc, k, w)]
    summary = ex.medians(raw, ["elapsed_ms", "process_cpu_ms"], by=("workload", "workers"))
    c.tables = {"raw": raw, "summary": summary}
    c.observed = {"summary": summary, "note": "CPU jobs share one lock (and Python's GIL), so extra workers "
                  "cannot run increments in parallel. File jobs release the GIL while the device syncs."}
    c.check("12 trials, all jobs completed", len(raw) == 12 and all(r["completed"] == 12 for r in raw))
    c.check("elapsed and CPU time recorded", all(r["elapsed_ms"] > 0 and r["process_cpu_ms"] >= 0 for r in raw))


@case("T23", "Memory budget", "3 workers, simulated budget 8 MiB", "Hold 6; submit 4 and 9; release", "4 waits then completes; 9 rejected; usage returns to 0")
def t23(svc, c):
    eng, a, b, held = ex.memory_budget(svc)
    why = refused(eng, "wait", units=9, tag="9 MiB")
    eng.open_all_gates()
    eng.wait_idle()
    c.observed = {"4_MiB_while_held": held, "9_MiB_rejection": why, "usage_sequence_MiB": eng.usage_seen}
    c.check("4 MiB job waited, then completed", held == QUEUED and all_done([a, b]) and b.started_ms >= a.finished_ms)
    c.check("9 MiB request rejected", why and "impossible" in why)
    c.check("usage within 8 MiB and back to zero", max(eng.usage_seen) <= 8 and eng.used == 0)


@case("T24", "Fault injection", THREE + ", 1 unit per job", "Success, error, success, twice", "Four sums of 12, two exits with code 2, usage 0")
def t24(svc, c):
    eng = svc.configure(workers=3, capacity=100)
    js = [eng.submit("child", {"a": 7, "b": 5, "fail": f}, units=1) for f in (False, True, False) * 2]
    eng.wait_idle()
    c.observed = {"jobs": [{"id": j.id, "state": j.state, **(j.result or {})} for j in js], "used_at_end": eng.used}
    c.check("four sums of 12", sum(child_ok(j) for j in js) == 4)
    c.check("exactly the two faulty jobs failed with code 2", [j.id for j in js if j.state == FAILED and j.result["exit_code"] == 2] == [js[1].id, js[4].id])
    c.check("resource usage returned to zero", eng.used == 0)


@case("T25", "Resource monitor", THREE, "90 CPU jobs x 10,000 increments", "CPU % and RSS before, during, after, with timestamps")
def t25(svc, c):
    m = ex.monitor(svc)
    c.tables = {"samples": m.pop("samples")}
    by = {}
    for p in ("before", "during", "after"):
        s = [x for x in c.tables["samples"] if x["phase"] == p]
        by[p] = {"samples": len(s), "mean_cpu_percent": round(sum(x["cpu_percent"] for x in s) / max(1, len(s)), 1),
                 "max_rss_mib": max((x["rss_mib"] for x in s), default=0)}
    c.observed = {**m, "phases": by, "note": "100 % means one full core"}
    c.check("90 jobs completed, counter 900,000", m["completed"] == 90 and m["counter"] == 900000)
    c.check("samples exist in all three phases", all(v["samples"] > 0 for v in by.values()))


# ------------------------------------------------------------ runner
def run_case(svc, id):
    info = {k: v for k, v in CASES[id].items() if k != "fn"}
    c, trace, error = Ctx(), [], ""
    began = datetime.now(timezone.utc).isoformat(timespec="seconds")
    svc.recorder = trace
    t0 = time.perf_counter()
    try:
        CASES[id]["fn"](svc, c)
    except Exception as err:
        error = f"{type(err).__name__}: {err}"
        c.check(f"no unexpected error ({error})", False)
    finally:
        svc.recorder = None
        svc.engine.open_all_gates()              # never leave a failed test holding jobs
        svc.engine.wait_idle(20)
    return {**info, "passed": bool(c.checks) and all(x["ok"] for x in c.checks), "checks": c.checks,
            "observed": c.observed, "tables": c.tables, "error": error, "utc": began,
            "duration_s": round(time.perf_counter() - t0, 2),
            "trace": f"traces/{id}.jsonl", "events": len(trace)}, trace
