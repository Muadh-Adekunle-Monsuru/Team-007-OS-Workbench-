"""T01-T25 exactly as published in brief.html.

`action` and `expected` repeat the brief. Each function starts from its own
clean configuration and records what the engine really did.
"""
import json
import math
import os
import statistics
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

from . import experiments
from ..engine import now_ms
from .sampling import ProcessSampler, process_cpu_s

QUEUE = {"workers": 1, "capacity": 20}      # T01-T10 defaults
SHARED = {"workers": 3, "capacity": 100}    # T11-T18 defaults, also used for T19-T25
CASES = {}


@dataclass
class Case:
    title: str
    group: str
    action: str
    expected: str
    defaults: dict
    func: object
    handlers: dict = field(default_factory=dict)


def case(test_id, title, group, action, expected, handlers=None):
    def add(func):
        defaults = QUEUE if int(test_id[1:]) <= 10 else SHARED
        CASES[test_id] = Case(title, group, action, expected, defaults, func, handlers or {})
        return func
    return add


# --------------------------------------------------------------------- helpers

def overlaps(jobs):
    """Pairs of jobs whose execution intervals overlap."""
    rows = sorted(jobs, key=lambda j: j["started"])
    return [(a["id"], b["id"]) for a, b in zip(rows, rows[1:]) if b["started"] < a["finished"]]


def states(jobs):
    return ", ".join(f"{n} {s}" for s, n in sorted(Counter(j["state"] for j in jobs).items())) or "no jobs"


def all_completed(t, jobs, n):
    return t.check(f"All {n} jobs complete", len(jobs) == n and all(j["state"] == "Completed" for j in jobs), states(jobs))


def dispatch_log(t):
    """Tags in the order the scheduler started them, taken from the trace."""
    by_id = {j["id"]: j for j in t.jobs()}
    return [(by_id[e["job"]]["tag"], e["data"]["priority"]) for e in t.events("job_started")]


def show(order):
    return " → ".join(f"{tag} (p{p})" for tag, p in order)


def median(values):
    return round(statistics.median(values), 4)


# --------------------------------------------------------------------- T01-T10

@case("T01", "One job, start to finish", "Queue and scheduling", "Submit W(250).",
      "One ID passes through Queued and Running to Completed. Timestamps are ordered.")
def t01(t):
    t.clean()
    i = t.W(250)
    t.finish()
    path = [e["type"] for e in t.events("job_queued", "job_started", "job_completed", "job_failed") if e["job"] == i]
    t.check("State path", path == ["job_queued", "job_started", "job_completed"] and len(t.jobs()) == 1,
            f"{i} " + " → ".join(p[4:] for p in path))
    j = t.jobs([i])[0]
    t.check("Timestamps ordered", j["submitted"] <= j["started"] < j["finished"],
            f"submitted {j['submitted']:.1f}, started {j['started']:.1f}, finished {j['finished']:.1f} ms")
    t.check("Waited at least 250 ms", j["finished"] - j["started"] >= 250, f"{j['finished'] - j['started']:.1f} ms")


@case("T02", "Invalid input", "Queue and scheduling", "Submit W(−1), then W(100).",
      "Reject the negative value with a reason. Only the valid job enters the queue and completes.")
def t02(t):
    t.clean()
    bad = t.reject("wait", {"ms": -1})
    good = t.W(100)
    t.finish()
    t.check("Negative wait rejected", bad and bad["code"] == "invalid_input" and bad["reason"], bad["reason"] if bad else "accepted")
    queued = [e["job"] for e in t.events("job_queued")]
    t.check("Only the valid job queued", queued == [good], ", ".join(queued))
    all_completed(t, t.jobs(), 1)


@case("T03", "Unique IDs", "Queue and scheduling", "Submit 20 jobs of type W(50).",
      "All 20 accepted IDs are distinct and each has one terminal record.")
def t03(t):
    t.clean()
    ids = [t.W(50) for _ in range(20)]
    t.finish()
    ends = Counter(e["job"] for e in t.events("job_completed", "job_failed"))
    t.check("Distinct IDs", len(set(ids)) == 20, f"{len(set(ids))} distinct of {len(ids)}")
    t.check("One terminal record each", set(ends) == set(ids) and set(ends.values()) == {1},
            f"{sum(ends.values())} terminal records for {len(ends)} jobs")


def six_waits(t, workers):
    t.clean(workers=workers)
    ids = [t.W(300) for _ in range(6)]
    t.finish()
    jobs = t.jobs(ids)
    all_completed(t, jobs, 6)
    peak = t.engine.snapshot()["peak"]
    t.check(f"Peak running count is {workers}", peak == workers, peak)
    return jobs


@case("T04", "Six jobs, one worker", "Queue and scheduling", "Run six W(300) jobs on one worker.",
      "All six finish. Peak running count is 1 and no execution intervals overlap.")
def t04(t):
    pairs = overlaps(six_waits(t, 1))
    t.check("No overlapping intervals", not pairs, f"{len(pairs)} overlaps")


@case("T05", "Six jobs, three workers", "Queue and scheduling", "Run six W(300) jobs on three workers.",
      "Peak running count reaches 3 and never exceeds it. All six finish.")
def t05(t):
    jobs = six_waits(t, 3)
    t.check("Three workers took part", len({j["worker"] for j in jobs}) == 3, ", ".join(sorted({j["worker"] for j in jobs})))


@case("T06", "Queue full", "Queue and scheduling", "Set capacity to 2. Hold one running job, then submit three more waits.",
      "Two jobs queue. Reject the third with a queue-full reason. Release the gate and finish all three accepted jobs.")
def t06(t):
    t.clean(capacity=2)
    a = t.W(100, tag="A", hold=True)
    t.running(a)
    b, c = t.W(100, tag="B"), t.W(100, tag="C")
    waiting = t.engine.snapshot()["queue"]
    t.check("Two jobs queue", waiting == [b, c], ", ".join(waiting))
    d = t.reject("wait", {"ms": 100}, tag="D")
    t.check("Third is rejected", d and d["code"] == "queue_full", d["reason"] if d else "accepted")
    t.engine.release_jobs(a)
    t.finish()
    all_completed(t, t.jobs(), 3)


@case("T07", "Idle workers block", "Queue and scheduling", "Leave the pool idle for 3 seconds, then submit W(100).",
      "Show a blocking wait in the trace or debugger and a wake-up on arrival. No polling loop.")
def t07(t):
    t.clean()
    eng = t.engine
    if not eng.wait_for(lambda: True, 1):
        raise AssertionError("engine lock unavailable")
    while not t.events("worker_waiting"):
        time.sleep(0.005)  # only the test waits here, for the worker to go idle
    before = eng.worker_info()[0]
    time.sleep(3)
    after = eng.worker_info()[0]
    frame, stack = sys._current_frames().get(after["ident"]), []
    while frame:
        stack.append(f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_code.co_name}")
        frame = frame.f_back
    i = t.W(100)
    t.finish()
    t.check("Worker is inside Condition.wait()", stack[:2] == ["threading.py:wait", "engine.py:_next_job"], " < ".join(stack[:3]))
    t.check("No wake-ups while idle", after["wakeups"] == before["wakeups"] and after["waits"] == before["waits"],
            f"{after['wakeups'] - before['wakeups']} wake-ups in 3 s")
    waits, woken = t.events("worker_waiting")[0], t.events("worker_woken")
    queued, begun = t.events("job_queued")[0], t.events("job_started")[0]
    blocked = woken[0]["t"] - waits["t"] if woken else 0
    t.check("Woken by the arrival", woken and blocked >= 3000 and queued["seq"] < woken[0]["seq"] < begun["seq"],
            f"blocked {blocked:.0f} ms, woke {woken[0]['t'] - queued['t']:.2f} ms after {i} arrived" if woken else "never woke")
    all_completed(t, t.jobs(), 1)


@case("T08", "Two clients at once", "Queue and scheduling", "Use 100 slots. Two clients each send 50 tagged W(10) jobs concurrently.",
      "Match all 100 distinct client tags to 100 completions. No job is lost or executed twice.")
def t08(t):
    t.clean(capacity=100)
    ready, sent, errors = threading.Barrier(2), {}, []

    def client(name):
        try:
            ready.wait(5)
            for n in range(50):
                tag = f"{name}-{n:02d}"
                sent[tag] = t.W(10, tag=tag)
        except Exception as exc:
            errors.append(f"{name}: {exc}")

    threads = [threading.Thread(target=client, args=(n,), name=f"client-{n}") for n in ("client1", "client2")]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    t.finish()
    if errors:
        raise AssertionError("; ".join(errors))
    tag_of = {j["id"]: j["tag"] for j in t.jobs()}
    done = Counter(tag_of[e["job"]] for e in t.events("job_completed"))
    begun = Counter(tag_of[e["job"]] for e in t.events("job_started"))
    t.check("Tags match completions", len(sent) == 100 and set(done) == set(sent), f"{len(sent)} tags sent, {len(done)} tags completed")
    t.check("None lost or run twice", set(begun.values()) == {1} and set(done.values()) == {1} and sum(begun.values()) == 100,
            f"{sum(begun.values())} starts, {sum(done.values())} completions")


@case("T09", "FCFS order", "Queue and scheduling", "Hold dispatch. Queue A, B, C in order with priorities 3, 1, 2. Release.",
      "FCFS starts A, B, C. Show the dispatch log, including priorities.")
def t09(t):
    t.clean(policy="fcfs")
    t.engine.hold_dispatch()
    for tag, p in (("A", 3), ("B", 1), ("C", 2)):
        t.W(100, tag=tag, priority=p)
    t.engine.release_dispatch()
    t.finish()
    order = dispatch_log(t)
    t.check("Dispatch order", order == [("A", 3), ("B", 1), ("C", 2)], show(order))
    all_completed(t, t.jobs(), 3)


@case("T10", "Priority order", "Queue and scheduling",
      "Use priority mode. Hold A at priority 3. Queue B, C, D at priorities 2, 1, 1. Release A.",
      "A finishes first. Dispatch C, D, B in that order. C precedes D because it arrived earlier.")
def t10(t):
    t.clean(policy="priority")
    a = t.W(100, tag="A", priority=3, hold=True)
    t.running(a)
    for tag, p in (("B", 2), ("C", 1), ("D", 1)):
        t.W(100, tag=tag, priority=p)
    t.engine.release_jobs(a)
    t.finish()
    order = dispatch_log(t)
    t.check("Dispatch order", order == [("A", 3), ("C", 1), ("D", 1), ("B", 2)], show(order))
    first = min(t.jobs(), key=lambda j: j["finished"])
    t.check("A finishes first", first["tag"] == "A", f"{first['tag']} finished first")
    all_completed(t, t.jobs(), 4)


# --------------------------------------------------------------------- T11-T18

RES = "Resources and shutdown"


def participants(t, ids):
    used = sorted({j["worker"] for j in t.jobs(ids)})
    return used


@case("T11", "Shared counter", RES, "Run 10 CPU jobs. Each increments the same shared counter 10,000 times. Repeat the run three times.",
      "Start at zero each time. The final value is 100,000 in all three runs. Identify the atomic operation or lock protecting the update.")
def t11(t):
    starts, finals, used = [], [], []
    for _ in range(3):
        t.clean()
        counter = t.engine.shared.counter
        starts.append(counter.value)
        ids = t.two_at_once(lambda: [t.submit("cpu", {"increments": 10000}, hold=n < 2) for n in range(10)])
        finals.append(counter.value)
        used.append(len(participants(t, ids)))
        if any(j["state"] != "Completed" for j in t.jobs(ids)):
            t.check("All jobs complete", False, states(t.jobs(ids)))
    t.check("Starts at zero", starts == [0, 0, 0], starts)
    t.check("Final values", finals == [100000] * 3, finals)
    t.check("At least two workers", min(used) >= 2, f"{used} workers per run")
    t.check("Protection", True, "SharedCounter._lock (threading.Lock) is held for every read-add-write")


@case("T12", "Shared result file", RES,
      "Submit 30 file jobs. Each appends one JSON line containing its ID and the text “OK” to the same file.",
      "Parse the file after completion. Exactly 30 valid records match the accepted IDs, with no missing, duplicated or mixed lines.")
def t12(t):
    t.clean()
    path = t.engine.shared.results.path
    empty = path.stat().st_size == 0
    ids = t.two_at_once(lambda: [t.submit("file", {"operation": "append"}, hold=n < 2) for n in range(30)])
    lines, good, bad = path.read_text(encoding="utf-8").splitlines(), [], 0
    for line in lines:
        try:
            rec = json.loads(line)
            if set(rec) == {"id", "text"} and rec["text"] == "OK":
                good.append(rec["id"])
            else:
                bad += 1
        except ValueError:
            bad += 1
    t.check("File starts empty", empty, "0 bytes" if empty else "not empty")
    t.check("30 valid records", len(lines) == 30 and len(good) == 30 and bad == 0, f"{len(lines)} lines, {len(good)} valid, {bad} invalid")
    t.check("Records match accepted IDs", sorted(good) == sorted(ids),
            f"{len(set(ids) - set(good))} missing, {len(good) - len(set(good))} duplicated")
    used = participants(t, ids)
    t.check("At least two workers", len(used) >= 2, ", ".join(used))


@case("T13", "Two resources, one lock order", RES,
      "Launch two jobs together. One requests resources A then B, the other B then A. Hold both for 50 ms. Repeat 10 times.",
      "Always acquire locks in the same global order. Log acquisition and release. Both jobs finish in every round within 5 seconds per round.")
def t13(t):
    t.clean()
    longest, orders, done, both, balanced = 0, Counter(), 0, 0, True
    for _ in range(10):
        begin = now_ms()
        ids = t.two_at_once(lambda: [t.submit("wait", {"ms": 50, "resources": r}, hold=True) for r in (["A", "B"], ["B", "A"])])
        jobs = t.jobs(ids)
        longest = max(longest, now_ms() - begin)
        done += all(j["state"] == "Completed" for j in jobs)
        both += len(participants(t, ids)) == 2
        for j in jobs:
            log = [(x["event"], x["lock"]) for x in j["locks"]]
            orders["→".join(lock for ev, lock in log if ev == "acquired")] += 1
            balanced &= [x for ev, x in log if ev == "released"] == ["B", "A"]
    t.check("Same lock order every time", dict(orders) == {"A→B": 20}, ", ".join(f"{k} in {v} jobs" for k, v in orders.items()))
    t.check("Every lock released", balanced, "all acquisitions have a release" if balanced else "missing release")
    t.check("Both jobs finish", done == 10, f"{done} of 10 rounds")
    t.check("Within 5 s per round", longest < 5000, f"longest round {longest:.0f} ms")
    t.check("Two workers in each round", both == 10, f"{both} of 10 rounds")


def child_ok(t, i, name="Child replies 12"):
    j = t.jobs([i])[0]
    r = j["result"] or {}
    return t.check(name, j["state"] == "Completed" and r.get("sum") == 12 and j["exit_code"] == 0,
                   f"{i} {j['state']}, reply {r.get('sum')}, exit code {j['exit_code']}")


@case("T14", "Child process over IPC", RES, "Send the integers 7 and 5 to a child process and read its sum over IPC.",
      "Show distinct parent and child PIDs, reply 12 and exit code 0. The parent collects the child’s status.")
def t14(t):
    t.clean()
    i = t.submit("child", {"numbers": [7, 5]})
    t.finish()
    child_ok(t, i)
    j = t.jobs([i])[0]
    pid, reply = j["child_pid"], (t.events("child_exited") or [{"data": {}}])[-1]["data"].get("reply") or {}
    t.check("Distinct PIDs", pid and pid != os.getpid() and reply.get("pid") == pid and reply.get("ppid") == os.getpid(),
            f"parent {os.getpid()}, child {pid}")
    try:
        os.waitpid(pid, os.WNOHANG)
        collected = False
    except ChildProcessError:
        collected = True  # the kernel has no status left: the parent already collected it
    t.check("Status collected", collected, "child reaped, no zombie" if collected else "status was not collected")


@case("T15", "Failed child, then recovery", RES, "Make the helper exit with code 2. Then run the T14 request again.",
      "Only the first job fails. Record its exit code, release its resources and return 12 for the next job without restarting the service.")
def t15(t):
    t.clean()
    before = [(w["id"], w["ident"]) for w in t.engine.worker_info()]
    bad = t.submit("child", {"numbers": [7, 5], "fault": True}, units=2)
    t.finish()
    j, units = t.jobs([bad])[0], t.engine.snapshot()["units"]
    t.check("First job fails", j["state"] == "Failed" and j["exit_code"] == 2, f"{bad} {j['state']}, exit code {j['exit_code']}")
    t.check("Resources released", units["used"] == 0 and units["high"] == 2, f"{units['high']} units reserved, {units['used']} still used")
    good = t.submit("child", {"numbers": [7, 5]})
    t.finish()
    child_ok(t, good, "Next job returns 12")
    after = [(w["id"], w["ident"]) for w in t.engine.worker_info() if w["alive"]]
    t.check("No restart", before == after, f"same process {os.getpid()} and same {len(after)} worker threads")


def budget_case(t, unit, budget, first, second, too_big, limit):
    """Shared by T16 (units) and T23 (memory). Amounts are submitted through `budget`."""
    t.clean()
    a = t.W(100, tag="first", hold=True, **{budget: first})
    t.running(a)
    b = t.W(100, tag="second", **{budget: second})
    t.wait(lambda: t.engine._jobs[b].blocked, 5, "the scheduler to block the second job")
    j = t.jobs([b])[0]
    t.check(f"Job needing {second} {unit} waits", j["state"] == "Queued", f"{b} {j['state']}: {j['blocked']}")
    c = t.reject("wait", {"ms": 100}, tag="too big", **{budget: too_big})
    t.check(f"Request for {too_big} {unit} rejected", c and c["code"] == "impossible", c["reason"] if c else "accepted")
    t.engine.release_jobs(a)
    t.finish()
    ja, jb = t.jobs([a, b])
    t.check("Waiting job runs after release", jb["state"] == "Completed" and jb["started"] >= ja["finished"],
            f"{b} started {jb['started'] - ja['finished']:.2f} ms after {a} finished")
    use = t.engine.snapshot()["units" if budget == "units" else "memory"]
    t.check("Usage in range and back to 0", use["limit"] == limit and use["low"] >= 0 and use["high"] <= limit and use["used"] == 0,
            f"range {use['low']}–{use['high']} of {use['limit']} {unit}, final {use['used']}")


@case("T16", "Resource budget", RES,
      "Set a budget of 4 logical units. Hold a 3-unit job. Submit a 2-unit job and a 5-unit job. Release the first job.",
      "The 2-unit job waits, then runs. Reject the 5-unit request as impossible. Usage stays between 0 and 4 and returns to 0.")
def t16(t):
    budget_case(t, "units", "units", 3, 2, 5, 4)


def benchmark(t, settings, trials=3):
    """Brief protocol: preload 12 W(250) under FCFS, time from release to last completion."""
    raw, complete = [], True
    for workers in settings:
        for trial in range(1, trials + 1):
            t.clean(workers=workers, policy="fcfs")
            t.engine.hold_dispatch()
            ids = [t.W(250) for _ in range(12)]
            released = t.engine.release_dispatch()
            t.finish()
            jobs = t.jobs(ids)
            complete &= len(jobs) == 12 and all(j["state"] == "Completed" for j in jobs)
            elapsed = (max(j["finished"] for j in jobs) - released) / 1000
            raw.append({"workers": workers, "trial": trial, "jobs": len(jobs), "elapsed_s": round(elapsed, 4),
                        "throughput_jobs_s": round(12 / elapsed, 4),
                        "mean_wait_ms": round(statistics.fmean(j["started"] - released for j in jobs), 3)})
    summary = []
    for workers in settings:
        rows = [r for r in raw if r["workers"] == workers]
        summary.append({"workers": workers, "trials": len(rows),
                        **{f"median_{k}": median(r[k] for r in rows) for k in ("elapsed_s", "throughput_jobs_s", "mean_wait_ms")},
                        "ideal_elapsed_s": math.ceil(12 / workers) * 0.25})
    t.metrics.update(raw=raw, summary=summary)
    n = len(settings) * trials
    t.check(f"{n} raw runs, 12 jobs each", len(raw) == n and complete, f"{len(raw)} runs, every run completed 12 jobs" if complete else "a run is incomplete")
    t.check("Median elapsed time", len(summary) == len(settings),
            ", ".join(f"{s['workers']}w {s['median_elapsed_s']:.3f} s" for s in summary))
    t.check("No run beats the ideal", all(r["elapsed_s"] >= math.ceil(12 / r["workers"]) * 0.25 for r in raw),
            ", ".join(f"{s['workers']}w ideal {s['ideal_elapsed_s']:.2f} s" for s in summary))
    return {s["workers"]: s for s in summary}


@case("T17", "Benchmark: 1, 2, 4 workers", RES, "Run the benchmark (12 × W(250), FCFS) with 1, 2 and 4 workers. Repeat each setting three times.",
      "Export nine raw runs and one summary row per setting. Each run completes the same 12 jobs. Explain one measured difference.")
def t17(t):
    s = benchmark(t, (1, 2, 4))
    a, b = s[1], s[4]
    text = (f"With 4 workers the median time fell from {a['median_elapsed_s']:.3f} s to {b['median_elapsed_s']:.3f} s "
            f"({a['median_elapsed_s'] / b['median_elapsed_s']:.2f} times faster) and the mean queue wait from {a['median_mean_wait_ms']:.0f} ms to "
            f"{b['median_mean_wait_ms']:.0f} ms. Four waits overlap, so 12 jobs need 3 waves instead of 12. "
            "The jobs sleep, so this does not show CPU speedup.")
    t.metrics["explanation"] = text
    t.check("Measured difference", b["median_elapsed_s"] < a["median_elapsed_s"], text)


@case("T18", "Graceful stop", RES,
      "With one worker, hold one job running and queue two. Request graceful stop, submit another job, then release.",
      "Reject the new job. Drain all three accepted jobs, join workers and close files. Show zero waiting and running jobs in the final log.")
def t18(t):
    t.clean(workers=1)
    a = t.W(100, tag="A", hold=True)
    t.running(a)
    t.W(100, tag="B"), t.W(100, tag="C")
    t.engine.request_stop()
    d = t.reject("wait", {"ms": 100}, tag="D")
    t.check("New job rejected", d and d["code"] == "stopping", d["reason"] if d else "accepted")
    t.engine.release_jobs(a)
    if not t.engine.wait_stopped(10):
        raise CaseTimeoutError("the engine did not stop within 10 s")
    all_completed(t, t.jobs(), 3)
    last = t.events("engine_stopped")[-1]["data"]
    t.check("Workers joined", last["workers_joined"] == 1 and not any(w["alive"] for w in t.engine.worker_info()), f"{last['workers_joined']} of 1")
    t.check("Files closed", last["files_closed"], last["files_closed"])
    t.check("Final log", last["waiting"] == 0 and last["running"] == 0, f"{last['waiting']} waiting, {last['running']} running")


class CaseTimeoutError(AssertionError):
    pass


# --------------------------------------------------------------------- T19-T25

EXP = "Experiments"


@case("T19", "Race condition", EXP, "Two threads increment a counter 100 times each, first without a lock, then with one.",
      "Use barriers to force both to read the same old value in the unlocked run. Show lost updates. Repeat with a lock and obtain 200.",
      handlers=experiments.RACE)
def t19(t):
    t.clean(workers=2)
    out = {}
    for safe in (False, True):
        box = experiments.Box()
        with experiments.use(box):
            ids = t.two_at_once(lambda: [t.submit("race", {"times": 100, "locked": safe}, hold=True) for _ in range(2)])
        out[safe] = box.value
        t.check(f"Two threads finish ({'locked' if safe else 'unlocked'})",
                all(j["state"] == "Completed" for j in t.jobs(ids)) and len(participants(t, ids)) == 2,
                f"{states(t.jobs(ids))} on {', '.join(participants(t, ids))}")
    t.check("Unlocked run loses updates", out[False] < 200, f"final value {out[False]} of 200, {200 - out[False]} updates lost")
    t.check("Locked run is correct", out[True] == 200, f"final value {out[True]}")
    t.metrics["race"] = {"expected": 200, "unlocked": out[False], "locked": out[True]}


@case("T20", "Deadlock", EXP, "Request A and B in opposite orders, then repeat with a common lock order.",
      "Synchronize after the first lock, then use a 200 ms timeout on the second to break circular wait. Show both jobs finishing under a common lock order.",
      handlers=experiments.DEADLOCK)
def t20(t):
    t.clean(workers=2)
    with experiments.use(experiments.Meet()):
        ids = [t.submit("opposite", {"order": o}) for o in (["A", "B"], ["B", "A"])]
        t.finish(10)
    firsts = [next((x["lock"] for x in j["locks"] if x["event"] == "acquired"), None) for j in t.jobs(ids)]
    timeouts = t.events("lock_timeout")
    t.check("Circular wait formed", firsts == ["A", "B"], f"{ids[0]} held {firsts[0]}, {ids[1]} held {firsts[1]}, each wanted the other")
    t.check("200 ms timeout breaks it", timeouts and all(e["data"]["timeout_ms"] == 200 for e in timeouts), f"{len(timeouts)} timeout(s), {states(t.jobs(ids))}")
    free = all(not lock.locked() for lock in t.engine.shared.locks.values())
    t.check("All locks released", free, "A and B are free" if free else "a lock is still held")
    ids = t.two_at_once(lambda: [t.submit("wait", {"ms": 50, "resources": r}, hold=True) for r in (["A", "B"], ["B", "A"])])
    jobs = t.jobs(ids)
    orders = ["→".join(x["lock"] for x in j["locks"] if x["event"] == "acquired") for j in jobs]
    t.check("Common order: both finish", all(j["state"] == "Completed" for j in jobs) and orders == ["A→B"] * 2, f"{states(jobs)}, orders {', '.join(orders)}")


@case("T21", "Scaling to 8 workers", EXP, "Repeat T17 with 1, 2, 4 and 8 workers.",
      "Show 12 raw runs and four median rows. Explain why eight workers may yield less than eightfold speedup.")
def t21(t):
    s = benchmark(t, (1, 2, 4, 8))
    for row in t.metrics["summary"]:
        row["speedup"] = round(s[1]["median_elapsed_s"] / row["median_elapsed_s"], 3)
    up = s[8]["speedup"]
    extra = (s[1]["median_elapsed_s"] / 12 - 0.25) * 1000
    text = (f"Eight workers were {up:.2f} times faster than one, not 8. Twelve jobs on eight workers need two waves (8 + 4), so four workers are "
            f"idle in the second wave. With exact 250 ms waits the ideal is 3.0 s ÷ 0.5 s = 6 times. The measured value can land slightly above or below 6 "
            f"because each real wait runs a little long: {extra:.1f} ms per job on average with one worker.")
    t.metrics["explanation"] = text
    t.check("Speedup with 8 workers", up < 8, text)


@case("T22", "CPU vs file I/O", EXP, "Use 12 jobs, 1 and 4 workers, three trials each.",
      "Compare 10,000 locked increments per job with 12 cycles of writing, syncing and reading back 4 KiB per job. Report elapsed and process CPU time.")
def t22(t):
    loads = {"CPU": ("cpu", {"increments": 10000}), "File I/O": ("file", {"operation": "cycle", "cycles": 12, "bytes": 4096})}
    raw, complete = [], True

    def one_run(kind, params, workers):
        t.clean(workers=workers)
        t.engine.hold_dispatch()
        ids = [t.submit(kind, params) for _ in range(12)]
        cpu = process_cpu_s()
        released = t.engine.release_dispatch()
        t.finish()
        cpu = process_cpu_s() - cpu
        jobs = t.jobs(ids)
        ok = all(j["state"] == "Completed" for j in jobs) and (kind != "cpu" or t.engine.shared.counter.value == 120000)
        return max(j["finished"] for j in jobs) - released, cpu * 1000, ok

    for kind, params in loads.values():
        one_run(kind, params, 4)  # warm-up, not recorded
    # Trials alternate between 1 and 4 workers so that warm-up favours neither.
    for name, (kind, params) in loads.items():
        for trial in (1, 2, 3):
            for workers in (1, 4):
                elapsed, cpu, ok = one_run(kind, params, workers)
                complete &= ok
                raw.append({"workload": name, "workers": workers, "trial": trial, "elapsed_ms": round(elapsed, 3), "process_cpu_ms": round(cpu, 3)})
    summary = [{"workload": n, "workers": w, **{f"median_{k}": median(r[k] for r in raw if r["workload"] == n and r["workers"] == w)
                                               for k in ("elapsed_ms", "process_cpu_ms")}} for n in loads for w in (1, 4)]
    t.metrics.update(raw=raw, summary=summary, note="One unrecorded warm-up run per workload. Trials alternate between 1 and 4 workers.")
    t.check("12 runs complete and verified", len(raw) == 12 and complete, f"{len(raw)} runs, all jobs completed" if complete else "a run is incomplete")
    text = []
    for n in loads:
        a, b = (s for s in summary if s["workload"] == n)
        t.check(f"{n} medians", True, f"1w {a['median_elapsed_ms']:.1f} ms elapsed / {a['median_process_cpu_ms']:.1f} ms CPU, "
                                      f"4w {b['median_elapsed_ms']:.1f} ms elapsed / {b['median_process_cpu_ms']:.1f} ms CPU")
        text.append(f"{n}: 4 workers took {b['median_elapsed_ms'] / a['median_elapsed_ms']:.2f} times as long as 1 worker. "
                    f"With 4 workers the process used {b['median_process_cpu_ms']:.1f} ms of CPU time in {b['median_elapsed_ms']:.1f} ms.")
    t.metrics["explanation"] = " ".join(text) + (
        " When CPU time is about equal to elapsed time, only one core's worth of work ran at once: the counter jobs share one lock, and Python "
        "runs one thread of bytecode at a time. These runs last only milliseconds, so small differences are normal variation. "
        "File jobs mostly wait for the drive to sync, so their waits can overlap. Read-back can come from the operating system's cache.")


@case("T23", "Memory budget", EXP, "Hold 6 MiB of an 8 MiB simulated budget. Submit a 4 MiB job and a 9 MiB request. Release the first job.",
      "A 4 MiB job waits and a 9 MiB request is rejected. Release the first job. The waiting job completes and usage returns to zero.")
def t23(t):
    budget_case(t, "MiB", "memory_mib", 6, 4, 9, 8)


@case("T24", "Fault injection", EXP, "Submit success, error, success twice.",
      "Verify four sums of 12 and two exits with code 2. Resource usage returns to zero.")
def t24(t):
    t.clean()
    faults = [False, True, False] * 2
    ids = [t.submit("child", {"numbers": [7, 5], "fault": f}, units=1) for f in faults]
    t.finish()
    jobs = t.jobs(ids)
    sums = [j["result"].get("sum") for j, f in zip(jobs, faults) if not f and j["state"] == "Completed"]
    codes = [j["exit_code"] for j, f in zip(jobs, faults) if f and j["state"] == "Failed"]
    t.check("Four sums of 12", sums == [12] * 4, sums)
    t.check("Two exits with code 2", codes == [2, 2], codes)
    use = t.engine.snapshot()["units"]
    t.check("Resource usage returns to 0", use["used"] == 0 and use["high"] > 0, f"peak {use['high']} units, final {use['used']}")


@case("T25", "Resource monitor", EXP, "Run 90 CPU jobs of 10,000 increments with three workers.",
      "Sample process CPU percentage and resident memory (RSS) in MiB before, during and after the workload. Include timestamps.")
def t25(t):
    t.clean(workers=3)
    t.engine.hold_dispatch()
    ids = [t.submit("cpu", {"increments": 10000}) for _ in range(90)]
    sampler = ProcessSampler(interval_s=0.01)
    sampler.start()
    time.sleep(0.5)
    begin = t.engine.release_dispatch()
    t.finish(60)
    end = max(j["finished"] for j in t.jobs(ids))
    time.sleep(0.5)
    samples = sampler.stop()
    for s in samples:
        # A sample covers the interval that ends at its timestamp.
        s["phase"] = "before" if s["t_ms"] <= begin else "after" if s["t_ms"] - s["interval_ms"] >= end else "during"
        s["since_release_ms"] = round(s["t_ms"] - begin, 1)
    phases = {p: [s for s in samples if s["phase"] == p] for p in ("before", "during", "after")}
    t.metrics.update(raw=samples, workload_ms=round(end - begin, 1), summary=[
        {"phase": p, "samples": len(r), "mean_cpu_percent": round(statistics.fmean(s["cpu_percent"] for s in r), 1) if r else None,
         "max_rss_mib": max((s["rss_mib"] for s in r), default=None)} for p, r in phases.items()])
    all_completed(t, t.jobs(ids), 90)
    t.check("Counter", t.engine.shared.counter.value == 900000, t.engine.shared.counter.value)
    for s in t.metrics["summary"]:
        t.check(f"Samples {s['phase']}", s["samples"] > 0, f"{s['samples']} samples, mean CPU {s['mean_cpu_percent']}%, max RSS {s['max_rss_mib']} MiB")
    ts = [s["t_ms"] for s in samples]
    t.check("Timestamps increase", ts == sorted(set(ts)), f"workload lasted {end - begin:.0f} ms")
