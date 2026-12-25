"""Data models and serialization helpers for OS Workbench."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import time


JOB_STATES = ("Queued", "Running", "Completed", "Failed")
SCHEDULING_POLICIES = ("fcfs", "priority")
JOB_TYPES = ("wait", "cpu", "file_append", "file_io", "lock_pair", "ipc_sum")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def mono_ms(origin: float) -> float:
    return round((time.monotonic() - origin) * 1000.0, 3)


@dataclass
class PoolConfig:
    worker_count: int = 3
    queue_capacity: int = 20
    policy: str = "fcfs"
    resource_budget: int = 0  # 0 disables resource budget enforcement
    budget_unit: str = "units"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class JobRecord:
    id: str
    seq: int
    type: str
    params: Dict[str, Any]
    priority: int = 5
    client_tag: Optional[str] = None
    resource_units: int = 0
    state: str = "Queued"
    worker_id: Optional[str] = None
    worker_tid: Optional[int] = None
    submitted_iso: str = ""
    submitted_mono: float = 0.0
    submitted_ms: float = 0.0
    started_iso: Optional[str] = None
    started_mono: Optional[float] = None
    started_ms: Optional[float] = None
    finished_iso: Optional[str] = None
    finished_mono: Optional[float] = None
    finished_ms: Optional[float] = None
    queue_wait_ms: Optional[float] = None
    exec_ms: Optional[float] = None
    result: Any = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "seq": self.seq,
            "type": self.type,
            "params": self.params,
            "priority": self.priority,
            "client_tag": self.client_tag,
            "resource_units": self.resource_units,
            "state": self.state,
            "worker_id": self.worker_id,
            "worker_tid": self.worker_tid,
            "submitted_at": self.submitted_iso,
            "submitted_ms": self.submitted_ms,
            "started_at": self.started_iso,
            "started_ms": self.started_ms,
            "finished_at": self.finished_iso,
            "finished_ms": self.finished_ms,
            "queue_wait_ms": self.queue_wait_ms,
            "exec_ms": self.exec_ms,
            "result": self.result,
            "error": self.error,
        }


@dataclass
class RejectionRecord:
    id: str
    type: str
    params: Dict[str, Any]
    priority: int
    reason: str
    code: str
    timestamp: str
    monotonic_ms: float
    client_tag: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TraceEvent:
    seq: int
    timestamp: str
    monotonic_ms: float
    event: str
    job_id: Optional[str] = None
    worker_id: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TestCaseResult:
    test_id: str
    name: str
    category: str
    settings: Dict[str, Any]
    input_summary: str
    expected: str
    observed: str
    passed: bool
    duration_ms: float
    trace_ref: str
    timestamp: str
    metrics: Dict[str, Any] = field(default_factory=dict)
    raw_runs: List[Dict[str, Any]] = field(default_factory=list)
    summary_rows: List[Dict[str, Any]] = field(default_factory=list)
    trace_excerpt: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
