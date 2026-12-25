"""T01-T10: queue and scheduling. One worker, 20 slots and FCFS unless stated."""
from __future__ import annotations

import json
import threading
import time
import urllib.request

from .. import analysis as an
from .base import case

GROUP = "Queue and scheduling"


@case("T01", "Follow one job", GROUP, 2, "Submit W(250).",
      "One ID passes through Queued and Running to Completed. Timestamps are ordered.",
      "1 x W(250)", workers=1)
def t01(ctx):
    engine = ctx.engine()
    job = ctx.submit(engine, "wait", ms=250)
    engine.wait_idle()
    events = [e for e in engine.trace.events() if e["job_id"] == job.id]
    states = [e["event"].split(".")[1] for e in events]
    times = [e["t_ms"] for e in events]
    ctx.check("States are queued, running, completed", states == ["queued", "running", "completed"], states)
    ctx.check("Timestamps are ordered", times == sorted(times), times)
    ctx.check("The job really waited 250 ms", times[-1] - times[1] >= 250, f"{times[-1] - times[1]:.1f} ms")
    ctx.observed = {"job": job.id, "states": states, "t_ms": times}


@case("T02", "Reject bad input", GROUP, 2, "Submit W(-1), then W(100).",
      "Reject the negative value with a reason. Only the valid job enters the queue and completes.",
      "W(-1), W(100)", workers=1)
def t02(ctx):
    engine = ctx.engine()
    status, rejection = engine.submit(ctx.request("wait", "bad", ms=-1))
    good = ctx.submit(engine, "wait", "good", ms=100)
    engine.wait_idle()
    events = engine.trace.events()
    queued = [e["job_id"] for e in an.named(events, "job.queued")]
    done = [e["job_id"] for e in an.named(events, "job.completed")]
    ctx.check("The negative wait is rejected with a reason", status == "rejected" and rejection["reason"],
              rejection["reason"] if status == "rejected" else status)
    ctx.check("Only the valid job was queued", queued == [good.id], queued)
    ctx.check("The valid job completed", done == [good.id], done)
    ctx.observed = {"rejection": rejection["reason"], "queued": queued, "completed": done}


@case("T03", "Twenty distinct jobs", GROUP, 2, "Submit 20 jobs of type W(50).",
      "All 20 accepted IDs are distinct and each has one terminal record.",
      "20 x W(50)", workers=1)
def t03(ctx):
    engine = ctx.engine()
    ids = [ctx.submit(engine, "wait", ms=50).id for _ in range(20)]
    engine.wait_idle()
    events = engine.trace.events()
    ended = [e["job_id"] for e in an.named(events, *an.TERMINAL)]
    ctx.check("20 distinct IDs", len(set(ids)) == 20, len(set(ids)))
    ctx.check("One terminal record each", sorted(ended) == sorted(ids), f"{len(ended)} terminal records")
    ctx.check("Every job has a clean history", not an.lifecycle_problems(events), an.lifecycle_problems(events) or "ok")
    ctx.observed = {"accepted": len(ids), "distinct_ids": len(set(ids)), "terminal_records": len(ended)}


def _six_waits(ctx, workers):
    engine = ctx.engine(workers=workers)
    for tag in "ABCDEF":
        ctx.submit(engine, "wait", tag, ms=300)
    engine.wait_idle()
    events = engine.trace.events()
    return events, an.peak_running(events), len(an.named(events, "job.completed"))


@case("T04", "One worker, no overlap", GROUP, 2, "Run six W(300) jobs on one worker.",
      "All six finish. Peak running count is 1 and no execution intervals overlap.",
      "6 x W(300)", workers=1)
def t04(ctx):
    events, peak, done = _six_waits(ctx, 1)
    ctx.check("All six finished", done == 6, done)
    ctx.check("Peak running count is 1", peak == 1, peak)
    ctx.check("No execution intervals overlap", not an.any_overlap(events), "compared start and finish times")
    ctx.observed = {"completed": done, "peak_running": peak, "elapsed_s": an.metrics(events)["elapsed_s"]}


@case("T05", "Three workers overlap", GROUP, 2, "Run six W(300) jobs on three workers.",
      "Peak running count reaches 3 and never exceeds it. All six finish.",
      "6 x W(300)", workers=3)
def t05(ctx):
    events, peak, done = _six_waits(ctx, 3)
    ctx.check("Peak running count is exactly 3", peak == 3, peak)
    ctx.check("All six finished", done == 6, done)
    ctx.observed = {"completed": done, "peak_running": peak, "workers": an.workers_used(events),
                    "elapsed_s": an.metrics(events)["elapsed_s"]}


@case("T06", "Queue full", GROUP, 2,
      "Set capacity to 2. Hold one running job, then submit three more waits.",
      "Two jobs queue. Reject the third with a queue-full reason. Release the gate and finish all three accepted jobs.",
      "A = held W(100), then B, C, D = W(100)", workers=1, capacity=2)
def t06(ctx):
    engine = ctx.engine()
    held = ctx.submit(engine, "wait", "A", hold=True, ms=100)
    ctx.wait_held(engine, held)
    accepted = [ctx.submit(engine, "wait", tag, ms=100).id for tag in "BC"]
    status, rejection = engine.submit(ctx.request("wait", "D", ms=100))
    waiting = engine.snapshot()["waiting"]
    engine.release(held.id)
    engine.wait_idle()
    done = [e["job_id"] for e in an.named(engine.trace.events(), "job.completed")]
    ctx.check("B and C are queued", waiting == accepted, f"{len(waiting)} waiting")
    ctx.check("D is rejected because the queue is full", status == "rejected" and rejection["code"] == "queue_full",
              rejection["reason"] if status == "rejected" else status)
    ctx.check("A, B and C all completed", done == [held.id, *accepted], f"{len(done)} completed")
    ctx.observed = {"queued": len(waiting), "rejection": rejection["reason"] if status == "rejected" else None,
                    "completed": len(done)}


@case("T07", "Idle workers block", GROUP, 2, "Leave the pool idle for 3 seconds, then submit W(100).",
      "Show a blocking wait in the trace or debugger and a wake-up on arrival. No polling loop.",
      "3 s idle, then W(100)", workers=1)
def t07(ctx):
    engine = ctx.engine()
    engine.trace.wait_for(lambda e: e["event"] == "worker.waiting")
    cpu_before, idle_from = time.process_time(), engine.trace.now_ms()
    time.sleep(3)
    cpu_used, idle_to = time.process_time() - cpu_before, engine.trace.now_ms()
    stack = engine.worker_stacks()["W1"]
    job = ctx.submit(engine, "wait", ms=100)
    engine.wait_idle()
    events = engine.trace.events()
    early = [e for e in an.named(events, "worker.woke") if e["t_ms"] < idle_to]
    queued = next(e for e in an.named(events, "job.queued"))
    woke = next((e for e in an.named(events, "worker.woke") if e["seq"] > queued["seq"]), None)
    ctx.check("The worker is blocked inside Condition.wait", stack[-1] == "threading.py:wait", " > ".join(stack[-2:]))
    ctx.check("No wake-up during 3 idle seconds", not early, f"{len(early)} wake-ups")
    ctx.check("The arrival woke the worker", woke is not None,
              f"{woke['t_ms'] - queued['t_ms']:.2f} ms after the job was queued" if woke else "never woke")
    ctx.check("The job completed", engine.snapshot()["jobs"][0]["state"] == "Completed", job.id)
    ctx.observed = {"idle_ms": round(idle_to - idle_from), "wakeups_while_idle": len(early),
                    "process_cpu_s_while_idle": round(cpu_used, 4), "blocked_in": stack[-1],
                    "wakeup_delay_ms": round(woke["t_ms"] - queued["t_ms"], 3) if woke else None}


def _http_client(ctx, run_id, name, start, answers):
    start.wait()
    for n in range(1, 51):
        body = json.dumps({**ctx.request("wait", f"{name}-{n:02d}", ms=10)}).encode()
        request = urllib.request.Request(ctx.base_url + "/api/jobs", body,
                                         {"Content-Type": "application/json", "X-Test-Run": run_id})
        with urllib.request.urlopen(request, timeout=30) as response:
            answers.append(json.load(response)["job"])


@case("T08", "Two clients at once", GROUP, 2, "Use 100 slots. Two clients each send 50 tagged W(10) jobs concurrently.",
      "Match all 100 distinct client tags to 100 completions. No job is lost or executed twice.",
      "2 HTTP clients x 50 tagged W(10)", workers=1, capacity=100)
def t08(ctx):
    engine = ctx.engine()
    start, answers = threading.Barrier(2, timeout=10), []
    clients = [threading.Thread(target=_http_client, args=(ctx, engine.run_id, name, start, answers))
               for name in ("client1", "client2")]
    for c in clients:
        c.start()
    for c in clients:
        c.join(60)
    engine.wait_idle(60)
    events = engine.trace.events()
    sent = {f"client{c}-{n:02d}" for c in (1, 2) for n in range(1, 51)}
    ran = [e["data"]["tag"] for e in an.named(events, "job.running")]
    done = [e["data"]["tag"] for e in an.named(events, "job.completed")]
    order = [e["data"]["tag"].split("-")[0] for e in an.named(events, "job.queued")]
    switches = sum(a != b for a, b in zip(order, order[1:]))
    ctx.check("100 requests were accepted", len(answers) == 100, len(answers))
    ctx.check("Completed tags match the sent tags", len(done) == 100 and set(done) == sent,
              f"{len(set(done) & sent)} of 100 matched")
    ctx.check("No job ran twice", len(ran) == len(set(ran)) == 100, f"{len(ran)} starts, {len(set(ran))} distinct")
    ctx.check("The clients really overlapped", switches > 1, f"arrivals switched client {switches} times")
    ctx.observed = {"accepted": len(answers), "distinct_tags_completed": len(set(done)), "starts": len(ran),
                    "client_switches_in_arrival_order": switches}


@case("T09", "First come, first served", GROUP, 2,
      "Hold dispatch. Queue A, B, C in order with priorities 3, 1, 2. Release.",
      "FCFS starts A, B, C. Show the dispatch log, including priorities.",
      "A(3), B(1), C(2), each W(100)", workers=1, policy="fcfs")
def t09(ctx):
    engine = ctx.engine()
    engine.set_dispatch(False)
    for tag, priority in (("A", 3), ("B", 1), ("C", 2)):
        ctx.submit(engine, "wait", tag, priority=priority, ms=100)
    engine.set_dispatch(True)
    engine.wait_idle()
    log = an.dispatch_log(engine.trace.events())
    order = [row["job"] for row in log]
    ctx.check("Dispatch order is A, B, C", order == ["A", "B", "C"], ", ".join(order))
    ctx.tables["dispatch_log"] = log
    ctx.observed = {"dispatch_order": [f"{r['job']}({r['priority']})" for r in log]}


@case("T10", "Priority, without preemption", GROUP, 2,
      "Use priority mode. Hold A at priority 3. Queue B, C, D at priorities 2, 1, 1. Release A.",
      "A finishes first. Dispatch C, D, B in that order. C precedes D because it arrived earlier.",
      "A(3) held, then B(2), C(1), D(1), each W(100)", workers=1, policy="priority")
def t10(ctx):
    engine = ctx.engine()
    held = ctx.submit(engine, "wait", "A", priority=3, hold=True, ms=100)
    ctx.wait_held(engine, held)
    for tag, priority in (("B", 2), ("C", 1), ("D", 1)):
        ctx.submit(engine, "wait", tag, priority=priority, ms=100)
    engine.release(held.id)
    engine.wait_idle()
    events = engine.trace.events()
    log = an.dispatch_log(events)
    order = [row["job"] for row in log]
    finished = [e["data"]["tag"] for e in an.named(events, "job.completed")]
    ctx.check("A was never interrupted and finished first", finished[0] == "A" and not an.any_overlap(events),
              ", ".join(finished))
    ctx.check("Dispatch order is A, then C, D, B", order == ["A", "C", "D", "B"], ", ".join(order))
    ctx.tables["dispatch_log"] = log
    ctx.observed = {"dispatch_order": [f"{r['job']}({r['priority']})" for r in log], "finish_order": finished}
