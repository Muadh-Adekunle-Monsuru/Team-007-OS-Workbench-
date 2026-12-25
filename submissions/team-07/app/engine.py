"""Engine: the orchestrator wiring queue, worker pool, gates, shared state,
event log and job history together.

Design notes:
- One Condition protects all shared mutable state. Worker threads BLOCK on it
  while idle (no polling loop -> T07).
- Gates: dispatch_paused (T09, T10, benchmarks) and held_job_id (T06, T16, T23).
- Graceful stop (T18): reject new work, drain queued jobs, join workers, close
  files, final log shows zero waiting and zero running.
- Settings change only between runs (no unfinished jobs).
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Optional

from .events import EventLog
from .executors import execute_job
from .models import (
    IdFactory, Job, JobState, JobType, Policy, Rejection, RejectionReason,
    SeqFactory, Settings,
)
from .queue import JobQueue
from .resources import Budget, FileAppender, ResourcePair, SharedCounter


class Engine:
    def __init__(self, data_dir: str = "evidence", helper_path: Optional[str] = None,
                 persist_events: bool = True):
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)

        root = Path(data_dir)
        root.mkdir(parents=True, exist_ok=True)
        self.helper_path = helper_path or str(Path(__file__).resolve().parent.parent / "helper" / "helper.py")

        self.settings = Settings()
        self.queue = JobQueue(self.settings.capacity, self.cond)
        self.events = EventLog(str(root / "events.jsonl") if persist_events else None)

        # shared state
        self.counter = SharedCounter()
        self.resource_pair = ResourcePair()
        self.logical_budget = Budget(total=4)
        self.memory_budget = Budget(total=8)
        self.file_appender = FileAppender(str(root / "file_jobs.jsonl"))

        # history / logs
        self.job_history: list[Job] = []
        self.rejections: list[Rejection] = []
        self.dispatch_log: list[dict] = []

        # gates
        self.dispatch_paused = False
        self.held_job_id: Optional[str] = None

        # running tracking
        self.running_count = 0
        self.peak_running = 0
        self.worker_states: dict[str, dict] = {}

        # lifecycle
        self.stopping = False
        self.closed = False

        # id / seq factories
        self.id_factory = IdFactory()
        self.seq_factory = SeqFactory()
        self._reject_n = 0

        # workers
        self.worker_threads: list[threading.Thread] = []
        self._start_workers()

    # ------------------------------------------------------------------ workers
    def _start_workers(self):
        for i in range(self.settings.worker_count):
            wid = f"W{i + 1}"
            self.worker_states[wid] = {"state": "idle", "job_id": None}
            t = threading.Thread(target=self._worker_loop, args=(wid,),
                                 name=f"worker-{wid}", daemon=True)
            self.worker_threads.append(t)
            t.start()

    def _stop_workers(self):
        with self.cond:
            self.stopping = True
            self.cond.notify_all()
        for t in self.worker_threads:
            t.join()
        self.worker_threads.clear()

    def _worker_loop(self, worker_id: str):
        while True:
            with self.cond:
                while True:
                    if self.stopping and self.queue.is_empty():
                        self.worker_states[worker_id] = {"state": "idle", "job_id": None}
                        return
                    if not self.queue.is_empty() and not self.dispatch_paused:
                        break
                    self.cond.wait()  # BLOCKING wait, no polling
                job = self.queue.select_next(self.settings.policy)
                if job is None:
                    continue
                job.state = JobState.RUNNING
                job.worker_id = worker_id
                job.started_at_mono = time.perf_counter()
                job.started_at_wall = time.time()
                self.running_count += 1
                if self.running_count > self.peak_running:
                    self.peak_running = self.running_count
                self.worker_states[worker_id] = {"state": "busy", "job_id": job.id}
                self.events.emit("STARTED", job.id, worker_id,
                                {"type": job.type.value, "priority": job.priority})
                self.dispatch_log.append({
                    "job_id": job.id, "worker_id": worker_id,
                    "priority": job.priority, "policy": self.settings.policy.value,
                    "ts_mono": job.started_at_mono, "ts_wall": job.started_at_wall,
                })
            # execute outside the lock
            try:
                result = execute_job(self, job)
                job.result = result
            except Exception as e:  # noqa: BLE001
                job.error = str(e)
            with self.cond:
                job.state = JobState.FAILED if job.error else JobState.COMPLETED
                job.finished_at_mono = time.perf_counter()
                job.finished_at_wall = time.time()
                self.running_count -= 1
                self.worker_states[worker_id] = {"state": "idle", "job_id": None}
                self.events.emit(job.state.value.upper(), job.id, worker_id,
                                {"result": job.result, "error": job.error})
                self.cond.notify_all()

    def wait_if_held(self, job: Job):
        with self.cond:
            while self.held_job_id == job.id:
                self.cond.wait()

    # ------------------------------------------------------------------ submit
    def submit(self, job_type: JobType, params: dict, priority: int = 0,
               client_tag: Optional[str] = None) -> object:
        with self.cond:
            if self.stopping or self.closed:
                return self._reject(job_type, params, priority,
                                    RejectionReason.SHUTTING_DOWN, "service is stopping")
            err = self._validate(job_type, params)
            if err:
                return self._reject(job_type, params, priority,
                                    RejectionReason.INVALID_PARAMS, err)
            if job_type == JobType.RESOURCE:
                if int(params["units"]) > self.logical_budget.total:
                    return self._reject(job_type, params, priority,
                                        RejectionReason.IMPOSSIBLE,
                                        f"{params['units']} > budget {self.logical_budget.total}")
            if job_type == JobType.MEMORY:
                if int(params["mib"]) > self.memory_budget.total:
                    return self._reject(job_type, params, priority,
                                        RejectionReason.IMPOSSIBLE,
                                        f"{params['mib']} > budget {self.memory_budget.total}")
            jid = self.id_factory.next()
            job = Job(id=jid, type=job_type, params=params, priority=priority,
                      arrival_seq=self.seq_factory.next(),
                      submitted_at_wall=time.time(),
                      submitted_at_mono=time.perf_counter(),
                      client_tag=client_tag)
            if not self.queue.enqueue(job):
                self._reject_n += 1
                rej = Rejection(id=f"R{self._reject_n:03d}", type=job_type.value,
                                params=params, priority=priority,
                                submitted_at_wall=job.submitted_at_wall,
                                submitted_at_mono=job.submitted_at_mono,
                                reason=RejectionReason.QUEUE_FULL.value,
                                detail=f"capacity {self.queue.capacity}")
                self.rejections.append(rej)
                self.events.emit("REJECTED", rej.id, detail={"reason": rej.reason, "detail": rej.detail})
                return rej
            self.job_history.append(job)
            self.events.emit("SUBMITTED", jid, detail={"type": job_type.value,
                                "priority": priority, "client_tag": client_tag})
            self.events.emit("QUEUED", jid, detail={"position": self.queue.size()})
            return job

    def _validate(self, job_type: JobType, params: dict) -> Optional[str]:
        try:
            if job_type == JobType.WAIT:
                ms = int(params["wait_ms"])
                if ms < 0:
                    return f"negative wait {ms}"
            elif job_type == JobType.CPU:
                n = int(params["increments"])
                if n <= 0:
                    return f"non-positive increments {n}"
            elif job_type == JobType.FILE:
                if "text" not in params:
                    return "missing text"
            elif job_type == JobType.CHILD:
                int(params["a"]); int(params["b"])
            elif job_type == JobType.RESOURCE:
                if int(params["units"]) <= 0:
                    return f"non-positive units {params['units']}"
            elif job_type == JobType.MEMORY:
                if int(params["mib"]) <= 0:
                    return f"non-positive mib {params['mib']}"
            elif job_type == JobType.LOCK:
                pass
        except (KeyError, ValueError, TypeError) as e:
            return f"invalid params: {e}"
        return None

    def _reject(self, job_type: JobType, params: dict, priority: int,
                reason: RejectionReason, detail: str) -> Rejection:
        self._reject_n += 1
        rej = Rejection(id=f"R{self._reject_n:03d}", type=job_type.value,
                        params=params, priority=priority,
                        submitted_at_wall=time.time(),
                        submitted_at_mono=time.perf_counter(),
                        reason=reason.value, detail=detail)
        self.rejections.append(rej)
        self.events.emit("REJECTED", rej.id, detail={"reason": rej.reason, "detail": detail})
        return rej

    # ------------------------------------------------------------------ gates
    def pause_dispatch(self):
        with self.cond:
            self.dispatch_paused = True
            self.events.emit("GATE_PAUSE", detail={"scope": "dispatch"})

    def resume_dispatch(self):
        with self.cond:
            self.dispatch_paused = False
            self.events.emit("GATE_RELEASE", detail={"scope": "dispatch"})
            self.cond.notify_all()

    def hold_job(self, job_id: str):
        with self.cond:
            self.held_job_id = job_id
            self.events.emit("GATE_HOLD", job_id, detail={"scope": "job"})

    def release_job(self, job_id: Optional[str] = None):
        with self.cond:
            self.held_job_id = None
            self.events.emit("GATE_RELEASE", job_id, detail={"scope": "job"})
            self.cond.notify_all()

    # ------------------------------------------------------------------ settings
    def configure(self, worker_count: int, capacity: int, policy: Policy):
        with self.cond:
            if not self.queue.is_empty() or self.running_count > 0:
                raise RuntimeError("settings can only change between runs (no unfinished jobs)")
            self.stopping = True
            self.cond.notify_all()
        for t in self.worker_threads:
            t.join()
        self.worker_threads.clear()
        with self.cond:
            self.settings.worker_count = worker_count
            self.settings.capacity = capacity
            self.settings.policy = policy
            self.queue.set_capacity(capacity)
            self.stopping = False
            self.events.emit("SETTINGS", detail=self.settings.to_dict())
            self._start_workers()
            self.cond.notify_all()

    def is_idle(self) -> bool:
        with self.cond:
            return self.queue.is_empty() and self.running_count == 0 and not self.stopping

    # ------------------------------------------------------------------ shutdown
    def request_stop(self):
        """Ask workers to drain and exit. New submissions are rejected. Does
        NOT block: call await_shutdown() after any held job is released."""
        with self.cond:
            self.stopping = True
            self.events.emit("SHUTDOWN_REQUEST", detail={})
            self.cond.notify_all()

    def await_shutdown(self, timeout: float = 30.0):
        """Join workers (they exit once the queue drains and stopping is set)."""
        for t in self.worker_threads:
            t.join(timeout)
        self.worker_threads.clear()
        with self.cond:
            self.closed = True
            self.stopping = False
            self.file_appender.close()
            self.events.emit("SHUTDOWN_COMPLETE", detail={
                "waiting": self.queue.size(), "running": self.running_count})

    def graceful_stop(self):
        """Convenience: request stop and wait (no held job blocking)."""
        self.request_stop()
        self.await_shutdown()

    # ------------------------------------------------------------------ reset
    def reset(self, worker_count: int = 1, capacity: int = 20,
              policy: Policy = Policy.FCFS, clear_events: bool = False):
        with self.cond:
            self.stopping = True
            self.cond.notify_all()
        for t in self.worker_threads:
            t.join()
        self.worker_threads.clear()
        with self.cond:
            self.queue.clear()
            self.job_history.clear()
            self.rejections.clear()
            self.dispatch_log.clear()
            self.dispatch_paused = False
            self.held_job_id = None
            self.running_count = 0
            self.peak_running = 0
            self.worker_states.clear()
            self.stopping = False
            self.closed = False
            self._reject_n = 0
            self.counter.reset()
            self.resource_pair.clear_log()
            self.logical_budget.reset()
            self.memory_budget.reset()
            self.file_appender.clear()
            self.id_factory.reset()
            self.seq_factory.reset()
            self.settings.worker_count = worker_count
            self.settings.capacity = capacity
            self.settings.policy = policy
            self.queue.set_capacity(capacity)
            if clear_events:
                self.events.clear()
            self.events.emit("RESET", detail=self.settings.to_dict())
            self._start_workers()
            self.cond.notify_all()

    # ------------------------------------------------------------------ snapshot
    def snapshot(self) -> dict:
        with self.cond:
            return {
                "settings": self.settings.to_dict(),
                "queue": [j.to_dict() for j in self.queue.peek_all()],
                "queue_size": self.queue.size(),
                "queue_capacity": self.queue.capacity,
                "workers": dict(self.worker_states),
                "running_count": self.running_count,
                "peak_running": self.peak_running,
                "history": [j.to_dict() for j in self.job_history],
                "rejections": [r.to_dict() for r in self.rejections],
                "dispatch_log": list(self.dispatch_log),
                "stopping": self.stopping,
                "closed": self.closed,
                "dispatch_paused": self.dispatch_paused,
                "held_job_id": self.held_job_id,
                "counter": self.counter.value,
                "logical_budget": self.logical_budget.snapshot(),
                "memory_budget": self.memory_budget.snapshot(),
                "resource_pair_log": self.resource_pair.snapshot_log(),
                "events_seq": self.events.current_seq(),
            }