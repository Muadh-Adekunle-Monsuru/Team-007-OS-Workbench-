"""Job types. Each has a validator (runs at submit) and a runner (runs in a worker)."""
import json
import os
import subprocess
import sys
import time

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "helper.py")


class JobError(Exception):
    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details


def is_int(v):
    return type(v) is int          # excludes True/False


def _int(params, name, default, low, high):
    v = params.get(name, default)
    if not is_int(v) or not low <= v <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}, got {v!r}")
    return v


# ---- wait: W(n) ------------------------------------------------------------
def check_wait(p):
    return {"ms": _int(p, "ms", 100, 0, 60000)}


def run_wait(engine, job):
    time.sleep(job.params["ms"] / 1000)
    return {"waited_ms": job.params["ms"]}


# ---- cpu: increment the shared counter --------------------------------------
def check_cpu(p):
    return {"increments": _int(p, "increments", 10000, 1, 1000000)}


def run_cpu(engine, job):
    # "counter += 1" is read, add, write: three steps. The lock makes them one.
    for _ in range(job.params["increments"]):
        with engine.counter_lock:
            engine.counter += 1
    return {"increments": job.params["increments"], "protected_by": "counter_lock"}


# ---- file: append one record, or do write/sync/read cycles ------------------
def check_file(p):
    if p.get("mode", "append") not in ("append", "cycles"):
        raise ValueError("mode must be append or cycles")
    if p.get("mode") == "cycles":
        return {"mode": "cycles", "cycles": _int(p, "cycles", 12, 1, 1000)}
    return {"mode": "append"}


def run_file(engine, job):
    if job.params["mode"] == "append":
        line = json.dumps({"id": job.id, "text": "OK"}) + "\n"
        with engine.file_lock:                    # whole line written by one worker at a time
            engine.records.write(line)
            engine.records.flush()
        return {"appended": job.id}
    block = os.urandom(4096)
    path = os.path.join(engine.workdir, f"{job.id}.bin")     # private file, no lock needed
    for _ in range(job.params["cycles"]):
        with open(path, "wb") as f:
            f.write(block)
            f.flush()
            os.fsync(f.fileno())                  # force it to the device
        with open(path, "rb") as f:
            if f.read() != block:
                raise JobError("read-back mismatch")
    os.remove(path)
    return {"cycles": job.params["cycles"], "bytes_each": 4096}


# ---- child: ask helper.py for a sum over pipes ------------------------------
def check_child(p):
    if type(p.get("fail", False)) is not bool:
        raise ValueError("fail must be true or false")
    return {"a": _int(p, "a", 7, -10**9, 10**9), "b": _int(p, "b", 5, -10**9, 10**9),
            "fail": p.get("fail", False)}


def run_child(engine, job):
    proc = subprocess.Popen([sys.executable, HELPER], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    engine.log("child_started", job=job.id, parent_pid=os.getpid(), child_pid=proc.pid,
               ipc="stdin/stdout pipes")
    try:
        # communicate() writes, reads to EOF, then waits, so no zombie is left.
        out, _ = proc.communicate(json.dumps(job.params) + "\n", timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise JobError("helper timed out", {"exit_code": proc.returncode})
    info = {"parent_pid": os.getpid(), "child_pid": proc.pid, "exit_code": proc.returncode}
    if proc.returncode == 0:
        info["sum"] = json.loads(out)["sum"]
    engine.log("child_exited", job=job.id, **info)
    if proc.returncode != 0:
        raise JobError(f"helper exited with code {proc.returncode}", info)
    return info


# ---- locks: use resources A and B together ----------------------------------
def check_locks(p):
    order = p.get("order", ["A", "B"])
    if order not in (["A", "B"], ["B", "A"]):
        raise ValueError("order must be [A, B] or [B, A]")
    return {"order": order, "hold_ms": _int(p, "hold_ms", 50, 0, 5000)}


def run_locks(engine, job):
    # Deadlock prevention: whatever order was REQUESTED, always ACQUIRE
    # alphabetically. A circular wait is then impossible.
    actual = sorted(job.params["order"])
    engine.log("locks_requested", job=job.id, requested=job.params["order"], acquiring=actual)
    held = []
    try:
        for name in actual:
            engine.resources[name].acquire()
            held.append(name)
            engine.log("lock_acquired", job=job.id, worker=job.worker, resource=name)
        time.sleep(job.params["hold_ms"] / 1000)
    finally:
        for name in reversed(held):
            engine.log("lock_released", job=job.id, worker=job.worker, resource=name)
            engine.resources[name].release()
    return {"requested": job.params["order"], "acquired": actual}


TYPES = {"wait": (check_wait, run_wait), "cpu": (check_cpu, run_cpu),
         "file": (check_file, run_file), "child": (check_child, run_child),
         "locks": (check_locks, run_locks)}
