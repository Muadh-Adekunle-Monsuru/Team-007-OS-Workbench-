"""Bounded queue, dispatch policy and worker pool.

Owner: NUCLEO.
Responsibility: accept or reject submissions, dispatch jobs by policy ("fcfs" or
"priority", non-preemptive), run them on worker threads and stop without losing
accepted work. Capacity counts waiting jobs only. Idle workers block.
Tests served: T01-T10, T17, T18, T21. All other job tests run through it.

Synchronization: one lock protects the queue, the running set and the history. Two
condition variables share that lock: _work wakes workers, _idle wakes wait_idle.
Handlers run outside the lock, so jobs overlap. Lock order is always scheduler
lock, then event log lock.

Import note: src.jobs imports ValidationError from this module, so this module
imports src.jobs inside functions only.
"""

from __future__ import annotations

import heapq
import threading
from dataclasses import asdict

from .eventlog import EventLog
from .jobs_model import Job, JobState, Rejection, clock

POLICIES = ("fcfs", "priority")


class QueueFullError(Exception):
    """All waiting slots are in use."""


class ValidationError(Exception):
    """The job type or its parameters are invalid."""


class ConfigChangeError(Exception):
    """Settings cannot change while unfinished jobs exist."""


class SchedulerStoppedError(Exception):
    """A graceful stop was requested, so no new jobs are accepted."""


def _check_config(workers: int, capacity: int, policy: str) -> None:
    if type(workers) is not int or not 1 <= workers <= 64:
        raise ValueError("workers must be an integer from 1 to 64")
    if type(capacity) is not int or not 1 <= capacity <= 10000:
        raise ValueError("capacity must be an integer from 1 to 10000")
    if policy not in POLICIES:
        raise ValueError(f"policy must be one of {', '.join(POLICIES)}")


def _job_dict(job: Job) -> dict:
    return {**asdict(job), "state": job.state.value}


class Scheduler:
    def __init__(
        self,
        workers: int = 1,
        capacity: int = 20,
        policy: str = "fcfs",
        log: EventLog | None = None,
        ctx=None,
    ):
        """ctx is the src.jobs.JobContext handed to every job handler."""
        _check_config(workers, capacity, policy)
        self._workers, self._capacity, self._policy = workers, capacity, policy
        self._log, self._ctx = log, ctx
        self._lock = threading.Lock()
        self._work = threading.Condition(self._lock)
        self._idle = threading.Condition(self._lock)
        self._queue: list[tuple] = []  # heap of (priority key, seq, job)
        self._running: dict[str, Job] = {}
        self._completed: list[Job] = []
        self._failed: list[Job] = []
        self._rejections: list[Rejection] = []
        self._seq = 0
        self._paused = self._stopping = self._stopped = self._started = False
        self._generation = 0
        self._threads: list[threading.Thread] = []

    def _event(self, event: str, **fields) -> None:
        if self._log and not self._log.closed:
            self._log.append(event, **fields)

    def _counts(self) -> dict:
        return {"queued": len(self._queue), "running": len(self._running)}

    # Submission

    def submit(
        self,
        type: str,
        params: dict,
        priority: int = 0,
        client_tag: str | None = None,
    ) -> Job:
        """Queue a job.

        Raises ValidationError, QueueFullError or SchedulerStoppedError. Every
        refusal is recorded as a Rejection.
        """
        from . import jobs

        problem = None
        try:
            jobs.validate(type, params)
            if not isinstance(priority, int) or isinstance(priority, bool):
                raise ValidationError("priority must be an integer")
            if self._ctx:
                self._ctx.check(params)
        except ValidationError as error:
            problem = error
        with self._lock:
            if problem is None and self._stopping:
                problem = SchedulerStoppedError("scheduler is stopping")
            if problem is None and len(self._queue) >= self._capacity:
                problem = QueueFullError(f"queue full: {self._capacity} waiting slots in use")
            if problem is not None:
                self._rejections.append(Rejection(str(problem), clock(), client_tag))
                self._event("rejected", reason=str(problem), type=type, client_tag=client_tag)
                raise problem
            self._seq += 1
            job = Job(
                id=f"J{self._seq:04d}", type=type, params=dict(params), priority=priority,
                seq=self._seq, client_tag=client_tag, state=JobState.QUEUED, worker_id=None,
                submitted_at=clock(), started_at=None, finished_at=None, result=None, error=None,
            )
            key = priority if self._policy == "priority" else 0
            heapq.heappush(self._queue, (key, job.seq, job))
            self._event("queued", job=job.id, type=type, params=job.params, priority=priority,
                        client_tag=client_tag, **self._counts())
            self._work.notify()
            return job

    # Workers

    def start(self) -> None:
        """Start the worker threads."""
        with self._lock:
            if self._started or self._stopping:
                return
            self._started = True
            self._spawn()

    def _spawn(self) -> None:
        self._threads = [
            threading.Thread(target=self._worker, args=(n, self._generation),
                             name=f"worker-{n}", daemon=True)
            for n in range(1, self._workers + 1)
        ]
        for thread in self._threads:
            thread.start()

    def _next_job(self, worker_id: int, generation: int) -> Job | None:
        """Block until a job can be dispatched. None tells the worker to exit."""
        with self._lock:
            while True:
                if generation != self._generation or (self._stopping and not self._queue):
                    return None
                if self._queue and not self._paused:
                    break
                self._event("worker_blocked", worker=worker_id)
                self._work.wait()  # No timeout: an idle worker does not poll.
                self._event("worker_woke", worker=worker_id)
            job = heapq.heappop(self._queue)[2]
            job.state, job.worker_id, job.started_at = JobState.RUNNING, worker_id, clock()
            self._running[job.id] = job
            self._event("dispatched", job=job.id, worker=worker_id, priority=job.priority,
                        client_tag=job.client_tag, policy=self._policy, **self._counts())
            return job

    def _worker(self, worker_id: int, generation: int) -> None:
        from . import jobs

        while (job := self._next_job(worker_id, generation)) is not None:
            result = error = None
            try:
                result = jobs.execute(job, self._ctx)
            except Exception as exc:  # A failed job must not end its worker.
                error = f"{exc.__class__.__name__}: {exc}"
            with self._lock:
                job.finished_at, job.result, job.error = clock(), result, error
                job.state = JobState.FAILED if error else JobState.COMPLETED
                del self._running[job.id]
                (self._failed if error else self._completed).append(job)
                self._event(job.state.value, job=job.id, worker=worker_id, result=result,
                            error=error, **self._counts())
                if not self._queue and not self._running:
                    self._idle.notify_all()

    # Control

    def pause_dispatch(self) -> None:
        """Test gate: keep accepting jobs, but do not dispatch them."""
        with self._lock:
            self._paused = True
            self._event("dispatch_paused")

    def resume_dispatch(self) -> None:
        """Release the test gate."""
        with self._lock:
            self._paused = False
            self._event("dispatch_released", **self._counts())
            self._work.notify_all()

    def graceful_stop(self) -> None:
        """Reject new jobs, drain accepted jobs, join workers and close the log.

        Also releases a paused dispatch, because accepted jobs must finish.
        """
        with self._lock:
            if not self._stopping:
                self._event("stop_requested", **self._counts())
                if not self._started and self._queue:
                    self._started = True
                    self._spawn()
            self._stopping, self._paused = True, False
            self._work.notify_all()
            threads = list(self._threads)
        for thread in threads:
            thread.join()
        with self._lock:
            if not self._stopped:
                self._stopped = True
                self._event("stopped", workers_joined=len(threads), **self._counts())
                if self._log:
                    self._log.close()

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Block until no unfinished jobs remain. Return False on timeout."""
        with self._lock:
            return self._idle.wait_for(lambda: not self._queue and not self._running, timeout)

    def snapshot(self) -> dict:
        """Return queued, running, completed, failed, rejections and config."""
        with self._lock:
            return {
                "queued": [_job_dict(item[2]) for item in sorted(self._queue, key=lambda i: i[:2])],
                "running": [_job_dict(job) for job in self._running.values()],
                "completed": [_job_dict(job) for job in self._completed],
                "failed": [_job_dict(job) for job in self._failed],
                "rejections": [asdict(item) for item in self._rejections],
                "config": {"workers": self._workers, "capacity": self._capacity,
                           "policy": self._policy, "paused": self._paused,
                           "stopping": self._stopping, "stopped": self._stopped},
            }

    def set_config(self, workers: int, capacity: int, policy: str) -> None:
        """Change settings. Raises ConfigChangeError if unfinished jobs exist."""
        _check_config(workers, capacity, policy)
        with self._lock:
            if self._queue or self._running:
                raise ConfigChangeError("settings can change only when no jobs are unfinished")
            if self._stopping:
                raise ConfigChangeError("scheduler is stopped")
            self._workers, self._capacity, self._policy = workers, capacity, policy
            self._event("config_changed", workers=workers, capacity=capacity, policy=policy)
            old = self._threads
            self._generation += 1  # Idle workers of the old generation exit.
            self._work.notify_all()
            if self._started:
                self._spawn()
        for thread in old:
            thread.join()
