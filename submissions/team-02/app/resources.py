"""Job handlers and the shared resources they use.

Each handler has the signature fn(job, engine) -> result. Raising JobError
fails only that job. Shared state lives in `RES` and is protected by:

* counter_lock : guards the shared counter (CPU jobs, T11/T22/T25)
* file_lock    : guards appends to the shared JSON-lines file (T12)
* locks A, B   : named resources (T13), always acquired in GLOBAL_ORDER
* child_lock   : guards the count of live child processes (T14/T15/T24)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from .engine import JobError

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "helper.py")
GLOBAL_ORDER = ["A", "B"]  # every job acquires named locks in this order


class Resources:
    def __init__(self):
        self.tmpdir = tempfile.mkdtemp(prefix="osworkbench-")
        self.counter = 0
        self.counter_lock = threading.Lock()
        self.file_lock = threading.Lock()
        self.file_path = os.path.join(self.tmpdir, "records.jsonl")
        self._fh = None
        self.named = {name: threading.Lock() for name in GLOBAL_ORDER}
        self.child_lock = threading.Lock()
        self.children_active = 0
        self.children_peak = 0
        self.contexts = {}  # shared objects for T19/T20 experiment jobs

    def reset(self):
        """Clear the counter and result files before a test."""
        with self.counter_lock:
            self.counter = 0
        self.close_files()
        for name in os.listdir(self.tmpdir):
            path = os.path.join(self.tmpdir, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        with self.child_lock:
            self.children_active = 0
            self.children_peak = 0
        self.contexts.clear()

    def close_files(self):
        with self.file_lock:
            if self._fh:
                self._fh.close()
                self._fh = None

    def files_closed(self):
        return self._fh is None


RES = Resources()


# ---------------------------------------------------------------- validators
def _int(params, key, lo=None, hi=None, default=None):
    if key not in params:
        if default is None:
            return None, f"missing parameter '{key}'"
        params[key] = default
    try:
        v = int(params[key])
    except (TypeError, ValueError):
        return None, f"'{key}' must be an integer"
    if lo is not None and v < lo:
        return None, f"'{key}' must be >= {lo} (got {v})"
    if hi is not None and v > hi:
        return None, f"'{key}' must be <= {hi} (got {v})"
    params[key] = v
    return v, None


def v_wait(p):
    return _int(p, "ms", 0, 600_000, default=100)[1]


def v_cpu(p):
    return _int(p, "increments", 1, 10_000_000, default=10_000)[1]


def v_file(p):
    p.setdefault("text", "OK")
    return None


def v_fileio(p):
    return _int(p, "cycles", 1, 10_000, default=12)[1] or _int(p, "size", 1, 1 << 24, default=4096)[1]


def v_locks(p):
    order = p.get("order", ["A", "B"])
    if isinstance(order, str):
        order = [x.strip() for x in order.replace(">", ",").split(",") if x.strip()]
    if sorted(order) != sorted(set(order)) or any(o not in GLOBAL_ORDER for o in order):
        return f"order must name resources from {GLOBAL_ORDER}"
    p["order"] = order
    return _int(p, "hold_ms", 0, 60_000, default=50)[1]


def v_child(p):
    p.setdefault("fail", False)
    if isinstance(p["fail"], str):
        p["fail"] = p["fail"].lower() in ("1", "true", "yes")
    return _int(p, "a", default=7)[1] or _int(p, "b", default=5)[1]


# ---------------------------------------------------------------- handlers
def h_wait(job, eng):
    time.sleep(job.params["ms"] / 1000)
    return {"slept_ms": job.params["ms"]}


def h_cpu(job, eng):
    n = job.params["increments"]
    for _ in range(n):
        with RES.counter_lock:  # the lock that makes `counter += 1` atomic
            RES.counter += 1
    return {"increments": n}


def h_file(job, eng):
    line = json.dumps({"id": job.id, "text": job.params.get("text", "OK")}) + "\n"
    with RES.file_lock:  # one writer at a time, whole line per write
        if RES._fh is None:
            RES._fh = open(RES.file_path, "a", encoding="utf-8")
        RES._fh.write(line)
        RES._fh.flush()
    return {"file": os.path.basename(RES.file_path)}


def h_fileio(job, eng):
    """T22: write, fsync and read back `size` bytes, `cycles` times."""
    size, cycles = job.params["size"], job.params["cycles"]
    path = os.path.join(RES.tmpdir, f"io-{job.id}.bin")
    data = (job.id.encode() * (size // len(job.id) + 1))[:size]
    with open(path, "w+b") as f:
        for _ in range(cycles):
            f.seek(0)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.seek(0)
            if f.read(size) != data:
                raise JobError("read-back mismatch")
    os.remove(path)
    return {"bytes": size * cycles}


def h_locks(job, eng):
    requested = job.params["order"]
    actual = [n for n in GLOBAL_ORDER if n in requested]  # impose global order
    eng.log("lock_request", job_id=job.id, requested=requested, acquire_order=actual)
    held = []
    try:
        for name in actual:
            RES.named[name].acquire()
            held.append(name)
            eng.log("lock_acquire", job_id=job.id, lock=name)
        time.sleep(job.params["hold_ms"] / 1000)
    finally:
        for name in reversed(held):
            RES.named[name].release()
            eng.log("lock_release", job_id=job.id, lock=name)
    return {"acquired": actual}


def h_child(job, eng):
    a, b, fail = job.params["a"], job.params["b"], job.params["fail"]
    cmd = [sys.executable, HELPER] + (["--fail"] if fail else [])
    with RES.child_lock:
        RES.children_active += 1
        RES.children_peak = max(RES.children_peak, RES.children_active)
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        eng.log("child_spawn", job_id=job.id, parent_pid=os.getpid(), child_pid=proc.pid,
                ipc="anonymous pipes (stdin/stdout)", request=f"{a} {b}")
        try:
            out, err = proc.communicate(f"{a} {b}\n", timeout=5)  # write, read, then reap
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            raise JobError("helper timed out", child_pid=proc.pid, exit_code=proc.returncode)
        code = proc.returncode
        eng.log("child_exit", job_id=job.id, child_pid=proc.pid, exit_code=code,
                stdout=out.strip(), stderr=err.strip())
        if code != 0:
            raise JobError(f"helper exited with code {code}", child_pid=proc.pid,
                           parent_pid=os.getpid(), exit_code=code, stderr=err.strip())
        reply = json.loads(out)
        return {"sum": reply["sum"], "child_pid": proc.pid, "child_reported_pid": reply["pid"],
                "parent_pid": os.getpid(), "exit_code": code}
    finally:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait()
        with RES.child_lock:
            RES.children_active -= 1


# ---------------------------------------------------------------- experiment jobs
def h_race(job, eng):
    """T19: two jobs on two workers increment one counter in lock-step rounds.

    Both modes use the same barrier schedule, so the lock is the only difference:
    unlocked, both threads read the same old value and one update is lost each round;
    locked, the read-modify-write is atomic and both updates survive.
    """
    ctx = RES.contexts[job.params["ctx"]]
    eng.log("race_thread", job_id=job.id, worker=job.worker, locked=ctx["locked"])
    for _ in range(job.params.get("n", 100)):
        ctx["barrier"].wait()           # both threads start the round together
        if ctx["locked"]:
            with ctx["lock"]:
                old = ctx["value"]
                ctx["value"] = old + 1
        else:
            old = ctx["value"]          # read
            ctx["barrier"].wait()       # both threads have now read the same old value
            ctx["value"] = old + 1      # write: one update is lost
        ctx["barrier"].wait()           # round complete
    return {"done": job.params.get("n", 100), "worker": job.worker}


def h_deadlock(job, eng):
    """T20: opposite-order locking, broken by a timeout, then retried in global order."""
    ctx = RES.contexts[job.params["ctx"]]
    first, second = job.params["first"], job.params["second"]
    timeout = job.params.get("timeout_ms", 200) / 1000
    la, lb = ctx["locks"][first], ctx["locks"][second]
    la.acquire()
    eng.log("lock_acquire", job_id=job.id, lock=first, phase="opposite-order")
    ctx["barrier"].wait()  # both jobs now hold their first lock
    got = lb.acquire(timeout=timeout)
    if got:
        lb.release()
    eng.log("lock_timeout" if not got else "lock_acquire", job_id=job.id, lock=second,
            phase="opposite-order", waited_ms=round(timeout * 1000), circular_wait=not got)
    la.release()
    eng.log("lock_release", job_id=job.id, lock=first, phase="opposite-order")
    ctx["barrier"].wait()
    for name in GLOBAL_ORDER:  # retry using the common order
        ctx["locks"][name].acquire()
        eng.log("lock_acquire", job_id=job.id, lock=name, phase="global-order")
    time.sleep(0.02)
    for name in reversed(GLOBAL_ORDER):
        ctx["locks"][name].release()
        eng.log("lock_release", job_id=job.id, lock=name, phase="global-order")
    return {"first_attempt_timed_out": not got, "finished_with": GLOBAL_ORDER}


HANDLERS = {"wait": h_wait, "cpu": h_cpu, "file": h_file, "fileio": h_fileio,
            "locks": h_locks, "child": h_child, "race": h_race, "deadlock": h_deadlock}
VALIDATORS = {"wait": v_wait, "cpu": v_cpu, "file": v_file, "fileio": v_fileio,
              "locks": v_locks, "child": v_child}
