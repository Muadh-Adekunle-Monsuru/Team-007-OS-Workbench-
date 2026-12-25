"""Test Center: T01-T25 from the brief, run against the live engine.

Every test starts from a clean run, drives the real engine, and returns a row:
test_id, title, settings, input, expected, observed, passed, trace_ref.
trace_ref points at the event-number range in results/trace.jsonl.
"""

import csv
import json
import os
import statistics
import threading
import time
from datetime import datetime, timezone

from .resources import RES

RESULTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results")


# ---------------------------------------------------------------- helpers
def fresh(eng, workers=1, capacity=20, policy="fcfs", budget=None):
    eng.release_all_jobs()
    if eng.dispatch_held:
        eng.release_dispatch()
    eng.wait_idle(30)
    if eng.stopping:
        eng.wait_stopped(10)
    eng.reset()
    RES.reset()
    eng.configure(workers=workers, capacity=capacity, policy=policy, budget=budget)


def ev(eng, start, name=None, **match):
    out = []
    for e in eng.events:
        if e["n"] <= start:
            continue
        if name and e["event"] != name:
            continue
        if all(e.get(k) == v for k, v in match.items()):
            out.append(e)
    return out


def started_order(eng, start):
    return [e["job_id"] for e in ev(eng, start, "started")]


def tagged(eng, label, **kw):
    r = eng.submit(**kw)
    r["label"] = label
    return r


def overlaps(intervals):
    s = sorted(intervals)
    return any(s[i + 1][0] < s[i][1] for i in range(len(s) - 1))


def ran_concurrently(eng, start, job_ids):
    """True if every job started before any of them finished, judged by event order
    (event numbers), so the check does not depend on clock resolution."""
    starts = {e["job_id"]: e["n"] for e in ev(eng, start, "started") if e["job_id"] in job_ids}
    ends = [e["n"] for e in ev(eng, start) if e["event"] in ("completed", "failed")
            and e.get("job_id") in job_ids]
    return len(starts) == len(job_ids) and bool(ends) and max(starts.values()) < min(ends)


def peak_overlap(intervals):
    points = sorted([(a, 1) for a, _ in intervals] + [(b, -1) for _, b in intervals],
                    key=lambda p: (p[0], p[1]))
    cur = peak = 0
    for _, d in points:
        cur += d
        peak = max(peak, cur)
    return peak


def job_rows(eng, ids):
    return [eng.jobs[i] for i in ids if i in eng.jobs]


# ---------------------------------------------------------------- T01-T10
def t01(eng, **o):
    fresh(eng)
    start = eng.last_event()
    r = eng.submit("wait", {"ms": 250})
    eng.wait_idle()
    j = eng.jobs[r["id"]]
    states = [e["event"] for e in ev(eng, start, job_id=j.id)
              if e["event"] in ("queued", "started", "completed", "failed")]
    ordered = j.submitted <= j.started <= j.finished
    ok = states == ["queued", "started", "completed"] and ordered and j.state == "Completed"
    return dict(settings="FCFS, 1 worker, capacity 20", input="W(250)",
                expected="One ID goes Queued -> Running -> Completed with ordered timestamps",
                observed=f"{j.id}: {' -> '.join(states)}; submitted<=started<=finished: {ordered}; "
                         f"ran {round((j.finished - j.started) * 1000)} ms", passed=ok)


def t02(eng, **o):
    fresh(eng)
    bad = eng.submit("wait", {"ms": -1})
    good = eng.submit("wait", {"ms": 100})
    eng.wait_idle()
    ok = "rejected" in bad and "id" in good and len(eng.jobs) == 1 \
        and eng.jobs[good["id"]].state == "Completed"
    return dict(settings="FCFS, 1 worker, capacity 20", input="W(-1), then W(100)",
                expected="W(-1) rejected with a reason; only W(100) queued and completed",
                observed=f"W(-1): {bad.get('rejected')}; W(100): {good.get('id')} "
                         f"{eng.jobs[good['id']].state if 'id' in good else '-'}; jobs in history: {len(eng.jobs)}",
                passed=ok)


def t03(eng, **o):
    fresh(eng)
    start = eng.last_event()
    rs = [eng.submit("wait", {"ms": 50}) for _ in range(20)]
    eng.wait_idle()
    ids = [r["id"] for r in rs if "id" in r]
    terminal = {}
    for e in ev(eng, start):
        if e["event"] in ("completed", "failed"):
            terminal[e["job_id"]] = terminal.get(e["job_id"], 0) + 1
    ok = len(ids) == 20 and len(set(ids)) == 20 and all(terminal.get(i) == 1 for i in ids)
    return dict(settings="FCFS, 1 worker, capacity 20", input="20 x W(50)",
                expected="20 distinct accepted IDs, one terminal record each",
                observed=f"accepted {len(ids)}, distinct {len(set(ids))}, "
                         f"terminal records per ID: {sorted(set(terminal.values()))}", passed=ok)


def _six(eng, workers):
    fresh(eng, workers=workers)
    rs = [eng.submit("wait", {"ms": 300}) for _ in range(6)]
    eng.wait_idle()
    jobs = job_rows(eng, [r["id"] for r in rs])
    iv = [(j.started, j.finished) for j in jobs]
    done = sum(j.state == "Completed" for j in jobs)
    return jobs, iv, done


def t04(eng, **o):
    jobs, iv, done = _six(eng, 1)
    ov = overlaps(iv)
    ok = done == 6 and eng.peak_running == 1 and not ov
    span = max(b for _, b in iv) - min(a for a, _ in iv)
    return dict(settings="FCFS, 1 worker, capacity 20", input="6 x W(300)",
                expected="All 6 finish, peak running 1, no overlapping intervals",
                observed=f"completed {done}, peak running {eng.peak_running}, overlap {ov}, "
                         f"span {span:.2f}s", passed=ok)


def t05(eng, **o):
    jobs, iv, done = _six(eng, 3)
    ok = done == 6 and eng.peak_running == 3 and peak_overlap(iv) <= 3
    workers = sorted({j.worker for j in jobs})
    return dict(settings="FCFS, 3 workers, capacity 20", input="6 x W(300)",
                expected="Peak running reaches 3 and never exceeds it; all 6 finish",
                observed=f"completed {done}, peak running {eng.peak_running}, "
                         f"peak interval overlap {peak_overlap(iv)}, workers used {workers}", passed=ok)


def t06(eng, **o):
    fresh(eng, workers=1, capacity=2)
    held = eng.submit("wait", {"ms": 100}, hold=True)
    eng.wait_for(lambda: eng.jobs[held["id"]].state == "Running")
    rs = [eng.submit("wait", {"ms": 100}) for _ in range(3)]
    waiting_before = len(eng.waiting)
    eng.release_job(held["id"])
    eng.wait_idle()
    acc = [held["id"]] + [r["id"] for r in rs if "id" in r]
    rej = [r["rejected"] for r in rs if "rejected" in r]
    done = sum(eng.jobs[i].state == "Completed" for i in acc)
    ok = waiting_before == 2 and len(rej) == 1 and "queue full" in rej[0] and done == 3
    return dict(settings="FCFS, 1 worker, capacity 2", input="held W(100), then 3 x W(100)",
                expected="2 queue, 3rd rejected (queue full), all 3 accepted jobs finish after release",
                observed=f"waiting before release {waiting_before}; rejected: {rej}; "
                         f"accepted completed {done}/3", passed=ok)


def t07(eng, idle_s=3, **o):
    s0 = eng.last_event()
    fresh(eng)
    start = eng.last_event()
    time.sleep(float(idle_s))
    before = eng.last_event()
    r = eng.submit("wait", {"ms": 100})
    eng.wait_idle()
    idle = ev(eng, s0, "worker_idle_wait", worker="W1")
    idle_before = [e for e in idle if e["n"] <= before]
    wakes_while_idle = [e for e in ev(eng, start, "worker_wake") if e["n"] <= before]
    queued = ev(eng, before, "queued", job_id=r["id"])[0]
    wake = [e for e in ev(eng, before, "worker_wake") if e["n"] > queued["n"]]
    ok = bool(idle_before) and not wakes_while_idle and bool(wake) \
        and eng.jobs[r["id"]].state == "Completed"
    return dict(settings="FCFS, 1 worker, capacity 20", input=f"idle {idle_s}s, then W(100)",
                expected="Worker blocks in a condition wait while idle, wakes on arrival, no polling",
                observed=f"W1 entered cond.wait() at event #{idle_before[-1]['n'] if idle_before else '-'}; "
                         f"wake-ups during {idle_s}s idle: {len(wakes_while_idle)}; "
                         f"queued at #{queued['n']}, woke at #{wake[0]['n'] if wake else '-'} "
                         f"(+{round(wake[0]['t_ms'] - queued['t_ms'], 2) if wake else '-'} ms)", passed=ok)


def t08(eng, **o):
    fresh(eng, workers=1, capacity=100)
    start = eng.last_event()
    barrier = threading.Barrier(2)
    results = {"c1": [], "c2": []}

    def client(name):
        barrier.wait()
        for i in range(50):
            results[name].append(eng.submit("wait", {"ms": 10}, tag=f"{name}-{i:02d}"))

    ts = [threading.Thread(target=client, args=(c,), name=f"client-{c}") for c in results]
    [t.start() for t in ts]
    [t.join() for t in ts]
    eng.wait_idle(30)
    ids = [r["id"] for rs in results.values() for r in rs if "id" in r]
    tags_done = {eng.jobs[i].tag for i in ids if eng.jobs[i].state == "Completed"}
    starts = {}
    for e in ev(eng, start, "started"):
        starts[e["job_id"]] = starts.get(e["job_id"], 0) + 1
    ok = len(ids) == 100 and len(set(ids)) == 100 and len(tags_done) == 100 \
        and all(v == 1 for v in starts.values()) and len(starts) == 100
    return dict(settings="FCFS, 1 worker, capacity 100", input="2 clients x 50 tagged W(10), concurrent",
                expected="100 distinct tags matched to 100 completions; none lost or run twice",
                observed=f"accepted {len(ids)}, distinct IDs {len(set(ids))}, completed tags {len(tags_done)}, "
                         f"max starts per job {max(starts.values()) if starts else 0}", passed=ok)


def _abc(eng, policy):
    fresh(eng, policy=policy)
    start = eng.last_event()
    eng.hold_dispatch()
    ids = {}
    for name, pr in (("A", 3), ("B", 1), ("C", 2)):
        ids[eng.submit("wait", {"ms": 100}, priority=pr, tag=name)["id"]] = name
    eng.release_dispatch()
    eng.wait_idle()
    log = [(ids[e["job_id"]], e["priority"]) for e in ev(eng, start, "started")]
    return log


def t09(eng, **o):
    log = _abc(eng, "fcfs")
    order = [n for n, _ in log]
    return dict(settings="FCFS, 1 worker, capacity 20",
                input="hold dispatch; A(p3), B(p1), C(p2); release",
                expected="Dispatch order A, B, C (priorities ignored under FCFS)",
                observed="dispatch log: " + ", ".join(f"{n}(p{p})" for n, p in log),
                passed=order == ["A", "B", "C"])


def t10(eng, **o):
    fresh(eng, policy="priority")
    start = eng.last_event()
    a = eng.submit("wait", {"ms": 100}, priority=3, tag="A", hold=True)["id"]
    eng.wait_for(lambda: eng.jobs[a].state == "Running")
    names = {a: "A"}
    for n, pr in (("B", 2), ("C", 1), ("D", 1)):
        names[eng.submit("wait", {"ms": 100}, priority=pr, tag=n)["id"]] = n
    eng.release_job(a)
    eng.wait_idle()
    log = [(names[e["job_id"]], e["priority"]) for e in ev(eng, start, "started")]
    order = [n for n, _ in log]
    first_done = ev(eng, start, "completed")[0]["job_id"] == a
    ok = order == ["A", "C", "D", "B"] and first_done
    return dict(settings="Priority, 1 worker, capacity 20",
                input="A(p3) held running; queue B(p2), C(p1), D(p1); release A",
                expected="A finishes first (no preemption); then C, D, B (C before D by arrival)",
                observed="dispatch log: " + ", ".join(f"{n}(p{p})" for n, p in log)
                         + f"; first completion A: {first_done}", passed=ok)


# ---------------------------------------------------------------- T11-T18
def t11(eng, jobs=10, increments=10_000, runs=3, **o):
    finals, workers_used = [], []
    for _ in range(int(runs)):
        fresh(eng, workers=3, capacity=100)
        eng.hold_dispatch()
        ids = [eng.submit("cpu", {"increments": int(increments)})["id"] for _ in range(int(jobs))]
        eng.release_dispatch()
        eng.wait_idle()
        finals.append(RES.counter)
        workers_used.append(len({eng.jobs[i].worker for i in ids}))
    target = int(jobs) * int(increments)
    ok = all(f == target for f in finals) and all(w >= 2 for w in workers_used)
    return dict(settings="FCFS, 3 workers, capacity 100",
                input=f"{jobs} CPU jobs x {increments} increments, {runs} runs from zero",
                expected=f"Final counter {target} in every run; >= 2 workers participate",
                observed=f"finals {finals}; workers per run {workers_used}; "
                         f"protection: threading.Lock (RES.counter_lock) around counter += 1", passed=ok)


def t12(eng, **o):
    fresh(eng, workers=3, capacity=100)
    ids = [eng.submit("file", {"text": "OK"})["id"] for _ in range(30)]
    eng.wait_idle()
    RES.close_files()
    good, bad = [], 0
    with open(RES.file_path, encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
                good.append(rec["id"]) if rec.get("text") == "OK" else None
            except (ValueError, KeyError):
                bad += 1
    workers = len({eng.jobs[i].worker for i in ids})
    ok = bad == 0 and len(good) == 30 and sorted(good) == sorted(ids)
    return dict(settings="FCFS, 3 workers, capacity 100", input="30 file jobs appending {id, text:'OK'}",
                expected="Exactly 30 valid JSON lines matching the accepted IDs",
                observed=f"valid lines {len(good)}, invalid {bad}, IDs match: {sorted(good) == sorted(ids)}, "
                         f"duplicates {len(good) - len(set(good))}, workers used {workers}; "
                         f"protection: RES.file_lock", passed=ok)


def t13(eng, rounds=10, **o):
    fresh(eng, workers=3, capacity=100)
    start = eng.last_event()
    times, all_ok, concurrent = [], True, 0
    for _ in range(int(rounds)):
        rs = eng.last_event()
        eng.hold_dispatch()
        a = eng.submit("locks", {"order": ["A", "B"], "hold_ms": 50})["id"]
        b = eng.submit("locks", {"order": ["B", "A"], "hold_ms": 50})["id"]
        t = eng.release_dispatch()
        finished = eng.wait_idle(5)
        dt = time.perf_counter() - t
        times.append(round(dt, 3))
        ja, jb = eng.jobs[a], eng.jobs[b]
        all_ok &= finished and dt < 5 and ja.state == jb.state == "Completed"
        concurrent += ja.worker != jb.worker and ran_concurrently(eng, rs, [a, b])
    reqs = ev(eng, start, "lock_request")
    orders = {tuple(e["acquire_order"]) for e in reqs}
    ok = all_ok and orders == {("A", "B")} and concurrent == int(rounds)
    return dict(settings="FCFS, 3 workers, capacity 100",
                input=f"{rounds} rounds: job1 requests A->B, job2 requests B->A, hold 50 ms",
                expected="Both finish every round within 5 s; locks always taken in global order A->B",
                observed=f"round times (s) {times}; rounds with both jobs on different, concurrent "
                         f"workers {concurrent}/{rounds}; actual acquire orders {sorted(orders)}; "
                         f"acquire/release events {len(ev(eng, start, 'lock_acquire'))}/"
                         f"{len(ev(eng, start, 'lock_release'))}", passed=ok)


def t14(eng, **o):
    fresh(eng, workers=3, capacity=100)
    r = eng.submit("child", {"a": 7, "b": 5})
    eng.wait_idle()
    j = eng.jobs[r["id"]]
    res = j.result or {}
    ok = j.state == "Completed" and res.get("sum") == 12 and res.get("exit_code") == 0 \
        and res.get("child_pid") != res.get("parent_pid") and res.get("child_pid") == res.get("child_reported_pid")
    return dict(settings="FCFS, 3 workers, capacity 100", input="child job: send 7 and 5 over a pipe",
                expected="Distinct parent/child PIDs, reply 12, exit code 0, status collected",
                observed=f"parent PID {res.get('parent_pid')}, child PID {res.get('child_pid')}, reply {res.get('sum')}, "
                         f"exit {res.get('exit_code')}; IPC: stdin/stdout pipes; reaped via communicate()", passed=ok)


def t15(eng, **o):
    fresh(eng, workers=3, capacity=100)
    workers_before = [t.ident for t in eng.workers]
    f = eng.submit("child", {"a": 7, "b": 5, "fail": True})["id"]
    eng.wait_idle()
    g = eng.submit("child", {"a": 7, "b": 5})["id"]
    eng.wait_idle()
    jf, jg = eng.jobs[f], eng.jobs[g]
    same = workers_before == [t.ident for t in eng.workers]
    ok = jf.state == "Failed" and jf.detail.get("exit_code") == 2 and jg.state == "Completed" \
        and jg.result["sum"] == 12 and RES.children_active == 0 and same
    return dict(settings="FCFS, 3 workers, capacity 100", input="child --fail, then child 7+5",
                expected="First fails with exit 2 and releases resources; next returns 12; no restart",
                observed=f"{f}: {jf.state}, exit {jf.detail.get('exit_code')}; {g}: {jg.state}, sum "
                         f"{(jg.result or {}).get('sum')}; live children {RES.children_active}; "
                         f"same worker threads: {same}", passed=ok)


def _budget(eng, budget, hold_u, wait_u, big_u, unit):
    fresh(eng, workers=3, capacity=100, budget=budget)
    x = eng.submit("wait", {"ms": 100}, units=hold_u, hold=True)["id"]
    eng.wait_for(lambda: eng.jobs[x].state == "Running")
    y = eng.submit("wait", {"ms": 100}, units=wait_u)["id"]
    z = eng.submit("wait", {"ms": 100}, units=big_u)
    time.sleep(0.2)
    y_waited = eng.jobs[y].state == "Queued"
    eng.release_job(x)
    eng.wait_idle()
    jx, jy = eng.jobs[x], eng.jobs[y]
    ok = y_waited and jy.state == "Completed" and jy.started >= jx.finished and "rejected" in z \
        and 0 <= eng.budget_min and eng.budget_peak <= budget and eng.budget_used == 0
    obs = (f"{wait_u}{unit} job queue wait {round((jy.started - jy.submitted) * 1000, 1)} ms; "
           f"waited while {hold_u}{unit} held: {y_waited}; ran after release: "
           f"{jy.started >= jx.finished}; {big_u}{unit}: {z.get('rejected', 'ACCEPTED')}; usage range "
           f"[{eng.budget_min}, {eng.budget_peak}] of {budget}{unit}, final {eng.budget_used}")
    return ok, obs


def t16(eng, **o):
    ok, obs = _budget(eng, 4, 3, 2, 5, " units")
    return dict(settings="FCFS, 3 workers, capacity 100, budget 4 units",
                input="hold 3-unit job; submit 2-unit and 5-unit; release",
                expected="2-unit waits then runs; 5-unit rejected as impossible; usage 0..4, back to 0",
                observed=obs, passed=ok)


def benchmark(eng, workers_list, reps=3, jobs=12, ms=250):
    raw, summary = [], []
    for w in workers_list:
        runs = []
        for rep in range(1, reps + 1):
            fresh(eng, workers=w, capacity=20)
            eng.hold_dispatch()
            ids = [eng.submit("wait", {"ms": ms})["id"] for _ in range(jobs)]
            t_rel = eng.release_dispatch()
            eng.wait_idle(60)
            js = [eng.jobs[i] for i in ids]
            elapsed = max(j.finished for j in js) - t_rel
            mean_wait = statistics.mean((j.started - t_rel) * 1000 for j in js)
            row = {"workers": w, "run": rep, "jobs_completed": sum(j.state == "Completed" for j in js),
                   "elapsed_s": round(elapsed, 4), "throughput_jobs_s": round(jobs / elapsed, 3),
                   "mean_queue_wait_ms": round(mean_wait, 2), "trace_from_event": ids and
                   ev(eng, 0, "queued", job_id=ids[0])[-1]["n"]}
            raw.append(row)
            runs.append(row)
        summary.append({"workers": w, "runs": reps,
                        "median_elapsed_s": round(statistics.median(r["elapsed_s"] for r in runs), 4),
                        "median_throughput_jobs_s": round(statistics.median(r["throughput_jobs_s"] for r in runs), 3),
                        "median_mean_queue_wait_ms": round(statistics.median(r["mean_queue_wait_ms"] for r in runs), 2)})
    return raw, summary


def write_bench(name, raw, summary):
    os.makedirs(RESULTS_DIR, exist_ok=True)
    path = os.path.join(RESULTS_DIR, f"{name}.csv")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["kind", "workers", "run", "jobs_completed", "elapsed_s", "throughput_jobs_s",
                    "mean_queue_wait_ms", "trace_from_event"])
        for r in raw:
            w.writerow(["raw", r["workers"], r["run"], r["jobs_completed"], r["elapsed_s"],
                        r["throughput_jobs_s"], r["mean_queue_wait_ms"], r["trace_from_event"]])
        for s in summary:
            w.writerow(["median", s["workers"], f"median of {s['runs']}", "", s["median_elapsed_s"],
                        s["median_throughput_jobs_s"], s["median_mean_queue_wait_ms"], ""])
    return os.path.relpath(path, os.path.dirname(RESULTS_DIR))


def t17(eng, **o):
    raw, summary = benchmark(eng, [1, 2, 4])
    path = write_bench("benchmark_t17", raw, summary)
    m = {s["workers"]: s for s in summary}
    ok = len(raw) == 9 and all(r["jobs_completed"] == 12 for r in raw) and len(summary) == 3
    expl = (f"2 workers: median {m[2]['median_elapsed_s']}s vs 1 worker {m[1]['median_elapsed_s']}s "
            f"({m[1]['median_elapsed_s'] / m[2]['median_elapsed_s']:.2f}x) because two W(250) waits overlap "
            f"per wave (6 waves of 250 ms = 1.5 s ideal); mean queue wait drops from "
            f"{m[1]['median_mean_queue_wait_ms']} to {m[2]['median_mean_queue_wait_ms']} ms")
    return dict(settings="FCFS, capacity 20, 1/2/4 workers x 3 runs",
                input="12 x W(250) preloaded, timed from dispatch release (time.perf_counter, a monotonic clock)",
                expected="9 raw runs + 3 median rows, every run completes 12 jobs",
                observed="medians " + "; ".join(
                    f"{s['workers']}w: {s['median_elapsed_s']}s, {s['median_throughput_jobs_s']} jobs/s, "
                    f"wait {s['median_mean_queue_wait_ms']} ms" for s in summary) + f". {expl}. File: {path}",
                passed=ok, data={"raw": raw, "summary": summary})


def t18(eng, **o):
    fresh(eng, workers=1, capacity=20)
    RES.reset()
    eng.submit("file", {"text": "OK"})  # opens the shared file so closing it is observable
    eng.wait_idle()
    h = eng.submit("wait", {"ms": 100}, hold=True)["id"]
    eng.wait_for(lambda: eng.jobs[h].state == "Running")
    q = [eng.submit("wait", {"ms": 100})["id"] for _ in range(2)]
    eng.stop_graceful()
    late = eng.submit("wait", {"ms": 100})
    eng.release_job(h)
    stopped = eng.wait_stopped(10)
    accepted = [h] + q
    done = sum(eng.jobs[i].state == "Completed" for i in accepted)
    final = [e for e in eng.events if e["event"] == "stopped"][-1]
    ok = stopped and "rejected" in late and done == 3 and final["waiting"] == 0 and final["running"] == 0 \
        and RES.files_closed() and final["workers_joined"] == 1
    obs = (f"late job: {late.get('rejected', 'ACCEPTED')}; drained {done}/3; final log: waiting "
           f"{final['waiting']}, running {final['running']}, workers joined {final['workers_joined']}; "
           f"files closed {RES.files_closed()}")
    eng.restart()
    return dict(settings="FCFS, 1 worker, capacity 20",
                input="1 held running + 2 queued; graceful stop; submit 1 more; release",
                expected="New job rejected; 3 accepted drained; workers joined; files closed; 0 waiting/running",
                observed=obs, passed=ok)


# ---------------------------------------------------------------- T19-T25
def t19(eng, n=100, **o):
    out, workers, overlap, elapsed = {}, {}, {}, {}
    for locked in (False, True):
        fresh(eng, workers=2, capacity=20)
        start = eng.last_event()
        ctx = f"race-{'locked' if locked else 'unlocked'}"
        RES.contexts[ctx] = {"value": 0, "locked": locked, "lock": threading.Lock(),
                             "barrier": threading.Barrier(2, timeout=5)}
        ids = [eng.submit("race", {"ctx": ctx, "n": int(n)})["id"] for _ in range(2)]
        eng.wait_idle()
        js = [eng.jobs[i] for i in ids]
        out[locked] = RES.contexts[ctx]["value"]
        elapsed[locked] = round((max(j.finished for j in js) - min(j.started for j in js)) * 1000, 2)
        workers[locked] = sorted({j.worker for j in js})
        overlap[locked] = ran_concurrently(eng, start, ids) and all(j.state == "Completed" for j in js)
    target = 2 * int(n)
    ok = out[False] < target and out[True] == target \
        and all(len(w) == 2 for w in workers.values()) and all(overlap.values())
    return dict(settings="2 workers; same barrier schedule in both runs, only the lock differs",
                input=f"2 jobs x {n} increments on 2 workers, unlocked then locked",
                expected=f"Both runs use 2 distinct worker threads running concurrently; unlocked loses "
                         f"updates (< {target}); locked reaches {target}",
                observed=f"unlocked final {out[False]} (lost {target - out[False]}), {elapsed[False]} ms, "
                         f"workers {workers[False]}, concurrent {overlap[False]}; locked final {out[True]}, "
                         f"{elapsed[True]} ms, workers {workers[True]}, concurrent {overlap[True]}", passed=ok)


def t20(eng, timeout_ms=200, **o):
    fresh(eng, workers=2, capacity=20)
    start = eng.last_event()
    RES.contexts["dl"] = {"locks": {"A": threading.Lock(), "B": threading.Lock()},
                          "barrier": threading.Barrier(2, timeout=5)}
    a = eng.submit("deadlock", {"ctx": "dl", "first": "A", "second": "B", "timeout_ms": int(timeout_ms)})["id"]
    b = eng.submit("deadlock", {"ctx": "dl", "first": "B", "second": "A", "timeout_ms": int(timeout_ms)})["id"]
    t0 = time.perf_counter()
    finished = eng.wait_idle(5)
    total_ms = round((time.perf_counter() - t0) * 1000, 1)
    timeouts = ev(eng, start, "lock_timeout")
    glob = ev(eng, start, "lock_acquire", phase="global-order")
    ok = finished and eng.jobs[a].state == eng.jobs[b].state == "Completed" and timeouts and len(glob) == 4
    return dict(settings="2 workers; barrier after the first lock",
                input=f"job1 A then B, job2 B then A; {timeout_ms} ms timeout on second lock",
                expected="Circular wait detected by timeout; both then finish using common order A->B",
                observed=f"both jobs finished in {total_ms} ms; timeouts on second lock: {len(timeouts)}; "
                         f"global-order acquisitions {len(glob)}; "
                         f"states {eng.jobs[a].state}/{eng.jobs[b].state}", passed=ok)


def t21(eng, workers="1,2,4,8", **o):
    wl = [int(x) for x in str(workers).split(",")]
    raw, summary = benchmark(eng, wl)
    path = write_bench("benchmark_t21", raw, summary)
    m = {s["workers"]: s for s in summary}
    lo, hi = min(wl), max(wl)
    speed = m[lo]["median_elapsed_s"] / m[hi]["median_elapsed_s"]
    waves = -(-12 // hi)
    ok = len(raw) == 3 * len(wl) and all(r["jobs_completed"] == 12 for r in raw)
    return dict(settings=f"FCFS, capacity 20, workers {wl} x 3 runs",
                input="12 x W(250) preloaded (T17 protocol)",
                expected=f"{len(raw)} raw runs and {len(wl)} median rows; explain sub-linear speedup",
                observed=f"medians: " + "; ".join(f"{s['workers']}w {s['median_elapsed_s']}s" for s in summary)
                         + f". {hi} workers give {speed:.2f}x, not {hi}x: 12 jobs need ceil(12/{hi})={waves} "
                           f"waves of 250 ms, so {hi - 12 % hi if 12 % hi else 0} workers idle in the last wave, "
                           f"plus dispatch/thread wake-up overhead. File: {path}",
                passed=ok, data={"raw": raw, "summary": summary})


def t22(eng, trials=3, **o):
    rows = []
    for kind, jtype, params in (("cpu", "cpu", {"increments": 10_000}),
                                ("file_io", "fileio", {"cycles": 12, "size": 4096})):
        for w in (1, 4):
            for trial in range(1, int(trials) + 1):
                fresh(eng, workers=w, capacity=20)
                eng.hold_dispatch()
                for _ in range(12):
                    eng.submit(jtype, dict(params))
                c0 = time.process_time()
                t0 = eng.release_dispatch()
                eng.wait_idle(60)
                rows.append({"kind": kind, "workers": w, "trial": trial,
                             "elapsed_s": round(time.perf_counter() - t0, 4),
                             "process_cpu_s": round(time.process_time() - c0, 4),
                             "completed": eng.snapshot()["counts"]["Completed"]})
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(os.path.join(RESULTS_DIR, "t22_cpu_vs_io.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    med = lambda k, wk, key: statistics.median(r[key] for r in rows if r["kind"] == k and r["workers"] == wk)
    def ratio(k):
        slow, fast = med(k, 1, "elapsed_s"), med(k, 4, "elapsed_s")
        return f"{slow / fast:.2f}x" if fast > 0 else "n/a (below clock resolution)"

    ok = all(r["completed"] == 12 for r in rows)
    return dict(settings=f"FCFS, capacity 20, 1 and 4 workers, {trials} trials",
                input="12 jobs: 10,000 locked increments  vs  12 x (write+fsync+read 4 KiB)",
                expected="Elapsed and process CPU time reported for both kinds",
                observed="; ".join(f"{k} {wk}w: elapsed {med(k, wk, 'elapsed_s')}s, CPU {med(k, wk, 'process_cpu_s')}s"
                                   for k in ("cpu", "file_io") for wk in (1, 4))
                         + f". Speedup 1->4 workers: CPU {ratio('cpu')}, file I/O {ratio('file_io')}. CPU jobs "
                           "share one lock and the GIL, so threads add little; fsync waits release the GIL and "
                           "can overlap. File: results/t22_cpu_vs_io.csv",
                passed=ok, data=rows)


def t23(eng, budget=8, hold=6, wait=4, big=9, **o):
    ok, obs = _budget(eng, int(budget), int(hold), int(wait), int(big), " MiB")
    return dict(settings=f"FCFS, 3 workers, simulated memory budget {budget} MiB",
                input=f"hold {hold} MiB; submit {wait} MiB and {big} MiB; release",
                expected=f"{wait} MiB waits then completes; {big} MiB rejected; usage returns to 0",
                observed=obs, passed=ok)


def t24(eng, **o):
    fresh(eng, workers=3, capacity=100)
    ids = []
    for _ in range(2):
        for fail in (False, True, False):
            ids.append(eng.submit("child", {"a": 7, "b": 5, "fail": fail})["id"])
            eng.wait_idle()
    js = [eng.jobs[i] for i in ids]
    sums = [j.result["sum"] for j in js if j.state == "Completed"]
    exits = [j.detail.get("exit_code") for j in js if j.state == "Failed"]
    ok = sums == [12] * 4 and exits == [2, 2] and RES.children_active == 0 and eng.budget_used == 0
    return dict(settings="FCFS, 3 workers, capacity 100",
                input="child jobs: success, error, success - submitted twice",
                expected="Four sums of 12, two exits with code 2, resource usage back to 0",
                observed=f"sums {sums}; failure exit codes {exits}; live children {RES.children_active} "
                         f"(peak {RES.children_peak})", passed=ok)


def t25(eng, jobs=90, workers=3, increments=10_000, **o):
    import psutil
    proc = psutil.Process()
    fresh(eng, workers=int(workers), capacity=max(100, int(jobs)))
    samples, phase = [], {"p": "before"}
    stop = threading.Event()
    proc.cpu_percent(None)

    def sampler():
        while not stop.is_set():
            samples.append({"t_ms": eng.now_ms(), "wall": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                            "phase": phase["p"], "cpu_percent": proc.cpu_percent(None),
                            "rss_mib": round(proc.memory_info().rss / 2**20, 2)})
            stop.wait(0.05)

    th = threading.Thread(target=sampler, name="monitor", daemon=True)
    th.start()
    time.sleep(0.5)
    phase["p"] = "during"
    eng.hold_dispatch()
    for _ in range(int(jobs)):
        eng.submit("cpu", {"increments": int(increments)})
    eng.release_dispatch()
    eng.wait_idle(120)
    phase["p"] = "after"
    time.sleep(0.5)
    stop.set()
    th.join()
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(os.path.join(RESULTS_DIR, "t25_monitor.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(samples[0]))
        w.writeheader()
        w.writerows(samples)
    by = lambda p: [s for s in samples if s["phase"] == p]
    summ = {p: (round(statistics.mean(s["cpu_percent"] for s in by(p)), 1),
                round(max(s["rss_mib"] for s in by(p)), 2)) for p in ("before", "during", "after") if by(p)}
    ok = set(summ) == {"before", "during", "after"} and RES.counter == int(jobs) * int(increments)
    return dict(settings=f"FCFS, {workers} workers, capacity {max(100, int(jobs))}, sample every 50 ms",
                input=f"{jobs} CPU jobs x {increments} increments",
                expected="Timestamped CPU % and RSS (MiB) before, during and after",
                observed="; ".join(f"{p}: mean CPU {c}%, max RSS {m} MiB" for p, (c, m) in summ.items())
                         + f"; {len(samples)} samples; counter {RES.counter}. File: results/t25_monitor.csv",
                passed=ok)


# ---------------------------------------------------------------- registry and runner
TESTS = {
    "T01": ("Single job lifecycle", t01), "T02": ("Reject invalid input", t02),
    "T03": ("20 distinct IDs", t03), "T04": ("One worker, no overlap", t04),
    "T05": ("Three workers, peak 3", t05), "T06": ("Bounded queue rejects", t06),
    "T07": ("Blocking idle wait", t07), "T08": ("Two concurrent clients", t08),
    "T09": ("FCFS dispatch order", t09), "T10": ("Non-preemptive priority", t10),
    "T11": ("Shared counter lock", t11), "T12": ("Shared file appends", t12),
    "T13": ("Global lock order", t13), "T14": ("Child process over pipe", t14),
    "T15": ("Failed child recovery", t15), "T16": ("Unit budget", t16),
    "T17": ("Benchmark 1/2/4 workers", t17), "T18": ("Graceful stop", t18),
    "T19": ("Race condition", t19), "T20": ("Deadlock and timeout", t20),
    "T21": ("Scaling 1/2/4/8", t21), "T22": ("CPU vs file I/O", t22),
    "T23": ("Memory budget", t23), "T24": ("Fault injection", t24),
    "T25": ("Resource monitor", t25),
}

RUN_LOCK = threading.Lock()


class TestCenter:
    def __init__(self, eng):
        self.eng = eng
        self.results = {}
        self.status = {"running": None, "queue": [], "done": 0}

    def run(self, tid, **opts):
        tid = tid.upper()
        title, fn = TESTS[tid]
        with RUN_LOCK:
            self.status["running"] = tid
            first = self.eng.log("test_start", test_id=tid, opts=opts or None)
            t0 = time.perf_counter()
            try:
                row = fn(self.eng, **opts)
            except Exception as e:
                row = dict(settings="-", input="-", expected="-", observed=f"ERROR {type(e).__name__}: {e}",
                           passed=False)
                try:  # leave the engine usable for the next test
                    self.eng.release_all_jobs()
                    if self.eng.dispatch_held:
                        self.eng.release_dispatch()
                    self.eng.wait_idle(10)
                    if not self.eng.workers:
                        self.eng.restart()
                except Exception:
                    pass
            last = self.eng.log("test_end", test_id=tid, passed=row["passed"])
            row = {"test_id": tid, "title": title, **row, "passed": bool(row["passed"]),
                   "opts": opts or None, "trace_ref": f"results/trace.jsonl#events-{first}-{last}",
                   "duration_s": round(time.perf_counter() - t0, 2),
                   "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            self.results[tid] = row
            self.status["running"] = None
            self.status["done"] += 1
            return row

    def run_many(self, ids):
        self.status.update(queue=list(ids), done=0)
        for tid in ids:
            self.status["queue"].remove(tid)
            self.run(tid)

    def run_all_async(self, ids=None):
        ids = ids or list(TESTS)
        threading.Thread(target=self.run_many, args=(ids,), name="testcenter", daemon=True).start()

    # ------------------------------------------------------------ export
    def rows(self):
        return [self.results[t] for t in TESTS if t in self.results]

    def export_json(self):
        rows = self.rows()
        return {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "summary": {"passed": sum(r["passed"] for r in rows),
                            "failed": sum(not r["passed"] for r in rows),
                            "not_run": len(TESTS) - len(rows)},
                "results": rows}

    CSV_FIELDS = ["test_id", "title", "settings", "input", "expected", "observed", "pass_fail",
                  "trace_ref", "duration_s", "run_at"]

    def export_csv(self, fh):
        w = csv.DictWriter(fh, fieldnames=self.CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in self.rows():
            w.writerow({**r, "pass_fail": "PASS" if r["passed"] else "FAIL"})

    def save(self):
        os.makedirs(RESULTS_DIR, exist_ok=True)
        with open(os.path.join(RESULTS_DIR, "test_results.json"), "w") as f:
            json.dump(self.export_json(), f, indent=2, default=str)
        with open(os.path.join(RESULTS_DIR, "test_results.csv"), "w", newline="") as f:
            self.export_csv(f)
        with open(os.path.join(RESULTS_DIR, "trace.jsonl"), "w") as f:
            for e in list(self.eng.events):
                f.write(json.dumps(e, default=str) + "\n")
        return RESULTS_DIR
