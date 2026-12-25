"""Core engine: job records, bounded queue, worker pool, scheduling and event log.

Synchronization summary
-----------------------
* One mutex (`self.lock`) protects every piece of shared engine state: the
  waiting list, job records, running count, budget usage and the event log.
* One condition variable (`self.cond`, built on that mutex) is used for all
  blocking waits.  Idle workers call `cond.wait()` with no timeout, so they
  sleep in the kernel until `submit`, `release_dispatch`, a job finishing or a
  stop request calls `notify_all()`.  There is no polling loop.
* Job handlers run *outside* the engine lock so several jobs execute at once.
"""

import itertools
import threading
import time
from datetime import datetime, timezone

STATES = ("Queued", "Running", "Completed", "Failed")


class JobError(Exception):
    """Raised by a handler to fail a job; `detail` is stored on the job record."""

    def __init__(self, message, **detail):
        super().__init__(message)
        self.detail = detail


class Job:
    def __init__(self, job_id, seq, jtype, params, priority, units, tag, hold):
        self.id = job_id
        self.seq = seq  # arrival order, used for FCFS and priority tie-breaks
        self.type = jtype
        self.params = params
        self.priority = priority
        self.units = units
        self.tag = tag
        self.state = "Queued"
        self.worker = None
        self.submitted = time.perf_counter()
        self.started = None
        self.finished = None
        self.result = None
        self.error = None
        self.detail = {}
        self.hold = hold
        self.gate = threading.Event()  # per-job test gate, used when hold=True
        if not hold:
            self.gate.set()

    def to_dict(self, t0):
        rel = lambda t: None if t is None else round((t - t0) * 1000, 3)
        return {
            "id": self.id, "seq": self.seq, "type": self.type, "params": self.params,
            "priority": self.priority, "units": self.units, "tag": self.tag,
            "state": self.state, "worker": self.worker,
            "submitted_ms": rel(self.submitted), "started_ms": rel(self.started),
            "finished_ms": rel(self.finished), "result": self.result,
            "error": self.error, "detail": self.detail,
            "held": self.hold and not self.gate.is_set(),
        }


class Engine:
    def __init__(self, handlers, validators=None):
        self.handlers = handlers
        self.validators = validators or {}
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.t0 = time.perf_counter()
        self.events = []
        self._event_seq = itertools.count(1)
        self.on_stop = []  # callbacks run after workers are joined (close files etc.)
        self.workers = []
        self.workers_n = 0
        self.capacity = 20
        self.policy = "fcfs"
        self.budget = None
        self._job_seq = itertools.count(1)  # never reset: job IDs stay unique for the process lifetime
        self._reset_run_state()
        self.configure(workers=1, capacity=20, policy="fcfs", budget=None)

    # ------------------------------------------------------------ helpers
    def _reset_run_state(self):
        self.jobs = {}
        self.rejections = []
        self.waiting = []
        self.running = 0
        self.peak_running = 0
        self.budget_used = 0
        self.budget_peak = 0
        self.budget_min = 0
        self.dispatch_held = False
        self.dispatch_release_t = None
        self.stopping = False
        self.exiting = False

    def now_ms(self):
        return round((time.perf_counter() - self.t0) * 1000, 3)

    def log(self, event, **data):
        """Append a trace event. Safe to call with or without the engine lock held."""
        entry = {
            "n": next(self._event_seq),
            "t_ms": self.now_ms(),
            "wall": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "thread": threading.current_thread().name,
            "event": event,
            **data,
        }
        self.events.append(entry)  # list.append is atomic under the GIL
        return entry["n"]

    def last_event(self):
        return self.events[-1]["n"] if self.events else 0

    def unfinished(self):
        return len(self.waiting) + self.running

    # ------------------------------------------------------------ settings
    def configure(self, workers=None, capacity=None, policy=None, budget="keep"):
        """Change settings. Only allowed when no job is waiting or running."""
        with self.cond:
            if self.unfinished():
                raise RuntimeError("settings can only change with no unfinished jobs")
        self._join_workers()
        with self.cond:
            if workers is not None:
                if int(workers) < 1:
                    raise ValueError("workers must be >= 1")
                self.workers_n = int(workers)
            if capacity is not None:
                if int(capacity) < 1:
                    raise ValueError("capacity must be >= 1")
                self.capacity = int(capacity)
            if policy is not None:
                if policy not in ("fcfs", "priority"):
                    raise ValueError("policy must be fcfs or priority")
                self.policy = policy
            if budget != "keep":
                self.budget = None if budget in (None, "", 0) else int(budget)
            self.stopping = False
            self.exiting = False
            self.peak_running = 0
            self.budget_peak = self.budget_min = self.budget_used
            self.log("configure", workers=self.workers_n, capacity=self.capacity,
                     policy=self.policy, budget=self.budget)
        self._start_workers()

    def settings(self):
        return {"workers": self.workers_n, "capacity": self.capacity,
                "policy": self.policy, "budget": self.budget}

    def _start_workers(self):
        self.workers = []
        for i in range(1, self.workers_n + 1):
            t = threading.Thread(target=self._worker_loop, args=(f"W{i}",),
                                 name=f"W{i}", daemon=True)
            self.workers.append(t)
            t.start()

    def _join_workers(self):
        with self.cond:
            self.exiting = True
            self.cond.notify_all()
        joined = 0
        for t in self.workers:
            t.join()
            joined += not t.is_alive()
        self.workers = []
        return joined

    def reset(self):
        """Clear jobs, counters and gates for a clean run. Keeps settings and the event log."""
        with self.cond:
            if self.unfinished():
                raise RuntimeError("cannot reset while jobs are unfinished")
        self._join_workers()
        with self.cond:
            self._reset_run_state()
            self.log("reset")
        self._start_workers()

    # ------------------------------------------------------------ submission
    def submit(self, jtype, params=None, priority=0, units=0, tag=None, hold=False):
        params = dict(params or {})
        try:
            priority = int(priority)
            units = int(units or 0)
        except (TypeError, ValueError):
            return self._reject(jtype, params, "priority and units must be integers", tag)
        if jtype not in self.handlers:
            return self._reject(jtype, params, f"unknown job type '{jtype}'", tag)
        validator = self.validators.get(jtype)
        if validator:
            reason = validator(params)
            if reason:
                return self._reject(jtype, params, reason, tag)
        if units < 0:
            return self._reject(jtype, params, "units must be >= 0", tag)
        with self.cond:
            if self.stopping:
                return self._reject(jtype, params, "service is stopping; not accepting new jobs", tag)
            if self.budget is not None and units > self.budget:
                return self._reject(jtype, params,
                                    f"impossible: needs {units} units, budget is {self.budget}", tag)
            if len(self.waiting) >= self.capacity:
                return self._reject(jtype, params,
                                    f"queue full: {len(self.waiting)}/{self.capacity} waiting", tag)
            seq = next(self._job_seq)
            job = Job(f"J{seq:04d}", seq, jtype, params, priority, units, tag, hold)
            self.jobs[job.id] = job
            self.waiting.append(job)
            self.log("queued", job_id=job.id, type=jtype, params=params, priority=priority,
                     units=units, tag=tag, hold=hold, waiting=len(self.waiting))
            self.cond.notify_all()
            return {"id": job.id}

    def _reject(self, jtype, params, reason, tag):
        rec = {"type": jtype, "params": params, "reason": reason, "tag": tag, "t_ms": self.now_ms()}
        self.rejections.append(rec)
        self.log("rejected", type=jtype, params=params, reason=reason, tag=tag)
        return {"rejected": reason}

    # ------------------------------------------------------------ gates
    def hold_dispatch(self):
        with self.cond:
            self.dispatch_held = True
            self.log("dispatch_hold")

    def release_dispatch(self):
        with self.cond:
            self.dispatch_held = False
            self.dispatch_release_t = time.perf_counter()
            self.log("dispatch_release", waiting=len(self.waiting))
            self.cond.notify_all()
        return self.dispatch_release_t

    def release_job(self, job_id):
        job = self.jobs.get(job_id)
        if not job:
            return False
        self.log("job_gate_release", job_id=job_id)
        job.gate.set()
        return True

    def release_all_jobs(self):
        for job in list(self.jobs.values()):
            if not job.gate.is_set():
                self.release_job(job.id)

    # ------------------------------------------------------------ shutdown
    def stop_graceful(self):
        """Reject new jobs, drain accepted ones, then join workers (non-blocking)."""
        with self.cond:
            self.stopping = True
            self.dispatch_held = False  # draining needs dispatch
            self.log("stop_requested", waiting=len(self.waiting), running=self.running)
            self.cond.notify_all()
        threading.Thread(target=self._finish_stop, name="stopper", daemon=True).start()

    def _finish_stop(self):
        joined = self._join_workers()
        for cb in self.on_stop:
            cb()
        self.log("stopped", waiting=len(self.waiting), running=self.running,
                 workers_joined=joined, workers_alive=0)

    def wait_stopped(self, timeout=10):
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            if any(e["event"] == "stopped" for e in self.events[-20:]):
                return True
            time.sleep(0.01)
        return False

    def restart(self):
        """Bring the service back after a graceful stop."""
        with self.cond:
            if self.workers:
                return
            self.stopping = False
            self.exiting = False
            self.log("restart")
        self._start_workers()

    # ------------------------------------------------------------ dispatch
    def _pick(self):
        if not self.waiting:
            return None
        if self.policy == "priority":
            return min(self.waiting, key=lambda j: (j.priority, j.seq))
        return min(self.waiting, key=lambda j: j.seq)

    def _fits(self, job):
        return self.budget is None or self.budget_used + job.units <= self.budget

    def _worker_loop(self, name):
        self.log("worker_start", worker=name)
        while True:
            with self.cond:
                waited = False
                while True:
                    if self.exiting and not self.waiting:
                        self.log("worker_exit", worker=name)
                        return
                    nxt = None if self.dispatch_held else self._pick()
                    if nxt is not None and self._fits(nxt):
                        break
                    if not waited:
                        reason = ("dispatch held" if self.dispatch_held and self.waiting
                                  else "budget" if nxt is not None else "queue empty")
                        self.log("worker_idle_wait", worker=name, reason=reason)
                        waited = True
                    self.cond.wait()  # blocking wait; no timeout, no polling
                    self.log("worker_wake", worker=name, waiting=len(self.waiting))
                    waited = False
                job = nxt
                self.waiting.remove(job)
                job.state = "Running"
                job.worker = name
                job.started = time.perf_counter()
                self.running += 1
                self.peak_running = max(self.peak_running, self.running)
                if job.units:
                    self.budget_used += job.units
                    self.budget_peak = max(self.budget_peak, self.budget_used)
                    self.log("budget_acquire", job_id=job.id, units=job.units, used=self.budget_used)
                self.log("started", job_id=job.id, worker=name, priority=job.priority,
                         type=job.type, running=self.running, waiting=len(self.waiting))
                self.cond.notify_all()  # wake observers waiting for a job to start
            self._execute(job, name)

    def _execute(self, job, name):
        if not job.gate.is_set():
            self.log("job_gate_wait", job_id=job.id, worker=name)
            job.gate.wait()
        ok = True
        try:
            job.result = self.handlers[job.type](job, self)
        except JobError as e:
            ok, job.error, job.detail = False, str(e), e.detail
        except Exception as e:  # any handler crash fails only this job
            ok, job.error = False, f"{type(e).__name__}: {e}"
        with self.cond:
            job.finished = time.perf_counter()
            job.state = "Completed" if ok else "Failed"
            self.running -= 1
            if job.units:
                self.budget_used -= job.units
                self.budget_min = min(self.budget_min, self.budget_used)
                self.log("budget_release", job_id=job.id, units=job.units, used=self.budget_used)
            self.log("completed" if ok else "failed", job_id=job.id, worker=name,
                     result=job.result, error=job.error, detail=job.detail or None,
                     running=self.running, waiting=len(self.waiting))
            self.cond.notify_all()

    # ------------------------------------------------------------ waiting helpers
    def wait_idle(self, timeout=30):
        """Block until no job is waiting or running. Returns True on success."""
        deadline = time.perf_counter() + timeout
        with self.cond:
            while self.unfinished():
                left = deadline - time.perf_counter()
                if left <= 0:
                    return False
                self.cond.wait(left)
        return True

    def wait_for(self, predicate, timeout=5):
        deadline = time.perf_counter() + timeout
        with self.cond:
            while not predicate():
                left = deadline - time.perf_counter()
                if left <= 0:
                    return False
                self.cond.wait(left)
        return True

    # ------------------------------------------------------------ views
    def snapshot(self, job_limit=200):
        with self.cond:
            jobs = sorted(self.jobs.values(), key=lambda j: j.seq)
            order = sorted(self.waiting, key=(lambda j: (j.priority, j.seq))
                           if self.policy == "priority" else (lambda j: j.seq))
            counts = {s: 0 for s in STATES}
            for j in jobs:
                counts[j.state] += 1
            return {
                "settings": self.settings(),
                "dispatch_held": self.dispatch_held,
                "stopping": self.stopping,
                "workers_alive": sum(t.is_alive() for t in self.workers),
                "running": self.running,
                "peak_running": self.peak_running,
                "waiting": [j.to_dict(self.t0) for j in order],
                "running_jobs": [j.to_dict(self.t0) for j in jobs if j.state == "Running"],
                "counts": counts,
                "rejected": len(self.rejections),
                "rejections": self.rejections[-20:],
                "budget_used": self.budget_used,
                "jobs": [j.to_dict(self.t0) for j in jobs[-job_limit:]],
                "last_event": self.last_event(),
            }
