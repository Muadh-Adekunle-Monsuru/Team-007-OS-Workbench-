"""The published Workbench cases. All durations in the trace are monotonic milliseconds."""
from concurrent.futures import ThreadPoolExecutor
from statistics import mean, median
from threading import Barrier, Event, Lock
from time import monotonic, process_time
import json
import psutil

from engine import Pool


# title, reproducible input, success criterion
CASES = [
    ("Job lifecycle", "W(250)", "Queued, Running, Completed with ordered times"),
    ("Input validation", "W(-1), W(100)", "Reject the negative wait only"),
    ("Unique IDs", "20 × W(50)", "20 distinct IDs, one finish each"),
    ("One worker", "6 × W(300)", "Peak 1 with no overlap"),
    ("Three workers", "6 × W(300)", "Peak 3 with six completions"),
    ("Queue limit", "Hold one, submit three W(100), capacity 2", "Two waiting, one full rejection"),
    ("Idle blocking", "Idle 3 s, submit W(100)", "Block, wake and serve"),
    ("Concurrent clients", "2 clients × 50 tagged W(10)", "100 distinct tags, each completed once"),
    ("FCFS dispatch", "One worker, 20 slots. Pause dispatch and submit A (P3), B (P1), C (P2). Each waits 100 ms.", "A, B, C. The oldest arrival starts first, even when B has higher priority."),
    ("Priority dispatch", "One worker, 20 slots. Hold A (P3) on the worker. Submit B (P2), C (P1), D (P1). Each waits 100 ms.", "A finishes first. C and D tie, so earlier arrival C goes first. B starts last."),
    ("Shared counter", "3 runs × 10 jobs × 10,000 increments", "100,000 each under counter_lock"),
    ("Shared file", "30 JSON lines with ID and OK", "30 valid records match accepted IDs"),
    ("Lock order", "AB vs BA, hold 50 ms, 10 rounds", "Acquire AB, release BA, both finish within 5 s"),
    ("Child IPC", "Send 7 and 5 via pipes", "Different PIDs, reply 12, exit 0"),
    ("Child recovery", "Force exit 2 then send 7 and 5", "One failed job then reply 12, no restart"),
    ("Resource admission", "Budget 4, hold 3, request 2 then 5", "Wait, reject, finish and restore budget"),
    ("Worker benchmark", "12 × W(250), 1/2/4 workers, 3 trials", "9 runs and 3 median rows"),
    ("Graceful stop", "Hold one, queue two, stop and submit one", "Reject last, drain three, join and close"),
    ("Lost update", "2 threads × 100 increments, unlocked then locked", "Lost updates then 200"),
    ("Circular wait", "Opposite locks with 200 ms timeout, then ordered", "Timeout breaks cycle, both finish in order mode"),
    ("Scaling", "12 × W(250), 1/2/4/8 workers, 3 trials", "12 runs and 4 median rows"),
    ("CPU and file I/O", "12 jobs, 10k increments or 12 × 4 KiB sync/read, 1/4 workers × 3", "12 elapsed and CPU time pairs"),
    ("Memory admission", "8 MiB simulated, hold 6, request 4 and 9", "Wait, reject, finish, return to zero"),
    ("Fault injection", "Success, error, success twice", "Four sums of 12, two exits 2, no leaks"),
    ("Process monitor", "3 workers, 90 × 10,000 increments", "CPU % and RSS MiB before, during and after"),
]


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def events(pool, name):
    with pool.cv:
        return [e for e in pool.events if e["event"] == name]


def verify(pool, count, failed=0):
    pool.drain()
    jobs = list(pool.jobs.values())
    check(len(jobs) == count, "Wrong accepted count")
    check(sum(j["state"] == "Failed" for j in jobs) == failed, "Unexpected failure count")
    check(all(j["submitted"] <= j["start"] <= j["finish"] for j in jobs), "Out of order")
    ids = sorted(pool.jobs)
    for group in [("Queued",), ("Running",), ("Completed", "Failed")]:
        check(sorted(e["id"] for name in group for e in events(pool, name)) == ids,
              f"Duplicate or missing event in {group}")
    check(pool.peak <= pool.settings["workers"] and pool.used == 0, "Pool limit or leak")
    return jobs


def batch(pool, n, kind="wait", **args):
    for _ in range(n):
        pool.submit(kind, **args)
    return verify(pool, n)


def queue_case(number, start, obs, checkpoint):
    workers = 3 if number == 5 else 1
    capacity = {6: 2, 8: 100}.get(number, 20)
    pool = start(workers, capacity, policy="Priority" if number == 10 else "FCFS",
                 paused=number == 9)
    if number == 1:
        obs["job"] = batch(pool, 1, ms=250)[0]
    elif number == 2:
        pool.submit(ms=-1)
        batch(pool, 1)
        obs["rejected"] = pool.rejections
        check(len(pool.rejections) == 1 and "Wait" in pool.rejections[0]["reason"], "Bad rejection")
    elif number == 3:
        jobs = batch(pool, 20, ms=50)
        obs["distinct"] = len({j["id"] for j in jobs})
    elif number in (4, 5):
        jobs = batch(pool, 6, ms=300)
        peak = max(sum(j["start"] <= a["start"] < j["finish"] for j in jobs) for a in jobs)
        obs.update(peak=peak, completed=len(jobs))
        check(peak == workers == pool.peak, "Wrong overlap")
    elif number in (6, 10):
        gate = Event()
        pool.submit(tag="A", priority=3, gate=gate)
        pool.wait_for(lambda: events(pool, "Held"))
        for tag, priority in zip("BCD", [2, 1, 1]):
            pool.submit(tag=tag, priority=priority)
        obs.update(waiting=len(pool.queue), rejected=pool.rejections)
        checkpoint(pool)
        gate.set()
        if number == 6:
            verify(pool, 3)
            check(obs["waiting"] == 2 and [r["reason"] for r in pool.rejections] == ["Queue full"],
                  "Capacity policy")
        else:
            jobs = verify(pool, 4)
            obs["dispatch"] = [e["tag"] for e in events(pool, "Running")]
            check(obs["dispatch"] == list("ACDB") and jobs[0]["finish"] <= jobs[2]["start"],
                  "Priority or preemption")
    elif number == 7:
        pool.wait_for(lambda: len(pool.idle) == 1)
        pool.delay(3)
        batch(pool, 1)
        blocked = events(pool, "Blocked")[0]["ms"]
        queued = events(pool, "Queued")[0]["ms"]
        wake = events(pool, "Awake")[0]["ms"]
        obs.update(blocked_ms=queued-blocked, wake_ms=wake, queued_ms=queued)
        check(queued - blocked >= 3000 and wake >= queued, "Unexpected idle behavior")
    elif number == 8:
        together = Barrier(2, timeout=5)

        def client(name):
            for i in range(50):
                together.wait()
                pool.submit(tag=f"{name}{i}", ms=10)

        with ThreadPoolExecutor(max_workers=2) as clients:
            list(clients.map(client, "AB"))
        jobs = verify(pool, 100)
        tags = {j["tag"] for j in jobs}
        obs.update(tags=len(tags), completed=len(jobs))
        check(tags == {f"{c}{i}" for c in "AB" for i in range(50)}, "Client tags")
    elif number == 9:
        for tag, priority in zip("ABC", [3, 1, 2]):
            pool.submit(tag=tag, priority=priority)
        checkpoint(pool)
        pool.release()
        verify(pool, 3)
        obs["dispatch"] = [e["tag"] for e in events(pool, "Running")]
        check(obs["dispatch"] == list("ABC"), "FCFS order")


def shared(number, start, obs):
    obs["trials"] = []
    for _ in range({11: 3, 12: 1, 13: 10}[number]):
        pool = start()
        initial = pool.counter
        gate = Barrier(2, timeout=3)
        count = {11: 10, 12: 30, 13: 2}[number]
        for i in range(count):
            sync = gate if i < 2 else None
            if number == 13:
                pool.submit("locks", order=("AB", "BA")[i], gate=sync)
            else:
                pool.submit("cpu" if number == 11 else "file", gate=sync)
        if number == 13:
            pool.drain(5)
        jobs = verify(pool, count)
        workers = sorted({j["worker"] for j in jobs})
        row = dict(workers=workers, run=pool.run)
        obs["trials"].append(row)
        check(len(workers) >= 2, "Need two workers")
        if number == 11:
            row.update(initial=initial, jobs=len(jobs), counter=pool.counter, protection="counter_lock per increment")
            check(initial == 0, "Counter not reset")
            check(all(j["increments"] == 10000 for j in jobs), "Incomplete CPU job")
            check(pool.counter == sum(j["increments"] for j in jobs) == 100000, "Lost updates")
        elif number == 12:
            records = [json.loads(line) for line in pool.records.read_text().splitlines()]
            row["records"] = len(records)
            pool.log("Parsed file", records=records)
            check(sorted(r["id"] for r in records) == sorted(pool.jobs)
                  and all(r["text"] == "OK" for r in records), "File mismatch")
        else:
            row["elapsed_ms"] = max(j["finish"] for j in jobs) - jobs[0]["submitted"]
            check(row["elapsed_ms"] <= 5000, "Slow round")
            for job in jobs:
                for name, order in [("Acquired", "AB"), ("Unlock", "BA")]:
                    locks = [e["resource"] for e in events(pool, name) if e["id"] == job["id"]]
                    check(locks == list(order), "Incorrect lock order")


def children(number, pool, obs):
    codes = {14: [0], 15: [2, 0], 24: [0, 2, 0] * 2}[number]
    for code in codes:
        pool.submit("child", fail=bool(code), units=1)
        pool.drain()
    jobs = verify(pool, len(codes), codes.count(2))
    replies = events(pool, "Child")
    obs.update(children=replies, used=pool.used)
    check([r["exit"] for r in replies] == codes, "Wrong exit codes")
    for job, r in zip(jobs, replies):
        check(r["parent"] != r["child"] and job["id"] == r["id"], "Child identity")
        if r["exit"]:
            check(job["state"] == "Failed", "Expected a failed job")
        else:
            check(r["response"] == "12" and job["result"] == 12, "Incorrect sum")
    check(all(e["used"] == 0 for e in events(pool, "Released")), "Helper leaked resources")


def admission(number, start, obs, checkpoint):
    factor = 1 if number == 16 else 2
    limit = 4 * factor
    pool = start(budget=limit)
    gate = Event()
    pool.submit(units=3 * factor, gate=gate)
    pool.wait_for(lambda: events(pool, "Held"))
    pool.submit(units=2 * factor)
    pool.wait_for(lambda: events(pool, "Budget wait"))
    pool.submit(units=limit + 1)
    checkpoint(pool)
    gate.set()
    first, second = verify(pool, 2)
    check(second["start"] >= first["finish"], "Started without a complete reservation")
    usage = [e["used"] for e in pool.events if e["event"] in ("Reserved", "Released")]
    obs.update(usage=usage, units="MiB" if factor == 2 else "logical units", rejected=pool.rejections)
    check(usage == [3*factor, 0, 2*factor, 0] and len(pool.rejections) == 1
          and "budget" in pool.rejections[0]["reason"], "Admission failure")


def shutdown(pool, obs, checkpoint):
    gate = Event()
    pool.submit(gate=gate)
    pool.wait_for(lambda: events(pool, "Held"))
    pool.submit()
    pool.submit()
    pool.close_admissions()
    pool.submit()
    checkpoint(pool)
    gate.set()
    pool.stop()
    verify(pool, 3)
    obs.update(final=pool.events[-1], rejected=pool.rejections, completed=len(pool.jobs),
               files_closed=not pool.folder.exists())
    check([r["reason"] for r in pool.rejections] == ["Admissions closed"]
          and all(not t.is_alive() for t in pool.threads) and not pool.folder.exists(),
          "Shutdown incomplete")


def benchmark(number, start, obs):
    counts = [1, 2, 4] if number == 17 else [1, 2, 4, 8]
    obs.update(raw=[], medians=[])
    for workers in counts:
        for trial in range(1, 4):
            pool = start(workers, paused=True)
            for _ in range(12):
                pool.submit(ms=250)
            release = pool.release()
            jobs = verify(pool, 12)
            check(all(j["start"] >= release for j in jobs), "Premature dispatch")
            seconds = (max(j["finish"] for j in jobs) - release) / 1000
            obs["raw"].append(dict(workers=workers, trial=trial, run=pool.run,
                                   elapsed_s=seconds, jobs_s=12/seconds,
                                   mean_wait_ms=mean(j["start"]-release for j in jobs)))
        rows = obs["raw"][-3:]
        metrics = {key: median(r[key] for r in rows)
                   for key in ("elapsed_s", "jobs_s", "mean_wait_ms")}
        obs["medians"].append(dict(workers=workers, **metrics))
    first, last = obs["medians"][0], obs["medians"][-1]
    obs["interpretation"] = (
        f"Median elapsed time changed from {first['elapsed_s']:.3f} s to {last['elapsed_s']:.3f} s. "
        f"{counts[-1]} workers overlap waits in {2 if number == 21 else 3} waves instead of 12. "
        "This measures overlap of waits. Scheduling adds overhead.")
    if number == 21:
        obs["interpretation"] += " Only four jobs fill the last wave, limiting ideal speedup to 6x."


def lost_update(pool, obs):
    for locked in (False, True):
        barrier = Barrier(2, timeout=3)
        value = 0
        mutex = Lock()

        def increment(thread):
            nonlocal value
            barrier.wait()
            for step in range(100):
                if locked:
                    with mutex:
                        value += 1
                else:
                    old = value
                    barrier.wait()
                    value = old + 1
                    barrier.wait()
                    if step in (0, 99):
                        pool.log("Split increment", thread=thread, step=step, read=old, wrote=old+1)

        with ThreadPoolExecutor(max_workers=2) as pair:
            list(pair.map(increment, [1, 2]))
        mode = "locked" if locked else "unlocked"
        obs[mode] = value
        pool.log("Counter", mode=mode, value=value)
    check(obs == {"unlocked": 100, "locked": 200}, "Race comparison failed")


def circular(pool, obs):
    locks = {key: Lock() for key in "AB"}
    rendezvous = Barrier(2, timeout=3)

    def contend(order):
        first, second = order
        with locks[first]:
            pool.log("First lock", order=order, held=first, requesting=second)
            rendezvous.wait()
            if locks[second].acquire(timeout=0.2):
                locks[second].release()
                return False
            pool.log("Timeout", order=order, resource=second)
            return True

    with ThreadPoolExecutor(max_workers=2) as pair:
        obs["timeouts"] = sum(pair.map(contend, ["AB", "BA"]))
    check(obs["timeouts"] and not any(lock.locked() for lock in locks.values()), "Cycle recovery")
    gate = Barrier(2, timeout=3)
    for order in ("AB", "BA"):
        pool.submit("locks", order=order, gate=gate)
    obs["ordered_completions"] = len(verify(pool, 2))


def compare(start, obs):
    obs["raw"] = []
    for kind in ("cpu", "io"):
        for workers in (1, 4):
            for trial in range(1, 4):
                pool = start(workers, paused=True)
                for _ in range(12):
                    pool.submit(kind)
                cpu = process_time()
                begin = monotonic()
                pool.release()
                pool.drain()
                seconds = monotonic() - begin
                cpu_seconds = process_time() - cpu
                verify(pool, 12)
                if kind == "cpu":
                    check(pool.counter == 120000, "Lost update")
                obs["raw"].append(dict(kind=kind, workers=workers, trial=trial, run=pool.run,
                                       elapsed_s=seconds, cpu_s=cpu_seconds))


def monitor(pool, obs):
    process = psutil.Process()
    process.cpu_percent()
    obs["samples"] = []

    def sample(phase):
        row = dict(phase=phase, cpu_pct=process.cpu_percent(),
                   rss_mib=process.memory_info().rss / 1048576)
        row["ms"] = pool.log("Sample", **row)
        obs["samples"].append(row)

    pool.delay(0.05)
    sample("before")
    for _ in range(90):
        pool.submit("cpu")
    pool.release()
    pool.wait_for(lambda: pool.peak > 0)
    while True:
        with pool.cv:
            if not pool.active and not pool.queue:
                break
            sample("during")
        pool.delay(0.02)
    verify(pool, 90)
    process.cpu_percent()
    pool.delay(0.05)
    sample("after")
    obs["counter"] = pool.counter
    check(pool.counter == 900000 and len(obs["samples"]) >= 3, "Missing workload sample")


GUIDED = (6, 9, 10, 16, 18, 23)


def run_case(number, publish=lambda pool: None, checkpoint=lambda pool: None):
    title, inputs, expected = CASES[number-1]
    obs = {}
    traces = []
    pool = None

    def finish():
        nonlocal pool
        if pool:
            pool.stop()
            traces.append(pool.snapshot(full=True))
            pool = None

    def start(workers=3, capacity=100, **options):
        nonlocal pool
        finish()
        pool = Pool(workers, capacity, **options)
        publish(pool)
        return pool

    error = None
    try:
        if number <= 10:
            queue_case(number, start, obs, checkpoint)
        elif number <= 13:
            shared(number, start, obs)
        elif number in (14, 15, 24):
            children(number, start(), obs)
        elif number in (16, 23):
            admission(number, start, obs, checkpoint)
        elif number in (17, 21):
            benchmark(number, start, obs)
        elif number == 18:
            shutdown(start(1), obs, checkpoint)
        elif number == 19:
            lost_update(start(2), obs)
        elif number == 20:
            circular(start(2), obs)
        elif number == 22:
            compare(start, obs)
        elif number == 25:
            monitor(start(paused=True), obs)
    except Exception as exc:
        if pool and pool.guided:
            pool.cancel()
        error = f"{type(exc).__name__}: {exc}"
    finally:
        finish()
    return dict(test=f"T{number:02}", title=title, input=inputs, expected=expected,
                settings=[t["settings"] for t in traces], observed=obs,
                status="FAIL" if error else "PASS", error=error,
                trace_reference=[t["run"] for t in traces], traces=traces)
