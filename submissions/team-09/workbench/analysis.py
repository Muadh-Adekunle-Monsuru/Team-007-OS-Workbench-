"""Facts read from a trace. Most test checks use these instead of asking the engine."""
from __future__ import annotations

from statistics import mean

TERMINAL = ("job.completed", "job.failed")


def named(events, *names):
    return [e for e in events if e["event"] in names]


def intervals(events):
    """{job_id: (start_ms, end_ms, worker_id)} for every job that ran to an end."""
    started = {e["job_id"]: e for e in named(events, "job.running")}
    return {e["job_id"]: (started[e["job_id"]]["t_ms"], e["t_ms"], e["worker_id"])
            for e in named(events, *TERMINAL) if e["job_id"] in started}


def peak_running(events):
    now = peak = 0
    for e in events:
        if e["event"] == "job.running":
            now += 1
            peak = max(peak, now)
        elif e["event"] in TERMINAL:
            now -= 1
    return peak


def any_overlap(events):
    spans = sorted(intervals(events).values())
    return any(later[0] < earlier[1] for earlier, later in zip(spans, spans[1:]))


def workers_used(events):
    return sorted({e["worker_id"] for e in named(events, "job.running")})


def label(event):
    return event["data"].get("tag") or event["job_id"].rsplit("-", 1)[-1]


def dispatch_log(events):
    return [{"position": n, "job": label(e), "priority": e["data"]["priority"], "worker": e["worker_id"],
             "t_ms": e["t_ms"], "trace_seq": e["seq"]} for n, e in enumerate(named(events, "job.running"), 1)]


def lifecycle_problems(events):
    """Accepted jobs that didn't go Queued -> Running -> one terminal state, in time order."""
    history = {}
    for e in named(events, "job.queued", "job.running", *TERMINAL):
        history.setdefault(e["job_id"], []).append(e)
    problems = []
    for job_id, steps in history.items():
        names = [e["event"] for e in steps]
        times = [e["t_ms"] for e in steps]
        if names[:2] != ["job.queued", "job.running"] or len(names) != 3 or names[2] not in TERMINAL:
            problems.append(f"{job_id}: {' > '.join(names)}")
        elif times != sorted(times):
            problems.append(f"{job_id}: timestamps out of order")
    return problems


def budget_levels(events):
    return [e["data"]["used"] for e in named(events, "budget.reserved", "budget.released")]


def metrics(events):
    """Timing summary of one run.

    A job's queue wait starts when it could first have been dispatched: at its
    submission, or at the dispatch release if it was submitted before that.
    """
    queued = {e["job_id"]: e["t_ms"] for e in named(events, "job.queued")}
    releases = [e["t_ms"] for e in named(events, "gate.opened")]
    spans = intervals(events)
    ready = {job: max([queued[job]] + [t for t in releases if queued[job] < t <= spans[job][0]]) for job in spans}
    done = len(spans)
    elapsed = (max(s[1] for s in spans.values()) - min(ready.values())) / 1000 if spans else 0
    return {
        "accepted": len(queued),
        "completed": len(named(events, "job.completed")),
        "failed": len(named(events, "job.failed")),
        "rejected": len(named(events, "job.rejected")),
        "peak_running": peak_running(events),
        "elapsed_s": round(elapsed, 4),
        "throughput_jobs_per_s": round(done / elapsed, 3) if elapsed else 0,
        "mean_wait_ms": round(mean(spans[j][0] - ready[j] for j in spans), 2) if spans else 0,
    }
