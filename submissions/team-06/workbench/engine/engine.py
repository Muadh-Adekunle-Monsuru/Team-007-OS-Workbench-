"""The engine: bounded queue, worker threads, budgets, gates and graceful stop.

It knows nothing about Flask or the dashboard. All shared state is protected by
one engine lock. Three conditions share that lock:

    _work     idle workers wait here until there is something to do
    _gate     running jobs held by a test gate wait here
    _changed  callers wait here for a state change (used by tests and stop)
"""
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .clock import now_ms
from .events import EventBus
from .jobs import COMPLETED, FAILED, HANDLERS, QUEUED, RUNNING, Invalid, Job, JobContext, JobError, integer
from .resources import Budget, RunResources
from .scheduler import POLICIES, BoundedQueue

ACTIVE, DRAINING, STOPPED = "Active", "Draining", "Stopped"


class Busy(RuntimeError):
    """Settings can change only when no job is unfinished."""


@dataclass(frozen=True)
class Config:
    workers: int = 3
    capacity: int = 20
    policy: str = "fcfs"
    units: int = 4
    memory_mib: int = 8

    def checked(self):
        integer(self.workers, "workers", 1, 16)
        integer(self.capacity, "queue capacity", 1, 1000)
        integer(self.units, "unit budget", 1, 1000)
        integer(self.memory_mib, "memory budget (MiB)", 1, 65536)
        if self.policy not in POLICIES:
            raise Invalid("policy must be 'fcfs' or 'priority'")
        return self


class Worker:
    def __init__(self, name):
        self.name = name
        self.state = "Starting"
        self.job = None
        self.thread = None
        self.waits = 0    # times it entered Condition.wait()
        self.wakeups = 0  # times it returned from Condition.wait()

    def view(self):
        return {"id": self.name, "state": self.state, "job": self.job}


class Engine:
    def __init__(self, data_dir, config=None, bus=None):
        self.data_dir = Path(data_dir)
        self.bus = bus or EventBus()
        self._lock = threading.Lock()
        self._work = threading.Condition(self._lock)
        self._gate = threading.Condition(self._lock)
        self._changed = threading.Condition(self._lock)
        self._lifecycle = threading.Lock()  # serialises start and stop; taken before the engine lock
        self._handlers = dict(HANDLERS)
        self._state = STOPPED
        self._stopper = None
        self._run = 0
        self._next_id = 0
        self._next_rejection = 0
        self._workers = []
        self._shared = None
        self._clear(config or Config())
        self.start_run()

    # ------------------------------------------------------------ life cycle

    def _clear(self, config):
        self.config = config.checked()
        self._queue = BoundedQueue(config.capacity, config.policy)
        self._jobs = {}
        self._rejections = []
        self._units = Budget("unit", config.units)
        self._memory = Budget("memory", config.memory_mib)
        self._running = self._peak_running = self._unfinished = 0
        self._held = False
        self._released_at = None

    def start_run(self, config=None, label=""):
        """Begin a clean run: fresh pool, queue, counters and result files."""
        config = (config or self.config).checked()
        with self._lock:
            if self._unfinished:
                raise Busy(f"{self._unfinished} job(s) are unfinished")
            stopper = self._stopper
        if stopper:
            stopper.join()  # let a graceful stop finish before the pool restarts
        with self._lifecycle:
            with self._lock:
                if self._unfinished:
                    raise Busy(f"{self._unfinished} job(s) are unfinished")
                self._state = DRAINING
                self._work.notify_all()
            self._join_workers()
            if self._shared:
                self._shared.close()
            shared = RunResources(self.data_dir / "run")
            with self._lock:
                self._run += 1
                self._shared = shared
                self._clear(config)
                self._workers = [Worker(f"W{i + 1}") for i in range(config.workers)]
                self._state = ACTIVE
                self._emit("run_started", data={"config": asdict(config), "label": label})
                for w in self._workers:
                    w.thread = threading.Thread(target=self._worker_loop, args=(w, shared), name=w.name, daemon=True)
                    w.thread.start()
            return self._run

    def _join_workers(self):
        for w in self._workers:
            if w.thread:
                w.thread.join()

    def request_stop(self):
        """Refuse new jobs now, drain accepted jobs, then join workers and close files."""
        with self._lock:
            if self._state != ACTIVE:
                return False
            self._state = DRAINING
            self._emit("stop_requested", data={"waiting": len(self._queue), "running": self._running})
            self._work.notify_all()
            self._stopper = threading.Thread(target=self._finish_stop, name="stopper", daemon=True)
            self._stopper.start()
            return True

    def _finish_stop(self):
        with self._lifecycle:
            self._join_workers()
            self._shared.close()
            with self._lock:
                self._state = STOPPED
                self._emit("engine_stopped", data={
                    "waiting": len(self._queue), "running": self._running,
                    "workers_joined": sum(not w.thread.is_alive() for w in self._workers),
                    "files_closed": self._shared.results.closed})
                self._changed.notify_all()

    # ------------------------------------------------------------ submission

    def submit(self, type_, params=None, *, priority=5, units=0, memory_mib=0, tag=None, hold=False):
        """Accept a job or record a rejection. Returns ("accepted", job) or ("rejected", record)."""
        params = {} if params is None else params
        try:
            if not isinstance(type_, str) or type_ not in self._handlers:
                raise Invalid(f"unknown job type {type_!r}")
            if not isinstance(params, dict):
                raise Invalid("params must be an object")
            clean = self._handlers[type_][0](params)
            integer(priority, "priority", 0, 99)
            integer(units, "units", 0, 10**6)
            integer(memory_mib, "memory (MiB)", 0, 10**6)
            if tag is not None and (not isinstance(tag, str) or len(tag) > 40):
                raise Invalid("tag must be text of at most 40 characters")
            if not isinstance(hold, bool):
                raise Invalid("hold must be true or false")
        except Invalid as exc:
            with self._lock:
                reason = str(exc)
                return self._reject("invalid_input", reason[0].upper() + reason[1:], type_, params, tag)
        with self._lock:
            if self._state != ACTIVE:
                why = "graceful stop in progress" if self._state == DRAINING else "the worker pool is stopped"
                return self._reject("stopping", f"Not accepting jobs: {why}", type_, clean, tag)
            for budget, amount, unit in ((self._units, units, "units"), (self._memory, memory_mib, "MiB")):
                if amount > budget.limit:
                    return self._reject("impossible", f"Needs {amount} {unit} but the whole budget is {budget.limit} {unit}",
                                        type_, clean, tag)
            if self._queue.full:
                return self._reject("queue_full", f"Queue full: {self._queue.capacity} of {self._queue.capacity} waiting slots used",
                                    type_, clean, tag)
            self._next_id += 1
            job = Job(id=f"J{self._next_id:04d}", type=type_, params=clean, priority=priority, arrival=self._next_id,
                      units=units, memory_mib=memory_mib, tag=tag, held=hold, submitted=now_ms())
            self._jobs[job.id] = job
            self._unfinished += 1
            self._queue.push(job)
            self._job_event("job_queued", job, {"priority": priority, "waiting": len(self._queue)})
            self._work.notify()
            self._changed.notify_all()
            return "accepted", job

    def _reject(self, code, reason, type_, params, tag):
        self._next_rejection += 1
        record = {"id": f"R{self._next_rejection:04d}", "code": code, "reason": reason, "type": str(type_)[:40],
                  "params": params if isinstance(params, dict) else str(params)[:200], "tag": tag if isinstance(tag, str) else None,
                  "t": now_ms()}
        self._rejections.append(record)
        self._emit("job_rejected", data={k: record[k] for k in ("id", "code", "reason", "type", "tag")}, extra={"rejection": record})
        self._changed.notify_all()
        return "rejected", record

    # ----------------------------------------------------------------- gates

    def hold_dispatch(self):
        with self._lock:
            if not self._held:
                self._held = True
                self._emit("dispatch_held")

    def release_dispatch(self):
        """Open the dispatch gate. Returns the monotonic release time in ms."""
        with self._lock:
            return self._release_dispatch()

    def _release_dispatch(self):
        if self._held:
            self._held = False
            self._released_at = now_ms()
            self._emit("dispatch_released", data={"waiting": len(self._queue)})
            self._work.notify_all()
        return self._released_at

    def release_jobs(self, *ids):
        """Release the named held jobs, or every held job when none is named."""
        with self._lock:
            return self._release_jobs(ids)

    def _release_jobs(self, ids=()):
        released = []
        for job in [self._jobs[i] for i in ids if i in self._jobs] if ids else list(self._jobs.values()):
            if job.held:
                job.held = False
                released.append(job.id)
                self._job_event("job_released", job)
        self._gate.notify_all()
        return released

    def release_all(self):
        with self._lock:
            self._release_jobs()
            self._release_dispatch()

    # --------------------------------------------------------------- workers

    def _blocked_reason(self, job):
        for budget, amount, unit in ((self._units, job.units, "units"), (self._memory, job.memory_mib, "MiB")):
            if not budget.fits(amount):
                return f"needs {amount} {unit}, {budget.limit - budget.used} free"
        return None

    def _can_dispatch(self):
        head = self._queue.peek()
        return head is not None and not self._held and self._blocked_reason(head) is None

    def _next_job(self, me):
        """Block until a job is dispatched to this worker, or return None to exit."""
        with self._lock:
            while True:
                if self._can_dispatch():
                    return self._dispatch(me)
                head = self._queue.peek()
                if head is None and self._state == DRAINING:
                    return None
                if head is not None and not self._held and head.blocked is None:
                    # The chosen job stays first in line until its resources are free.
                    head.blocked = self._blocked_reason(head)
                    self._job_event("job_blocked", head, {"reason": head.blocked})
                    self._changed.notify_all()
                me.state = "Idle"
                me.waits += 1
                self._emit("worker_waiting", worker=me, data={"call": "Condition.wait()"})
                self._work.wait()
                me.wakeups += 1
                self._emit("worker_woken", worker=me)

    def _dispatch(self, me):
        job = self._queue.pop()
        job.state, job.worker, job.started, job.blocked = RUNNING, me.name, now_ms(), None
        self._units.reserve(job.units)
        self._memory.reserve(job.memory_mib)
        self._running += 1
        self._peak_running = max(self._peak_running, self._running)
        me.state, me.job = "Running", job.id
        self._job_event("job_started", job, {"priority": job.priority, "running": self._running}, worker=me)
        if self._can_dispatch():
            self._work.notify()       # another waiting job can start: wake one more worker
        elif self._state == DRAINING and not len(self._queue):
            self._work.notify_all()   # nothing left to wait for: let idle workers exit
        self._changed.notify_all()
        return job

    def _worker_loop(self, me, shared):
        while (job := self._next_job(me)) is not None:
            self._execute(me, job, shared)
        with self._lock:
            me.state = "Stopped"
            self._emit("worker_exited", worker=me)
            self._changed.notify_all()

    def _execute(self, me, job, shared):
        with self._lock:
            if job.held:
                self._job_event("job_held", job, worker=me)
                self._changed.notify_all()
                while job.held:
                    self._gate.wait()
        result = error = None
        try:
            result = self._handlers[job.type][1](JobContext(self, job, shared), job.params)
        except JobError as exc:
            error, result = str(exc), exc.detail
        except Exception as exc:  # a broken job must never kill its worker
            error = f"{type(exc).__name__}: {exc}"
        with self._lock:
            job.finished = now_ms()
            job.result, job.error = result, error
            job.state = FAILED if error else COMPLETED
            self._units.release(job.units)
            self._memory.release(job.memory_mib)
            self._running -= 1
            self._unfinished -= 1
            me.state, me.job = "Idle", None
            self._job_event("job_failed" if error else "job_completed", job,
                            {"error": error} if error else {"run_ms": round(job.finished - job.started, 3)}, worker=me)
            self._changed.notify_all()

    # ---------------------------------------------------------------- events

    def _emit(self, type_, job=None, worker=None, data=None, extra=None):
        view = {"waiting": len(self._queue), "running": self._running, "peak": self._peak_running,
                "units": self._units.view(), "memory": self._memory.view(), "state": self._state, "held": self._held}
        if job:
            view["job"] = job.view()
        if worker:
            view["worker"] = worker.view()
        if extra:
            view.update(extra)
        return self.bus.publish(type_, run=self._run, job=job.id if job else None,
                                worker=worker.name if worker else (job.worker if job else None), data=data, view=view)

    def _job_event(self, type_, job, data=None, worker=None):
        event = self._emit(type_, job, worker, data)
        job.history.append({"t": event["t"], "type": type_, "data": event["data"]})

    def note(self, job, type_, data):
        """Trace note written by a running job (locks, child process)."""
        with self._lock:
            self._job_event(type_, job, data)
            if type_.startswith("lock_"):
                job.locks.append({"t": now_ms(), "event": type_[5:], "lock": data["lock"]})

    # ------------------------------------------------------- reading/waiting

    def wait_for(self, predicate, timeout):
        """Block until predicate() is true. It is called with the engine lock held."""
        with self._lock:
            return self._changed.wait_for(predicate, timeout)

    def wait_idle(self, timeout):
        return self.wait_for(lambda: self._unfinished == 0, timeout)

    def wait_stopped(self, timeout):
        return self.wait_for(lambda: self._state == STOPPED, timeout)

    @property
    def state(self):
        with self._lock:
            return self._state

    @property
    def unfinished(self):
        with self._lock:
            return self._unfinished

    @property
    def run(self):
        with self._lock:
            return self._run

    @property
    def shared(self):
        return self._shared

    def job(self, job_id, full=True):
        with self._lock:
            job = self._jobs.get(job_id)
            return job.view(full) if job else None

    def _snapshot(self):
        return {"seq": self.bus.seq, "now": now_ms(), "run": self._run, "state": self._state, "held": self._held,
                "config": asdict(self.config), "waiting": len(self._queue), "running": self._running,
                "peak": self._peak_running, "queue": self._queue.ids(), "units": self._units.view(),
                "memory": self._memory.view(), "workers": [w.view() for w in self._workers],
                "jobs": [j.view() for j in self._jobs.values()], "rejections": list(self._rejections)}

    def snapshot(self):
        with self._lock:
            return self._snapshot()

    def attach(self):
        """Subscribe and take a snapshot atomically, so a client misses nothing."""
        with self._lock:
            sub = self.bus.subscribe()
            return sub, self._snapshot()

    def worker_info(self):
        with self._lock:
            return [{**w.view(), "ident": w.thread.ident, "alive": w.thread.is_alive(), "waits": w.waits, "wakeups": w.wakeups}
                    for w in self._workers]

    def with_config(self, **changes):
        return replace(self.config, **changes).checked()

    @contextmanager
    def experiment(self, handlers):
        """Temporarily allow experiment-only job types. Never used by the public API."""
        with self._lock:
            self._handlers = {**HANDLERS, **handlers}
        try:
            yield
        finally:
            with self._lock:
                self._handlers = dict(HANDLERS)
