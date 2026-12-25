"""OS Workbench engine: bounded queue + worker threads + event log.

SYNCHRONIZATION IN ONE PARAGRAPH
One mutex (self.mu) protects the queue, job states, counters and budget.
Two condition variables share that mutex:
  work_cv - workers sleep here until there is something they may dispatch
  idle_cv - test code sleeps here until a job/engine reaches some state
A worker removes a job AND reserves its budget units in one critical section,
so a job can never be dispatched twice and usage can never exceed the budget.
Jobs execute OUTSIDE the mutex, otherwise workers could not overlap.
"""
import heapq
import json
import os
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import jobs as jobtypes

QUEUED, RUNNING, COMPLETED, FAILED = "Queued", "Running", "Completed", "Failed"


class Rejected(Exception):
    """The submission was refused; it never became a job."""


class Busy(Exception):
    """Settings cannot change now."""


@dataclass
class Job:
    id: str
    seq: int                      # arrival number, breaks priority ties
    type: str
    params: dict
    priority: int = 5             # lower number = more important
    units: int = 0                # budget units reserved while running
    tag: str = ""
    gate: str = ""                # if set, the job is held until the gate opens
    meet: str = ""                # if set, two jobs start together (barrier)
    state: str = QUEUED
    worker: str = ""
    submitted_ms: float = 0.0
    started_ms: float = None
    finished_ms: float = None
    result: object = None
    error: str = ""
    history: list = field(default_factory=list)

    def public(self):
        d = dict(self.__dict__)
        d.pop("meet")
        return d


class Engine:
    def __init__(self, workers=3, capacity=20, policy="fcfs", budget=4,
                 budget_unit="units", on_event=None):
        for name, v, top in (("workers", workers, 32), ("capacity", capacity, 1000),
                             ("budget", budget, 1024)):
            if type(v) is not int or not 1 <= v <= top:
                raise ValueError(f"{name} must be an integer from 1 to {top}")
        if policy not in ("fcfs", "priority"):
            raise ValueError("policy must be fcfs or priority")
        self.config = dict(workers=workers, capacity=capacity, policy=policy,
                           budget=budget, budget_unit=budget_unit)
        self.on_event = on_event

        self.mu = threading.Lock()
        self.work_cv = threading.Condition(self.mu)
        self.idle_cv = threading.Condition(self.mu)

        self.heap = []            # waiting jobs only: this is what capacity limits
        self.jobs = {}            # every accepted job, by ID
        self.rejections = []      # kept separately from jobs
        self.events = []
        self.paused = False       # dispatch gate
        self.stopping = False
        self.stopped = False
        self.running = 0
        self.peak_running = 0
        self.used = 0
        self.usage_seen = [0]
        self.gates = {}
        self.barriers = {}
        self.worker_state = {}

        # Data shared BY JOBS. Each item has its own lock, separate from mu.
        self.counter = 0
        self.counter_lock = threading.Lock()
        self.file_lock = threading.Lock()
        self.resources = {"A": threading.Lock(), "B": threading.Lock()}

        self.t0 = time.perf_counter()      # monotonic clock
        self.workdir = tempfile.mkdtemp(prefix="osw_")
        self.records_path = os.path.join(self.workdir, "records.jsonl")
        self.records = open(self.records_path, "a", encoding="utf-8")

        with self.mu:
            self._log("engine_started", **self.config)
        self.threads = [threading.Thread(target=self._worker, args=(f"W{i+1}",),
                                         name=f"W{i+1}", daemon=True)
                        for i in range(workers)]
        for t in self.threads:
            self.worker_state[t.name] = None
        for t in self.threads:
            t.start()

    # ---------------------------------------------------------------- log
    def now(self):
        return round((time.perf_counter() - self.t0) * 1000, 3)

    def _log(self, event, **data):
        """Append one event. Caller holds self.mu, so seq order = real order."""
        e = {"seq": len(self.events) + 1, "ms": self.now(),
             "utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
             "event": event, **data}
        self.events.append(e)
        if self.on_event:
            self.on_event(e)
        return e

    def log(self, event, **data):
        with self.mu:
            return self._log(event, **data)

    # ------------------------------------------------------------- submit
    def submit(self, type, params=None, priority=5, units=0, tag="", gate="", meet=""):
        params = dict(params or {})
        with self.mu:
            try:
                if self.stopping:
                    raise Rejected("service is stopping")
                if type not in jobtypes.TYPES:
                    raise Rejected(f"unknown job type: {type}")
                for name, v in (("priority", priority), ("units", units)):
                    if not jobtypes.is_int(v) or v < 0:
                        raise Rejected(f"{name} must be a non-negative integer")
                try:
                    params = jobtypes.TYPES[type][0](params)
                except ValueError as err:
                    raise Rejected(str(err))
                if units > self.config["budget"]:
                    raise Rejected(f"impossible: needs {units}, budget is {self.config['budget']}")
                if len(self.heap) >= self.config["capacity"]:
                    raise Rejected(f"queue full (capacity {self.config['capacity']})")
            except Rejected as err:
                r = {"id": f"R{len(self.rejections)+1:03d}", "ms": self.now(), "type": str(type),
                     "params": params, "tag": tag, "reason": str(err)}
                self.rejections.append(r)
                self._log("rejected", rejection=r["id"], type=r["type"], params=params,
                          tag=tag, reason=r["reason"])
                raise

            seq = len(self.jobs) + 1
            job = Job(f"J{seq:03d}", seq, type, params, priority, units, tag, gate, meet)
            job.submitted_ms = self.now()
            job.history.append([QUEUED, job.submitted_ms])
            self.jobs[job.id] = job
            if gate:
                self.gates.setdefault(gate, threading.Event())
            if meet:
                self.barriers.setdefault(meet, threading.Barrier(2))
            # The policy is only this sort key. seq makes ties first-come first-served.
            key = (priority, seq) if self.config["policy"] == "priority" else (0, seq)
            heapq.heappush(self.heap, (key, job.id))
            self._log("queued", job=job.id, type=type, priority=priority, units=units,
                      tag=tag, waiting=len(self.heap))
            if not self.paused:
                self.work_cv.notify()          # wake ONE sleeping worker
            return job

    # ------------------------------------------------------------- worker
    def _next_job(self):
        """Head of the queue if it may run now, else None. Caller holds mu.

        If the head does not fit the budget we do not skip past it: that keeps
        the policy order and means a big job cannot starve.
        """
        if self.paused or not self.heap:
            return None
        job = self.jobs[self.heap[0][1]]
        if self.used + job.units > self.config["budget"]:
            return None
        heapq.heappop(self.heap)
        return job

    def _worker(self, name):
        while True:
            with self.mu:
                job = self._next_job()
                while job is None:                       # loop: wake-ups can be stale
                    if self.stopping and not self.heap:
                        self._log("worker_exit", worker=name)
                        return
                    cpu = time.thread_time()
                    since = self.now()
                    self._log("worker_wait", worker=name, on="Condition.wait(), no timeout")
                    self.work_cv.wait()                  # releases mu and sleeps
                    self._log("worker_wake", worker=name,
                              slept_ms=round(self.now() - since, 3),
                              cpu_ms=round((time.thread_time() - cpu) * 1000, 3))
                    job = self._next_job()
                job.state, job.worker, job.started_ms = RUNNING, name, self.now()
                job.history.append([RUNNING, job.started_ms])
                self.running += 1
                self.peak_running = max(self.peak_running, self.running)
                self.worker_state[name] = job.id
                self._use(job, +job.units)
                self._log("dispatch", job=job.id, worker=name, priority=job.priority,
                          tag=job.tag, policy=self.config["policy"], running=self.running)
                self.idle_cv.notify_all()

            result, error = None, ""
            try:
                if job.gate:
                    self.log("gate_hold", job=job.id, gate=job.gate)
                    self.gates[job.gate].wait()
                if job.meet:
                    self.barriers[job.meet].wait(timeout=10)
                result = jobtypes.TYPES[job.type][1](self, job)
            except jobtypes.JobError as err:
                error, result = str(err), err.details
            except Exception as err:                     # a bad job must not kill the worker
                error = f"{type(err).__name__}: {err}".replace(self.workdir, "<workdir>")

            with self.mu:
                job.finished_ms = self.now()
                job.result, job.error = result, error
                job.state = FAILED if error else COMPLETED
                job.history.append([job.state, job.finished_ms])
                self.running -= 1
                self.worker_state[name] = None
                self._use(job, -job.units)
                self._log(job.state.lower(), job=job.id, worker=name, tag=job.tag,
                          result=result, error=error, running=self.running)
                if job.units:
                    self.work_cv.notify_all()            # freed budget may unblock the head
                self.idle_cv.notify_all()

    def _use(self, job, delta):
        if delta:
            self.used += delta
            self.usage_seen.append(self.used)
            self._log("budget_reserve" if delta > 0 else "budget_release", job=job.id,
                      units=abs(delta), used=self.used, budget=self.config["budget"])

    # ----------------------------------------------------- gates and stop
    def hold_dispatch(self):
        with self.mu:
            self.paused = True
            self._log("dispatch_held")

    def release_dispatch(self):
        with self.mu:
            self.paused = False
            e = self._log("dispatch_released", waiting=len(self.heap))
            self.work_cv.notify_all()
            return e["ms"]

    def open_gate(self, gate):
        with self.mu:
            self._log("gate_open", gate=gate)
            self.gates.setdefault(gate, threading.Event()).set()

    def open_all_gates(self):
        for g in [g for g, e in list(self.gates.items()) if not e.is_set()]:
            self.open_gate(g)

    def request_stop(self):
        """Refuse new work, keep draining what was accepted. Does not block."""
        with self.mu:
            if not self.stopping:
                self.stopping, self.paused = True, False
                self._log("stop_requested", waiting=len(self.heap), running=self.running)
                self.work_cv.notify_all()

    def finish_stop(self, timeout=30):
        """Join the workers, close files, write the final log line."""
        self.request_stop()
        end = time.perf_counter() + timeout
        for t in self.threads:
            t.join(max(0, end - time.perf_counter()))
        alive = sum(t.is_alive() for t in self.threads)
        with self.mu:
            if alive == 0 and not self.stopped:
                self.records.close()
                self.stopped = True
                self._log("engine_stopped", waiting=len(self.heap), running=self.running,
                          workers_alive=alive, files_closed=self.records.closed)
        return alive == 0

    def dispose(self):
        self.open_all_gates()
        if self.finish_stop():
            shutil.rmtree(self.workdir, ignore_errors=True)

    # ------------------------------------------------------------ waiting
    def wait_until(self, predicate, timeout=10):
        """Sleep on idle_cv until predicate() is true; False on timeout."""
        with self.mu:
            return self.idle_cv.wait_for(predicate, timeout)

    def wait_running(self, job, timeout=10):
        return self.wait_until(lambda: job.state != QUEUED, timeout)

    def wait_idle(self, timeout=30):
        return self.wait_until(lambda: not self.heap and self.running == 0, timeout)

    def unfinished(self):
        with self.mu:
            return len(self.heap) + self.running

    def snapshot(self):
        with self.mu:
            done = [j for j in self.jobs.values() if j.state in (COMPLETED, FAILED)]
            return json.loads(json.dumps({
                "config": self.config, "now_ms": self.now(), "paused": self.paused,
                "stopping": self.stopping, "stopped": self.stopped,
                "waiting": len(self.heap), "running": self.running,
                "peak_running": self.peak_running, "used": self.used,
                "completed": sum(j.state == COMPLETED for j in done),
                "failed": sum(j.state == FAILED for j in done),
                "counter": self.counter,
                "held_gates": sorted({j.gate for j in self.jobs.values()
                                      if j.gate and not self.gates[j.gate].is_set()}),
                "queue": [i for _, i in sorted(self.heap)],
                "workers": self.worker_state,
                "jobs": [j.public() for j in list(self.jobs.values())[-150:]],
                "rejections": self.rejections[-50:], "events": self.events[-120:]}))


class Service:
    """Owns the current engine. Changing settings = a clean run with a new pool."""

    def __init__(self, **config):
        self.version = 0
        self.changed = threading.Condition()
        self.recorder = None               # list that collects a test's trace
        self.run = 0
        self.engine = None
        self.configure(**config)

    def _on_event(self, e):
        if e["event"] == "engine_started":
            self.run += 1
        if self.recorder is not None:
            self.recorder.append({"run": self.run, **e})
        self.touch()

    def touch(self):
        with self.changed:
            self.version += 1
            self.changed.notify_all()

    def configure(self, **config):
        if self.engine:
            if self.engine.unfinished():
                raise Busy("finish all jobs before changing settings")
        # Build first: if a setting is invalid the old engine stays usable.
        new = Engine(on_event=self._on_event, **config)
        old, self.engine = self.engine, new
        if old:
            old.dispose()
        return self.engine
