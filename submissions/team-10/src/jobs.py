"""Job types, handlers and parameter validation.

Owner: RECURSOS (wait, counter, file, file_io), PROCESOS (child, fail).
Responsibility: validate parameters before a job enters the queue, and run the
handler registered for each job type.
Tests served: T01-T10 and T17 (wait), T11, T22 and T25 (counter), T12 (file), T22
(file_io), T13, T16 and T23 (shared resources), T14, T15 and T24 (child, fail).

Handler signature for every job type: run(job: Job, ctx: JobContext) -> object

Every type also accepts three optional parameters:
    units  budget units held while the job runs
    locks  names of locks held while the handler runs
    gate   name of a gate where the running job waits until it is released
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .eventlog import EventLog
from .jobs_model import Job
from .resources import Gates, ImpossibleRequestError, OrderedLocks, SharedCounter, UnitBudget
from .scheduler import ValidationError

WAIT = "wait"
COUNTER = "counter"
FILE = "file"
FILE_IO = "file_io"
CHILD = "child"
FAIL = "fail"

HELPER = Path(__file__).resolve().parent.parent / "helper" / "child_sum.py"
CHILD_TIMEOUT_S = 15


@dataclass
class JobContext:
    """Shared state passed to every handler."""

    counter: SharedCounter
    data_dir: str
    budget: UnitBudget
    locks: OrderedLocks
    log: EventLog
    gates: Gates = field(default_factory=Gates)
    file_lock: threading.Lock = field(default_factory=threading.Lock)

    def check(self, params: dict) -> None:
        """Reject requests that this run's resources can never satisfy."""
        try:
            self.budget.check(params.get("units", 0))
        except ImpossibleRequestError as error:
            raise ValidationError(str(error)) from error
        unknown = set(params.get("locks", [])) - set(self.locks.names)
        if unknown:
            raise ValidationError(f"unknown locks: {', '.join(sorted(unknown))}")


def run_wait(job: Job, ctx: JobContext) -> object:
    """Wait for params["ms"] milliseconds."""
    time.sleep(job.params["ms"] / 1000)
    return f"waited {job.params['ms']} ms"


def run_counter(job: Job, ctx: JobContext) -> object:
    """Increment the shared counter params["increments"] times."""
    for _ in range(job.params["increments"]):
        ctx.counter.increment()
    return job.params["increments"]


def run_file(job: Job, ctx: JobContext) -> object:
    """Append one JSON line with the job ID and params["text"]."""
    line = json.dumps({"id": job.id, "text": job.params["text"]}) + "\n"
    with ctx.file_lock:
        with open(Path(ctx.data_dir) / "results.jsonl", "a", encoding="utf-8") as output:
            output.write(line)
    return "1 line appended"


def run_file_io(job: Job, ctx: JobContext) -> object:
    """Repeat: write a block, sync it to disk and read it back."""
    block = os.urandom(job.params["bytes"])
    path = Path(ctx.data_dir) / f"io-{job.id}.bin"
    try:
        for _ in range(job.params["cycles"]):
            with open(path, "wb") as output:
                output.write(block)
                output.flush()
                os.fsync(output.fileno())
            if path.read_bytes() != block:
                raise OSError("read-back does not match the written block")
    finally:
        path.unlink(missing_ok=True)
    return f"{job.params['cycles']} cycles"


def _child_sum(job: Job, ctx: JobContext, a: int, b: int, fail: bool) -> int:
    """Send a and b to the helper over a stdin pipe and read the reply on stdout."""
    env = {key: value for key, value in os.environ.items() if key != "FAIL_MODE"}
    if fail:
        env["FAIL_MODE"] = "1"
    try:
        child = subprocess.Popen(
            [sys.executable, "-I", str(HELPER)], env=env, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    except OSError as error:
        diagnostic = str(error)[:500]
        ctx.log.append("child_start_failed", job=job.id, parent_pid=os.getpid(),
                       error=diagnostic)
        raise ChildProcessError(f"helper failed to start: {diagnostic}") from error

    ctx.log.append("child_started", job=job.id, parent_pid=os.getpid(), child_pid=child.pid,
                   ipc="stdin/stdout pipes", sent=[a, b])
    reply, stderr = "", ""
    timed_out = False
    try:
        try:
            reply, stderr = child.communicate(f"{a} {b}\n", timeout=CHILD_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            timed_out = True
            child.kill()
            reply, stderr = child.communicate()
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate()
        diagnostic = (stderr or "").strip()[:500]
        ctx.log.append("child_exited", job=job.id, child_pid=child.pid,
                       exit_code=child.returncode, timed_out=timed_out,
                       stderr=diagnostic or None)
    if timed_out:
        raise ChildProcessError(f"helper timed out after {CHILD_TIMEOUT_S} seconds")
    if child.returncode != 0:
        message = f"helper exited with code {child.returncode}"
        if diagnostic:
            message += f": {diagnostic}"
        raise ChildProcessError(message)
    ctx.log.append("child_reply", job=job.id, child_pid=child.pid, reply=int(reply))
    return int(reply)


def run_child(job: Job, ctx: JobContext) -> object:
    """Send params["a"] and params["b"] to helper/child_sum.py; return the sum."""
    return _child_sum(job, ctx, job.params["a"], job.params["b"], fail=False)


def run_fail(job: Job, ctx: JobContext) -> object:
    """Run the helper with FAIL_MODE=1, set for that child process only."""
    return _child_sum(job, ctx, 7, 5, fail=True)


REGISTRY: dict[str, Callable[[Job, JobContext], object]] = {
    WAIT: run_wait,
    COUNTER: run_counter,
    FILE: run_file,
    FILE_IO: run_file_io,
    CHILD: run_child,
    FAIL: run_fail,
}

# Required integer parameters per type, with inclusive limits.
_INTEGERS = {
    WAIT: {"ms": (0, 600_000)},
    COUNTER: {"increments": (0, 10_000_000)},
    FILE: {},
    FILE_IO: {"cycles": (1, 1000), "bytes": (1, 1_048_576)},
    CHILD: {"a": (-10**9, 10**9), "b": (-10**9, 10**9)},
    FAIL: {},
}


def _integer(params: dict, name: str, low: int, high: int) -> None:
    value = params.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValidationError(f"{name} must be an integer")
    if not low <= value <= high:
        raise ValidationError(f"{name} must be from {low} to {high}, got {value}")


def validate(type: str, params: dict) -> None:
    """Raise ValidationError for an unknown type or bad parameters.

    A negative wait, such as W(-1) in T02, is rejected here.
    """
    if not isinstance(type, str) or type not in REGISTRY:
        raise ValidationError(f"unknown job type: {type}")
    if not isinstance(params, dict):
        raise ValidationError("params must be an object")
    allowed = {"units", "locks", "gate", *_INTEGERS[type]} | ({"text"} if type == FILE else set())
    if set(params) - allowed:
        raise ValidationError(f"unknown parameters: {', '.join(sorted(set(params) - allowed))}")
    for name, (low, high) in _INTEGERS[type].items():
        _integer(params, name, low, high)
    if type == FILE and not (isinstance(params.get("text"), str) and len(params["text"]) <= 1000):
        raise ValidationError("text must be a string of at most 1000 characters")
    if "units" in params:
        _integer(params, "units", 1, 10**9)
    if "locks" in params and not (
        isinstance(params["locks"], list) and all(isinstance(n, str) for n in params["locks"])
    ):
        raise ValidationError("locks must be a list of names")
    if "gate" in params and not (isinstance(params["gate"], str) and params["gate"]):
        raise ValidationError("gate must be a non-empty string")


def execute(job: Job, ctx: JobContext) -> object:
    """Run one job with its units, gate and locks. Always releases them."""
    units = job.params.get("units", 0)
    if units:
        ctx.budget.acquire(units, owner=job.id)
    try:
        if "gate" in job.params:
            ctx.log.append("gate_wait", job=job.id, gate=job.params["gate"])
            ctx.gates.wait(job.params["gate"])
            ctx.log.append("gate_passed", job=job.id, gate=job.params["gate"])
        if job.params.get("locks"):
            with ctx.locks.hold(job.params["locks"], owner=job.id):
                return REGISTRY[job.type](job, ctx)
        return REGISTRY[job.type](job, ctx)
    finally:
        if units:
            ctx.budget.release(units, owner=job.id)
