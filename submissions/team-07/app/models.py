"""Job schema, states, settings and rejection records.

Every accepted job gets a unique ID and a full lifecycle record. Rejections
are recorded separately with a reason. States: Queued -> Running ->
Completed/Failed.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


class JobType(str, Enum):
    WAIT = "WAIT"        # W(n): timed wait, sleeps n milliseconds
    CPU = "CPU"          # increments a shared counter n times (locked)
    FILE = "FILE"        # appends a JSON line to a shared file
    CHILD = "CHILD"      # runs the helper program over a pipe, reads its reply
    RESOURCE = "RESOURCE"  # acquires logical units from a budget
    MEMORY = "MEMORY"    # acquires MiB from a simulated memory budget
    LOCK = "LOCK"        # acquires resource locks A and B (deadlock demos)


class JobState(str, Enum):
    QUEUED = "Queued"
    RUNNING = "Running"
    COMPLETED = "Completed"
    FAILED = "Failed"


class Policy(str, Enum):
    FCFS = "FCFS"
    PRIORITY = "PRIORITY"


class RejectionReason(str, Enum):
    INVALID_PARAMS = "INVALID_PARAMS"
    QUEUE_FULL = "QUEUE_FULL"
    IMPOSSIBLE = "IMPOSSIBLE"
    SHUTTING_DOWN = "SHUTTING_DOWN"


@dataclass
class Job:
    id: str
    type: JobType
    params: dict
    priority: int
    arrival_seq: int
    submitted_at_wall: float
    submitted_at_mono: float
    state: JobState = JobState.QUEUED
    worker_id: Optional[str] = None
    started_at_mono: Optional[float] = None
    started_at_wall: Optional[float] = None
    finished_at_mono: Optional[float] = None
    finished_at_wall: Optional[float] = None
    result: Optional[Any] = None
    error: Optional[str] = None
    client_tag: Optional[str] = None
    child_pid: Optional[int] = None
    child_exit: Optional[int] = None
    resource_units: int = 0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["type"] = self.type.value
        d["state"] = self.state.value
        return d


@dataclass
class Rejection:
    id: str
    type: str
    params: dict
    priority: int
    submitted_at_wall: float
    submitted_at_mono: float
    reason: str
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Settings:
    worker_count: int = 1
    capacity: int = 20
    policy: Policy = Policy.FCFS

    def to_dict(self) -> dict:
        return {
            "worker_count": self.worker_count,
            "capacity": self.capacity,
            "policy": self.policy.value,
        }


class IdFactory:
    """Generates unique, human-readable job IDs (J001, J002, ...)."""

    def __init__(self, start: int = 0):
        self._n = start

    def next(self) -> str:
        self._n += 1
        return f"J{self._n:03d}"

    def reset(self, start: int = 0):
        self._n = start


class SeqFactory:
    def __init__(self, start: int = 0):
        self._n = start

    def next(self) -> int:
        self._n += 1
        return self._n - 1

    def reset(self, start: int = 0):
        self._n = start