"""Job types: how a request is checked, and what a worker does with it."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

HELPER = Path(__file__).resolve().parent.parent / "helper" / "sum_helper.py"

# Inside a Windows virtual environment, sys.executable is a small launcher that
# starts the real interpreter as its own child. Popen.pid would then be the
# launcher's PID, not the helper's. The base interpreter has no such extra step.
CHILD_PYTHON = getattr(sys, "_base_executable", None) or sys.executable
CHILD_TIMEOUT_S = 10

QUEUED, RUNNING, COMPLETED, FAILED = "Queued", "Running", "Completed", "Failed"


class InvalidJob(ValueError):
    """The request can't become a job. The message is shown to the user."""


class JobFailed(Exception):
    """The job ran but didn't succeed. `details` is kept with the job."""

    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


@dataclass
class Job:
    id: str
    seq: int                       # arrival order, used to break priority ties
    type: str
    params: dict
    priority: int
    units: int                     # budget units held while running
    tag: str | None
    hold: bool
    state: str = QUEUED
    worker_id: str | None = None
    submitted_ms: float | None = None
    started_ms: float | None = None
    finished_ms: float | None = None
    result: dict | None = None
    error: str | None = None
    gate: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self):
        return {name: getattr(self, name) for name in (
            "id", "seq", "type", "params", "priority", "units", "tag", "hold", "state", "worker_id",
            "submitted_ms", "started_ms", "finished_ms", "result", "error")}


# --- checking requests ------------------------------------------------------

def whole_number(data, name, default, low, high):
    value = data.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidJob(f"{name} must be a whole number")
    if not low <= value <= high:
        raise InvalidJob(f"{name} must be between {low} and {high}, got {value}")
    return value


def _check_wait(p):
    return {"ms": whole_number(p, "ms", 100, 0, 60_000)}


def _check_cpu(p):
    return {"increments": whole_number(p, "increments", 10_000, 1, 5_000_000)}


def _check_file(p):
    text = p.get("text", "OK")
    if not isinstance(text, str) or not 1 <= len(text) <= 200:
        raise InvalidJob("text must be 1 to 200 characters")
    return {"text": text}


def _check_child(p):
    numbers = p.get("numbers", [7, 5])
    if (not isinstance(numbers, list) or not 1 <= len(numbers) <= 100
            or any(isinstance(n, bool) or not isinstance(n, int) for n in numbers)):
        raise InvalidJob("numbers must be a list of 1 to 100 whole numbers")
    return {"numbers": numbers, "exit_code": whole_number(p, "exit_code", 0, 0, 255)}


def _check_locks(p):
    order = p.get("order", "AB")
    if order not in ("AB", "BA"):
        raise InvalidJob("order must be AB or BA")
    return {"order": order, "hold_ms": whole_number(p, "hold_ms", 50, 0, 5_000)}


def _check_fileio(p):
    return {"cycles": whole_number(p, "cycles", 12, 1, 1_000),
            "size": whole_number(p, "size", 4096, 1, 1_048_576)}


def parse_request(data):
    """Turn untrusted input into checked values, or raise InvalidJob."""
    if not isinstance(data, dict):
        raise InvalidJob("the request must be a JSON object")
    kind = data.get("type")
    if not isinstance(kind, str) or kind not in JOB_TYPES:
        raise InvalidJob(f"unknown job type; use one of {', '.join(JOB_TYPES)}")
    params = data.get("params", {})
    if not isinstance(params, dict):
        raise InvalidJob("params must be a JSON object")
    tag = data.get("tag")
    if tag is not None and (not isinstance(tag, str) or len(tag) > 40):
        raise InvalidJob("tag must be text of at most 40 characters")
    checked = JOB_TYPES[kind][0](params)
    unknown = set(params) - set(checked)
    if unknown:
        raise InvalidJob(f"unknown parameter: {', '.join(sorted(unknown))}")
    return {
        "type": kind,
        "params": checked,
        "priority": whole_number(data, "priority", 5, 0, 99),
        "units": whole_number(data, "units", 0, 0, 1_000_000),
        "tag": tag or None,
        "hold": data.get("hold") is True,
    }


# --- running jobs -----------------------------------------------------------

def _run_wait(job, engine, emit):
    time.sleep(job.params["ms"] / 1000)
    return {"waited_ms": job.params["ms"]}


def _run_cpu(job, engine, emit):
    engine.counter.add(job.params["increments"])
    return {"increments": job.params["increments"]}


def _run_file(job, engine, emit):
    engine.sink.append({"id": job.id, "text": job.params["text"]})
    emit("file.appended", file=engine.sink.path.name)
    return {"file": engine.sink.path.name}


def _run_child(job, engine, emit):
    request = json.dumps(job.params) + "\n"
    child = subprocess.Popen(
        [CHILD_PYTHON, "-I", str(HELPER)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    emit("child.started", parent_pid=os.getpid(), child_pid=child.pid, ipc="stdin/stdout pipe")
    try:
        out, _ = child.communicate(request, timeout=CHILD_TIMEOUT_S)   # also waits for the child
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate()
        emit("child.exited", child_pid=child.pid, exit_code=child.returncode, reply=None)
        raise JobFailed(f"child gave no answer within {CHILD_TIMEOUT_S} s", child_pid=child.pid,
                        exit_code=child.returncode)
    try:
        reply = json.loads(out)
    except ValueError:
        reply = None
    emit("child.exited", child_pid=child.pid, exit_code=child.returncode, reply=reply)
    details = {"parent_pid": os.getpid(), "child_pid": child.pid, "exit_code": child.returncode}
    if child.returncode != 0:
        raise JobFailed(f"child exited with code {child.returncode}", **details)
    if not isinstance(reply, dict) or "sum" not in reply:
        raise JobFailed("child sent an unreadable reply", **details)
    return {**details, "sum": reply["sum"], "pid_reported_by_child": reply.get("pid")}


def _run_locks(job, engine, emit):
    wanted = tuple(job.params["order"])
    emit("lock.wanted", requested_order="".join(wanted))
    engine.locks.acquire(wanted, emit)
    try:
        time.sleep(job.params["hold_ms"] / 1000)
    finally:
        engine.locks.release(wanted, emit)
    return {"requested_order": job.params["order"], "held_ms": job.params["hold_ms"]}


def _run_fileio(job, engine, emit):
    path = engine.workdir / f"{job.id}.bin"
    for cycle in range(job.params["cycles"]):
        block = os.urandom(job.params["size"])
        with open(path, "wb") as handle:
            handle.write(block)
            handle.flush()
            os.fsync(handle.fileno())
        with open(path, "rb") as handle:
            if handle.read() != block:
                raise JobFailed(f"cycle {cycle + 1} read back different data")
    path.unlink()
    return {"cycles": job.params["cycles"], "bytes_per_cycle": job.params["size"]}


JOB_TYPES = {
    "wait": (_check_wait, _run_wait),
    "cpu": (_check_cpu, _run_cpu),
    "file": (_check_file, _run_file),
    "child": (_check_child, _run_child),
    "locks": (_check_locks, _run_locks),
    "fileio": (_check_fileio, _run_fileio),
}


def run_job(job, engine, emit):
    return JOB_TYPES[job.type][1](job, engine, emit)
