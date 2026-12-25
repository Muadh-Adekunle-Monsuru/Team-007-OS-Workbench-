"""One run of the system: scheduler, resources, event log and data folder.

Owner: NUCLEO.
Responsibility: connect the modules, so that the server, the Test Center and the
benchmark all create a clean run in the same way.
Tests served: T01-T25.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from .eventlog import EventLog
from .jobs import JobContext
from .resources import OrderedLocks, SharedCounter, UnitBudget
from .scheduler import Scheduler


class Platform:
    def __init__(self, label: str, trace: Path, workers: int = 1, capacity: int = 20,
                 policy: str = "fcfs", budget: int = 4):
        self.label, self.trace = label, trace
        trace.parent.mkdir(parents=True, exist_ok=True)
        self.data_dir = Path(tempfile.mkdtemp(prefix="os-workbench-"))
        self.log = EventLog(str(trace))
        self.log.append("run_started", run=label, workers=workers, capacity=capacity,
                        policy=policy, budget=budget)
        self.ctx = JobContext(SharedCounter(), str(self.data_dir), UnitBudget(budget, self.log),
                              OrderedLocks(["A", "B"], self.log), self.log)
        self.scheduler = Scheduler(workers, capacity, policy, self.log, self.ctx)
        self.scheduler.start()

    def close(self) -> None:
        """Release held jobs, drain the queue, join workers and delete the data."""
        self.ctx.gates.open_all()
        self.scheduler.graceful_stop()
        shutil.rmtree(self.data_dir, ignore_errors=True)
