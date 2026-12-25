import time
from concurrent.futures import ThreadPoolExecutor
from collections import Counter

CASES = [
    "One ordered Queued → Running → Completed lifecycle",
    "Reject −1 ms and complete 100 ms",
    "20 distinct IDs and one completion each",
    "Six waits, peak one without overlap",
    "Six waits, peak three",
    "Hold one, queue two, reject overflow",
    "Block for three seconds and wake on arrival",
    "Two clients, 100 unique tagged completions",
    "FCFS dispatch A B C",
    "Priority dispatch A C D B, without preemption",
]


def exercise(n, pool, client):
    def wait(predicate):
        with pool.cv:
            if not pool.cv.wait_for(predicate, timeout=8):
                raise TimeoutError("Worker state deadline exceeded")

    def send(ms=100, priority=1, tag=""):
        result = pool.submit(ms, priority, tag)
        if "error" in result:
            raise RuntimeError(result["error"])

    if n == 1:
        send(250)
    elif n == 2:
        pool.submit(-1)
        send()
    elif n in (3, 4, 5):
        for _ in range(20 if n == 3 else 6):
            send(50 if n == 3 else 300)
    elif n in (6, 10):
        pool.gate.clear()
        send(100, 3, "A")
        wait(lambda: bool(pool.active))
        send(100, 2, "B")
        send(100, 1, "C")
        if n == 6:
            pool.submit(100)
        else:
            send(100, 1, "D")
        pool.release()
    elif n == 7:
        pool.ready.wait(2)
        # Acquiring the condition after Blocked ensures the worker is in wait().
        with pool.cv:
            if not pool.ready.is_set():
                raise RuntimeError("Worker has not entered wait")
        time.sleep(3)
        send()
    elif n == 8:
        with ThreadPoolExecutor(2) as executor:
            list(executor.map(client, "AB"))
    elif n == 9:
        for tag, priority in zip("ABC", [3, 1, 2]):
            send(100, priority, tag)
        pool.release()
    wait(lambda: not pool.active and not pool.queue)


def verify(n, data):
    jobs, events = data["jobs"], data["events"]
    count = [1, 1, 20, 6, 6, 3, 1, 100, 3, 4][n-1]
    ids = {j["id"] for j in jobs}
    starts = [e for e in events if e["event"] == "Running"]
    order = "".join(e["tag"] for e in starts)
    errors = [e["reason"] for e in events if e["event"] == "Rejected"]
    ok = len(ids) == len(jobs) == count and all(
        j["state"] == "Completed" and j["submitted"] <= j["start"] <= j["finish"]
        for j in jobs)
    for state in ("Queued", "Running", "Completed"):
        ok &= Counter(e["id"] for e in events if e["event"] == state) == Counter(ids)
    ok &= errors == {2: ["Wait must be 0–60000 ms"], 6: ["Queue full"]}.get(n, [])
    if n == 2:
        ok &= jobs[0]["ms"] == 100
    if n in (4, 5):
        ok &= data["peak"] == (1 if n == 4 else 3)
    if n == 4:
        ok &= all(a["finish"] <= b["start"] for a, b in zip(jobs, jobs[1:]))
    if n == 6:
        reject = next(e for e in events if e["event"] == "Rejected")
        ok &= jobs[0]["start"] <= jobs[2]["submitted"] <= reject["ms"] <= jobs[0]["finish"]
    if n == 7:
        ok &= [e["event"] for e in events[:4]] == ["Blocked", "Queued", "Wake", "Running"]
        ok &= jobs[0]["submitted"] - events[0]["ms"] >= 3000
    if n == 8:
        ok &= {j["tag"] for j in jobs} == {f"{c}{i}" for c in "AB" for i in range(50)}
    if n in (9, 10):
        ok &= order == ("ABC" if n == 9 else "ACDB")
        if n == 10:
            ok &= jobs[3]["submitted"] <= jobs[0]["finish"] <= starts[1]["ms"]
    return ok
