"""Shared job data model.

Owner: NUCLEO (all changes go through this role; every module uses it).
Responsibility: define job states, the job record and the rejection record.
Tests served: T01-T25 (all tests read these records).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum

# One monotonic, high-resolution clock for every timestamp in the system.
clock = time.perf_counter


class JobState(Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class Job:
    """One accepted job. Lower priority numbers run first; seq breaks ties."""

    id: str
    type: str
    params: dict
    priority: int
    seq: int
    client_tag: str | None
    state: JobState
    worker_id: int | None
    submitted_at: float
    started_at: float | None
    finished_at: float | None
    result: object | None
    error: str | None


@dataclass
class Rejection:
    """One refused submission. Rejections never receive a job ID."""

    reason: str
    submitted_at: float
    client_tag: str | None
