"""Engine tests. They do not use Flask or the dashboard."""
import json
import threading
import time

import pytest

from workbench.engine import Busy, Config, Invalid
from workbench.engine.scheduler import BoundedQueue


class J:
    def __init__(self, id, priority, arrival):
        self.id, self.priority, self.arrival = id, priority, arrival


def started(e):
    return [ev["job"] for ev in e.bus.since(0) if ev["type"] == "job_started"]


def test_queue_orders():
    for policy, want in (("fcfs", "abcd"), ("priority", "bdca")):
        q = BoundedQueue(4, policy)
        for i, (n, p) in enumerate(zip("abcd", (3, 1, 2, 1))):
            q.push(J(n, p, i))
        assert q.full
        with pytest.raises(OverflowError):
            q.push(J("x", 0, 9))
        assert "".join(q.pop().id for _ in range(4)) == want


@pytest.mark.parametrize("type_,params,extra", [
    ("wait", {"ms": -1}, {}), ("wait", {"ms": "5"}, {}), ("wait", {"ms": True}, {}), ("wait", {"ms": 1.5}, {}),
    ("wait", {"x": 1}, {}), ("wait", {"ms": 1, "resources": ["C"]}, {}), ("cpu", {"increments": 0}, {}),
    ("file", {"operation": "rm"}, {}), ("child", {"numbers": []}, {}), ("child", {"numbers": ["a"]}, {}),
    ("child", {"fault": 1}, {}), ("nope", {}, {}), ("wait", [], {}), ("wait", {}, {"priority": -1}),
    ("wait", {}, {"units": -1}), ("wait", {}, {"tag": 5}), ("wait", {}, {"hold": "yes"}), ([], {}, {})])
def test_bad_input_is_rejected_with_reason(make, type_, params, extra):
    e = make()
    status, rec = e.submit(type_, params, **extra)
    assert status == "rejected" and rec["code"] == "invalid_input" and rec["reason"]
    snap = e.snapshot()
    assert snap["jobs"] == [] and len(snap["rejections"]) == 1


def test_all_job_types(make):
    e = make()
    ids = [e.submit(t, p)[1].id for t, p in (("cpu", {"increments": 50}), ("file", {}), ("file", {"operation": "cycle", "cycles": 2}),
                                             ("wait", {"ms": 5}), ("child", {"numbers": [7, 5]}))]
    assert e.wait_idle(10)
    jobs = [e.job(i) for i in ids]
    assert [j["state"] for j in jobs] == ["Completed"] * 5
    assert all(j["submitted"] <= j["started"] <= j["finished"] for j in jobs)
    assert e.shared.counter.value == 50
    assert json.loads(e.shared.results.path.read_text()) == {"id": ids[1], "text": "OK"}
    assert jobs[4]["result"]["sum"] == 12 and jobs[4]["exit_code"] == 0
    assert jobs[4]["child_pid"] != jobs[4]["result"]["parent_pid"]


def test_unexpected_error_does_not_kill_worker(make):
    e = make(workers=1)

    def boom(ctx, p):
        raise ZeroDivisionError("x")

    with e.experiment({"boom": (lambda p: {}, boom)}):
        bad = e.submit("boom", {})[1].id
        ok = e.submit("wait", {"ms": 1})[1].id
        assert e.wait_idle(5)
    assert e.job(bad)["state"] == "Failed" and "ZeroDivisionError" in e.job(bad)["error"]
    assert e.job(ok)["state"] == "Completed"
    assert e.submit("boom", {})[0] == "rejected"


def test_running_job_is_never_preempted(make):
    e = make(workers=1, policy="priority")
    a = e.submit("wait", {"ms": 1}, priority=9, hold=True)[1].id
    assert e.wait_for(lambda: e._jobs[a].state == "Running", 5)
    b = e.submit("wait", {"ms": 1}, priority=0)[1].id
    time.sleep(0.05)
    assert e.job(b)["state"] == "Queued"
    e.release_all()
    assert e.wait_idle(5) and started(e) == [a, b]


def test_budget_blocks_then_wakes_several(make):
    e = make(workers=4, units=4)
    big = e.submit("wait", {"ms": 1}, units=4, hold=True)[1].id
    small = [e.submit("wait", {"ms": 100}, units=1)[1].id for _ in range(3)]
    assert e.wait_for(lambda: e._jobs[small[0]].blocked, 5)
    e.release_jobs(big)
    assert e.wait_idle(5)
    s = e.snapshot()
    assert s["peak"] == 3 and s["units"] == {"used": 0, "limit": 4, "low": 0, "high": 4}


def test_settings_need_no_unfinished_jobs(make):
    e = make()
    e.submit("wait", {"ms": 1}, hold=True)
    with pytest.raises(Busy):
        e.start_run()
    e.release_all()
    e.wait_idle(5)
    e.start_run(Config(workers=2))
    assert len(e.worker_info()) == 2 and e.snapshot()["jobs"] == []
    with pytest.raises(Invalid):
        e.start_run(Config(workers=0))


def test_stop_drains_and_pool_restarts(make):
    e = make(workers=2)
    for _ in range(6):
        e.submit("wait", {"ms": 10})
    e.hold_dispatch()
    assert e.request_stop() and not e.request_stop()
    assert e.submit("wait", {"ms": 1})[1]["code"] == "stopping"
    e.release_all()
    assert e.wait_stopped(5)
    s = e.snapshot()
    assert [j["state"] for j in s["jobs"]] == ["Completed"] * 6 and e.shared.results.closed
    assert not any(w["alive"] for w in e.worker_info())
    e.start_run()
    e.submit("wait", {"ms": 1})
    assert e.wait_idle(5)


def test_stop_and_restart_storm(make):
    e = make(workers=4)
    for _ in range(40):
        e.submit("wait", {"ms": 0})
        e.request_stop()
        assert e.wait_idle(5)
        e.start_run()
    assert e.state == "Active"


def test_many_submitters_lose_nothing(make):
    e = make(workers=8, capacity=1000)
    out = []

    def client():
        for _ in range(100):
            out.append(e.submit("wait", {"ms": 0})[1].id)

    ts = [threading.Thread(target=client) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert e.wait_idle(20)
    assert len(set(out)) == 800 and sorted(started(e)) == sorted(out)


def test_snapshot_plus_events_equals_state(make):
    e = make(workers=4, capacity=1000)
    t = threading.Thread(target=lambda: [e.submit("wait", {"ms": 0}) for _ in range(300)])
    t.start()
    time.sleep(0.005)
    sub, snap = e.attach()
    t.join()
    assert e.wait_idle(10)
    jobs = {j["id"]: j for j in snap["jobs"]}
    events, lagged = sub.take(1)
    assert not lagged
    for ev in events:
        if ev["seq"] > snap["seq"] and ev.get("view", {}).get("job"):
            jobs[ev["job"]] = ev["view"]["job"]
    assert {k: v["state"] for k, v in jobs.items()} == {j["id"]: j["state"] for j in e.snapshot()["jobs"]}
    e.bus.unsubscribe(sub)
