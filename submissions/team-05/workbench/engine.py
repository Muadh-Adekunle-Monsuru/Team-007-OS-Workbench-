"""Core concurrent job processing engine for CCIP504 OS Workbench.

Implements:
- Bounded waiting queue (waiting jobs only) with FCFS and non-preemptive priority dispatch
- Configurable pool of OS worker threads that block on threading.Condition.wait() (no polling)
- Test gates (dispatch pause/release and per-job running hold gates)
- Protected shared counter (threading.Lock)
- Managed JSONL file store (threading.Lock + clean file closing on shutdown)
- Global lock-ordering manager (deadlock-free lock_pair jobs)
- Logical / memory resource budget allocator
- Child-process IPC via anonymous stdin/stdout pipes with explicit child reaping
- Graceful shutdown draining accepted work, joining workers, and closing open files
- Real-time EventLog with SSE subscriber fan-out
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .models import (
    JOB_TYPES,
    SCHEDULING_POLICIES,
    JobRecord,
    PoolConfig,
    RejectionRecord,
    TraceEvent,
    mono_ms,
    utc_now_iso,
)
from .monitor import ProcessMonitor


HELPER_PATH = Path(__file__).resolve().parent / "helper.py"


class EventLog:
    """Thread-safe event trace buffer with real-time pub/sub for SSE clients."""

    def __init__(self, origin_mono: float, max_events: int = 25000) -> None:
        self._origin = origin_mono
        self._max_events = max_events
        self._lock = threading.Lock()
        self._seq = 0
        self._events: List[TraceEvent] = []
        self._subscribers: List[queue.Queue] = []

    def reset(self, origin_mono: float) -> None:
        with self._lock:
            self._origin = origin_mono
            self._seq = 0
            self._events.clear()

    def record(
        self,
        event: str,
        job_id: Optional[str] = None,
        worker_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> TraceEvent:
        with self._lock:
            self._seq += 1
            entry = TraceEvent(
                seq=self._seq,
                timestamp=utc_now_iso(),
                monotonic_ms=mono_ms(self._origin),
                event=event,
                job_id=job_id,
                worker_id=worker_id,
                details=details or {},
            )
            self._events.append(entry)
            if len(self._events) > self._max_events:
                self._events = self._events[-self._max_events :]
            subs = list(self._subscribers)

        payload = entry.to_dict()
        for sub in subs:
            try:
                sub.put_nowait(payload)
            except queue.Full:
                pass
        return entry

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=500)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def snapshot(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            items = self._events[-limit:] if limit else list(self._events)
        return [e.to_dict() for e in items]

    def count(self) -> int:
        with self._lock:
            return len(self._events)


class SharedCounter:
    """Shared integer counter protected by an explicit threading.Lock (T11, T22, T25)."""

    PRIMITIVE_NAME = "threading.Lock (SharedCounter._lock)"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._value = 0

    def reset(self) -> None:
        with self._lock:
            self._value = 0

    def increment_many(self, n: int) -> int:
        lock = self._lock
        for _ in range(n):
            with lock:
                self._value += 1
        with lock:
            return self._value

    @property
    def value(self) -> int:
        with self._lock:
            return self._value


class ManagedFileStore:
    """Lock-protected JSONL file store in a dedicated temp folder with explicit close_all()."""

    PRIMITIVE_NAME = "threading.Lock (ManagedFileStore._lock)"

    def __init__(self, tmp_dir: Path) -> None:
        self.tmp_dir = tmp_dir
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._open_handles: Dict[str, Any] = {}

    def _safe_path(self, filename: str) -> Path:
        clean = Path(filename).name
        if not clean or clean in (".", ".."):
            clean = "records.jsonl"
        return self.tmp_dir / clean

    def append_jsonl(self, filename: str, record: Dict[str, Any]) -> str:
        path = self._safe_path(filename)
        line = json.dumps(record, separators=(",", ":")) + "\n"
        with self._lock:
            self.tmp_dir.mkdir(parents=True, exist_ok=True)
            fh = self._open_handles.get(path.name)
            if fh is None or fh.closed:
                fh = open(path, "a", encoding="utf-8")
                self._open_handles[path.name] = fh
            fh.write(line)
            fh.flush()
        return path.name

    def read_jsonl(self, filename: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        path = self._safe_path(filename)
        parsed: List[Dict[str, Any]] = []
        raw_lines: List[str] = []
        with self._lock:
            fh = self._open_handles.get(path.name)
            if fh is not None and not fh.closed:
                fh.flush()
            if not path.exists():
                return parsed, raw_lines
            with open(path, "r", encoding="utf-8") as rf:
                for line in rf:
                    raw_lines.append(line)
                    parsed.append(json.loads(line))
        return parsed, raw_lines

    def run_sync_io_cycles(self, job_id: str, cycles: int, byte_count: int) -> Dict[str, Any]:
        """Perform write + os.fsync + read-back cycles on a dedicated per-job temp file (T22)."""
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        path = self.tmp_dir / f"io_{job_id}.bin"
        payload = (f"{job_id}:".encode("ascii") * ((byte_count // max(1, len(job_id) + 1)) + 1))[:byte_count]
        verified_bytes = 0
        try:
            with open(path, "w+b") as fh:
                fd = fh.fileno()
                for _ in range(cycles):
                    fh.seek(0)
                    fh.write(payload)
                    fh.flush()
                    os.fsync(fd)
                    fh.seek(0)
                    data = fh.read(byte_count)
                    if len(data) != byte_count or data != payload:
                        raise IOError(f"read-back mismatch: expected {byte_count} bytes, got {len(data)}")
                    verified_bytes += len(data)
        finally:
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
        return {
            "cycles": cycles,
            "bytes_per_cycle": byte_count,
            "total_verified_bytes": verified_bytes,
            "fsync": True,
        }

    def open_file_count(self) -> int:
        with self._lock:
            return sum(1 for fh in self._open_handles.values() if not fh.closed)

    def close_all(self) -> int:
        closed = 0
        with self._lock:
            for fh in self._open_handles.values():
                if not fh.closed:
                    try:
                        fh.flush()
                    finally:
                        fh.close()
                    closed += 1
            self._open_handles.clear()
        return closed

    def clear_all(self) -> None:
        self.close_all()
        with self._lock:
            if self.tmp_dir.exists():
                for child in self.tmp_dir.iterdir():
                    if child.is_file():
                        child.unlink(missing_ok=True)
                    elif child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
            self.tmp_dir.mkdir(parents=True, exist_ok=True)


class OrderedLockManager:
    """Named locks acquired strictly in canonical global order to prevent circular wait (T13, T20)."""

    def __init__(self) -> None:
        self._registry_lock = threading.Lock()
        self._locks: Dict[str, threading.Lock] = {
            "A": threading.Lock(),
            "B": threading.Lock(),
        }

    def _get_lock(self, name: str) -> threading.Lock:
        with self._registry_lock:
            if name not in self._locks:
                self._locks[name] = threading.Lock()
            return self._locks[name]

    def execute_ordered(
        self,
        requested_order: List[str],
        hold_ms: float,
        job_id: str,
        worker_id: str,
        event_log: EventLog,
    ) -> Dict[str, Any]:
        # Canonical global lock order prevents circular wait regardless of request order
        acquired_order = sorted(dict.fromkeys(requested_order))
        locks = [(name, self._get_lock(name)) for name in acquired_order]

        event_log.record(
            "lock_request",
            job_id=job_id,
            worker_id=worker_id,
            details={"requested_order": requested_order, "global_order": acquired_order},
        )
        acquired: List[Tuple[str, threading.Lock]] = []
        try:
            for name, lock in locks:
                lock.acquire()
                acquired.append((name, lock))
                event_log.record(
                    "lock_acquired",
                    job_id=job_id,
                    worker_id=worker_id,
                    details={"resource": name, "requested_order": requested_order, "global_order": acquired_order},
                )
            if hold_ms > 0:
                time.sleep(hold_ms / 1000.0)
        finally:
            for name, lock in reversed(acquired):
                lock.release()
                event_log.record(
                    "lock_released",
                    job_id=job_id,
                    worker_id=worker_id,
                    details={"resource": name},
                )
        return {
            "requested_order": requested_order,
            "acquired_order": acquired_order,
            "hold_ms": hold_ms,
            "strategy": "canonical_global_lock_order",
        }


class WorkbenchEngine:
    """Concurrent Job Processing Platform backend engine."""

    def __init__(self, tmp_dir: Path, config: Optional[PoolConfig] = None) -> None:
        self.tmp_dir = tmp_dir
        self.config = config or PoolConfig()
        self.origin_mono = time.monotonic()

        self._cond = threading.Condition(threading.Lock())
        self._queue: List[JobRecord] = []
        self._jobs_by_id: Dict[str, JobRecord] = {}
        self._jobs_order: List[JobRecord] = []
        self._running_jobs: Dict[str, JobRecord] = {}
        self._rejections: List[RejectionRecord] = []

        self._job_seq = 0
        self._rej_seq = 0
        self._running_count = 0
        self._peak_running = 0
        self._peak_waiting = 0

        # Resource budget tracking (protected by self._cond)
        self._budget_used = 0
        self._budget_peak = 0
        self._budget_history: List[Dict[str, Any]] = []

        # Test gates
        self._dispatch_paused = False
        self._dispatch_released_mono: Optional[float] = None
        self._gates_lock = threading.Lock()
        self._gates: Dict[str, Tuple[threading.Event, threading.Event]] = {}

        # Worker pool state
        self._workers: List[threading.Thread] = []
        self._worker_status: Dict[str, Dict[str, Any]] = {}
        self._started = False
        self._stopping = False
        self._stopped = False
        self._last_wake_reason = "init"

        # Active child process tracking for IPC cleanup verification
        self._ipc_lock = threading.Lock()
        self._active_children = 0

        # Shared subsystems
        self.events = EventLog(self.origin_mono)
        self.counter = SharedCounter()
        self.files = ManagedFileStore(tmp_dir)
        self.locks = OrderedLockManager()
        self.monitor = ProcessMonitor()

    # ------------------------------------------------------------------
    # Lifecycle & configuration
    # ------------------------------------------------------------------

    def start(self) -> None:
        with self._cond:
            if self._started and not self._stopped:
                return
            self._stopping = False
            self._stopped = False
            self._started = True
            self._workers = []
            self._worker_status = {}
            for idx in range(1, self.config.worker_count + 1):
                wid = f"W{idx}"
                self._worker_status[wid] = {
                    "worker_id": wid,
                    "state": "starting",
                    "tid": None,
                    "current_job_id": None,
                    "completed": 0,
                    "failed": 0,
                    "wait_count": 0,
                }
                t = threading.Thread(target=self._worker_loop, args=(wid,), name=f"workbench-{wid}", daemon=False)
                self._workers.append(t)
                t.start()

        self.events.record(
            "pool_started",
            details={
                "worker_count": self.config.worker_count,
                "queue_capacity": self.config.queue_capacity,
                "policy": self.config.policy,
                "resource_budget": self.config.resource_budget,
                "budget_unit": self.config.budget_unit,
            },
        )

    def configure(
        self,
        worker_count: Optional[int] = None,
        queue_capacity: Optional[int] = None,
        policy: Optional[str] = None,
        resource_budget: Optional[int] = None,
        budget_unit: Optional[str] = None,
    ) -> PoolConfig:
        """Update pool settings only when there are no unfinished jobs."""
        new_workers = self.config.worker_count if worker_count is None else int(worker_count)
        new_capacity = self.config.queue_capacity if queue_capacity is None else int(queue_capacity)
        new_policy = self.config.policy if policy is None else str(policy).lower().strip()
        new_budget = self.config.resource_budget if resource_budget is None else int(resource_budget)
        new_unit = self.config.budget_unit if budget_unit is None else str(budget_unit).strip() or "units"

        if new_workers < 1 or new_workers > 64:
            raise ValueError("worker_count must be between 1 and 64")
        if new_capacity < 1 or new_capacity > 10000:
            raise ValueError("queue_capacity must be between 1 and 10000")
        if new_policy not in SCHEDULING_POLICIES:
            raise ValueError(f"policy must be one of {SCHEDULING_POLICIES}")
        if new_budget < 0:
            raise ValueError("resource_budget must be >= 0")

        with self._cond:
            if len(self._queue) > 0 or self._running_count > 0:
                raise RuntimeError("Cannot change pool configuration while jobs are waiting or running")
            worker_count_changed = new_workers != self.config.worker_count
            was_running = self._started and not self._stopped

        if worker_count_changed and was_running:
            self.stop_graceful()

        with self._cond:
            self.config = PoolConfig(
                worker_count=new_workers,
                queue_capacity=new_capacity,
                policy=new_policy,
                resource_budget=new_budget,
                budget_unit=new_unit,
            )
            self._budget_used = 0
            self._budget_peak = 0
            self._budget_history.clear()

        if worker_count_changed or not was_running:
            self.start()
        else:
            self.events.record("pool_configured", details=self.config.to_dict())
        return self.config

    def reset(self, config: Optional[PoolConfig] = None, clear_files: bool = True) -> PoolConfig:
        """Stop workers cleanly, wipe history/counters/files, and start fresh."""
        if self._started and not self._stopped:
            self.stop_graceful()

        if config is not None:
            self.config = config

        with self._cond:
            self.origin_mono = time.monotonic()
            self._queue.clear()
            self._jobs_by_id.clear()
            self._jobs_order.clear()
            self._running_jobs.clear()
            self._rejections.clear()
            self._job_seq = 0
            self._rej_seq = 0
            self._running_count = 0
            self._peak_running = 0
            self._peak_waiting = 0
            self._budget_used = 0
            self._budget_peak = 0
            self._budget_history.clear()
            self._dispatch_paused = False
            self._dispatch_released_mono = None
            self._stopping = False
            self._stopped = False
            self._started = False

        with self._gates_lock:
            self._gates.clear()

        self.counter.reset()
        if clear_files:
            self.files.clear_all()
        else:
            self.files.close_all()
        self.events.reset(self.origin_mono)
        self.start()
        return self.config

    def request_graceful_stop(self) -> Dict[str, Any]:
        """Mark service as shutting down (rejects new submissions, drains accepted work)."""
        with self._cond:
            self._stopping = True
            self._dispatch_paused = False
            self._last_wake_reason = "graceful_stop"
            snapshot = {
                "waiting": len(self._queue),
                "running": self._running_count,
                "open_files": self.files.open_file_count(),
            }
            self._cond.notify_all()
        self.events.record("shutdown_requested", details=snapshot)
        return snapshot

    def await_graceful_stop(self, timeout: float = 15.0) -> Dict[str, Any]:
        """Wait for all accepted jobs to drain, join all worker threads, and close files."""
        deadline = time.monotonic() + timeout
        workers = list(self._workers)
        for t in workers:
            remaining = max(0.0, deadline - time.monotonic())
            t.join(timeout=remaining)

        alive = [t.name for t in workers if t.is_alive()]
        closed_files = self.files.close_all()

        with self._cond:
            self._stopped = True
            self._started = False
            summary = {
                "waiting": len(self._queue),
                "running": self._running_count,
                "alive_workers": alive,
                "joined_workers": len(workers) - len(alive),
                "closed_files": closed_files,
                "open_files": self.files.open_file_count(),
                "budget_used": self._budget_used,
            }

        self.events.record("shutdown_complete", details=summary)
        return summary

    def stop_graceful(self, timeout: float = 15.0) -> Dict[str, Any]:
        """Request graceful stop and wait until fully drained, joined, and closed."""
        self.request_graceful_stop()
        return self.await_graceful_stop(timeout=timeout)

    # ------------------------------------------------------------------
    # Test Gates (dispatch pause + per-job hold gate)
    # ------------------------------------------------------------------

    def pause_dispatch(self) -> None:
        with self._cond:
            self._dispatch_paused = True
        self.events.record("dispatch_paused")

    def release_dispatch(self) -> float:
        with self._cond:
            self._dispatch_paused = False
            now = time.monotonic()
            self._dispatch_released_mono = now
            self._last_wake_reason = "dispatch_released"
            self._cond.notify_all()
        self.events.record("dispatch_released", details={"queued": len(self._queue)})
        return now

    def create_gate(self, name: str) -> None:
        with self._gates_lock:
            self._gates[name] = (threading.Event(), threading.Event())

    def wait_for_gate_reached(self, name: str, timeout: float = 5.0) -> bool:
        with self._gates_lock:
            pair = self._gates.get(name)
        if pair is None:
            return False
        return pair[0].wait(timeout=timeout)

    def release_gate(self, name: str) -> bool:
        with self._gates_lock:
            pair = self._gates.get(name)
        if pair is None:
            return False
        pair[1].set()
        self.events.record("gate_released", details={"gate": name})
        return True

    def wait_until_idle(self, timeout: float = 30.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._cond:
            while len(self._queue) > 0 or self._running_count > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return True

    def wait_for_workers_blocked(self, timeout: float = 3.0) -> bool:
        """Wait until all active workers have entered Condition.wait()."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._cond:
                states = [w["state"] for w in self._worker_status.values()]
                if states and all(s == "idle_blocked" for s in states):
                    return True
            time.sleep(0.01)
        return False

    # ------------------------------------------------------------------
    # Job Submission & Validation
    # ------------------------------------------------------------------

    def _validate_job(
        self,
        job_type: str,
        params: Dict[str, Any],
        priority: int,
        resource_units: int,
    ) -> Optional[Tuple[str, str]]:
        if job_type not in JOB_TYPES:
            return ("invalid_type", f"Unsupported job type '{job_type}'. Valid types: {', '.join(JOB_TYPES)}")
        if not isinstance(params, dict):
            return ("invalid_params", "Job params must be a JSON object")
        if not isinstance(priority, int):
            return ("invalid_priority", "Priority must be an integer")
        if not isinstance(resource_units, int) or resource_units < 0:
            return ("invalid_resource_units", "resource_units must be an integer >= 0")

        if job_type == "wait":
            dur = params.get("duration_ms", 100)
            if not isinstance(dur, (int, float)) or dur < 0:
                return ("invalid_duration", f"Invalid wait duration_ms={dur}: must be >= 0")
        elif job_type == "cpu":
            inc = params.get("increments", 10000)
            if not isinstance(inc, int) or inc < 1 or inc > 5_000_000:
                return ("invalid_increments", f"Invalid increments={inc}: must be an integer between 1 and 5,000,000")
        elif job_type == "file_append":
            text = params.get("text", "OK")
            if not isinstance(text, str):
                return ("invalid_text", "file_append text must be a string")
        elif job_type == "file_io":
            cycles = params.get("cycles", 12)
            byte_count = params.get("bytes", 4096)
            if not isinstance(cycles, int) or cycles < 1 or cycles > 500:
                return ("invalid_cycles", f"Invalid cycles={cycles}: must be between 1 and 500")
            if not isinstance(byte_count, int) or byte_count < 1 or byte_count > 1024 * 1024:
                return ("invalid_bytes", f"Invalid bytes={byte_count}: must be between 1 and 1048576")
        elif job_type == "lock_pair":
            order = params.get("order", ["A", "B"])
            hold_ms = params.get("hold_ms", 50)
            if not isinstance(order, list) or len(order) < 2 or not all(isinstance(x, str) and x for x in order):
                return ("invalid_order", "lock_pair order must be a list of at least 2 lock names")
            if not isinstance(hold_ms, (int, float)) or hold_ms < 0:
                return ("invalid_hold_ms", "lock_pair hold_ms must be >= 0")
        elif job_type == "ipc_sum":
            a = params.get("a", 7)
            b = params.get("b", 5)
            fail_code = params.get("fail_exit_code", 0)
            if not isinstance(a, int) or not isinstance(b, int):
                return ("invalid_operands", "ipc_sum operands a and b must be integers")
            if not isinstance(fail_code, int) or fail_code < 0 or fail_code > 255:
                return ("invalid_fail_code", "fail_exit_code must be an integer between 0 and 255")

        return None

    def _record_rejection(
        self,
        job_type: str,
        params: Dict[str, Any],
        priority: int,
        code: str,
        reason: str,
        client_tag: Optional[str],
    ) -> RejectionRecord:
        self._rej_seq += 1
        rej = RejectionRecord(
            id=f"R{self._rej_seq:04d}",
            type=job_type,
            params=dict(params) if isinstance(params, dict) else {"raw": params},
            priority=priority if isinstance(priority, int) else 0,
            reason=reason,
            code=code,
            timestamp=utc_now_iso(),
            monotonic_ms=mono_ms(self.origin_mono),
            client_tag=client_tag,
        )
        self._rejections.append(rej)
        return rej

    def submit_job(
        self,
        job_type: str,
        params: Optional[Dict[str, Any]] = None,
        priority: int = 5,
        client_tag: Optional[str] = None,
        resource_units: int = 0,
    ) -> Tuple[bool, Dict[str, Any]]:
        """Validate and enqueue a job, or record a rejection without touching the queue."""
        params_dict: Dict[str, Any] = dict(params) if isinstance(params, dict) else ({} if params is None else params)  # type: ignore[assignment]

        validation_err = self._validate_job(job_type, params_dict, priority, resource_units)
        with self._cond:
            if validation_err is not None:
                code, reason = validation_err
                rej = self._record_rejection(job_type, params_dict, priority, code, reason, client_tag)
                self.events.record("job_rejected", details=rej.to_dict())
                return False, rej.to_dict()

            if self._stopping or self._stopped or not self._started:
                rej = self._record_rejection(
                    job_type,
                    params_dict,
                    priority,
                    "shutting_down",
                    "Service is shutting down or stopped; new submissions are rejected",
                    client_tag,
                )
                self.events.record("job_rejected", details=rej.to_dict())
                return False, rej.to_dict()

            if self.config.resource_budget > 0 and resource_units > self.config.resource_budget:
                rej = self._record_rejection(
                    job_type,
                    params_dict,
                    priority,
                    "budget_impossible",
                    (
                        f"Requested {resource_units} {self.config.budget_unit} exceeds total "
                        f"budget of {self.config.resource_budget} {self.config.budget_unit}"
                    ),
                    client_tag,
                )
                self.events.record("job_rejected", details=rej.to_dict())
                return False, rej.to_dict()

            if len(self._queue) >= self.config.queue_capacity:
                rej = self._record_rejection(
                    job_type,
                    params_dict,
                    priority,
                    "queue_full",
                    f"Waiting queue is full ({len(self._queue)}/{self.config.queue_capacity} waiting slots)",
                    client_tag,
                )
                self.events.record("job_rejected", details=rej.to_dict())
                return False, rej.to_dict()

            self._job_seq += 1
            now_mono = time.monotonic()
            job = JobRecord(
                id=f"J{self._job_seq:04d}",
                seq=self._job_seq,
                type=job_type,
                params=params_dict,
                priority=priority,
                client_tag=client_tag,
                resource_units=resource_units,
                state="Queued",
                submitted_iso=utc_now_iso(),
                submitted_mono=now_mono,
                submitted_ms=round((now_mono - self.origin_mono) * 1000.0, 3),
            )
            self._queue.append(job)
            self._jobs_by_id[job.id] = job
            self._jobs_order.append(job)
            if len(self._queue) > self._peak_waiting:
                self._peak_waiting = len(self._queue)

            self._last_wake_reason = f"job_submitted:{job.id}"
            self._cond.notify()

        self.events.record(
            "job_queued",
            job_id=job.id,
            details={
                "type": job.type,
                "priority": job.priority,
                "client_tag": job.client_tag,
                "resource_units": job.resource_units,
                "params": job.params,
                "waiting": len(self._queue),
            },
        )
        return True, job.to_dict()

    # ------------------------------------------------------------------
    # Dispatch & Worker Loop (blocking Condition.wait(), zero polling)
    # ------------------------------------------------------------------

    def _pop_next_runnable_locked(self) -> Optional[JobRecord]:
        if self._dispatch_paused or not self._queue:
            return None

        budget_limit = self.config.resource_budget
        available = (budget_limit - self._budget_used) if budget_limit > 0 else None

        candidates: List[Tuple[int, JobRecord]] = []
        for idx, job in enumerate(self._queue):
            if available is not None and job.resource_units > available:
                continue
            candidates.append((idx, job))

        if not candidates:
            return None

        if self.config.policy == "priority":
            # Lower priority number runs first; break ties by arrival sequence (FIFO)
            chosen_idx, chosen_job = min(candidates, key=lambda pair: (pair[1].priority, pair[1].seq))
        else:
            # FCFS: strictly earliest arrival sequence
            chosen_idx, chosen_job = min(candidates, key=lambda pair: pair[1].seq)

        return self._queue.pop(chosen_idx)

    def _worker_loop(self, worker_id: str) -> None:
        tid = threading.get_native_id()
        with self._cond:
            self._worker_status[worker_id]["tid"] = tid
            self._worker_status[worker_id]["state"] = "idle"

        while True:
            with self._cond:
                while True:
                    job = self._pop_next_runnable_locked()
                    if job is not None:
                        now_mono = time.monotonic()
                        job.state = "Running"
                        job.worker_id = worker_id
                        job.worker_tid = tid
                        job.started_iso = utc_now_iso()
                        job.started_mono = now_mono
                        job.started_ms = round((now_mono - self.origin_mono) * 1000.0, 3)
                        job.queue_wait_ms = round((now_mono - job.submitted_mono) * 1000.0, 3)

                        self._running_count += 1
                        if self._running_count > self._peak_running:
                            self._peak_running = self._running_count
                        self._running_jobs[job.id] = job

                        if self.config.resource_budget > 0 and job.resource_units > 0:
                            self._budget_used += job.resource_units
                            if self._budget_used > self._budget_peak:
                                self._budget_peak = self._budget_used
                            b_entry = {
                                "monotonic_ms": mono_ms(self.origin_mono),
                                "event": "allocate",
                                "job_id": job.id,
                                "delta": job.resource_units,
                                "used": self._budget_used,
                                "limit": self.config.resource_budget,
                                "unit": self.config.budget_unit,
                            }
                            self._budget_history.append(b_entry)

                        self._worker_status[worker_id]["state"] = "running"
                        self._worker_status[worker_id]["current_job_id"] = job.id
                        waiting_now = len(self._queue)
                        running_now = self._running_count
                        budget_used_now = self._budget_used
                        break

                    if self._stopping and len(self._queue) == 0:
                        self._worker_status[worker_id]["state"] = "stopped"
                        self._worker_status[worker_id]["current_job_id"] = None
                        self._cond.notify_all()
                        self.events.record("worker_exit", worker_id=worker_id, details={"tid": tid})
                        return

                    # True blocking wait on condition variable (NO timeout / NO polling loop)
                    self._worker_status[worker_id]["state"] = "idle_blocked"
                    self._worker_status[worker_id]["current_job_id"] = None
                    self._worker_status[worker_id]["wait_count"] += 1
                    wait_start = time.monotonic()
                    self.events.record(
                        "worker_wait_enter",
                        worker_id=worker_id,
                        details={
                            "tid": tid,
                            "mechanism": "threading.Condition.wait() (blocking, no timeout)",
                            "waiting_jobs": len(self._queue),
                            "budget_used": self._budget_used,
                        },
                    )
                    self._cond.wait()
                    idle_ms = round((time.monotonic() - wait_start) * 1000.0, 3)
                    self.events.record(
                        "worker_wakeup",
                        worker_id=worker_id,
                        details={
                            "tid": tid,
                            "idle_wait_ms": idle_ms,
                            "wake_reason": self._last_wake_reason,
                        },
                    )

            self.events.record(
                "job_dispatched",
                job_id=job.id,
                worker_id=worker_id,
                details={
                    "type": job.type,
                    "priority": job.priority,
                    "client_tag": job.client_tag,
                    "policy": self.config.policy,
                    "worker_tid": tid,
                    "queue_wait_ms": job.queue_wait_ms,
                    "waiting": waiting_now,
                    "running": running_now,
                    "resource_units": job.resource_units,
                    "budget_used": budget_used_now,
                },
            )

            # Execute outside the queue lock
            ok, result, err_msg = self._execute_job(job, worker_id)

            with self._cond:
                now_mono = time.monotonic()
                job.finished_iso = utc_now_iso()
                job.finished_mono = now_mono
                job.finished_ms = round((now_mono - self.origin_mono) * 1000.0, 3)
                job.exec_ms = round((now_mono - (job.started_mono or now_mono)) * 1000.0, 3)
                if ok:
                    job.state = "Completed"
                    job.result = result
                    self._worker_status[worker_id]["completed"] += 1
                else:
                    job.state = "Failed"
                    job.result = result
                    job.error = err_msg
                    self._worker_status[worker_id]["failed"] += 1

                if self.config.resource_budget > 0 and job.resource_units > 0:
                    self._budget_used -= job.resource_units
                    b_entry = {
                        "monotonic_ms": mono_ms(self.origin_mono),
                        "event": "release",
                        "job_id": job.id,
                        "delta": -job.resource_units,
                        "used": self._budget_used,
                        "limit": self.config.resource_budget,
                        "unit": self.config.budget_unit,
                    }
                    self._budget_history.append(b_entry)

                self._running_count -= 1
                self._running_jobs.pop(job.id, None)
                self._worker_status[worker_id]["state"] = "idle"
                self._worker_status[worker_id]["current_job_id"] = None
                self._last_wake_reason = f"job_finished:{job.id}"
                budget_after = self._budget_used
                waiting_after = len(self._queue)
                running_after = self._running_count
                self._cond.notify_all()

            self.events.record(
                "job_completed" if ok else "job_failed",
                job_id=job.id,
                worker_id=worker_id,
                details={
                    "state": job.state,
                    "exec_ms": job.exec_ms,
                    "result": result,
                    "error": err_msg,
                    "waiting": waiting_after,
                    "running": running_after,
                    "budget_used": budget_after,
                },
            )

    def _execute_job(self, job: JobRecord, worker_id: str) -> Tuple[bool, Any, Optional[str]]:
        try:
            hold_gate = job.params.get("hold_gate")
            if hold_gate:
                with self._gates_lock:
                    pair = self._gates.get(hold_gate)
                if pair is not None:
                    self.events.record("job_hold_enter", job_id=job.id, worker_id=worker_id, details={"gate": hold_gate})
                    pair[0].set()
                    pair[1].wait()
                    self.events.record("job_hold_release", job_id=job.id, worker_id=worker_id, details={"gate": hold_gate})

            if job.type == "wait":
                dur_ms = float(job.params.get("duration_ms", 100))
                if dur_ms > 0:
                    time.sleep(dur_ms / 1000.0)
                return True, {"slept_ms": dur_ms}, None

            if job.type == "cpu":
                increments = int(job.params.get("increments", 10000))
                after = self.counter.increment_many(increments)
                return (
                    True,
                    {
                        "increments": increments,
                        "counter_after": after,
                        "sync_primitive": SharedCounter.PRIMITIVE_NAME,
                    },
                    None,
                )

            if job.type == "file_append":
                text = str(job.params.get("text", "OK"))
                filename = str(job.params.get("filename", "records.jsonl"))
                rec = {"job_id": job.id, "text": text, "worker_id": worker_id}
                saved_name = self.files.append_jsonl(filename, rec)
                return (
                    True,
                    {
                        "filename": saved_name,
                        "record": rec,
                        "sync_primitive": ManagedFileStore.PRIMITIVE_NAME,
                    },
                    None,
                )

            if job.type == "file_io":
                cycles = int(job.params.get("cycles", 12))
                byte_count = int(job.params.get("bytes", 4096))
                res = self.files.run_sync_io_cycles(job.id, cycles, byte_count)
                return True, res, None

            if job.type == "lock_pair":
                order = list(job.params.get("order", ["A", "B"]))
                hold_ms = float(job.params.get("hold_ms", 50))
                res = self.locks.execute_ordered(order, hold_ms, job.id, worker_id, self.events)
                return True, res, None

            if job.type == "ipc_sum":
                return self._run_ipc_sum(job, worker_id)

            return False, None, f"Unknown job type: {job.type}"
        except Exception as exc:
            return False, None, f"{type(exc).__name__}: {exc}"

    def _run_ipc_sum(self, job: JobRecord, worker_id: str) -> Tuple[bool, Any, Optional[str]]:
        a = int(job.params.get("a", 7))
        b = int(job.params.get("b", 5))
        fail_code = int(job.params.get("fail_exit_code", 0))
        parent_pid = os.getpid()

        cmd = [sys.executable, str(HELPER_PATH)]
        if fail_code != 0:
            cmd.extend(["--fail-code", str(fail_code)])

        with self._ipc_lock:
            self._active_children += 1

        proc: Optional[subprocess.Popen] = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            child_pid = proc.pid
            self.events.record(
                "ipc_spawn",
                job_id=job.id,
                worker_id=worker_id,
                details={
                    "parent_pid": parent_pid,
                    "child_pid": child_pid,
                    "ipc_channel": "anonymous stdin/stdout pipes",
                    "payload": {"a": a, "b": b, "fail_exit_code": fail_code},
                },
            )
            stdout_data, stderr_data = proc.communicate(
                json.dumps({"a": a, "b": b, "fail_exit_code": fail_code}) + "\n",
                timeout=10.0,
            )
            exit_code = proc.returncode
            reaped = proc.poll() is not None

            if exit_code != 0:
                err_info = {
                    "parent_pid": parent_pid,
                    "child_pid": child_pid,
                    "ipc_channel": "anonymous stdin/stdout pipes",
                    "exit_code": exit_code,
                    "reaped": reaped,
                    "stderr": stderr_data.strip(),
                }
                self.events.record("ipc_exit", job_id=job.id, worker_id=worker_id, details=err_info)
                return False, err_info, f"Helper exited with code {exit_code}: {stderr_data.strip()}"

            parsed = json.loads(stdout_data.strip())
            reply_info = {
                "parent_pid": parent_pid,
                "child_pid": child_pid,
                "ipc_channel": "anonymous stdin/stdout pipes",
                "reply": parsed["sum"],
                "exit_code": exit_code,
                "reaped": reaped,
            }
            self.events.record("ipc_exit", job_id=job.id, worker_id=worker_id, details=reply_info)
            return True, reply_info, None
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
            with self._ipc_lock:
                self._active_children -= 1

    # ------------------------------------------------------------------
    # State Inspection
    # ------------------------------------------------------------------

    def get_state(self, event_limit: int = 120) -> Dict[str, Any]:
        with self._cond:
            waiting = [j.to_dict() for j in self._queue]
            running = [j.to_dict() for j in self._running_jobs.values()]
            history = [j.to_dict() for j in self._jobs_order[-200:]]
            rejections = [r.to_dict() for r in self._rejections[-100:]]
            workers = [dict(w) for w in self._worker_status.values()]
            stats = {
                "total_accepted": len(self._jobs_order),
                "waiting": len(self._queue),
                "running": self._running_count,
                "completed": sum(1 for j in self._jobs_order if j.state == "Completed"),
                "failed": sum(1 for j in self._jobs_order if j.state == "Failed"),
                "rejected": len(self._rejections),
                "peak_running": self._peak_running,
                "peak_waiting": self._peak_waiting,
                "shared_counter": self.counter.value,
                "open_files": self.files.open_file_count(),
                "active_children": self._active_children,
                "budget_used": self._budget_used,
                "budget_peak": self._budget_peak,
                "budget_limit": self.config.resource_budget,
                "budget_unit": self.config.budget_unit,
                "dispatch_paused": self._dispatch_paused,
                "stopping": self._stopping,
                "stopped": self._stopped,
                "started": self._started,
            }
            cfg = self.config.to_dict()

        return {
            "config": cfg,
            "stats": stats,
            "workers": workers,
            "waiting_queue": waiting,
            "running_jobs": running,
            "jobs": history,
            "rejections": rejections,
            "events": self.events.snapshot(limit=event_limit),
            "process": self.monitor.sample(phase="live", origin_mono=self.origin_mono),
        }

    def get_all_jobs(self) -> List[JobRecord]:
        with self._cond:
            return list(self._jobs_order)

    def get_all_rejections(self) -> List[RejectionRecord]:
        with self._cond:
            return list(self._rejections)

    def get_budget_history(self) -> List[Dict[str, Any]]:
        with self._cond:
            return list(self._budget_history)

    @property
    def peak_running(self) -> int:
        with self._cond:
            return self._peak_running

    @property
    def active_children(self) -> int:
        with self._ipc_lock:
            return self._active_children
