"""The scheduler: a bounded queue and a pool of worker threads.

One lock protects all shared scheduling state (queue, running set, budget,
counters). Two condition variables use that lock:
  work     workers sleep here while there is nothing they may run
  changed  tests and shutdown sleep here until a state they wait for is reached
"""
import itertools
import shutil
import threading
import time

from . import jobs
from .trace import now_ms

QUEUED, RUNNING, COMPLETED, FAILED = "Queued", "Running", "Completed", "Failed"


class Rejected(Exception):
    """The job was not accepted. It never gets an ID and never enters the queue."""


class Job:
    def __init__(self, job_id, seq, type_, params, priority, units, tag, hold):
        self.id, self.seq, self.type, self.params = job_id, seq, type_, params
        self.priority, self.units, self.tag = priority, units, tag
        self.state = QUEUED
        self.worker = None
        self.submitted = now_ms()
        self.started = self.finished = None
        self.result = self.error = None
        self.gate = threading.Event() if hold else None  # test gate for "hold this job"
        self.waiting_for_budget = False

    @property
    def held(self):
        return self.gate is not None and not self.gate.is_set()

    def as_dict(self):
        ms = lambda v: None if v is None else round(v, 3)
        return {"id": self.id, "type": self.type, "params": self.params, "priority": self.priority,
                "units": self.units, "tag": self.tag, "state": self.state, "worker": self.worker,
                "held": self.held, "waiting_for_budget": self.waiting_for_budget,
                "submitted_ms": ms(self.submitted), "started_ms": ms(self.started),
                "finished_ms": ms(self.finished), "result": self.result, "error": self.error}


class Engine:
    def __init__(self, trace, run, workdir, workers=1, capacity=20, policy="FCFS",
                 budget=None, unit="units", ids=None, prefix="J", experimental=False,
                 hold_dispatch=False):
        if policy not in ("FCFS", "PRIORITY"):
            raise ValueError("policy must be FCFS or PRIORITY")
        if not 1 <= workers <= 64 or not 1 <= capacity <= 10000:
            raise ValueError("workers must be 1..64 and capacity 1..10000")
        if budget is not None and budget <= 0:
            raise ValueError("budget must be positive")
        self.trace, self.run, self.workdir = trace, run, workdir
        self.n_workers, self.capacity, self.policy = workers, capacity, policy
        self.budget, self.unit, self.experimental = budget, unit, experimental
        self.prefix, self._ids, self._seq = prefix, ids or itertools.count(1), itertools.count(1)

        self.lock = threading.RLock()
        self.work = threading.Condition(self.lock)
        self.changed = threading.Condition(self.lock)
        self.queue, self.running = [], {}
        self.history, self.rejections = [], []
        self.used = self.peak_used = self.min_used = 0
        self.peak_running = 0
        self.dispatch_held = hold_dispatch
        self.stopping = self.stopped = False

        # Resources shared by the jobs themselves.
        self.counter = 0
        self.counter_lock = threading.Lock()
        self.file_lock = threading.Lock()
        self.resources = {"A": threading.Lock(), "B": threading.Lock()}
        self.barrier = threading.Barrier(2)  # used by the T19 and T20 experiments only
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True)
        self.records_path = workdir / "records.jsonl"
        self.records = open(self.records_path, "a", encoding="utf-8", newline="\n")

        self._emit("ENGINE_START", workers=workers, capacity=capacity, policy=policy,
                   budget=budget, dispatch_held=hold_dispatch)
        self.worker_state = {f"W{i}": {"state": "starting", "job": None, "tid": None}
                             for i in range(1, workers + 1)}
        self.threads = [threading.Thread(target=self._worker, args=(name,), name=name, daemon=True)
                        for name in self.worker_state]
        for t in self.threads:
            t.start()

    def _emit(self, kind, job=None, worker=None, **detail):
        return self.trace.emit(kind, self.run, job, worker, **detail)

    # ---- submission -----------------------------------------------------

    def submit(self, type_, params=None, priority=5, units=0, tag=None, hold=False):
        """Accept a job and return it, or raise Rejected with the reason."""
        with self.lock:
            try:
                if self.stopping:
                    raise Rejected("service is shutting down")
                try:
                    params = jobs.validate(type_, params or {}, self.experimental)
                    priority = jobs.integer("priority", priority, 0, 99)
                    units = jobs.integer("units", units, 0, 10 ** 6)
                except ValueError as e:
                    raise Rejected(f"invalid job: {e}") from None
                if self.budget is not None and units > self.budget:
                    raise Rejected(f"impossible request: needs {units} {self.unit}, "
                                   f"budget is {self.budget}")
                if len(self.queue) >= self.capacity:
                    raise Rejected(f"queue full: capacity {self.capacity}")
            except Rejected as e:
                self.rejections.append({"t_ms": round(now_ms(), 3), "type": type_,
                                        "params": params, "tag": tag, "reason": str(e)})
                self._emit("JOB_REJECTED", type=type_, params=params, tag=tag, reason=str(e))
                self.changed.notify_all()
                raise
            job = Job(f"{self.prefix}{next(self._ids)}", next(self._seq),
                      type_, params, priority, units, tag, hold)
            self.queue.append(job)
            self._emit("JOB_QUEUED", job.id, type=type_, params=params, priority=priority,
                       units=units, tag=tag, waiting=len(self.queue))
            self.work.notify_all()
            self.changed.notify_all()
            return job

    # ---- dispatch -------------------------------------------------------

    def _order(self):
        """Waiting jobs in the order they will be dispatched."""
        if self.policy == "PRIORITY":
            return sorted(self.queue, key=lambda j: (j.priority, j.seq))
        return sorted(self.queue, key=lambda j: j.seq)

    def _pick(self):
        """Next job a worker may start now, or None. Caller holds the lock.

        If the first job does not fit in the free budget, nobody overtakes it.
        This keeps the dispatch order exact and prevents starvation.
        """
        if self.dispatch_held or not self.queue:
            return None
        job = self._order()[0]
        if self.budget is not None and self.used + job.units > self.budget:
            if not job.waiting_for_budget:
                job.waiting_for_budget = True
                self._emit("BUDGET_WAIT", job.id, needs=job.units,
                           free=self.budget - self.used, unit=self.unit)
                self.changed.notify_all()
            return None
        return job

    def _worker(self, name):
        me = self.worker_state[name]
        me["tid"] = threading.get_native_id()
        while True:
            with self.lock:
                job = self._pick()
                if job is None and not (self.stopping and not self.queue):
                    me["state"] = "idle"
                    self._emit("WORKER_BLOCK", worker=name, tid=me["tid"],
                               reason="dispatch held" if self.dispatch_held else
                               "budget" if self.queue else "queue empty")
                    cpu, since, wakeups = time.thread_time(), now_ms(), 0
                    while job is None and not (self.stopping and not self.queue):
                        self.work.wait()  # releases the lock and sleeps, no polling
                        wakeups += 1
                        job = self._pick()
                    self._emit("WORKER_WAKE", worker=name, wakeups=wakeups,
                               slept_ms=round(now_ms() - since, 1),
                               cpu_ms=round((time.thread_time() - cpu) * 1000, 3))
                if job is None:
                    me["state"] = "exited"
                    self._emit("WORKER_EXIT", worker=name)
                    self.changed.notify_all()
                    return
                self._start(job, name)
            self._execute(job, name)

    def _start(self, job, name):
        self.queue.remove(job)
        job.waiting_for_budget = False
        self.running[job.id] = job
        self.used += job.units
        self.peak_used = max(self.peak_used, self.used)
        self.peak_running = max(self.peak_running, len(self.running))
        job.state, job.worker, job.started = RUNNING, name, now_ms()
        self.worker_state[name].update(state="running", job=job.id)
        self._emit("JOB_RUNNING", job.id, name, priority=job.priority,
                   waited_ms=round(job.started - job.submitted, 1),
                   running=len(self.running), waiting=[j.id for j in self._order()],
                   used=self.used)
        self.changed.notify_all()

    def _execute(self, job, name):
        try:
            if job.gate is not None:
                self._emit("JOB_HELD", job.id, name)
                job.gate.wait()
                self._emit("JOB_RELEASED", job.id, name)
            result, error = jobs.HANDLERS[job.type](self, job), None
        except jobs.JobError as e:
            result, error = e.data, str(e)
        except Exception as e:  # a broken job must never kill its worker
            result, error = None, f"{type(e).__name__}: {e}"
        with self.lock:
            job.finished, job.result, job.error = now_ms(), result, error
            job.state = FAILED if error else COMPLETED
            del self.running[job.id]
            self.used -= job.units
            self.min_used = min(self.min_used, self.used)
            self.history.append(job)
            self.worker_state[name].update(state="idle", job=None)
            self._emit("JOB_FAILED" if error else "JOB_COMPLETED", job.id, name,
                       ran_ms=round(job.finished - job.started, 1), used=self.used,
                       **({"error": error} if error else {"result": result}))
            if self.queue:
                self.work.notify_all()  # freed budget may let a sleeping worker continue
            self.changed.notify_all()

    # ---- test gates -----------------------------------------------------

    def hold_dispatch(self):
        with self.lock:
            self.dispatch_held = True
            self._emit("DISPATCH_HELD")

    def release_dispatch(self):
        """Open the gate and return the release time (benchmarks start here)."""
        with self.lock:
            self.dispatch_held = False
            t = now_ms()
            self._emit("DISPATCH_RELEASED", waiting=[j.id for j in self._order()])
            self.work.notify_all()
            return t

    def release(self, job_id=None):
        """Release one held job, or all of them."""
        with self.lock:
            for job in list(self.running.values()) + self.queue:
                if job.gate is not None and job_id in (None, job.id):
                    job.gate.set()

    # ---- waiting and shutdown -------------------------------------------

    def wait_until(self, predicate, timeout=30.0):
        with self.lock:
            return self.changed.wait_for(predicate, timeout)

    def wait_done(self, timeout=60.0):
        """Block until no accepted job is unfinished."""
        return self.wait_until(lambda: not self.queue and not self.running, timeout)

    def unfinished(self):
        with self.lock:
            return len(self.queue) + len(self.running)

    def request_stop(self):
        """Refuse new jobs from now on. Accepted jobs still run to the end."""
        with self.lock:
            if self.stopping:
                return
            self.stopping, self.dispatch_held = True, False
            self._emit("STOP_REQUESTED", waiting=len(self.queue), running=len(self.running))
            self.work.notify_all()

    def join(self, timeout=60.0):
        """Wait for the drain, join every worker and close files."""
        deadline = time.monotonic() + timeout
        for t in self.threads:
            t.join(max(0.0, deadline - time.monotonic()))
        alive = sum(t.is_alive() for t in self.threads)
        with self.lock:
            if alive == 0 and not self.stopped:
                self.records.close()
                self.stopped = True
                self._emit("ENGINE_STOPPED", waiting=len(self.queue), running=len(self.running),
                           workers_alive=alive, files_closed=self.records.closed)
        return alive == 0

    # ---- view -----------------------------------------------------------

    def snapshot(self, history=200):
        with self.lock:
            done = self.history[-history:]
            return {
                "run": self.run, "now_ms": round(now_ms(), 3),
                "settings": {"workers": self.n_workers, "capacity": self.capacity,
                             "policy": self.policy, "budget": self.budget, "unit": self.unit},
                "dispatch_held": self.dispatch_held, "stopping": self.stopping,
                "stopped": self.stopped, "used": self.used, "counter": self.counter,
                "queue": [j.as_dict() for j in self._order()],
                "running": [j.as_dict() for j in self.running.values()],
                "history": [j.as_dict() for j in done],
                "rejections": self.rejections[-50:],
                "workers": [{"name": n, **s} for n, s in self.worker_state.items()],
                "totals": {"completed": sum(j.state == COMPLETED for j in self.history),
                           "failed": sum(j.state == FAILED for j in self.history),
                           "rejected": len(self.rejections), "peak_running": self.peak_running}}
