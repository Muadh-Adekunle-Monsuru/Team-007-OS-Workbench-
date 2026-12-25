"""A bounded job queue and a fixed pool of blocking worker threads."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from time import monotonic
from concurrent.futures import CancelledError
from uuid import uuid4


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer between {low} and {high}")
    return value


def parameters(kind, args):
    if kind == "wait":
        return {"ms": integer(args.get("ms", 100), 0, 60000, "Wait (ms)")}
    if kind == "cpu":
        return {"steps": integer(args.get("steps", 10000), 1, 1000000, "Increments")}
    if kind == "child":
        if type(args.get("fail", False)) is not bool:
            raise ValueError("Invalid helper mode")
        return {"a": integer(args.get("a", 7), -1000000, 1000000, "A"),
                "b": integer(args.get("b", 5), -1000000, 1000000, "B"),
                "fail": args.get("fail", False)}
    if kind == "locks" and args.get("order") in ("AB", "BA"):
        return {"order": args["order"]}
    if kind in ("file", "io"):
        return {}
    raise ValueError("Unknown job or invalid parameters")


class Pool:
    def __init__(self, workers=3, capacity=20, policy="FCFS", budget=8, paused=False):
        integer(workers, 1, 32, "Workers")
        integer(capacity, 1, 1000, "Queue capacity")
        integer(budget, 1, 1024, "Budget")
        if policy not in ("FCFS", "Priority"):
            raise ValueError("Unknown scheduling policy")
        self.settings = dict(workers=workers, capacity=capacity, policy=policy, budget=budget)
        self.run = uuid4().hex[:16]
        self.zero = monotonic()
        self.release_time = None
        self.budget_wait = None
        mutex = threading.RLock()
        self.cv = threading.Condition(mutex)
        self.ready = threading.Condition(mutex)  # same state, distinct wait sets
        self.paused = paused
        self.manual = False
        self.step_slots = 0
        self.held = set()
        self.cancelled = threading.Event()
        self.gates = {}
        self.guided = False
        self.children = {}
        self.state = "Open"
        self.queue = []
        self.jobs = {}
        self.events = []
        self.rejections = []
        self.active = {}
        self.idle = set()
        self.peak = self.used = self.counter = 0
        self.counter_lock = threading.Lock()
        self.file_lock = threading.Lock()
        self.locks = {name: threading.Lock() for name in "AB"}
        self.tmp = tempfile.TemporaryDirectory(prefix="workbench-")
        self.folder = Path(self.tmp.name)
        self.records = self.folder / "records.jsonl"
        self.threads = [threading.Thread(target=self.worker, args=(i,), name=f"worker-{i}")
                        for i in range(1, workers + 1)]
        for thread in self.threads:
            thread.start()

    def now(self):
        return round((monotonic() - self.zero) * 1000, 6)

    def log(self, event, **info):
        with self.cv:
            t = self.now()
            self.events.append(dict(ms=t, event=event, **info))
            self.cv.notify_all()
            return t

    def submit(self, kind="wait", priority=1, tag="", units=0, gate=None, **args):
        with self.cv:
            try:
                if self.state != "Open":
                    raise ValueError("Admissions closed")
                integer(priority, 0, 9999, "Priority")
                integer(units, 0, 1000000, "Units")
                if units > self.settings["budget"]:
                    raise ValueError("Request exceeds total budget")
                if not isinstance(tag, str) or len(tag) > 64:
                    raise ValueError("Invalid tag")
                params = parameters(kind, args)
                if len(self.queue) >= self.settings["capacity"]:
                    raise ValueError("Queue full")
            except ValueError as error:
                t = self.log("Rejected", reason=str(error), tag=tag)
                self.rejections.append(dict(ms=t, kind=kind, args=args, tag=tag,
                                            units=units, priority=priority, reason=str(error)))
                return None
            seq = len(self.jobs) + 1
            jid = f"{self.run}-{seq:03d}"
            job = dict(id=jid, seq=seq, kind=kind, params=params, priority=priority,
                       tag=tag, units=units, state="Queued", worker=None, start=None,
                       finish=None, result=None, error=None)
            if kind == "cpu":
                job.update(increments=0, shared_at_finish=None)
            self.jobs[jid] = job
            self.queue.append((job, gate))
            if self.settings["policy"] == "Priority":
                self.queue.sort(key=lambda pair: (pair[0]["priority"], pair[0]["seq"]))
            job["submitted"] = self.log("Queued", id=jid, tag=tag, priority=priority)
            if not self.paused:
                self.ready.notify()
            return jid

    def enable_steps(self):
        with self.cv:
            if self.state != "Open" or self.active:
                raise ValueError("Enable step mode before starting jobs")
            self.manual = True
            self.paused = True
            self.log("Step mode enabled")

    def step(self, count):
        with self.cv:
            if not self.manual or self.step_slots:
                raise ValueError("Wait for step mode to be ready")
            free = len(self.threads) - len(self.active)
            slots = min(count, free, len(self.queue))
            if not slots:
                raise ValueError("Queue jobs or release a worker first")
            # Only grant slots for the jobs that can be admitted right now.
            remaining = self.settings["budget"] - self.used
            for job, _ in self.queue[:slots]:
                if job["units"] > remaining:
                    break
                remaining -= job["units"]
                self.step_slots += 1
            if not self.step_slots:
                raise ValueError("Release a worker to free budget for the next job")
            self.log("Step", count=self.step_slots)
            self.ready.notify_all()

    def release_job(self, jid):
        with self.cv:
            if jid not in self.held:
                raise ValueError("This job is no longer held")
            self.held.remove(jid)
            self.log("Gate released", id=jid)

    def clear_steps(self):
        self.manual = False
        self.step_slots = 0
        self.held.clear()
        self.cv.notify_all()

    def release(self):
        with self.cv:
            self.clear_steps()
            self.paused = False
            t = self.log("Dispatch released")
            if not self.active and self.queue and all(j["state"] == "Queued" for j in self.jobs.values()):
                self.release_time = t
            self.ready.notify_all()
            return t

    def worker(self, worker):
        while True:
            with self.cv:
                while True:
                    if self.queue and (not self.paused or self.step_slots):
                        head = self.queue[0][0]
                        if self.used + head["units"] <= self.settings["budget"]:
                            self.budget_wait = None
                            break
                        self.step_slots = 0
                        if self.budget_wait != head["id"]:
                            self.budget_wait = head["id"]
                            self.log("Budget wait", id=head["id"], used=self.used, requested=head["units"])
                    if self.state != "Open" and not self.queue:
                        self.log("Worker exited", worker=worker)
                        return
                    self.idle.add(worker)
                    self.log("Blocked", worker=worker)
                    self.ready.wait()
                    self.idle.remove(worker)
                    self.log("Awake", worker=worker)
                job, gate = self.queue.pop(0)
                if self.queue:
                    self.ready.notify()
                elif self.state == "Draining":
                    self.ready.notify_all()
                jid = job["id"]
                self.active[worker] = jid
                self.peak = max(self.peak, len(self.active))
                t = self.log("Running", id=jid, worker=worker, priority=job["priority"],
                             tag=job["tag"], running=len(self.active))
                job.update(state="Running", worker=worker, start=t)
                units = job["units"]
                if units:
                    self.used += units
                    self.log("Reserved", id=jid, used=self.used)
                if gate is not None:
                    self.gates[jid] = gate
                if self.manual:
                    self.step_slots -= 1
                    self.held.add(jid)
                    self.log("Held", id=jid, worker=worker)
                    self.cv.wait_for(lambda: jid not in self.held)
                    if not self.cancelled.is_set():
                        self.log("Work started", id=jid, worker=worker)
            result = error = None
            try:
                if gate is not None:
                    self.log("Held", id=jid)
                    if gate.wait(timeout=None if self.guided else 10) is False:
                        raise TimeoutError("Test gate expired")
                    if isinstance(gate, threading.Event) and not self.cancelled.is_set():
                        self.log("Gate released", id=jid, worker=worker)
                self.check_cancelled()
                result = self.execute(job)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            finally:
                with self.cv:
                    if units:
                        self.used -= units
                        self.log("Released", id=jid, used=self.used)
                        self.ready.notify_all()
                    del self.active[worker]
                    self.gates.pop(jid, None)
                    state = "Failed" if error else "Completed"
                    if self.cancelled.is_set() and error is not None:
                        state = "Cancelled"
                        error = "Stopped by user"
                    t = self.log(state, id=jid, worker=worker, running=len(self.active),
                                 result=result, error=error)
                    job.update(state=state, finish=t, result=result, error=error)

    def check_cancelled(self):
        if self.cancelled.is_set():
            raise CancelledError("Stopped by user")

    def delay(self, seconds):
        if self.cancelled.wait(seconds):
            raise CancelledError("Stopped by user")

    def execute(self, job):
        params, jid = job["params"], job["id"]
        match job["kind"]:
            case "wait":
                self.delay(params["ms"] / 1000)
                return params["ms"]
            case "cpu":
                for step in range(params["steps"]):
                    if step % 256 == 0:
                        self.check_cancelled()
                    with self.counter_lock:
                        self.counter += 1
                        job["increments"] += 1
                        if job["increments"] == params["steps"]:
                            job["shared_at_finish"] = self.counter
                return job["increments"]
            case "file":
                with self.file_lock, self.records.open("a", encoding="utf8") as output:
                    self.check_cancelled()
                    output.write(json.dumps({"id": jid, "text": "OK"}) + "\n")
                return "OK"
            case "io":
                block = b"x" * 4096
                with (self.folder / jid).open("w+b") as stream:
                    for _ in range(12):
                        self.check_cancelled()
                        stream.seek(0)
                        stream.write(block)
                        stream.flush()
                        os.fsync(stream.fileno())
                        stream.seek(0)
                        if stream.read(4096) != block:
                            raise IOError("Readback mismatch")
                return "12 verified cycles"
            case "locks":
                acquired = []
                try:
                    for name in sorted(params["order"]):
                        if not self.locks[name].acquire(timeout=2):
                            raise TimeoutError(name)
                        acquired.append(name)
                        self.log("Acquired", id=jid, resource=name)
                    self.delay(0.05)
                finally:
                    for name in reversed(acquired):
                        self.log("Unlock", id=jid, resource=name)
                        self.locks[name].release()
                return "AB"
            case "child":
                return self.child(jid, params)

    def child(self, jid, params):
        helper = Path(__file__).with_name("helper.py")
        with subprocess.Popen([sys.executable, str(helper)], cwd=self.folder,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as proc:
            try:
                with self.cv:
                    self.children[jid] = proc
                    if self.cancelled.is_set():
                        proc.kill()
                out, _ = proc.communicate(json.dumps(params), timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, _ = proc.communicate()
            finally:
                with self.cv:
                    self.children.pop(jid, None)
            self.log("Child", id=jid, parent=os.getpid(), child=proc.pid,
                     response=out.strip(), exit=proc.returncode)
            if proc.returncode:
                raise ChildProcessError(f"Helper exit {proc.returncode}")
            return int(out)

    def wait_for(self, predicate, timeout=10):
        with self.cv:
            ready = self.cv.wait_for(lambda: self.cancelled.is_set() or predicate(), timeout)
            self.check_cancelled()
            if not ready:
                raise TimeoutError("Timed out waiting for pool state")

    def drain(self, timeout=20):
        self.wait_for(lambda: not self.queue and not self.active, timeout)

    def cancel(self):
        """Wake all waiters and interrupt unfinished work. The caller joins via stop()."""
        with self.cv:
            if self.state == "Stopped" or self.cancelled.is_set():
                return
            self.cancelled.set()
            self.state = "Cancelling"
            self.paused = False
            self.budget_wait = None
            self.log("Stop requested", waiting=len(self.queue), running=len(self.active))
            for job, _ in self.queue:
                finish = self.log("Cancelled", id=job["id"], worker=None)
                job.update(state="Cancelled", finish=finish, error="Stopped before dispatch")
            self.queue.clear()
            self.clear_steps()
            self.ready.notify_all()
            for gate in self.gates.values():
                if isinstance(gate, threading.Barrier):
                    gate.abort()
                else:
                    gate.set()
            for proc in self.children.values():
                if proc.poll() is None:
                    proc.kill()

    def close_admissions(self):
        with self.cv:
            if self.state == "Open":
                self.state = "Draining"
                self.clear_steps()
                self.paused = False
                self.log("Admissions closed")
                self.ready.notify_all()

    def stop(self):
        self.close_admissions()
        for thread in self.threads:
            thread.join()
        with self.cv:
            if self.state != "Stopped":
                self.tmp.cleanup()
                self.state = "Stopped"
                self.log("Stopped", waiting=len(self.queue), running=len(self.active),
                         joined=len(self.threads), used=self.used)

    def snapshot(self, full=False):
        with self.cv, self.counter_lock:
            jobs = list(self.jobs.values())
            done = [j for j in jobs if j["state"] in ("Completed", "Failed")]
            metrics = {}
            if done:
                elapsed = (max(j["finish"] for j in done) -
                           (self.release_time or jobs[0]["submitted"])) / 1000
                wait = sum(j["start"] - (max(self.release_time or 0, j["submitted"])) for j in done)
                metrics = dict(mean_wait_ms=wait / len(done), elapsed_s=elapsed,
                               jobs_s=len(done) / elapsed if elapsed > 0 else 0)
            return dict(run=self.run, metrics=metrics, budget_wait=self.budget_wait, settings=self.settings, state=self.state, paused=self.paused,
                        manual=self.manual, held=sorted(self.held | {
                            jid for jid, gate in self.gates.items()
                            if isinstance(gate, threading.Event) and not gate.is_set()
                        }), step_slots=self.step_slots,
                        now=self.now(), used=self.used, peak=self.peak, counter=self.counter,
                        queue=[job["id"] for job, _ in self.queue], active=dict(self.active),
                        rejected=len(self.rejections), rejections=self.rejections.copy(),
                        jobs=[j.copy() for j in jobs],
                        events=self.events.copy() if full else self.events[-100:])
