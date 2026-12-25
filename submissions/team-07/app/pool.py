from .resources import Resources
import threading
import time
from uuid import uuid4


class Pool:
    def __init__(self, workers=1, capacity=20, policy="FCFS", paused=False, budget=4):
        if (type(budget) is not int or not 1 <= budget <= 1000 or
                type(workers) is not int or not 1 <= workers <= 32 or
                type(capacity) is not int or not 1 <= capacity <= 1000 or
                policy not in ("FCFS", "Priority")):
            raise ValueError("Invalid worker count, capacity or policy")
        self.settings = dict(workers=workers, capacity=capacity, policy=policy, budget=budget)
        self.resources = Resources()
        self.used = 0
        self.stopped = False
        self.cv = threading.Condition()
        self.queue, self.jobs, self.events = [], [], []
        self.active = {}
        self.peak = self.rejected = 0
        self.paused, self.closed = paused, False
        self.gate = threading.Event()
        self.gate.set()
        self.ready = threading.Event()
        self.origin = time.monotonic_ns()
        self.threads = [threading.Thread(target=self.work, args=(i+1,), daemon=True)
                        for i in range(workers)]
        for thread in self.threads:
            thread.start()

    def log(self, event, **fields):
        ms = (time.monotonic_ns() - self.origin) / 1e6
        self.events.append(dict(ms=ms, event=event, **fields))
        return ms

    def submit(self, ms=100, priority=1, tag="", kind="Wait", units=0, order="AB", fail=False):
        with self.cv:
            reason = None
            params = dict(kind=kind, units=units, order=order, fail=fail, tag=tag,
                          duration=ms, priority=priority)
            if self.closed:
                reason = "Closed"
            elif kind not in ("Wait", "CPU", "File", "Locks", "Child"):
                reason = "Unknown job type"
            elif type(units) is not int or not 0 <= units <= self.settings["budget"]:
                reason = "Impossible resource demand"
            elif order not in ("AB", "BA") or type(fail) is not bool:
                reason = "Invalid job parameters"
            elif type(ms) is not int or not 0 <= ms <= 60000:
                reason = "Wait must be 0–60000 ms"
            elif type(priority) is not int or not isinstance(tag, str) or len(tag) > 64:
                reason = "Invalid priority or tag"
            elif len(self.queue) >= self.settings["capacity"]:
                reason = "Queue full"
            if reason:
                self.rejected += 1
                self.log("Rejected", reason=reason, **params)
                return dict(error=reason)
            uid = uuid4().hex
            job = dict(id=uid, type=kind, units=units, order=order, fail=fail, ms=ms, priority=priority, tag=tag,
                       state="Queued", worker=None, start=None, finish=None, result=None,
                       submitted=self.log("Queued", id=uid, **params))
            self.jobs.append(job)
            self.queue.append(job)
            if self.settings["policy"] == "Priority":
                self.queue.sort(key=lambda j: j["priority"])  # stable for equal priorities
            self.cv.notify_all()
            return job.copy()

    def work(self, worker):
        while True:
            with self.cv:
                while (self.paused or not self.queue or
                       self.used + self.queue[0]["units"] > self.settings["budget"]):
                    if self.closed and not self.queue:
                        return
                    self.log("Blocked", worker=worker)
                    self.ready.set()
                    self.cv.wait()
                    self.log("Wake", worker=worker)
                job = self.queue.pop(0)
                self.used += job["units"]
                self.active[worker] = job
                self.peak = max(self.peak, len(self.active))
                job.update(state="Running", worker=worker,
                           start=self.log("Running", used=self.used, worker=worker, id=job["id"],
                                          tag=job["tag"], priority=job["priority"]))
                self.cv.notify_all()
            def emit(event, **details):
                with self.cv:
                    self.log(event, worker=worker, id=job["id"], **details)

            try:
                self.gate.wait()
                result = self.resources.execute(job, emit)
                state = "Completed"
            except Exception as exc:
                state, result = "Failed", str(exc)
            with self.cv:
                del self.active[worker]
                self.used -= job["units"]
                job.update(state=state, result=result,
                           finish=self.log(state, worker=worker, id=job["id"],
                                           used=self.used, result=result))
                self.cv.notify_all()

    def release(self):
        with self.cv:
            self.paused = False
            self.gate.set()
            self.cv.notify_all()

    def snapshot(self):
        with self.cv:
            return dict(used=self.used, counter=self.resources.counter,
                        closed=self.closed, stopped=self.stopped, settings=self.settings, peak=self.peak, rejected=self.rejected,
                        jobs=[j.copy() for j in self.jobs], events=self.events.copy(),
                        queue=[j["id"] for j in self.queue], running=len(self.active))

    def request_stop(self):
        with self.cv:
            if not self.closed:
                self.closed = True
                self.log("Draining", waiting=len(self.queue), running=len(self.active))
                self.paused = False
                self.cv.notify_all()

    def close(self):
        self.request_stop()
        self.release()
        for thread in self.threads:
            thread.join()
        with self.cv:
            if not self.stopped:
                self.resources.directory.cleanup()
                self.stopped = True
                self.log("Stopped", waiting=len(self.queue), running=len(self.active),
                         joined=len(self.threads), used=self.used)
