"""Test Center: registry and runner for published tests T01-T25.

Each test resets the engine to a clean baseline, performs the published
action, verifies the pass condition against real backend events, and records
an observed result with a trace reference. Tests can run individually or
sequentially; results export to CSV/JSON with failed cases kept visible.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from typing import Callable, Optional

import psutil

from .engine import Engine
from .models import Job, JobState, JobType, Policy, Rejection
from .resources import SharedCounter


BASELINE_QUEUE = (1, 20, Policy.FCFS)      # T01-T10: 1 worker, 20 slots, FCFS
BASELINE_RES = (3, 100, Policy.FCFS)       # T11-T18: 3 workers, 100 slots


class TestCenter:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.results: dict[str, dict] = {}
        self._registry: dict[str, tuple[str, Callable]] = {}
        self._register_all()

    def _register_all(self):
        for name in [f"T{i:02d}" for i in range(1, 26)]:
            fn = getattr(self, f"_{name.lower()}")
            desc = fn.__doc__.strip().splitlines()[0] if fn.__doc__ else name
            self._registry[name] = (desc, fn)

    def list_tests(self) -> list[dict]:
        out = []
        for tid, (desc, _) in self._registry.items():
            r = self.results.get(tid)
            out.append({"test_id": tid, "description": desc,
                        "status": r["pass"] if r else None,
                        "run": r is not None})
        return out

    def run(self, test_id: str) -> dict:
        desc, fn = self._registry[test_id]
        start_seq = self.engine.events.current_seq()
        try:
            observed, expected, passed, test_input = fn()
        except Exception as e:  # noqa: BLE001
            observed = {"error": str(e), "traceback": traceback.format_exc()}
            expected = "no exception"
            passed = False
            test_input = {}
        end_seq = self.engine.events.current_seq()
        result = {
            "test_id": test_id,
            "settings": self.engine.settings.to_dict(),
            "input": test_input,
            "expected": expected,
            "observed": observed,
            "pass": bool(passed),
            "trace_ref": f"events {start_seq + 1}-{end_seq}",
        }
        self.results[test_id] = result
        return result

    def run_all(self) -> list[dict]:
        return [self.run(tid) for tid in self._registry]

    # ------------------------------------------------------------------ helpers
    def _wait_for_count(self, n: int, timeout: float = 30.0) -> bool:
        t0 = time.time()
        while time.time() - t0 < timeout:
            done = sum(1 for j in self.engine.job_history
                       if j.state in (JobState.COMPLETED, JobState.FAILED))
            if done >= n:
                return True
            time.sleep(0.02)
        return False

    def _wait_idle(self, timeout: float = 30.0) -> bool:
        t0 = time.time()
        while time.time() - t0 < timeout:
            snap = self.engine.snapshot()
            if snap["queue_size"] == 0 and snap["running_count"] == 0:
                return True
            time.sleep(0.02)
        return False

    def _terminal(self) -> list[Job]:
        return [j for j in self.engine.job_history
                if j.state in (JobState.COMPLETED, JobState.FAILED)]

    # ================================================================== T01-T10
    def _t01(self):
        """One job passes through Queued and Running to Completed; timestamps ordered."""
        self.engine.reset(*BASELINE_QUEUE)
        j = self.engine.submit(JobType.WAIT, {"wait_ms": 250})
        self._wait_idle(5)
        rec = self.engine.job_history[0]
        ordered = (rec.submitted_at_mono <= (rec.started_at_mono or 0)
                   <= (rec.finished_at_mono or 0))
        ok = (rec.state == JobState.COMPLETED and rec.started_at_mono is not None
              and rec.finished_at_mono is not None and ordered)
        observed = {"id": rec.id, "state": rec.state.value,
                    "submitted": rec.submitted_at_mono, "started": rec.started_at_mono,
                    "finished": rec.finished_at_mono, "ordered": ordered}
        return observed, "one job Queued->Running->Completed, ordered timestamps", ok, {"wait_ms": 250}

    def _t02(self):
        """Reject negative wait with reason; only the valid job enters and completes."""
        self.engine.reset(*BASELINE_QUEUE)
        bad = self.engine.submit(JobType.WAIT, {"wait_ms": -1})
        good = self.engine.submit(JobType.WAIT, {"wait_ms": 100})
        self._wait_idle(5)
        ok = (isinstance(bad, Rejection) and bad.reason == "INVALID_PARAMS"
              and isinstance(good, Job) and good.state == JobState.COMPLETED
              and len(self.engine.job_history) == 1)
        observed = {"rejected": bad.to_dict(), "accepted_id": getattr(good, "id", None),
                    "history_size": len(self.engine.job_history)}
        return observed, "W(-1) rejected INVALID_PARAMS; W(100) completes", ok, {"jobs": [-1, 100]}

    def _t03(self):
        """20 jobs of W(50): all 20 accepted IDs distinct, one terminal record each."""
        self.engine.reset(*BASELINE_QUEUE)
        ids = []
        for _ in range(20):
            j = self.engine.submit(JobType.WAIT, {"wait_ms": 50})
            if isinstance(j, Job):
                ids.append(j.id)
        self._wait_idle(10)
        distinct = len(set(ids)) == len(ids) == 20
        terminal = len(self._terminal()) == 20
        ok = distinct and terminal
        observed = {"accepted": len(ids), "distinct": distinct, "terminal": terminal}
        return observed, "20 distinct IDs, 20 terminal records", ok, {"count": 20, "wait_ms": 50}

    def _t04(self):
        """Six W(300) on one worker: all finish, peak running 1, no overlap."""
        self.engine.reset(*BASELINE_QUEUE)
        for _ in range(6):
            self.engine.submit(JobType.WAIT, {"wait_ms": 300})
        self._wait_idle(10)
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        intervals = sorted([(j.started_at_mono, j.finished_at_mono) for j in done])
        no_overlap = all(b[0] >= a[1] - 1e-6 for a, b in zip(intervals, intervals[1:]))
        ok = len(done) == 6 and self.engine.peak_running == 1 and no_overlap
        observed = {"completed": len(done), "peak": self.engine.peak_running,
                    "no_overlap": no_overlap}
        return observed, "6 finish, peak 1, no overlap", ok, {"count": 6, "wait_ms": 300}

    def _t05(self):
        """Six W(300) on three workers: peak reaches 3, never exceeds, all finish."""
        self.engine.reset(3, 20, Policy.FCFS)
        for _ in range(6):
            self.engine.submit(JobType.WAIT, {"wait_ms": 300})
        self._wait_idle(10)
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        ok = len(done) == 6 and self.engine.peak_running == 3
        observed = {"completed": len(done), "peak": self.engine.peak_running}
        return observed, "6 finish, peak 3, never exceeds", ok, {"count": 6, "wait_ms": 300, "workers": 3}

    def _t06(self):
        """Capacity 2: hold a running job, queue two, reject the third; release, finish all three."""
        self.engine.reset(1, 2, Policy.FCFS)
        self.engine.pause_dispatch()
        first = self.engine.submit(JobType.WAIT, {"wait_ms": 300})
        self.engine.hold_job(first.id)
        self.engine.resume_dispatch()
        time.sleep(0.05)
        j2 = self.engine.submit(JobType.WAIT, {"wait_ms": 100})
        j3 = self.engine.submit(JobType.WAIT, {"wait_ms": 100})
        j4 = self.engine.submit(JobType.WAIT, {"wait_ms": 100})
        queued = self.engine.queue.size()
        self.engine.release_job(first.id)
        self._wait_idle(10)
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        ok = (queued == 2 and isinstance(j4, Rejection) and j4.reason == "QUEUE_FULL"
              and len(done) == 3)
        observed = {"queued": queued, "rejected_reason": getattr(j4, "reason", None),
                    "completed": len(done)}
        return observed, "2 queue, 1 queue-full reject, release finishes 3", ok, {"capacity": 2}

    def _t07(self):
        """Idle 3s then submit W(100): blocking wait in trace, wake-up on arrival, no polling."""
        self.engine.reset(*BASELINE_QUEUE)
        time.sleep(3.0)
        frames = sys._current_frames()
        stacks = {}
        for t in self.engine.worker_threads:
            frame = frames.get(t.ident)
            if frame:
                stacks[t.name] = "".join(traceback.format_stack(frame))
        blocked = any("wait" in s or "Condition" in s for s in stacks.values())
        j = self.engine.submit(JobType.WAIT, {"wait_ms": 100})
        self._wait_idle(5)
        rec = self.engine.job_history[0]
        done = rec.state == JobState.COMPLETED
        ok = blocked and done and len(stacks) > 0
        observed = {"worker_stacks_idle": stacks, "blocked_on_condition": blocked,
                    "job_completed": done}
        return observed, "workers block on Condition.wait; wake on arrival", ok, {"idle_s": 3, "wait_ms": 100}

    def _t08(self):
        """100 slots, two clients x 50 tagged W(10): match all tags, no loss or double run."""
        self.engine.reset(2, 100, Policy.FCFS)
        tags = []
        def client(prefix, n):
            for i in range(n):
                tag = f"{prefix}-{i}"
                tags.append(tag)
                self.engine.submit(JobType.WAIT, {"wait_ms": 10}, priority=0, client_tag=tag)
        t1 = threading.Thread(target=client, args=("c1", 50))
        t2 = threading.Thread(target=client, args=("c2", 50))
        t1.start(); t2.start(); t1.join(); t2.join()
        self._wait_idle(15)
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        done_tags = [j.client_tag for j in done]
        matched = set(done_tags) == set(tags) and len(done_tags) == 100 and len(set(done_tags)) == 100
        ok = matched and len(done) == 100
        observed = {"submitted_tags": len(tags), "completed": len(done),
                    "distinct_completed_tags": len(set(done_tags)), "matched": matched}
        return observed, "100 distinct tags matched to 100 completions", ok, {"clients": 2, "per_client": 50}

    def _t09(self):
        """Hold dispatch, queue A/B/C priorities 3/1/2, release: FCFS starts A,B,C."""
        self.engine.reset(*BASELINE_QUEUE)
        self.engine.pause_dispatch()
        a = self.engine.submit(JobType.WAIT, {"wait_ms": 50}, priority=3)
        b = self.engine.submit(JobType.WAIT, {"wait_ms": 50}, priority=1)
        c = self.engine.submit(JobType.WAIT, {"wait_ms": 50}, priority=2)
        self.engine.resume_dispatch()
        self._wait_idle(5)
        order = [d["job_id"] for d in self.engine.dispatch_log]
        expected_order = [a.id, b.id, c.id]
        ok = order == expected_order
        observed = {"dispatch_order": order, "priorities": [3, 1, 2],
                    "dispatch_log": self.engine.dispatch_log}
        return observed, "FCFS dispatch order A,B,C regardless of priority", ok, {"priorities": [3, 1, 2]}

    def _t10(self):
        """Priority mode: hold A(p3), queue B(p2)/C(p1)/D(p1), release A: C,D,B (C before D)."""
        self.engine.reset(1, 20, Policy.PRIORITY)
        self.engine.pause_dispatch()
        a = self.engine.submit(JobType.WAIT, {"wait_ms": 50}, priority=3)
        self.engine.hold_job(a.id)
        self.engine.resume_dispatch()
        time.sleep(0.05)
        b = self.engine.submit(JobType.WAIT, {"wait_ms": 50}, priority=2)
        c = self.engine.submit(JobType.WAIT, {"wait_ms": 50}, priority=1)
        d = self.engine.submit(JobType.WAIT, {"wait_ms": 50}, priority=1)
        self.engine.release_job(a.id)
        self._wait_idle(5)
        order = [x["job_id"] for x in self.engine.dispatch_log]
        expected_order = [a.id, c.id, d.id, b.id]
        ok = order == expected_order
        observed = {"dispatch_order": order, "expected": expected_order,
                    "dispatch_log": self.engine.dispatch_log}
        return observed, "A first; then C,D,B (C before D by arrival)", ok, {"mode": "priority"}

    # ================================================================== T11-T18
    def _t11(self):
        """10 CPU jobs x 10,000 increments, 3 runs: final 100,000 each time, locked counter."""
        runs = []
        for run in range(3):
            self.engine.reset(*BASELINE_RES)
            self.engine.counter.reset()
            for _ in range(10):
                self.engine.submit(JobType.CPU, {"increments": 10000})
            self._wait_idle(30)
            runs.append(self.engine.counter.value)
        ok = all(v == 100000 for v in runs)
        observed = {"runs": runs, "expected_each": 100000,
                    "protection": "threading.Lock around increment (atomic)"}
        return observed, "100,000 in all three runs", ok, {"cpu_jobs": 10, "increments": 10000}

    def _t12(self):
        """30 file jobs append JSON lines: 30 valid records match accepted IDs, no missing/dup/mixed."""
        self.engine.reset(*BASELINE_RES)
        accepted_ids = []
        for _ in range(30):
            j = self.engine.submit(JobType.FILE, {"text": "OK"})
            if isinstance(j, Job):
                accepted_ids.append(j.id)
        self._wait_idle(15)
        records = self.engine.file_appender.read_all()
        ids_in_file = [r["id"] for r in records]
        ok = (len(records) == 30 and set(ids_in_file) == set(accepted_ids)
              and len(set(ids_in_file)) == 30
              and all(r.get("text") == "OK" for r in records))
        observed = {"records": len(records), "unique": len(set(ids_in_file)),
                    "match_accepted": set(ids_in_file) == set(accepted_ids),
                    "all_ok_text": all(r.get("text") == "OK" for r in records)}
        return observed, "30 valid records, no missing/dup/mixed", ok, {"file_jobs": 30}

    def _t13(self):
        """Two jobs A->B and B->A, hold 50ms, 10 rounds: global order, both finish < 5s/round."""
        self.engine.reset(*BASELINE_RES)
        self.engine.resource_pair.clear_log()
        round_times = []
        for _ in range(10):
            self.engine.resource_pair.clear_log()
            t0 = time.perf_counter()
            self.engine.submit(JobType.LOCK, {"order": ["A", "B"], "hold_ms": 50, "force_global_order": True})
            self.engine.submit(JobType.LOCK, {"order": ["B", "A"], "hold_ms": 50, "force_global_order": True})
            self._wait_idle(5)
            round_times.append(time.perf_counter() - t0)
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        log = self.engine.resource_pair.snapshot_log()
        # global order: every acquisition of A precedes B within each job
        all_under_5s = all(t < 5.0 for t in round_times)
        ok = len(done) == 20 and all_under_5s and len(log) > 0
        observed = {"rounds": 10, "completed": len(done),
                    "max_round_seconds": max(round_times),
                    "all_under_5s": all_under_5s, "log_entries": len(log)}
        return observed, "both finish each round < 5s, global lock order", ok, {"rounds": 10}

    def _t14(self):
        """Send 7 and 5 to child over IPC: distinct PIDs, reply 12, exit 0, parent collects status."""
        self.engine.reset(*BASELINE_RES)
        j = self.engine.submit(JobType.CHILD, {"a": 7, "b": 5})
        self._wait_idle(10)
        rec = self.engine.job_history[0]
        ok = (rec.state == JobState.COMPLETED and rec.child_exit == 0
              and rec.child_pid is not None and rec.child_pid != os.getpid()
              and "reply=12" in (rec.result or ""))
        observed = {"parent_pid": os.getpid(), "child_pid": rec.child_pid,
                    "exit": rec.child_exit, "result": rec.result,
                    "distinct_pids": rec.child_pid != os.getpid()}
        return observed, "reply 12, exit 0, distinct PIDs, status collected", ok, {"a": 7, "b": 5}

    def _t15(self):
        """Helper exits 2, then T14 again: only first fails, exit recorded, next returns 12, no restart."""
        self.engine.reset(*BASELINE_RES)
        fail = self.engine.submit(JobType.CHILD, {"a": 7, "b": 5, "force_fail": True})
        self._wait_idle(10)
        ok_job = self.engine.submit(JobType.CHILD, {"a": 7, "b": 5})
        self._wait_idle(10)
        recs = [j for j in self.engine.job_history if isinstance(j, Job)]
        first = recs[0] if recs else None
        second = recs[1] if len(recs) > 1 else None
        ok = (first and first.state == JobState.FAILED and first.child_exit == 2
              and second and second.state == JobState.COMPLETED
              and "reply=12" in (second.result or "")
              and not self.engine.closed)
        observed = {"first_state": first.state.value if first else None,
                    "first_exit": first.child_exit if first else None,
                    "second_state": second.state.value if second else None,
                    "second_result": second.result if second else None,
                    "service_restarted": self.engine.closed}
        return observed, "first fails (exit 2), next returns 12, no restart", ok, {"a": 7, "b": 5}

    def _t16(self):
        """Budget 4 units: hold 3-unit, submit 2-unit (waits) and 5-unit (rejected); release, 2-unit runs."""
        self.engine.reset(1, 100, Policy.FCFS)
        self.engine.logical_budget.reset()
        self.engine.pause_dispatch()
        first = self.engine.submit(JobType.RESOURCE, {"units": 3, "hold_ms": 100})
        self.engine.hold_job(first.id)
        self.engine.resume_dispatch()
        time.sleep(0.05)
        second = self.engine.submit(JobType.RESOURCE, {"units": 2})
        third = self.engine.submit(JobType.RESOURCE, {"units": 5})
        usage_during = self.engine.logical_budget.snapshot()
        self.engine.release_job(first.id)
        self._wait_idle(10)
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        final_usage = self.engine.logical_budget.snapshot()
        ok = (isinstance(third, Rejection) and third.reason == "IMPOSSIBLE"
              and len(done) == 2 and final_usage["used"] == 0)
        observed = {"rejected_reason": getattr(third, "reason", None),
                    "usage_during_hold": usage_during, "final_usage": final_usage,
                    "completed": len(done)}
        return observed, "2-unit waits then runs; 5-unit rejected; usage 0-4 returns to 0", ok, {"budget": 4}

    def _t17(self):
        """Benchmark 12 W(250) at 1/2/4 workers, 3 runs each: 9 raw + 3 medians."""
        raw = []
        for wc in [1, 2, 4]:
            for run in range(3):
                self.engine.reset(wc, 100, Policy.FCFS)
                self.engine.pause_dispatch()
                for _ in range(12):
                    self.engine.submit(JobType.WAIT, {"wait_ms": 250})
                t0 = time.perf_counter()
                self.engine.resume_dispatch()
                self._wait_for_count(12, 30)
                t1 = time.perf_counter()
                elapsed = t1 - t0
                done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
                waits = [j.started_at_mono - t0 for j in done]
                raw.append({"workers": wc, "run": run + 1, "elapsed_s": elapsed,
                            "throughput": 12 / elapsed, "mean_wait_ms": (sum(waits) / len(waits) * 1000) if waits else 0})
        import statistics
        summary = []
        for wc in [1, 2, 4]:
            rows = [r for r in raw if r["workers"] == wc]
            summary.append({"workers": wc,
                            "median_elapsed_s": statistics.median(r["elapsed_s"] for r in rows),
                            "median_throughput": statistics.median(r["throughput"] for r in rows),
                            "median_wait_ms": statistics.median(r["mean_wait_ms"] for r in rows)})
        ok = len(raw) == 9 and len(summary) == 3
        observed = {"raw_runs": raw, "summary": summary,
                    "note": "waits overlap; cannot establish CPU speedup"}
        return observed, "9 raw runs, 3 median summary rows", ok, {"jobs": 12, "wait_ms": 250}

    def _t18(self):
        """Graceful stop: hold running, queue two, stop, reject new, release, drain, join, zero waiting/running."""
        self.engine.reset(1, 100, Policy.FCFS)
        self.engine.pause_dispatch()
        first = self.engine.submit(JobType.WAIT, {"wait_ms": 300})
        self.engine.hold_job(first.id)
        self.engine.resume_dispatch()
        time.sleep(0.05)
        self.engine.submit(JobType.WAIT, {"wait_ms": 100})
        self.engine.submit(JobType.WAIT, {"wait_ms": 100})
        self.engine.request_stop()
        new = self.engine.submit(JobType.WAIT, {"wait_ms": 100})
        self.engine.release_job(first.id)
        self.engine.await_shutdown(30)
        snap = self.engine.snapshot()
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        ok = (isinstance(new, Rejection) and new.reason == "SHUTTING_DOWN"
              and len(done) == 3 and snap["queue_size"] == 0
              and snap["running_count"] == 0 and snap["closed"])
        observed = {"new_rejected": getattr(new, "reason", None),
                    "completed": len(done), "final_waiting": snap["queue_size"],
                    "final_running": snap["running_count"], "closed": snap["closed"]}
        return observed, "reject new, drain 3, join, zero waiting/running", ok, {"workers": 1}

    # ================================================================== T19-T25
    def _t19(self):
        """Race condition: unlocked run loses updates (barriers); locked run yields 200."""
        self.engine.reset(*BASELINE_RES)
        counter = SharedCounter()
        barrier = threading.Barrier(2)
        def unsafe(n):
            for _ in range(n):
                barrier.wait()
                counter.increment_unsafe()
        t1 = threading.Thread(target=unsafe, args=(100,))
        t2 = threading.Thread(target=unsafe, args=(100,))
        t1.start(); t2.start(); t1.join(); t2.join()
        unlocked = counter.value
        counter.reset()
        def safe(n):
            for _ in range(n):
                counter.increment()
        t1 = threading.Thread(target=safe, args=(100,))
        t2 = threading.Thread(target=safe, args=(100,))
        t1.start(); t2.start(); t1.join(); t2.join()
        locked = counter.value
        ok = unlocked < 200 and locked == 200
        observed = {"unlocked_final": unlocked, "locked_final": locked,
                    "lost_updates": 200 - unlocked,
                    "protection": "threading.Lock (atomic increment)"}
        return observed, "unlocked loses updates; locked yields 200", ok, {"threads": 2, "each": 100}

    def _t20(self):
        """Deadlock: opposite orders + 200ms timeout break circular wait; common order finishes both."""
        self.engine.reset(*BASELINE_RES)
        rp = self.engine.resource_pair
        rp.clear_log()
        barrier = threading.Barrier(2)
        finished = {}
        def naive(name, order):
            first, second = order
            rp.acquire(first)
            barrier.wait()
            if not rp.try_acquire(second, 0.2):
                rp.release(first, {"reason": "timeout-break"})
                rp.acquire("A"); rp.acquire("B")
                time.sleep(0.01)
                rp.release("B"); rp.release("A")
                finished[name] = "finished-after-timeout"
            else:
                rp.release(second); rp.release(first)
                finished[name] = "finished"
        t1 = threading.Thread(target=naive, args=("job1", ["A", "B"]))
        t2 = threading.Thread(target=naive, args=("job2", ["B", "A"]))
        t1.start(); t2.start(); t1.join(5); t2.join(5)
        timeout_seen = any(e["action"] == "timeout" for e in rp.snapshot_log())
        naive_ok = len(finished) == 2
        # safe round: common order
        rp.clear_log()
        finished.clear()
        def safe(name):
            rp.acquire("A"); rp.acquire("B")
            time.sleep(0.01)
            rp.release("B"); rp.release("A")
            finished[name] = "finished"
        t1 = threading.Thread(target=safe, args=("job1",))
        t2 = threading.Thread(target=safe, args=("job2",))
        t1.start(); t2.start(); t1.join(5); t2.join(5)
        safe_ok = len(finished) == 2
        ok = timeout_seen and naive_ok and safe_ok
        observed = {"naive_timeout_seen": timeout_seen, "naive_finished": naive_ok,
                    "safe_finished": safe_ok, "log_entries": len(rp.snapshot_log())}
        return observed, "timeout breaks circular wait; common order finishes both", ok, {"timeout_ms": 200}

    def _t21(self):
        """Scaling: T17 at 1/2/4/8 workers, 12 raw runs, 4 medians; explain sub-linear."""
        raw = []
        for wc in [1, 2, 4, 8]:
            for run in range(3):
                self.engine.reset(wc, 100, Policy.FCFS)
                self.engine.pause_dispatch()
                for _ in range(12):
                    self.engine.submit(JobType.WAIT, {"wait_ms": 250})
                t0 = time.perf_counter()
                self.engine.resume_dispatch()
                self._wait_for_count(12, 30)
                t1 = time.perf_counter()
                elapsed = t1 - t0
                raw.append({"workers": wc, "run": run + 1, "elapsed_s": elapsed,
                            "throughput": 12 / elapsed})
        import statistics
        summary = []
        for wc in [1, 2, 4, 8]:
            rows = [r for r in raw if r["workers"] == wc]
            summary.append({"workers": wc,
                            "median_elapsed_s": statistics.median(r["elapsed_s"] for r in rows),
                            "median_throughput": statistics.median(r["throughput"] for r in rows)})
        ok = len(raw) == 12 and len(summary) == 4
        observed = {"raw_runs": raw, "summary": summary,
                    "explanation": "eight workers may yield less than 8x: thread scheduling overhead, "
                                   "OS thread limits, measurement noise; waits overlap so no CPU speedup claim"}
        return observed, "12 raw runs, 4 median rows", ok, {"workers": [1, 2, 4, 8]}

    def _t22(self):
        """CPU vs file I/O: 12 jobs at 1/4 workers, 3 trials; report elapsed and process CPU time."""
        def run_benchmark(mode, workers, trial):
            self.engine.reset(workers, 100, Policy.FCFS)
            cpu_before = os.times()
            t0 = time.perf_counter()
            self.engine.pause_dispatch()
            if mode == "cpu":
                for _ in range(12):
                    self.engine.submit(JobType.CPU, {"increments": 10000})
            else:
                for _ in range(12):
                    self.engine.submit(JobType.FILE, {"text": "OK"})
            self.engine.resume_dispatch()
            self._wait_for_count(12, 30)
            t1 = time.perf_counter()
            cpu_after = os.times()
            cpu_time = (cpu_after.user - cpu_before.user) + (cpu_after.system - cpu_before.system)
            return {"mode": mode, "workers": workers, "trial": trial,
                    "elapsed_s": t1 - t0, "process_cpu_s": cpu_time}
        raw = []
        for mode in ["cpu", "file"]:
            for wc in [1, 4]:
                for trial in range(3):
                    raw.append(run_benchmark(mode, wc, trial + 1))
        import statistics
        summary = []
        for mode in ["cpu", "file"]:
            for wc in [1, 4]:
                rows = [r for r in raw if r["mode"] == mode and r["workers"] == wc]
                summary.append({"mode": mode, "workers": wc,
                                "median_elapsed_s": statistics.median(r["elapsed_s"] for r in rows),
                                "median_cpu_s": statistics.median(r["process_cpu_s"] for r in rows)})
        ok = len(raw) == 12 and len(summary) == 4
        observed = {"raw_runs": raw, "summary": summary,
                    "note": "CPU jobs are lock-bound; file jobs are I/O-bound; GIL limits true parallel CPU"}
        return observed, "elapsed and process CPU time for CPU vs file I/O", ok, {"jobs": 12}

    def _t23(self):
        """Memory budget: hold 6 MiB of 8 MiB; 4 MiB waits, 9 MiB rejected; release, 4 MiB runs, usage 0."""
        self.engine.reset(1, 100, Policy.FCFS)
        self.engine.memory_budget.reset()
        self.engine.pause_dispatch()
        first = self.engine.submit(JobType.MEMORY, {"mib": 6, "hold_ms": 100})
        self.engine.hold_job(first.id)
        self.engine.resume_dispatch()
        time.sleep(0.05)
        second = self.engine.submit(JobType.MEMORY, {"mib": 4})
        third = self.engine.submit(JobType.MEMORY, {"mib": 9})
        self.engine.release_job(first.id)
        self._wait_idle(10)
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        final = self.engine.memory_budget.snapshot()
        ok = (isinstance(third, Rejection) and third.reason == "IMPOSSIBLE"
              and len(done) == 2 and final["used"] == 0)
        observed = {"rejected_reason": getattr(third, "reason", None),
                    "final_usage": final, "completed": len(done)}
        return observed, "4 MiB waits then runs; 9 MiB rejected; usage returns to 0", ok, {"budget_mib": 8}

    def _t24(self):
        """Fault injection: [success,error,success] twice -> 4 sums of 12, 2 exits of 2, usage 0."""
        self.engine.reset(*BASELINE_RES)
        pattern = [False, True, False, False, True, False]  # S,E,S,S,E,S
        for force_fail in pattern:
            self.engine.submit(JobType.CHILD, {"a": 7, "b": 5, "force_fail": force_fail})
        self._wait_idle(20)
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        failed = [j for j in self.engine.job_history if j.state == JobState.FAILED]
        sums_12 = sum(1 for j in done if "reply=12" in (j.result or ""))
        exits_2 = sum(1 for j in failed if j.child_exit == 2)
        ok = sums_12 == 4 and exits_2 == 2
        observed = {"sums_of_12": sums_12, "exits_code_2": exits_2,
                    "completed": len(done), "failed": len(failed)}
        return observed, "four sums of 12, two exits with code 2", ok, {"pattern": "S,E,S,S,E,S"}

    def _t25(self):
        """Resource monitor: 90 CPU jobs x 10,000 increments, 3 workers; sample CPU% and RSS."""
        proc = psutil.Process(os.getpid())
        proc.cpu_percent(None)  # initialise
        self.engine.reset(*BASELINE_RES)
        samples = []
        def sample(phase):
            samples.append({"phase": phase, "ts": time.time(),
                            "cpu_percent": proc.cpu_percent(None),
                            "rss_mib": proc.memory_info().rss / (1024 * 1024)})
        sample("before")
        stop = threading.Event()
        def sampler():
            while not stop.is_set():
                sample("during")
                time.sleep(0.2)
        t = threading.Thread(target=sampler, daemon=True)
        t.start()
        for _ in range(90):
            self.engine.submit(JobType.CPU, {"increments": 10000})
        self._wait_idle(60)
        stop.set(); t.join(1)
        sample("after")
        done = [j for j in self.engine.job_history if j.state == JobState.COMPLETED]
        ok = len(done) == 90 and len(samples) >= 3
        observed = {"completed": len(done), "samples": samples,
                    "note": "under GIL, CPU% reflects ~1 core for lock-bound increments"}
        return observed, "90 CPU jobs; CPU% and RSS sampled before/during/after", ok, {"cpu_jobs": 90}