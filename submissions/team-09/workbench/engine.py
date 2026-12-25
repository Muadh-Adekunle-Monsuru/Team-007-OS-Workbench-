"""The scheduler: a bounded queue, a dispatch policy and a pool of worker threads.

One lock protects everything the scheduler decides on: the queue, the running
jobs, the budget, the dispatch gate and the shutdown state. Two condition
variables share that lock:

    _work   idle workers sleep here until the job at the head can be dispatched
    _idle   callers sleep here until nothing is waiting or running
"""
from __future__ import annotations

import sys
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .jobs import (COMPLETED, FAILED, RUNNING, InvalidJob, Job, JobFailed, parse_request, run_job,
                   whole_number)
from .resources import FileSink, OrderedLocks, SharedCounter
from .trace import Trace

ACCEPTING, DRAINING, STOPPED = "accepting", "draining", "stopped"
FCFS, PRIORITY = "fcfs", "priority"


@dataclass(frozen=True)
class Settings:
    workers: int = 3
    capacity: int = 20            # waiting jobs only; running jobs don't count
    policy: str = FCFS
    budget: int = 4
    budget_unit: str = "units"

    def changed(self, data):
        """A checked copy with some values replaced. Raises InvalidJob."""
        if not isinstance(data, dict):
            raise InvalidJob("settings must be a JSON object")
        policy = data.get("policy", self.policy)
        if policy not in (FCFS, PRIORITY):
            raise InvalidJob("policy must be fcfs or priority")
        unit = data.get("budget_unit", self.budget_unit)
        if unit not in ("units", "MiB"):
            raise InvalidJob("budget_unit must be units or MiB")
        return replace(
            self, policy=policy, budget_unit=unit,
            workers=whole_number(data, "workers", self.workers, 1, 32),
            capacity=whole_number(data, "capacity", self.capacity, 1, 1_000),
            budget=whole_number(data, "budget", self.budget, 1, 1_000_000))


class Engine:
    """One run of the service. A new run gets a new engine, so it starts clean."""

    def __init__(self, run_id, settings, workdir, test_id=None, hub=None):
        self.run_id = run_id
        self.settings = settings
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.trace = Trace(run_id, test_id, hub)
        self.counter = SharedCounter()
        self.sink = FileSink(self.workdir / "records.jsonl")
        self.locks = OrderedLocks()

        lock = threading.RLock()
        self._work = threading.Condition(lock)
        self._idle = threading.Condition(lock)
        self._state = ACCEPTING
        self._waiting = []
        self._running = {}
        self._jobs = {}
        self._rejections = []
        self._budget_used = 0
        self._dispatch_open = True
        self._start_barrier = None
        self._start_barrier_left = 0
        self._stopped = threading.Event()

        self.trace.emit("engine.started", **asdict(settings))
        self._workers = [
            threading.Thread(target=self._worker, args=(f"W{n}",), name=f"{run_id}-W{n}", daemon=True)
            for n in range(1, settings.workers + 1)]
        for thread in self._workers:
            thread.start()

    # --- submitting ---------------------------------------------------------

    def submit(self, request):
        """Accept or reject one request. Returns ("accepted", job) or ("rejected", record)."""
        try:
            spec = parse_request(request)
        except InvalidJob as problem:
            with self._work:
                return self._reject(request, "invalid", str(problem))
        with self._work:
            if self._state != ACCEPTING:
                return self._reject(request, "stopping", "the service is stopping and accepts no new jobs")
            if spec["units"] > self.settings.budget:
                return self._reject(request, "impossible",
                                    f"needs {spec['units']} {self.settings.budget_unit}, "
                                    f"but the whole budget is {self.settings.budget}")
            if len(self._waiting) >= self.settings.capacity:
                return self._reject(request, "queue_full",
                                    f"queue full: {len(self._waiting)} of {self.settings.capacity} slots taken")
            seq = len(self._jobs) + 1
            job = Job(id=f"{self.run_id}-J{seq:03d}", seq=seq, **spec)
            self._jobs[job.id] = job
            self._waiting.append(job)
            job.submitted_ms = self.trace.emit(
                "job.queued", job.id, type=job.type, params=job.params, priority=job.priority,
                units=job.units, tag=job.tag, hold=job.hold, waiting=len(self._waiting))["t_ms"]
            self._wake_workers()
            return "accepted", job

    def _reject(self, request, code, reason):
        shown = request if isinstance(request, dict) else {}
        record = {"id": f"{self.run_id}-X{len(self._rejections) + 1:03d}", "code": code, "reason": reason,
                  "type": str(shown.get("type"))[:40], "tag": str(shown["tag"])[:40] if shown.get("tag") else None,
                  "params": shown.get("params") if isinstance(shown.get("params"), dict) else {}}
        self._rejections.append(record)
        self.trace.emit("job.rejected", None, rejection_id=record["id"],
                        **{k: v for k, v in record.items() if k != "id"})
        return "rejected", record

    # --- dispatching --------------------------------------------------------

    def _head(self):
        """The job that must run next, or None if nothing may be dispatched now.

        If the head doesn't fit in the budget, later jobs don't overtake it. That
        keeps the dispatch order true to the policy and starves nobody.
        """
        if not self._dispatch_open or not self._waiting:
            return None
        if self.settings.policy == PRIORITY:
            job = min(self._waiting, key=lambda j: (j.priority, j.seq))
        else:
            job = self._waiting[0]
        return job if self._budget_used + job.units <= self.settings.budget else None

    def _wake_workers(self):
        if self._head() is not None:
            self._work.notify_all()

    def _worker(self, worker_id):
        while True:
            with self._work:
                job = self._head()
                while job is None:
                    if self._state != ACCEPTING and not self._waiting:
                        self.trace.emit("worker.finished", worker_id=worker_id)
                        return
                    self.trace.emit("worker.waiting", worker_id=worker_id)
                    self._work.wait()                 # no timeout: an idle worker truly sleeps
                    self.trace.emit("worker.woke", worker_id=worker_id)
                    job = self._head()
                barrier = self._dispatch(job, worker_id)
            self._execute(job, worker_id, barrier)

    def _dispatch(self, job, worker_id):
        self._waiting.remove(job)
        self._running[job.id] = job
        job.state, job.worker_id = RUNNING, worker_id
        if job.units:
            self._budget_used += job.units
            self.trace.emit("budget.reserved", job.id, worker_id, units=job.units, used=self._budget_used,
                            limit=self.settings.budget)
        job.started_ms = self.trace.emit(
            "job.running", job.id, worker_id, tag=job.tag, priority=job.priority,
            waiting=len(self._waiting), running=len(self._running))["t_ms"]
        self._wake_workers()                          # the next head may be dispatchable too
        if self._start_barrier_left:
            self._start_barrier_left -= 1
            return self._start_barrier
        return None

    def _execute(self, job, worker_id, barrier):
        def emit(event, **data):
            return self.trace.emit(event, job.id, worker_id, **data)

        state, result, error = COMPLETED, None, None
        try:
            if barrier:
                barrier.wait(10)
            if job.hold:
                emit("job.held")
                job.gate.wait()
                emit("job.released")
            result = run_job(job, self, emit)
        except JobFailed as problem:
            state, result, error = FAILED, problem.details, str(problem)
        except Exception as problem:                  # a broken job must never kill its worker
            state, error = FAILED, f"{type(problem).__name__}: {problem}"
        finally:
            with self._work:
                if job.units:
                    self._budget_used -= job.units
                    emit("budget.released", units=job.units, used=self._budget_used, limit=self.settings.budget)
                del self._running[job.id]
                job.state, job.result, job.error = state, result, error
                job.finished_ms = emit(
                    "job.completed" if state == COMPLETED else "job.failed", tag=job.tag, result=result,
                    error=error, waiting=len(self._waiting), running=len(self._running))["t_ms"]
                self._wake_workers()
                if not self._waiting and not self._running:
                    self._idle.notify_all()

    # --- gates --------------------------------------------------------------

    def set_dispatch(self, is_open):
        with self._work:
            if is_open != self._dispatch_open:
                self._dispatch_open = is_open
                self.trace.emit("gate.opened" if is_open else "gate.closed", waiting=len(self._waiting))
                self._wake_workers()

    def release(self, job_id):
        with self._work:
            job = self._jobs.get(job_id)
            if job is None or not job.hold or job.gate.is_set():
                return False
            job.gate.set()
            return True

    def start_together(self, count):
        """Make the next `count` dispatched jobs wait for each other before working.

        Each of them occupies a worker while it waits, so at least `count` workers
        are guaranteed to take part, however short the jobs are.
        """
        with self._work:
            if count > self.settings.workers:
                raise ValueError("can't hold more jobs together than there are workers")
            self._start_barrier = threading.Barrier(count)
            self._start_barrier_left = count

    # --- finishing ----------------------------------------------------------

    def request_stop(self):
        """Refuse new work and let accepted work finish. Returns immediately."""
        with self._work:
            if self._state != ACCEPTING:
                return
            self._state = DRAINING
            self.trace.emit("engine.draining", waiting=len(self._waiting), running=len(self._running))
            self._work.notify_all()
        threading.Thread(target=self._finish, name=f"{self.run_id}-finish", daemon=True).start()

    def _finish(self):
        for number, thread in enumerate(self._workers, 1):
            thread.join()
            self.trace.emit("worker.joined", worker_id=f"W{number}")
        self.trace.emit("files.closed", closed=int(self.sink.close()))
        with self._work:
            self._state = STOPPED
            self.trace.emit("engine.stopped", waiting=len(self._waiting), running=len(self._running),
                            budget_used=self._budget_used)
        self._stopped.set()

    def wait_stopped(self, timeout=30):
        """Wait until accepted jobs are done and the workers have ended. None waits as long as that takes."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self._stopped.wait(0.2):            # short waits, so Ctrl+C works on Windows
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(f"run {self.run_id} did not stop within {timeout} s")

    def close(self, timeout=None):
        """Open every gate, finish accepted jobs and stop, however long the jobs take.

        Every job type has an upper limit, so this always ends.
        """
        self.set_dispatch(True)
        with self._work:
            for job in self._jobs.values():
                job.gate.set()
        self.request_stop()
        self.wait_stopped(timeout)

    def wait_idle(self, timeout=30):
        deadline = time.monotonic() + timeout
        with self._idle:
            while self._waiting or self._running:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"run {self.run_id} still has work after {timeout} s")
                self._idle.wait(remaining)

    # --- looking inside -----------------------------------------------------

    def snapshot(self):
        with self._work:
            return {
                "run_id": self.run_id, "test_id": self.trace.test_id, "state": self._state,
                "settings": asdict(self.settings), "dispatch_open": self._dispatch_open,
                "waiting": [j.id for j in self._waiting], "running": list(self._running),
                "budget_used": self._budget_used, "counter": self.counter.value,
                "jobs": [j.public() for j in self._jobs.values()], "rejections": list(self._rejections)}

    def has_unfinished(self):
        with self._work:
            return bool(self._waiting or self._running)

    def worker_stacks(self):
        """What each worker thread is executing right now, innermost call last."""
        frames, stacks = sys._current_frames(), {}
        for number, thread in enumerate(self._workers, 1):
            frame, calls = frames.get(thread.ident), []
            while frame:
                calls.append(f"{Path(frame.f_code.co_filename).name}:{frame.f_code.co_name}")
                frame = frame.f_back
            stacks[f"W{number}"] = calls[::-1]
        return stacks
