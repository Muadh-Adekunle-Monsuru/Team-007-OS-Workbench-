"""Job types: what a worker does once it has a job.

Each handler gets (engine, job) and returns a result dict, or raises JobError.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HELPER = Path(__file__).resolve().parent.parent / "helper.py"


class JobError(Exception):
    def __init__(self, message, data=None):
        super().__init__(message)
        self.data = data


def integer(name, value, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")
    return value


def run_wait(engine, job):
    time.sleep(job.params["ms"] / 1000)
    return {"slept_ms": job.params["ms"]}


def run_cpu(engine, job):
    """Increment the shared counter. counter_lock makes read-add-write one atomic step."""
    for _ in range(job.params["increments"]):
        with engine.counter_lock:
            engine.counter += 1
    return {"increments": job.params["increments"]}


def run_file(engine, job):
    """Append one JSON line to the shared file. file_lock keeps lines whole."""
    line = json.dumps({"id": job.id, "text": job.params["text"]})
    with engine.file_lock:
        engine.records.write(line + "\n")
        engine.records.flush()
    return {"file": engine.records_path.name, "bytes": len(line) + 1}


def run_fileio(engine, job):
    """Write a block, force it to the disk, read it back. Each job has its own file."""
    cycles, size = job.params["cycles"], job.params["bytes"]
    path = engine.workdir / f"{job.id}.bin"
    with open(path, "w+b", buffering=0) as f:
        for i in range(cycles):
            block = bytes([i % 256]) * size
            f.seek(0)
            f.write(block)
            os.fsync(f.fileno())
            f.seek(0)
            if f.read(size) != block:
                raise JobError("read back different data")
    path.unlink()
    return {"cycles": cycles, "bytes_per_cycle": size}


def run_child(engine, job):
    """Send two integers to a child process over a pipe and read the sum back."""
    p = subprocess.Popen([sys.executable, str(HELPER)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    info = {"parent_pid": os.getpid(), "child_pid": p.pid}
    engine._emit("CHILD_SPAWN", job.id, job.worker, **info)
    try:
        out, err = p.communicate(json.dumps(job.params) + "\n", timeout=15)  # also reaps the child
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise JobError("child timed out", {**info, "exit_code": p.returncode})
    info["exit_code"] = p.returncode
    if p.returncode != 0:
        engine._emit("CHILD_EXIT", job.id, job.worker, **info, stderr=err.strip())
        raise JobError(f"child exited with code {p.returncode}", info)
    reply = json.loads(out)
    info["reply"] = reply["sum"]
    engine._emit("CHILD_EXIT", job.id, job.worker, **info, channel="stdin/stdout pipe")
    return info


def run_locks(engine, job):
    """Hold two resources together. Always lock in alphabetical order, whatever was requested."""
    requested = job.params["request"]
    order = sorted(requested)
    for name in order:
        engine.resources[name].acquire()
        engine._emit("LOCK_ACQUIRED", job.id, job.worker, lock=name, requested="".join(requested))
    try:
        time.sleep(job.params["hold_ms"] / 1000)
    finally:
        for name in reversed(order):
            engine._emit("LOCK_RELEASED", job.id, job.worker, lock=name)
            engine.resources[name].release()
    return {"requested": requested, "acquired": order}


# ---- isolated experiments: faulty on purpose, refused by a normal engine -----

def run_race(engine, job):
    """T19. Unlocked: the barrier forces both threads to read the same old value."""
    rounds, locked = job.params["rounds"], job.params["locked"]
    for i in range(1, rounds + 1):
        if locked:
            with engine.counter_lock:
                old = engine.counter
                engine.counter = old + 1
        else:
            engine.barrier.wait(5)
            old = engine.counter       # both read the same value
            engine.barrier.wait(5)
            engine.counter = old + 1   # both write the same value: one update is lost
        if i <= 3 or i == rounds:
            engine._emit("RACE_STEP", job.id, job.worker, round=i, read=old, wrote=old + 1,
                         locked=locked)
    return {"increments": rounds, "locked": locked}


def run_deadlock(engine, job):
    """T20. Take locks in the requested order, so two opposite jobs form a circular wait."""
    first, second = job.params["request"]
    timeout = job.params["timeout_ms"]
    with engine.resources[first]:
        engine._emit("LOCK_ACQUIRED", job.id, job.worker, lock=first)
        engine.barrier.wait(5)  # both jobs now own their first lock
        engine._emit("LOCK_WAIT", job.id, job.worker, lock=second, timeout_ms=timeout)
        t = time.perf_counter()
        got = engine.resources[second].acquire(timeout=timeout / 1000)
        waited = round((time.perf_counter() - t) * 1000, 1)
        if got:
            engine.resources[second].release()
        else:
            engine._emit("LOCK_TIMEOUT", job.id, job.worker, lock=second, waited_ms=waited)
        engine.barrier.wait(5 + timeout / 1000)  # nobody backs off before both have timed out
    engine._emit("LOCK_RELEASED", job.id, job.worker, lock=first)
    if not got:
        raise JobError(f"circular wait: {second} not free after {timeout} ms, released {first}",
                       {"waited_ms": waited})
    return {"waited_ms": waited}


HANDLERS = {"wait": run_wait, "cpu": run_cpu, "file": run_file, "fileio": run_fileio,
            "child": run_child, "locks": run_locks, "race": run_race, "deadlock": run_deadlock}
EXPERIMENTAL = {"race", "deadlock"}


def validate(type_, p, experimental=False):
    """Return clean parameters with defaults filled in, or raise ValueError."""
    if type_ not in HANDLERS or (type_ in EXPERIMENTAL and not experimental):
        raise ValueError(f"unknown job type {type_!r}")
    if not isinstance(p, dict):
        raise ValueError("params must be an object")
    get = lambda name, default, low, high: integer(name, p.get(name, default), low, high)

    def request():
        r = p.get("request", ["A", "B"])
        if sorted(r) != ["A", "B"]:
            raise ValueError("request must contain A and B once each")
        return list(r)

    if type_ == "wait":
        clean = {"ms": get("ms", 100, 0, 600000)}
    elif type_ == "cpu":
        clean = {"increments": get("increments", 10000, 1, 10 ** 7)}
    elif type_ == "file":
        text = p.get("text", "OK")
        if not isinstance(text, str) or len(text) > 200:
            raise ValueError("text must be a string of at most 200 characters")
        clean = {"text": text}
    elif type_ == "fileio":
        clean = {"cycles": get("cycles", 12, 1, 1000), "bytes": get("bytes", 4096, 1, 1 << 20)}
    elif type_ == "child":
        clean = {"a": get("a", 7, -10 ** 9, 10 ** 9), "b": get("b", 5, -10 ** 9, 10 ** 9),
                 "exit_code": get("exit_code", 0, 0, 125)}
    elif type_ == "locks":
        clean = {"request": request(), "hold_ms": get("hold_ms", 50, 0, 60000)}
    elif type_ == "race":
        clean = {"rounds": get("rounds", 100, 1, 100000), "locked": bool(p.get("locked", False))}
    else:
        clean = {"request": request(), "timeout_ms": get("timeout_ms", 200, 1, 10000)}
    unknown = set(p) - set(clean)
    if unknown:
        raise ValueError(f"unknown parameter {sorted(unknown)[0]!r}")
    return clean
