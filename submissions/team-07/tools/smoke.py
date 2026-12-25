"""Quick smoke test of the engine core (not a published test)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.engine import Engine
from app.models import JobType, Policy, JobState, RejectionReason


def main():
    eng = Engine(data_dir="evidence_smoke")
    # T01-like: one WAIT job completes
    eng.configure(1, 20, Policy.FCFS)
    j = eng.submit(JobType.WAIT, {"wait_ms": 100}, priority=0)
    assert j.id.startswith("J"), j
    time.sleep(0.3)
    rec = eng.job_history[0]
    assert rec.state == JobState.COMPLETED, rec.state
    assert rec.started_at_mono is not None and rec.finished_at_mono is not None
    assert rec.finished_at_mono >= rec.started_at_mono
    print("T01-like OK:", rec.id, rec.state, rec.result)

    # T02-like: negative wait rejected, valid accepted
    eng.reset(1, 20, Policy.FCFS)
    bad = eng.submit(JobType.WAIT, {"wait_ms": -1})
    assert bad.reason == RejectionReason.INVALID_PARAMS.value, bad
    good = eng.submit(JobType.WAIT, {"wait_ms": 100})
    assert good.id.startswith("J")
    time.sleep(0.3)
    assert len(eng.job_history) == 1
    assert eng.job_history[0].state == JobState.COMPLETED
    print("T02-like OK: rejected", bad.id, bad.reason, "| accepted", good.id)

    # T04-like: one worker, no overlap
    eng.reset(1, 20, Policy.FCFS)
    for _ in range(6):
        eng.submit(JobType.WAIT, {"wait_ms": 300})
    time.sleep(2.5)
    assert eng.peak_running == 1, eng.peak_running
    completed = [j for j in eng.job_history if j.state == JobState.COMPLETED]
    assert len(completed) == 6
    # check no overlap
    intervals = sorted([(j.started_at_mono, j.finished_at_mono) for j in completed])
    for a, b in zip(intervals, intervals[1:]):
        assert b[0] >= a[1] - 1e-6, (a, b)
    print("T04-like OK: peak", eng.peak_running, "all 6 completed, no overlap")

    # T05-like: three workers, peak 3
    eng.reset(3, 20, Policy.FCFS)
    for _ in range(6):
        eng.submit(JobType.WAIT, {"wait_ms": 300})
    time.sleep(1.2)
    assert eng.peak_running >= 3, eng.peak_running
    assert eng.peak_running <= 3, eng.peak_running
    completed = [j for j in eng.job_history if j.state == JobState.COMPLETED]
    assert len(completed) == 6
    print("T05-like OK: peak", eng.peak_running, "all 6 completed")

    # T06-like: capacity 2, hold running job, reject third
    eng.reset(1, 2, Policy.FCFS)
    eng.pause_dispatch()
    first = eng.submit(JobType.WAIT, {"wait_ms": 300})
    eng.hold_job(first.id)
    eng.resume_dispatch()
    time.sleep(0.1)
    j2 = eng.submit(JobType.WAIT, {"wait_ms": 100})
    j3 = eng.submit(JobType.WAIT, {"wait_ms": 100})
    j4 = eng.submit(JobType.WAIT, {"wait_ms": 100})
    from app.models import Job, Rejection
    assert isinstance(j2, Job) and isinstance(j3, Job), (j2, j3)
    assert isinstance(j4, Rejection) and j4.reason == RejectionReason.QUEUE_FULL.value, j4
    assert eng.queue.size() == 2
    eng.release_job(first.id)
    time.sleep(1.0)
    done = [j for j in eng.job_history if j.state == JobState.COMPLETED]
    assert len(done) == 3, len(done)
    print("T06-like OK: 3 accepted completed, 1 rejected queue-full")

    # T09-like: FCFS ignores priority when dispatch held
    eng.reset(1, 20, Policy.FCFS)
    eng.pause_dispatch()
    a = eng.submit(JobType.WAIT, {"wait_ms": 50}, priority=3)
    b = eng.submit(JobType.WAIT, {"wait_ms": 50}, priority=1)
    c = eng.submit(JobType.WAIT, {"wait_ms": 50}, priority=2)
    eng.resume_dispatch()
    time.sleep(0.5)
    order = [d["job_id"] for d in eng.dispatch_log]
    assert order == [a.id, b.id, c.id], order
    print("T09-like OK: FCFS dispatch order", order)

    # T10-like: priority mode, ties by arrival
    eng.reset(1, 20, Policy.PRIORITY)
    eng.pause_dispatch()
    a = eng.submit(JobType.WAIT, {"wait_ms": 50}, priority=3)
    eng.hold_job(a.id)
    eng.resume_dispatch()
    time.sleep(0.05)
    b = eng.submit(JobType.WAIT, {"wait_ms": 50}, priority=2)
    c = eng.submit(JobType.WAIT, {"wait_ms": 50}, priority=1)
    d = eng.submit(JobType.WAIT, {"wait_ms": 50}, priority=1)
    eng.release_job(a.id)
    time.sleep(0.6)
    order = [x["job_id"] for x in eng.dispatch_log]
    # a first (held), then C (prio1, earlier), D (prio1, later), B (prio2)
    assert order == [a.id, c.id, d.id, b.id], order
    print("T10-like OK: priority dispatch order", order)

    # CPU counter
    eng.reset(2, 100, Policy.FCFS)
    for _ in range(4):
        eng.submit(JobType.CPU, {"increments": 1000})
    time.sleep(1.0)
    assert eng.counter.value == 4000, eng.counter.value
    print("CPU counter OK:", eng.counter.value)

    print("ALL SMOKE TESTS PASSED")


if __name__ == "__main__":
    main()