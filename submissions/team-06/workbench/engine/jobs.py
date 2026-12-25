"""Job record, input validation and the code each job type runs on a worker."""
import os
import time
from dataclasses import dataclass, field

from .clock import now_ms
from .ipc import call_helper
from .resources import NAMED_LOCKS

QUEUED, RUNNING, COMPLETED, FAILED = "Queued", "Running", "Completed", "Failed"
JOB_TYPES = ("cpu", "file", "wait", "child")


class Invalid(ValueError):
    """The request is not valid. It becomes a rejection with this reason."""


class JobError(Exception):
    """The job ran but failed. `detail` is kept in the job record."""

    def __init__(self, message, detail=None):
        super().__init__(message)
        self.detail = detail


@dataclass
class Job:
    id: str
    type: str
    params: dict
    priority: int
    arrival: int
    units: int = 0
    memory_mib: int = 0
    tag: str | None = None
    held: bool = False
    state: str = QUEUED
    worker: str | None = None
    submitted: float = 0.0
    started: float | None = None
    finished: float | None = None
    result: dict | None = None
    error: str | None = None
    blocked: str | None = None
    child_pid: int | None = None
    exit_code: int | None = None
    locks: list = field(default_factory=list)
    history: list = field(default_factory=list)

    def view(self, full=False):
        keys = ("id", "type", "params", "priority", "arrival", "units", "memory_mib", "tag", "held", "state", "worker",
                "submitted", "started", "finished", "result", "error", "blocked", "child_pid", "exit_code")
        out = {k: getattr(self, k) for k in keys}
        if full:
            out["locks"] = [dict(x) for x in self.locks]
            out["history"] = [dict(x) for x in self.history]
        return out


# ---------------------------------------------------------------- validation

def integer(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        raise Invalid(f"{name} must be a whole number")
    if value < low or value > high:
        raise Invalid(f"{name} must be between {low} and {high}, got {value}")
    return value


def _only(params, allowed):
    extra = sorted(set(params) - set(allowed))
    if extra:
        raise Invalid(f"unknown parameter: {', '.join(extra)}")


def _check_cpu(p):
    _only(p, ("increments",))
    return {"increments": integer(p.get("increments", 10000), "increments", 1, 1_000_000)}


def _check_file(p):
    _only(p, ("operation", "cycles", "bytes"))
    op = p.get("operation", "append")
    if op == "append":
        _only(p, ("operation",))
        return {"operation": "append"}
    if op == "cycle":
        return {"operation": "cycle", "cycles": integer(p.get("cycles", 12), "cycles", 1, 1000),
                "bytes": integer(p.get("bytes", 4096), "bytes", 1, 1_048_576)}
    raise Invalid("operation must be 'append' or 'cycle'")


def _check_wait(p):
    _only(p, ("ms", "resources"))
    out = {"ms": integer(p.get("ms", 100), "wait time (ms)", 0, 60_000)}
    names = p.get("resources") or []
    if names:
        if not isinstance(names, list) or any(n not in NAMED_LOCKS for n in names) or len(set(names)) != len(names):
            raise Invalid("resources must be a list using A and B once each")
        out["resources"] = list(names)
    return out


def _check_child(p):
    _only(p, ("numbers", "fault"))
    numbers = p.get("numbers", [7, 5])
    if not isinstance(numbers, list) or not 1 <= len(numbers) <= 100:
        raise Invalid("numbers must be a list of 1 to 100 whole numbers")
    fault = p.get("fault", False)
    if not isinstance(fault, bool):
        raise Invalid("fault must be true or false")
    return {"numbers": [integer(n, "each number", -10**9, 10**9) for n in numbers], "fault": fault}


# ----------------------------------------------------------------- execution

class JobContext:
    """What a job may use while it runs: shared resources and trace notes."""

    def __init__(self, engine, job, shared):
        self.engine, self.job, self.shared = engine, job, shared

    def note(self, type_, **data):
        self.engine.note(self.job, type_, data)

    def lock(self, name, timeout=None):
        """Acquire a named lock and log it. Returns False if `timeout` seconds pass."""
        self.note("lock_requested", lock=name)
        if self.shared.locks[name].acquire(timeout=-1 if timeout is None else timeout):
            self.note("lock_acquired", lock=name)
            return True
        self.note("lock_timeout", lock=name, timeout_ms=round(timeout * 1000))
        return False

    def unlock(self, name):
        # Log first: once released, another thread may log its acquisition.
        self.note("lock_released", lock=name)
        self.shared.locks[name].release()


def _run_cpu(ctx, p):
    ctx.shared.counter.add_many(p["increments"])
    return {"increments": p["increments"], "lock": "counter", "lock_acquisitions": p["increments"]}


def _run_file(ctx, p):
    if p["operation"] == "append":
        ctx.shared.results.append({"id": ctx.job.id, "text": "OK"})
        return {"written": "results.jsonl", "lock": "result_file"}
    ctx.shared.file_cycle(ctx.job.id, p["cycles"], p["bytes"])
    return {"cycles": p["cycles"], "bytes_per_cycle": p["bytes"], "verified": True}


def _run_wait(ctx, p):
    # The requested order may be B, A. We always lock in the global order A, B.
    order = [n for n in NAMED_LOCKS if n in p.get("resources", ())]
    held = []
    begin = None
    try:
        for name in order:
            ctx.lock(name)
            held.append(name)
        begin = now_ms()
        time.sleep(p["ms"] / 1000)
        waited = now_ms() - begin
    finally:
        for name in reversed(held):
            ctx.unlock(name)
    out = {"waited_ms": round(waited, 3)}
    if order:
        out["lock_order"] = order
    return out


def _run_child(ctx, p):
    def started(pid):
        ctx.job.child_pid = pid
        ctx.note("child_started", child_pid=pid, parent_pid=os.getpid(), channel="stdin/stdout pipes")

    r = call_helper(p["numbers"], p["fault"], started)
    ctx.job.exit_code = r["exit_code"]
    ctx.note("child_exited", child_pid=r["child_pid"], exit_code=r["exit_code"], reply=r["reply"])
    detail = {"parent_pid": os.getpid(), "child_pid": r["child_pid"], "exit_code": r["exit_code"]}
    if r["exit_code"] != 0 or r["reply"] is None:
        raise JobError(f"child process exited with code {r['exit_code']}", {**detail, "stderr": r["stderr"]})
    return {**detail, "sum": r["reply"]["sum"], "channel": "pipes"}


HANDLERS = {
    "cpu": (_check_cpu, _run_cpu),
    "file": (_check_file, _run_file),
    "wait": (_check_wait, _run_wait),
    "child": (_check_child, _run_child),
}
