"""Owns the current run and remembers earlier ones."""
from __future__ import annotations

import shutil
import tempfile
import threading
from collections import OrderedDict
from dataclasses import asdict
from pathlib import Path

from .engine import Engine, Settings
from .trace import Hub, Trace

KEEP_RUNS = 150


class Busy(Exception):
    """The action has to wait until current work is finished."""


class Workbench:
    def __init__(self, runtime_dir):
        self.runtime = Path(runtime_dir)
        (self.runtime / "runs").mkdir(parents=True, exist_ok=True)
        self._session = Path(tempfile.mkdtemp(prefix="session-", dir=self.runtime / "runs"))
        self.hub = Hub()
        self.lock = threading.RLock()
        self.engine = None
        self.settings = Settings()
        self.runs = OrderedDict()      # run_id -> {"meta": ..., "trace": Trace}
        self.run_number = 0
        self._owner = None             # "Test Center" or "E26 lab" while one of them has control

    # --- runs ---------------------------------------------------------------

    def _register(self, label, test_id, settings):
        self.run_number += 1
        run_id = f"{label}-{self.run_number:04d}"
        meta = {"run_id": run_id, "label": label, "test_id": test_id, "settings": settings}
        self.hub.begin_run(meta)
        return run_id, meta

    def _remember(self, meta, trace):
        meta["started_utc"] = trace.started_utc
        self.runs[meta["run_id"]] = {"meta": meta, "trace": trace}
        while len(self.runs) > KEEP_RUNS:
            self.runs.popitem(last=False)

    def new_run(self, settings, label="LIVE", test_id=None):
        """Finish the current engine and start a fresh one."""
        with self.lock:
            self.close_engine()
            run_id, meta = self._register(label, test_id, asdict(settings))
            self.engine = Engine(run_id, settings, self._session / run_id, test_id, self.hub)
            self._remember(meta, self.engine.trace)
            return self.engine

    def new_experiment(self, label, test_id):
        """A run without an engine, for the isolated experiments."""
        with self.lock:
            self.close_engine()
            run_id, meta = self._register(label, test_id, None)
            trace = Trace(run_id, test_id, self.hub)
            self._remember(meta, trace)
            return trace

    def configure(self, changes):
        """Apply new settings. Only possible while no job is unfinished."""
        with self.lock:
            self.require_free()
            settings = self.settings.changed(changes)
            if self.engine and self.engine.has_unfinished():
                raise Busy("settings can only change when no job is waiting or running")
            self.settings = settings
            return self.new_run(settings)

    def close_engine(self, timeout=None):
        """Finish accepted jobs and stop. Only a timeout can give up on them."""
        with self.lock:
            if self.engine:
                self.engine.close(timeout)
                self.engine = None

    # --- one user at a time -------------------------------------------------

    def claim(self, owner):
        with self.lock:
            self.require_free()
            if self.engine and self.engine.has_unfinished():
                raise Busy("finish the live jobs first")
            self._owner = owner

    def give_back(self):
        with self.lock:
            self._owner = None

    def require_free(self):
        if self._owner:
            raise Busy(f"the {self._owner} is running")

    @property
    def owner(self):
        return self._owner

    def shutdown(self):
        self.close_engine()
        shutil.rmtree(self._session, ignore_errors=True)
