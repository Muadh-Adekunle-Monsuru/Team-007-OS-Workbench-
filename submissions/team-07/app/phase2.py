import json
import time

CASES = {
    11: "Three runs of 100,000 locked increments",
    12: "30 valid JSON lines matching accepted IDs",
    13: "Ten rounds of ordered locks under five seconds each",
    14: "Pipe sum 7 + 5 = 12, exit 0",
    15: "Helper exit 2 followed by successful sum",
    16: "Budget four: hold three, wait for two, reject five",
    18: "Close admission, drain three jobs and join workers",
}


def run(n, pool):
    def check(condition, message):
        if not condition:
            raise AssertionError(message)

    def wait(predicate, timeout=8):
        with pool.cv:
            check(pool.cv.wait_for(predicate, timeout), "Worker state deadline exceeded")

    def drain(timeout=8):
        wait(lambda: not pool.active and not pool.queue, timeout)

    def submit(kind="Wait", units=1, **kwargs):
        response = pool.submit(kind=kind, units=units, **kwargs)
        check("id" in response, response.get("error"))

    def batch(kind, size):
        pool.gate.clear()
        for i in range(size):
            submit(kind, order="BA" if kind == "Locks" and i else "AB")
        wait(lambda: len(pool.active) >= 2)
        pool.release()
        drain(4.9 if kind == "Locks" else 8)
        jobs = pool.jobs[-size:]
        check(len({j["worker"] for j in jobs}) >= 2, "Need two participating workers")
        check(all(j["state"] == "Completed" for j in jobs), "Batch failed")

    if n == 11:
        for trial in range(1, 4):
            with pool.resources.counter_lock:
                pool.resources.counter = 0
            with pool.cv:
                pool.log("Counter reset", trial=trial, value=0)
            batch("CPU", 10)
            with pool.cv:
                pool.log("Counter total", trial=trial, value=pool.resources.counter,
                         protection="counter_lock per increment")
            check(pool.resources.counter == 100000, "Incorrect counter total")
    elif n == 12:
        batch("File", 30)
        records = [json.loads(line) for line in pool.resources.path.read_text().splitlines()]
        with pool.cv:
            pool.log("File records", records=records)
        check(len(records) == 30 and all(r["text"] == "OK" for r in records)
              and {r["id"] for r in records} == {j["id"] for j in pool.jobs},
              "Invalid or duplicate file records")
    elif n == 13:
        for trial in range(10):
            start = time.monotonic()
            batch("Locks", 2)
            elapsed = time.monotonic() - start
            with pool.cv:
                pool.log("Lock round", trial=trial+1, seconds=elapsed)
            check(elapsed < 5, "Lock deadline exceeded")
            for job in pool.jobs[-2:]:
                trace = [(e["event"], e["resource"]) for e in pool.events
                         if e.get("id") == job["id"] and "resource" in e]
                check(trace == [("Acquired", "A"), ("Acquired", "B"),
                                ("Released", "B"), ("Released", "A")], "Lock order")
    elif n in (14, 15):
        if n == 15:
            submit("Child", fail=True)
            drain()
            check(pool.jobs[-1]["state"] == "Failed" and pool.used == 0, "Failure cleanup")
        submit("Child")
        drain()
        ipc = [e for e in pool.events if e["event"] == "IPC"]
        check([e["exit"] for e in ipc] == ([2, 0] if n == 15 else [0]), "Exit status")
        check(all(e["parent"] != e["child"] for e in ipc) and ipc[-1]["reply"] == "12"
              and pool.jobs[-1]["result"] == 12, "Invalid child response")
    else:
        pool.gate.clear()
        submit(units=3 if n == 16 else 1)
        wait(lambda: len(pool.active) == 1)
        if n == 16:
            submit(units=2)
            check(pool.submit(100, units=5).get("error") == "Impossible resource demand",
                  "Impossible job accepted")
            with pool.cv:
                check(pool.used == 3 and len(pool.queue) == 1, "Expected resource wait")
                pool.log("Budget wait", used=pool.used, demand=2)
            pool.release()
            drain()
            check(pool.jobs[1]["start"] >= pool.jobs[0]["finish"], "Early dispatch")
        else:
            submit()
            submit()
            pool.request_stop()
            check(pool.submit(100).get("error") == "Closed", "Admission still open")
            pool.close()
            check(pool.stopped and not any(t.is_alive() for t in pool.threads)
                  and not pool.queue and not pool.active and len(pool.jobs) == 3
                  and not pool.resources.path.parent.exists(), "Incomplete shutdown")
        check(all(j["state"] == "Completed" for j in pool.jobs), "Lost accepted job")
    check(pool.used == 0 and all(0 <= e.get("used", 0) <= 4 for e in pool.events),
          "Budget violation")
