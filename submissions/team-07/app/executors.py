"""Job-type executors. Each function performs the work for one job type and
returns a result string, or raises on failure. Shared state lives on the
Engine (counter, file appender, budgets, resource pair).

Hold-gate placement:
- RESOURCE / MEMORY jobs acquire their units FIRST, then honour the hold gate,
  so a held job visibly holds its resources while paused (T16, T23).
- All other job types honour the hold gate at the start of execution (T06).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import TYPE_CHECKING

from .models import Job, JobType

if TYPE_CHECKING:
    from .engine import Engine


class ChildError(Exception):
    pass


class LockTimeoutError(Exception):
    pass


def execute_job(engine: "Engine", job: Job) -> str:
    t = job.type

    if t in (JobType.RESOURCE, JobType.MEMORY):
        # Acquire first, then honour the hold gate while still holding units.
        budget = engine.logical_budget if t == JobType.RESOURCE else engine.memory_budget
        amount = int(job.params["units"]) if t == JobType.RESOURCE else int(job.params["mib"])
        budget.acquire(amount)
        job.resource_units = amount
        try:
            engine.wait_if_held(job)
            time.sleep(float(job.params.get("hold_ms", 0)) / 1000.0)
            snap = budget.snapshot()
            return (f"{t.value} {amount} held; budget={snap}")
        finally:
            budget.release(amount)
            job.resource_units = 0

    # All other types: honour the hold gate at the start of execution.
    engine.wait_if_held(job)

    if t == JobType.WAIT:
        ms = int(job.params["wait_ms"])
        time.sleep(ms / 1000.0)
        return f"W({ms}) completed"

    if t == JobType.CPU:
        n = int(job.params["increments"])
        for _ in range(n):
            engine.counter.increment()
        return f"CPU {n} increments done; counter={engine.counter.value}"

    if t == JobType.FILE:
        record = {"id": job.id, "text": job.params.get("text", "OK")}
        engine.file_appender.append(record)
        return f"FILE appended {job.id}"

    if t == JobType.CHILD:
        return _execute_child(engine, job)

    if t == JobType.LOCK:
        return _execute_lock(engine, job)

    raise ValueError(f"unknown job type {t}")


def _execute_child(engine: "Engine", job: Job) -> str:
    a = int(job.params["a"])
    b = int(job.params["b"])
    force_fail = bool(job.params.get("force_fail", False))
    command = "FAIL" if force_fail else f"ADD {a} {b}"
    proc = subprocess.Popen(
        [sys.executable, engine.helper_path],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True,
    )
    job.child_pid = proc.pid
    stdout, stderr = proc.communicate(command + "\n", timeout=10)
    job.child_exit = proc.returncode
    if proc.returncode == 0:
        reply = stdout.strip()
        return f"CHILD parent={os.getpid()} child={proc.pid} reply={reply} exit=0"
    raise ChildError(f"child exit={proc.returncode} stderr={stderr.strip()}")


def _execute_lock(engine: "Engine", job: Job) -> str:
    order = list(job.params.get("order", ["A", "B"]))
    if job.params.get("force_global_order"):
        order = ["A", "B"]
    hold_ms = float(job.params.get("hold_ms", 50)) / 1000.0
    timeout_mode = bool(job.params.get("timeout_mode", False))
    timeout = float(job.params.get("timeout", 0.2))
    rp = engine.resource_pair
    first, second = order[0], order[1]

    rp.acquire(first)
    time.sleep(hold_ms)
    if timeout_mode:
        ok = rp.try_acquire(second, timeout)
        if not ok:
            rp.release(first, {"reason": "timeout-break"})
            raise LockTimeoutError(f"timeout acquiring {second} (circular wait broken)")
    else:
        rp.acquire(second)
    time.sleep(hold_ms)
    rp.release(second)
    rp.release(first)
    return f"LOCK order={order} done"