"""Joins the engine, the Test Center and the process monitor for the web layer.

A test run owns the engine. While it is active, every other change is refused,
so nobody can disturb a measurement.
"""
import threading
from collections import deque

from ..engine import JOB_TYPES, Busy, Config, Engine, Invalid
from ..testcenter.runner import Busy as TestsBusy
from ..testcenter.runner import TestCenter
from ..testcenter.sampling import ProcessSampler

MAX_WORKERS, MAX_CAPACITY = 8, 100


class Conflict(RuntimeError):
    pass


class Workbench:
    def __init__(self, data_dir):
        self.engine = Engine(data_dir)
        self.tests = TestCenter(self.engine, data_dir)
        self._lock = threading.Lock()  # taken before any engine lock
        self.samples = deque(maxlen=60)
        self._sampler = ProcessSampler(1.0, self._on_sample)
        self._sampler.start()

    def _on_sample(self, sample):
        self.samples.append(sample)
        self.engine.bus.publish("sample", run=self.engine.run, data=sample, store=False)

    def _exclusive(self):
        if self.tests.active:
            raise Conflict(f"{self.tests.current or 'A test'} is running. Wait for the tests to finish")

    def submit(self, body):
        count = body.pop("count", 1)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 100:
            raise Invalid("count must be a whole number from 1 to 100")
        allowed = {"type", "params", "priority", "units", "memory_mib", "tag", "hold"}
        if set(body) - allowed:
            raise Invalid(f"unknown field: {', '.join(sorted(set(body) - allowed))}")
        kind, params = body.pop("type", None), body.pop("params", None)
        with self._lock:
            self._exclusive()
            out = {"accepted": [], "rejected": []}
            for _ in range(count):
                status, rec = self.engine.submit(kind, params, **body)
                out[status].append(rec.id if status == "accepted" else rec)
            return out

    def configure(self, body):
        if set(body) - {"workers", "capacity", "policy", "units", "memory_mib"}:
            raise Invalid("unknown setting")
        with self._lock:
            self._exclusive()
            cfg = self.engine.with_config(**body)
            if cfg.workers > MAX_WORKERS or cfg.capacity > MAX_CAPACITY:
                raise Invalid(f"Use at most {MAX_WORKERS} workers and {MAX_CAPACITY} waiting slots")
            self._start(cfg)

    def reset(self):
        with self._lock:
            self._exclusive()
            self._start(Config())

    def restart(self):
        with self._lock:
            self._exclusive()
            self._start(self.engine.config)

    def _start(self, cfg):
        try:
            self.engine.start_run(cfg)
        except Busy as exc:
            raise Conflict(f"{exc}. Wait for them or press Release") from exc

    def hold(self):
        with self._lock:
            self._exclusive()
            self.engine.hold_dispatch()

    def release(self, job=None):
        with self._lock:
            self._exclusive()
            if job:
                if not self.engine.release_jobs(str(job)):
                    raise Conflict(f"{job} is not held")
            else:
                self.engine.release_all()

    def stop(self):
        with self._lock:
            self._exclusive()
            if not self.engine.request_stop():
                raise Conflict("The pool is already stopping or stopped")

    def run_tests(self, ids):
        if ids == "all":
            ids = list(self.tests.published)
        if not isinstance(ids, list) or not ids or any(i not in self.tests.cases for i in ids if isinstance(i, str)) \
                or not all(isinstance(i, str) for i in ids):
            raise Invalid("ids must be 'all' or a list such as [\"T01\"]")
        with self._lock:
            try:
                self.tests.start(ids)
            except TestsBusy as exc:
                raise Conflict(str(exc)) from exc
        return ids

    def attach(self):
        sub, snap = self.engine.attach()
        return sub, self._with_extras(snap)

    def state(self):
        return self._with_extras(self.engine.snapshot())

    def _with_extras(self, snap):
        snap.update(log=self.engine.bus.tail(200, run=snap["run"]), samples=list(self.samples), tests=self.tests.status(), job_types=JOB_TYPES)
        return snap

    def shutdown(self, timeout=30):
        """Drain accepted jobs, join workers, close files, disconnect browsers."""
        self.tests.pending.clear()
        self.engine.release_all()
        self.engine.request_stop()
        clean = self.engine.wait_stopped(timeout)
        self._sampler.stop()
        self.engine.bus.close_all()
        return clean
