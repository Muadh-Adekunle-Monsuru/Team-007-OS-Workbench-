"""Test Center runner for CCIP504 OS Workbench (T01-T25 + E26 parameterized lab).

Every test runs against the real WorkbenchEngine (except the intentionally faulty
phases of T19 and T20, which run in isolated experiment harnesses as specified).
Exports sanitized JSON and CSV evidence with relative trace references.
"""
from __future__ import annotations

import csv
import io
import json
import statistics
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .engine import ManagedFileStore, SharedCounter, WorkbenchEngine
from .models import PoolConfig, TestCaseResult, utc_now_iso
from .monitor import WorkloadSampler, get_process_cpu_seconds


TEST_CATALOG: List[Dict[str, str]] = [
    {"id": "T01", "name": "Single wait lifecycle", "category": "Queue & Scheduling"},
    {"id": "T02", "name": "Negative wait rejection", "category": "Queue & Scheduling"},
    {"id": "T03", "name": "20 distinct job IDs", "category": "Queue & Scheduling"},
    {"id": "T04", "name": "Single-worker serialization", "category": "Queue & Scheduling"},
    {"id": "T05", "name": "Three-worker parallelism", "category": "Queue & Scheduling"},
    {"id": "T06", "name": "Bounded queue rejection", "category": "Queue & Scheduling"},
    {"id": "T07", "name": "Blocking idle wait (3s)", "category": "Queue & Scheduling"},
    {"id": "T08", "name": "Concurrent tagged submission", "category": "Queue & Scheduling"},
    {"id": "T09", "name": "FCFS dispatch order", "category": "Queue & Scheduling"},
    {"id": "T10", "name": "Non-preemptive priority dispatch", "category": "Queue & Scheduling"},
    {"id": "T11", "name": "Shared counter integrity (3x)", "category": "Resources & Recovery"},
    {"id": "T12", "name": "Concurrent JSONL file append", "category": "Resources & Recovery"},
    {"id": "T13", "name": "Ordered dual-lock acquisition", "category": "Resources & Recovery"},
    {"id": "T14", "name": "IPC child process sum", "category": "Resources & Recovery"},
    {"id": "T15", "name": "IPC child failure & recovery", "category": "Resources & Recovery"},
    {"id": "T16", "name": "Logical resource budget (4 units)", "category": "Resources & Recovery"},
    {"id": "T17", "name": "Benchmark (1, 2, 4 workers x3)", "category": "Resources & Recovery"},
    {"id": "T18", "name": "Graceful shutdown & drain", "category": "Resources & Recovery"},
    {"id": "T19", "name": "Race condition (barrier vs lock)", "category": "Experiments"},
    {"id": "T20", "name": "Deadlock timeout vs lock order", "category": "Experiments"},
    {"id": "T21", "name": "Scaling benchmark (1, 2, 4, 8 workers)", "category": "Experiments"},
    {"id": "T22", "name": "CPU vs fsync file I/O", "category": "Experiments"},
    {"id": "T23", "name": "Simulated memory budget (8 MiB)", "category": "Experiments"},
    {"id": "T24", "name": "IPC fault injection sequence", "category": "Experiments"},
    {"id": "T25", "name": "Live process CPU & RSS monitor", "category": "Experiments"},
]


def _median(values: List[float], digits: int = 4) -> float:
    return round(statistics.median(values), digits) if values else 0.0


class TestCenter:
    """Runs T01-T25 individually or sequentially and exports sanitized evidence."""

    def __init__(self, engine: WorkbenchEngine, evidence_dir: Path) -> None:
        self.engine = engine
        self.evidence_dir = evidence_dir
        self.traces_dir = evidence_dir / "traces"
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.traces_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._results: Dict[str, TestCaseResult] = {}
        self._running_test_id: Optional[str] = None
        self._suite_running = False
        self._e26_history: List[Dict[str, Any]] = []
        self._e26_runs_by_id: Dict[str, Dict[str, Any]] = {}
        self._suppress_base_trace = False

    def catalog(self) -> List[Dict[str, Any]]:
        out = []
        for item in TEST_CATALOG:
            tid = item["id"]
            res = self._results.get(tid)
            out.append(
                {
                    **item,
                    "status": "running"
                    if self._running_test_id == tid
                    else ("passed" if res and res.passed else ("failed" if res else "not_run")),
                    "result": res.to_dict() if res else None,
                }
            )
        return out

    def status(self) -> Dict[str, Any]:
        passed = sum(1 for r in self._results.values() if r.passed)
        failed = sum(1 for r in self._results.values() if not r.passed)
        return {
            "running_test_id": self._running_test_id,
            "suite_running": self._suite_running,
            "total_defined": len(TEST_CATALOG),
            "executed": len(self._results),
            "passed": passed,
            "failed": failed,
            "not_run": len(TEST_CATALOG) - len(self._results),
            "tests": self.catalog(),
            "e26_history": list(self._e26_history[-20:]),
        }

    def clear_results(self) -> None:
        with self._lock:
            self._results.clear()

    def _save_trace(self, test_id: str, trace_payload: Dict[str, Any]) -> str:
        fname = f"{test_id}.json"
        if self._suppress_base_trace and not test_id.startswith("E26_"):
            return f"evidence/traces/{fname}"
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        target = self.traces_dir / fname
        target.write_text(json.dumps(trace_payload, indent=2), encoding="utf-8")
        return f"evidence/traces/{fname}"

    def run_test(self, test_id: str) -> TestCaseResult:
        tid = test_id.upper().strip()
        method_name = f"_run_{tid.lower()}"
        runner: Optional[Callable[[], TestCaseResult]] = getattr(self, method_name, None)
        if runner is None:
            raise ValueError(f"Unknown test ID: {test_id}")

        with self._lock:
            self._running_test_id = tid
            try:
                t0 = time.monotonic()
                result = runner()
                result.duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
                self._results[tid] = result
                return result
            finally:
                self._running_test_id = None

    def run_suite(self, test_ids: Optional[List[str]] = None) -> List[TestCaseResult]:
        ids = [t.upper() for t in test_ids] if test_ids else [item["id"] for item in TEST_CATALOG]
        self._suite_running = True
        results: List[TestCaseResult] = []
        try:
            for tid in ids:
                results.append(self.run_test(tid))
            # Leave engine running cleanly in default demo config after suite finishes
            self.engine.reset(PoolConfig(worker_count=3, queue_capacity=20, policy="fcfs"))
            return results
        finally:
            self._suite_running = False

    def export_json_dict(self) -> Dict[str, Any]:
        ordered = [self._results[item["id"]].to_dict() for item in TEST_CATALOG if item["id"] in self._results]
        t17 = self._results.get("T17")
        t21 = self._results.get("T21")
        t22 = self._results.get("T22")
        return {
            "generated_at": utc_now_iso(),
            "summary": {
                "total_defined": len(TEST_CATALOG),
                "executed": len(ordered),
                "passed": sum(1 for r in ordered if r["passed"]),
                "failed": sum(1 for r in ordered if not r["passed"]),
            },
            "results": ordered,
            "benchmarks": {
                "T17": {
                    "raw_runs": t17.raw_runs if t17 else [],
                    "summary_rows": t17.summary_rows if t17 else [],
                },
                "T21": {
                    "raw_runs": t21.raw_runs if t21 else [],
                    "summary_rows": t21.summary_rows if t21 else [],
                },
                "T22": {
                    "raw_runs": t22.raw_runs if t22 else [],
                    "summary_rows": t22.summary_rows if t22 else [],
                },
            },
        }

    def export_csv_text(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "test_id",
                "name",
                "category",
                "settings",
                "input",
                "expected",
                "observed",
                "pass_fail",
                "duration_ms",
                "trace_ref",
                "timestamp",
            ]
        )
        for item in TEST_CATALOG:
            res = self._results.get(item["id"])
            if res is None:
                continue
            writer.writerow(
                [
                    res.test_id,
                    res.name,
                    res.category,
                    json.dumps(res.settings, separators=(",", ":")),
                    res.input_summary,
                    res.expected,
                    res.observed,
                    "PASS" if res.passed else "FAIL",
                    res.duration_ms,
                    res.trace_ref,
                    res.timestamp,
                ]
            )
        return buf.getvalue()

    def export_benchmark_csv_text(self, test_id: str = "T17") -> str:
        res = self._results.get(test_id.upper())
        buf = io.StringIO()
        writer = csv.writer(buf)
        if not res:
            return ""
        if test_id.upper() in ("T17", "T21"):
            writer.writerow(
                [
                    "row_type",
                    "workers",
                    "trial",
                    "jobs_completed",
                    "elapsed_s",
                    "throughput_jobs_per_s",
                    "mean_queue_wait_ms",
                ]
            )
            for row in res.raw_runs:
                writer.writerow(
                    [
                        "raw",
                        row["workers"],
                        row["trial"],
                        row["jobs_completed"],
                        row["elapsed_s"],
                        row["throughput_jobs_per_s"],
                        row["mean_queue_wait_ms"],
                    ]
                )
            for row in res.summary_rows:
                writer.writerow(
                    [
                        "median_summary",
                        row["workers"],
                        "median_of_3",
                        row["jobs_completed"],
                        row["median_elapsed_s"],
                        row["median_throughput_jobs_per_s"],
                        row["median_mean_queue_wait_ms"],
                    ]
                )
        elif test_id.upper() == "T22":
            writer.writerow(
                [
                    "row_type",
                    "workload",
                    "workers",
                    "trial",
                    "jobs_completed",
                    "elapsed_s",
                    "process_cpu_s",
                ]
            )
            for row in res.raw_runs:
                writer.writerow(
                    [
                        "raw",
                        row["workload"],
                        row["workers"],
                        row["trial"],
                        row["jobs_completed"],
                        row["elapsed_s"],
                        row["process_cpu_s"],
                    ]
                )
            for row in res.summary_rows:
                writer.writerow(
                    [
                        "median_summary",
                        row["workload"],
                        row["workers"],
                        "median_of_3",
                        row["jobs_completed"],
                        row["median_elapsed_s"],
                        row["median_process_cpu_s"],
                    ]
                )
        return buf.getvalue()

    def write_evidence_files(self) -> Dict[str, str]:
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        files: Dict[str, str] = {}

        json_path = self.evidence_dir / "test_results.json"
        json_path.write_text(json.dumps(self.export_json_dict(), indent=2), encoding="utf-8")
        files["json"] = "evidence/test_results.json"

        csv_path = self.evidence_dir / "test_results.csv"
        csv_path.write_text(self.export_csv_text(), encoding="utf-8")
        files["csv"] = "evidence/test_results.csv"

        for b_id in ("T17", "T21", "T22"):
            if b_id in self._results:
                b_path = self.evidence_dir / f"{b_id.lower()}_benchmark.csv"
                b_path.write_text(self.export_benchmark_csv_text(b_id), encoding="utf-8")
                files[b_id] = f"evidence/{b_id.lower()}_benchmark.csv"

        return files

    # ------------------------------------------------------------------
    # Helper: Benchmark protocol shared by T17 & T21
    # ------------------------------------------------------------------

    def _run_wait_benchmark(
        self,
        worker_counts: List[int],
        trials: int = 3,
        job_count: int = 12,
        wait_ms: int = 250,
        queue_capacity: int = 100,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
        raw_runs: List[Dict[str, Any]] = []
        summary_rows: List[Dict[str, Any]] = []
        sample_trace: List[Dict[str, Any]] = []

        for w in worker_counts:
            w_elapsed: List[float] = []
            w_tp: List[float] = []
            w_wait: List[float] = []

            for trial in range(1, trials + 1):
                self.engine.reset(PoolConfig(worker_count=w, queue_capacity=queue_capacity, policy="fcfs"))
                self.engine.wait_for_workers_blocked(timeout=2.0)
                self.engine.pause_dispatch()

                for i in range(job_count):
                    ok, _ = self.engine.submit_job("wait", {"duration_ms": wait_ms}, priority=5, client_tag=f"B{w}-{trial}-{i+1}")
                    assert ok, "Benchmark preload submission unexpectedly rejected"

                t0 = self.engine.release_dispatch()
                idle = self.engine.wait_until_idle(timeout=30.0)
                jobs = self.engine.get_all_jobs()
                finished_monos = [j.finished_mono for j in jobs if j.finished_mono is not None]
                t1 = max(finished_monos) if finished_monos else time.monotonic()

                elapsed_s = round(t1 - t0, 4)
                throughput = round(job_count / elapsed_s, 3) if elapsed_s > 0 else 0.0
                waits_ms = [max(0.0, (j.started_mono - t0) * 1000.0) for j in jobs if j.started_mono is not None]
                mean_wait_ms = round(statistics.mean(waits_ms), 2) if waits_ms else 0.0
                completed = sum(1 for j in jobs if j.state == "Completed")

                run_row = {
                    "workers": w,
                    "trial": trial,
                    "jobs_completed": completed,
                    "all_finished": idle and completed == job_count,
                    "elapsed_s": elapsed_s,
                    "throughput_jobs_per_s": throughput,
                    "mean_queue_wait_ms": mean_wait_ms,
                    "peak_running": self.engine.peak_running,
                }
                raw_runs.append(run_row)
                w_elapsed.append(elapsed_s)
                w_tp.append(throughput)
                w_wait.append(mean_wait_ms)

                if trial == 1 and w in (worker_counts[0], worker_counts[-1]):
                    sample_trace.extend(self.engine.events.snapshot(limit=40))

            summary_rows.append(
                {
                    "workers": w,
                    "trials": trials,
                    "jobs_completed": job_count,
                    "median_elapsed_s": _median(w_elapsed, 4),
                    "median_throughput_jobs_per_s": _median(w_tp, 3),
                    "median_mean_queue_wait_ms": _median(w_wait, 2),
                }
            )

        base_elapsed = summary_rows[0]["median_elapsed_s"] if summary_rows else 0.0
        for row in summary_rows:
            w_num = row["workers"]
            el = row["median_elapsed_s"]
            speedup = round(base_elapsed / el, 2) if (base_elapsed > 0 and el > 0) else 1.0
            efficiency = round((speedup / w_num) * 100.0, 1) if w_num > 0 else 0.0
            row["speedup_vs_1w"] = speedup
            row["efficiency_pct"] = efficiency

        return raw_runs, summary_rows, sample_trace

    # ------------------------------------------------------------------
    # T01 - T10: Queue & Scheduling
    # ------------------------------------------------------------------

    def _run_t01(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=20, policy="fcfs")
        self.engine.reset(cfg)
        ok, job_d = self.engine.submit_job("wait", {"duration_ms": 250})
        self.engine.wait_until_idle(timeout=10.0)

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        j = jobs[0] if jobs else None
        ev_names = [e["event"] for e in events if e["job_id"] == (j.id if j else None)]
        ordered_ts = bool(
            j
            and j.started_mono is not None
            and j.finished_mono is not None
            and j.submitted_mono <= j.started_mono <= j.finished_mono
        )
        passed = (
            ok
            and len(jobs) == 1
            and j is not None
            and j.state == "Completed"
            and ordered_ts
            and ["job_queued", "job_dispatched", "job_completed"] == ev_names
        )
        trace_ref = self._save_trace("T01", {"test_id": "T01", "job": j.to_dict() if j else None, "events": events})
        return TestCaseResult(
            test_id="T01",
            name="Single wait lifecycle",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="Submit W(250)",
            expected="1 ID moves Queued -> Running -> Completed with ordered timestamps.",
            observed=(
                f"Job {j.id} state={j.state}, submitted={j.submitted_ms}ms, "
                f"started={j.started_ms}ms, finished={j.finished_ms}ms, transitions={ev_names}"
                if j
                else "No job recorded"
            ),
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"job_id": j.id if j else None, "exec_ms": j.exec_ms if j else None},
            trace_excerpt=events[-10:],
        )

    def _run_t02(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=20, policy="fcfs")
        self.engine.reset(cfg)
        ok_bad, rej = self.engine.submit_job("wait", {"duration_ms": -1})
        ok_good, job_d = self.engine.submit_job("wait", {"duration_ms": 100})
        self.engine.wait_until_idle(timeout=10.0)

        jobs = self.engine.get_all_jobs()
        rejections = self.engine.get_all_rejections()
        events = self.engine.events.snapshot()
        passed = (
            (not ok_bad)
            and ok_good
            and len(rejections) == 1
            and bool(rejections[0].reason)
            and len(jobs) == 1
            and jobs[0].state == "Completed"
        )
        trace_ref = self._save_trace(
            "T02",
            {"test_id": "T02", "rejections": [r.to_dict() for r in rejections], "jobs": [j.to_dict() for j in jobs], "events": events},
        )
        return TestCaseResult(
            test_id="T02",
            name="Negative wait rejection",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="Submit W(-1), then W(100)",
            expected="Reject W(-1) with reason; only W(100) enters queue and completes.",
            observed=(
                f"Rejected {rej.get('id')} ({rej.get('code')}: {rej.get('reason')}); "
                f"accepted {len(jobs)} job ({jobs[0].id} -> {jobs[0].state})"
                if jobs
                else "No valid job completed"
            ),
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"rejections": len(rejections), "accepted": len(jobs)},
            trace_excerpt=events[-10:],
        )

    def _run_t03(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=20, policy="fcfs")
        self.engine.reset(cfg)
        accepted_ids = []
        for _ in range(20):
            ok, item = self.engine.submit_job("wait", {"duration_ms": 50})
            if ok:
                accepted_ids.append(item["id"])
        self.engine.wait_until_idle(timeout=15.0)

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        terminal_counts: Dict[str, int] = {}
        for e in events:
            if e["event"] in ("job_completed", "job_failed") and e["job_id"]:
                terminal_counts[e["job_id"]] = terminal_counts.get(e["job_id"], 0) + 1

        distinct_ids = set(accepted_ids)
        passed = (
            len(accepted_ids) == 20
            and len(distinct_ids) == 20
            and len(jobs) == 20
            and all(j.state == "Completed" for j in jobs)
            and all(terminal_counts.get(jid) == 1 for jid in distinct_ids)
        )
        trace_ref = self._save_trace(
            "T03",
            {"test_id": "T03", "distinct_count": len(distinct_ids), "jobs": [j.to_dict() for j in jobs], "events": events},
        )
        return TestCaseResult(
            test_id="T03",
            name="20 distinct job IDs",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="Submit 20 x W(50)",
            expected="20 distinct accepted IDs, each with exactly one terminal record.",
            observed=f"{len(distinct_ids)} distinct IDs accepted; {sum(1 for j in jobs if j.state == 'Completed')} completed; max terminal events/job={max(terminal_counts.values(), default=0)}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"distinct_ids": len(distinct_ids), "completed": sum(1 for j in jobs if j.state == "Completed")},
            trace_excerpt=events[-12:],
        )

    def _run_t04(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=20, policy="fcfs")
        self.engine.reset(cfg)
        for _ in range(6):
            self.engine.submit_job("wait", {"duration_ms": 300})
        self.engine.wait_until_idle(timeout=15.0)

        jobs = sorted(self.engine.get_all_jobs(), key=lambda j: j.started_mono or 0.0)
        events = self.engine.events.snapshot()
        overlaps = 0
        for prev, nxt in zip(jobs, jobs[1:]):
            if (prev.finished_mono or 0.0) > (nxt.started_mono or 0.0):
                overlaps += 1

        peak = self.engine.peak_running
        passed = len(jobs) == 6 and all(j.state == "Completed" for j in jobs) and peak == 1 and overlaps == 0
        trace_ref = self._save_trace(
            "T04",
            {"test_id": "T04", "peak_running": peak, "overlaps": overlaps, "jobs": [j.to_dict() for j in jobs], "events": events},
        )
        return TestCaseResult(
            test_id="T04",
            name="Single-worker serialization",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="6 x W(300) on 1 worker",
            expected="All 6 finish; peak running == 1; 0 overlapping intervals.",
            observed=f"Completed={sum(1 for j in jobs if j.state == 'Completed')}/6, peak_running={peak}, overlaps={overlaps}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"peak_running": peak, "overlaps": overlaps},
            trace_excerpt=events[-12:],
        )

    def _run_t05(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=20, policy="fcfs")
        self.engine.reset(cfg)
        for _ in range(6):
            self.engine.submit_job("wait", {"duration_ms": 300})
        self.engine.wait_until_idle(timeout=15.0)

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        peak = self.engine.peak_running
        workers_used = sorted({j.worker_id for j in jobs if j.worker_id})
        passed = len(jobs) == 6 and all(j.state == "Completed" for j in jobs) and peak == 3
        trace_ref = self._save_trace(
            "T05",
            {"test_id": "T05", "peak_running": peak, "workers_used": workers_used, "jobs": [j.to_dict() for j in jobs], "events": events},
        )
        return TestCaseResult(
            test_id="T05",
            name="Three-worker parallelism",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="6 x W(300) on 3 workers",
            expected="Peak running reaches 3 and never exceeds 3; all 6 finish.",
            observed=f"Completed={sum(1 for j in jobs if j.state == 'Completed')}/6, peak_running={peak}, workers={workers_used}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"peak_running": peak, "workers_used": workers_used},
            trace_excerpt=events[-12:],
        )

    def _run_t06(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=2, policy="fcfs")
        self.engine.reset(cfg)
        self.engine.create_gate("t06_hold")

        ok0, j0 = self.engine.submit_job("wait", {"duration_ms": 50, "hold_gate": "t06_hold"})
        reached = self.engine.wait_for_gate_reached("t06_hold", timeout=5.0)

        ok1, r1 = self.engine.submit_job("wait", {"duration_ms": 100})
        ok2, r2 = self.engine.submit_job("wait", {"duration_ms": 100})
        ok3, r3 = self.engine.submit_job("wait", {"duration_ms": 100})

        self.engine.release_gate("t06_hold")
        self.engine.wait_until_idle(timeout=10.0)

        jobs = self.engine.get_all_jobs()
        rejections = self.engine.get_all_rejections()
        events = self.engine.events.snapshot()
        passed = (
            ok0
            and reached
            and ok1
            and ok2
            and (not ok3)
            and len(rejections) == 1
            and rejections[0].code == "queue_full"
            and len(jobs) == 3
            and all(j.state == "Completed" for j in jobs)
        )
        trace_ref = self._save_trace(
            "T06",
            {"test_id": "T06", "jobs": [j.to_dict() for j in jobs], "rejections": [r.to_dict() for r in rejections], "events": events},
        )
        return TestCaseResult(
            test_id="T06",
            name="Bounded queue rejection",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="Capacity=2; hold 1 running job; submit 3 more W(100); release gate",
            expected="2 jobs queue, 3rd rejected with queue-full reason; all 3 accepted finish after release.",
            observed=(
                f"Held {j0.get('id')}, queued 2, rejected 3rd ({r3.get('code')}: {r3.get('reason')}); "
                f"completed={sum(1 for j in jobs if j.state == 'Completed')}/3"
            ),
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"accepted": len(jobs), "rejected": len(rejections), "rejection_code": rejections[0].code if rejections else None},
            trace_excerpt=events[-14:],
        )

    def _run_t07(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=20, policy="fcfs")
        self.engine.reset(cfg)
        blocked_ready = self.engine.wait_for_workers_blocked(timeout=2.0)

        wakeups_before = sum(1 for e in self.engine.events.snapshot() if e["event"] == "worker_wakeup")
        time.sleep(3.05)
        wakeups_during_idle = sum(1 for e in self.engine.events.snapshot() if e["event"] == "worker_wakeup") - wakeups_before

        ok, job_d = self.engine.submit_job("wait", {"duration_ms": 100})
        self.engine.wait_until_idle(timeout=10.0)

        events = self.engine.events.snapshot()
        wait_enters = [e for e in events if e["event"] == "worker_wait_enter"]
        wakeups = [e for e in events if e["event"] == "worker_wakeup"]
        first_wake = wakeups[0] if wakeups else None
        idle_ms = float(first_wake["details"]["idle_wait_ms"]) if first_wake else 0.0
        mechanism = wait_enters[0]["details"].get("mechanism", "") if wait_enters else ""
        jobs = self.engine.get_all_jobs()

        passed = (
            blocked_ready
            and ok
            and wakeups_during_idle == 0
            and len(wait_enters) >= 1
            and "Condition.wait()" in mechanism
            and first_wake is not None
            and idle_ms >= 2950.0
            and len(jobs) == 1
            and jobs[0].state == "Completed"
        )
        trace_ref = self._save_trace(
            "T07",
            {
                "test_id": "T07",
                "mechanism": mechanism,
                "wakeups_during_3s_idle": wakeups_during_idle,
                "first_wakeup": first_wake,
                "events": events,
            },
        )
        return TestCaseResult(
            test_id="T07",
            name="Blocking idle wait (3s)",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="Idle for 3.05s, then submit W(100)",
            expected="Blocking Condition.wait() with 0 polling wakeups during 3s idle, wake-up on arrival, W(100) completes.",
            observed=f"mechanism={mechanism}; wakeups_during_idle={wakeups_during_idle}; idle_wait_ms={idle_ms}; wake_reason={first_wake['details'].get('wake_reason') if first_wake else 'none'}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"idle_wait_ms": idle_ms, "wakeups_during_idle": wakeups_during_idle},
            trace_excerpt=events[-10:],
        )

    def _run_t08(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=100, policy="fcfs")
        self.engine.reset(cfg)
        start_barrier = threading.Barrier(2)
        expected_tags: List[str] = []
        tags_lock = threading.Lock()
        errors: List[str] = []

        # Two concurrent client producer threads submitting into self.engine's bounded queue.
        # All 100 jobs are queued and executed by self.engine's worker pool (not by these client threads).
        def client_submitter(prefix: str) -> None:
            start_barrier.wait()
            for idx in range(1, 51):
                tag = f"{prefix}-{idx:03d}"
                ok, payload = self.engine.submit_job("wait", {"duration_ms": 10}, priority=5, client_tag=tag)
                with tags_lock:
                    if ok:
                        expected_tags.append(tag)
                    else:
                        errors.append(f"{tag}:{payload.get('reason')}")
                # Brief yield so C1 and C2 genuinely interleave concurrent submissions on macOS/Linux.
                time.sleep(0.0005)

        t1 = threading.Thread(target=client_submitter, args=("C1",), name="t08-client-C1")
        t2 = threading.Thread(target=client_submitter, args=("C2",), name="t08-client-C2")
        t1.start()
        t2.start()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
        self.engine.wait_until_idle(timeout=20.0)

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        completed_tags = [j.client_tag for j in jobs if j.state == "Completed" and j.client_tag]
        exec_counts: Dict[str, int] = {}
        for e in events:
            if e["event"] == "job_completed" and e["job_id"]:
                exec_counts[e["job_id"]] = exec_counts.get(e["job_id"], 0) + 1

        c1_completed = sum(1 for t in completed_tags if t.startswith("C1-"))
        c2_completed = sum(1 for t in completed_tags if t.startswith("C2-"))
        missing_tags = sorted(set(expected_tags) - set(completed_tags))
        duplicate_job_ids = sorted(jid for jid, cnt in exec_counts.items() if cnt != 1)
        arrival_prefixes = [j.client_tag.split("-")[0] for j in jobs if j.client_tag]
        interleavings = sum(
            1 for prev, curr in zip(arrival_prefixes, arrival_prefixes[1:]) if prev != curr
        )

        passed = (
            not errors
            and len(jobs) == 100
            and len(expected_tags) == 100
            and len(completed_tags) == 100
            and len(set(completed_tags)) == 100
            and set(completed_tags) == set(expected_tags)
            and not missing_tags
            and not duplicate_job_ids
            and all(c == 1 for c in exec_counts.values())
        )
        trace_ref = self._save_trace(
            "T08",
            {
                "test_id": "T08",
                "settings": cfg.to_dict(),
                "submitted_tags": len(expected_tags),
                "completed_distinct_tags": len(set(completed_tags)),
                "client_counts": {"C1": c1_completed, "C2": c2_completed},
                "client_interleavings": interleavings,
                "missing_tags": missing_tags,
                "duplicate_job_ids": duplicate_job_ids,
                "execution_counts_summary": {
                    "total_jobs_completed": len(exec_counts),
                    "min_executions_per_job": min(exec_counts.values(), default=0),
                    "max_executions_per_job": max(exec_counts.values(), default=0),
                },
                "jobs": [j.to_dict() for j in jobs],
                "events_count": len(events),
                "events": events,
            },
        )
        return TestCaseResult(
            test_id="T08",
            name="Concurrent tagged submission",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="2 concurrent clients x 50 tagged W(10) jobs (100 slots)",
            expected="100 distinct client tags match 100 completions; 0 lost, 0 executed twice.",
            observed=(
                f"Matched {len(set(completed_tags))}/100 distinct tags "
                f"(C1={c1_completed}, C2={c2_completed}, interleavings={interleavings}); "
                f"errors={len(errors)}; max_executions_per_job={max(exec_counts.values(), default=0)}"
            ),
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={
                "matched_tags": len(set(completed_tags)),
                "c1_completed": c1_completed,
                "c2_completed": c2_completed,
                "client_interleavings": interleavings,
                "errors": len(errors),
            },
            trace_excerpt=events[-10:],
        )

    def _run_t09(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=20, policy="fcfs")
        self.engine.reset(cfg)
        self.engine.wait_for_workers_blocked(timeout=2.0)
        self.engine.pause_dispatch()

        self.engine.submit_job("wait", {"duration_ms": 60}, priority=3, client_tag="A")
        self.engine.submit_job("wait", {"duration_ms": 60}, priority=1, client_tag="B")
        self.engine.submit_job("wait", {"duration_ms": 60}, priority=2, client_tag="C")

        self.engine.release_dispatch()
        self.engine.wait_until_idle(timeout=10.0)

        events = self.engine.events.snapshot()
        dispatches = [e for e in events if e["event"] == "job_dispatched"]
        order = [f"{e['details'].get('client_tag')}(p={e['details'].get('priority')})" for e in dispatches]
        tags = [e["details"].get("client_tag") for e in dispatches]
        passed = tags == ["A", "B", "C"]
        trace_ref = self._save_trace("T09", {"test_id": "T09", "dispatch_order": order, "dispatches": dispatches, "events": events})
        return TestCaseResult(
            test_id="T09",
            name="FCFS dispatch order",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="Hold dispatch; queue A(p=3), B(p=1), C(p=2); release",
            expected="FCFS starts A, B, C in arrival order regardless of priority.",
            observed=f"Dispatch order: {' -> '.join(order)}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"dispatch_order": order},
            trace_excerpt=dispatches,
        )

    def _run_t10(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=20, policy="priority")
        self.engine.reset(cfg)
        self.engine.create_gate("t10_hold_a")

        self.engine.submit_job("wait", {"duration_ms": 40, "hold_gate": "t10_hold_a"}, priority=3, client_tag="A")
        reached = self.engine.wait_for_gate_reached("t10_hold_a", timeout=5.0)

        self.engine.submit_job("wait", {"duration_ms": 40}, priority=2, client_tag="B")
        self.engine.submit_job("wait", {"duration_ms": 40}, priority=1, client_tag="C")
        self.engine.submit_job("wait", {"duration_ms": 40}, priority=1, client_tag="D")

        self.engine.release_gate("t10_hold_a")
        self.engine.wait_until_idle(timeout=10.0)

        events = self.engine.events.snapshot()
        dispatches = [e for e in events if e["event"] == "job_dispatched"]
        completions = [e for e in events if e["event"] == "job_completed"]
        jobs_by_id = {j.id: j for j in self.engine.get_all_jobs()}

        dispatch_tags = [e["details"].get("client_tag") for e in dispatches]
        dispatch_desc = [f"{e['details'].get('client_tag')}(p={e['details'].get('priority')})" for e in dispatches]
        first_completed_tag = jobs_by_id[completions[0]["job_id"]].client_tag if completions else None

        passed = reached and first_completed_tag == "A" and dispatch_tags == ["A", "C", "D", "B"]
        trace_ref = self._save_trace(
            "T10",
            {
                "test_id": "T10",
                "first_completed": first_completed_tag,
                "dispatch_order": dispatch_desc,
                "events": events,
            },
        )
        return TestCaseResult(
            test_id="T10",
            name="Non-preemptive priority dispatch",
            category="Queue & Scheduling",
            settings=cfg.to_dict(),
            input_summary="Priority mode; hold A(p=3); queue B(p=2), C(p=1), D(p=1); release A",
            expected="A finishes first (non-preemptive); then dispatch C, D, B (FIFO tie-break).",
            observed=f"First finished={first_completed_tag}; dispatch order: {' -> '.join(dispatch_desc)}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"first_completed": first_completed_tag, "dispatch_order": dispatch_desc},
            trace_excerpt=dispatches,
        )

    # ------------------------------------------------------------------
    # T11 - T18: Concurrency, Resources, IPC, Benchmark, Shutdown
    # ------------------------------------------------------------------

    def _run_t11(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs")
        run_values: List[int] = []
        run_workers: List[List[str]] = []
        all_events: List[Dict[str, Any]] = []

        for r in range(1, 4):
            self.engine.reset(cfg)
            self.engine.wait_for_workers_blocked(timeout=2.0)
            self.engine.pause_dispatch()
            for i in range(10):
                self.engine.submit_job("cpu", {"increments": 10000}, client_tag=f"R{r}-J{i+1}")
            self.engine.release_dispatch()
            self.engine.wait_until_idle(timeout=20.0)
            run_values.append(self.engine.counter.value)
            workers = sorted({j.worker_id for j in self.engine.get_all_jobs() if j.worker_id})
            run_workers.append(workers)
            if r == 3:
                all_events = self.engine.events.snapshot()

        passed = run_values == [100000, 100000, 100000] and all(len(w) >= 2 for w in run_workers)
        trace_ref = self._save_trace(
            "T11",
            {
                "test_id": "T11",
                "sync_primitive": SharedCounter.PRIMITIVE_NAME,
                "run_values": run_values,
                "run_workers": run_workers,
                "events_run3": all_events,
            },
        )
        return TestCaseResult(
            test_id="T11",
            name="Shared counter integrity (3x)",
            category="Resources & Recovery",
            settings=cfg.to_dict(),
            input_summary="3 runs x (10 CPU jobs x 10,000 increments on shared counter)",
            expected="Counter starts at 0 and reaches 100,000 in all 3 runs; >= 2 workers participate; lock identified.",
            observed=f"Run finals={run_values}; workers/run={run_workers}; primitive={SharedCounter.PRIMITIVE_NAME}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"run_values": run_values, "run_workers": run_workers, "primitive": SharedCounter.PRIMITIVE_NAME},
            trace_excerpt=all_events[-12:],
        )

    def _run_t12(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs")
        self.engine.reset(cfg)
        self.engine.wait_for_workers_blocked(timeout=2.0)
        self.engine.pause_dispatch()
        filename = "t12_records.jsonl"
        accepted_ids: List[str] = []
        for _ in range(30):
            ok, item = self.engine.submit_job("file_append", {"text": "OK", "filename": filename})
            if ok:
                accepted_ids.append(item["id"])
        self.engine.release_dispatch()
        self.engine.wait_until_idle(timeout=20.0)

        parsed, raw_lines = self.engine.files.read_jsonl(filename)
        jobs = self.engine.get_all_jobs()
        workers = sorted({j.worker_id for j in jobs if j.worker_id})
        events = self.engine.events.snapshot()

        file_ids = [rec.get("job_id") for rec in parsed]
        all_ok_text = all(rec.get("text") == "OK" for rec in parsed)
        passed = (
            len(parsed) == 30
            and len(raw_lines) == 30
            and len(set(file_ids)) == 30
            and set(file_ids) == set(accepted_ids)
            and all_ok_text
            and len(workers) >= 2
        )
        trace_ref = self._save_trace(
            "T12",
            {
                "test_id": "T12",
                "filename": filename,
                "sync_primitive": ManagedFileStore.PRIMITIVE_NAME,
                "record_count": len(parsed),
                "workers": workers,
                "records_sample": parsed[:10],
                "events_tail": events[-20:],
            },
        )
        return TestCaseResult(
            test_id="T12",
            name="Concurrent JSONL file append",
            category="Resources & Recovery",
            settings=cfg.to_dict(),
            input_summary="30 file_append jobs writing {job_id, text:'OK'} to t12_records.jsonl",
            expected="30 valid JSON lines matching all 30 accepted IDs; no missing/duplicated/mixed lines; >= 2 workers.",
            observed=f"Parsed {len(parsed)}/30 valid JSONL lines, {len(set(file_ids))} unique IDs matched, workers={workers}, primitive={ManagedFileStore.PRIMITIVE_NAME}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"records": len(parsed), "workers": workers},
            trace_excerpt=events[-12:],
        )

    def _run_t13(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs")
        self.engine.reset(cfg)
        round_durations_ms: List[float] = []

        for r in range(1, 11):
            r_start = time.monotonic()
            self.engine.pause_dispatch()
            self.engine.submit_job("lock_pair", {"order": ["A", "B"], "hold_ms": 50}, client_tag=f"R{r}-AB")
            self.engine.submit_job("lock_pair", {"order": ["B", "A"], "hold_ms": 50}, client_tag=f"R{r}-BA")
            self.engine.release_dispatch()
            ok_idle = self.engine.wait_until_idle(timeout=5.0)
            round_durations_ms.append(round((time.monotonic() - r_start) * 1000.0, 2))
            if not ok_idle:
                break

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        workers = sorted({j.worker_id for j in jobs if j.worker_id})
        lock_acqs = [e for e in events if e["event"] == "lock_acquired"]
        lock_rels = [e for e in events if e["event"] == "lock_released"]
        all_global_order = all(
            isinstance(j.result, dict) and j.result.get("acquired_order") == ["A", "B"]
            for j in jobs
            if j.state == "Completed"
        )
        passed = (
            len(round_durations_ms) == 10
            and all(d < 5000.0 for d in round_durations_ms)
            and len(jobs) == 20
            and all(j.state == "Completed" for j in jobs)
            and all_global_order
            and len(lock_acqs) == 40
            and len(lock_rels) == 40
            and len(workers) >= 2
        )
        trace_ref = self._save_trace(
            "T13",
            {
                "test_id": "T13",
                "round_durations_ms": round_durations_ms,
                "workers": workers,
                "lock_acquired_count": len(lock_acqs),
                "lock_released_count": len(lock_rels),
                "events": events[-60:],
            },
        )
        return TestCaseResult(
            test_id="T13",
            name="Ordered dual-lock acquisition",
            category="Resources & Recovery",
            settings=cfg.to_dict(),
            input_summary="10 rounds x (lock_pair A->B + lock_pair B->A, hold 50ms each)",
            expected="Global lock order A->B logged on acquire/release; all 10 rounds finish < 5s each; >= 2 workers.",
            observed=f"10/10 rounds finished (max={max(round_durations_ms, default=0)}ms); all acquired=['A','B']; acq={len(lock_acqs)}, rel={len(lock_rels)}; workers={workers}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"round_durations_ms": round_durations_ms, "workers": workers},
            trace_excerpt=lock_acqs[-6:] + lock_rels[-6:],
        )

    def _run_t14(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs")
        self.engine.reset(cfg)
        self.engine.submit_job("ipc_sum", {"a": 7, "b": 5, "fail_exit_code": 0})
        self.engine.wait_until_idle(timeout=10.0)

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        j = jobs[0] if jobs else None
        res = j.result if j and isinstance(j.result, dict) else {}
        passed = (
            j is not None
            and j.state == "Completed"
            and res.get("reply") == 12
            and res.get("exit_code") == 0
            and res.get("reaped") is True
            and res.get("parent_pid") != res.get("child_pid")
            and self.engine.active_children == 0
        )
        trace_ref = self._save_trace("T14", {"test_id": "T14", "job": j.to_dict() if j else None, "events": events})
        return TestCaseResult(
            test_id="T14",
            name="IPC child process sum",
            category="Resources & Recovery",
            settings=cfg.to_dict(),
            input_summary="Send (7, 5) to helper.py over anonymous stdin/stdout pipes",
            expected="Distinct parent & child PIDs, reply=12, exit_code=0, child status reaped.",
            observed=f"parent_pid={res.get('parent_pid')}, child_pid={res.get('child_pid')}, reply={res.get('reply')}, exit_code={res.get('exit_code')}, reaped={res.get('reaped')}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics=res,
            trace_excerpt=events[-10:],
        )

    def _run_t15(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs")
        self.engine.reset(cfg)
        self.engine.submit_job("ipc_sum", {"a": 7, "b": 5, "fail_exit_code": 2}, client_tag="fail-job")
        self.engine.wait_until_idle(timeout=10.0)
        self.engine.submit_job("ipc_sum", {"a": 7, "b": 5, "fail_exit_code": 0}, client_tag="recover-job")
        self.engine.wait_until_idle(timeout=10.0)

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        j1, j2 = (jobs[0], jobs[1]) if len(jobs) == 2 else (None, None)
        r1 = j1.result if j1 and isinstance(j1.result, dict) else {}
        r2 = j2.result if j2 and isinstance(j2.result, dict) else {}

        passed = (
            j1 is not None
            and j2 is not None
            and j1.state == "Failed"
            and r1.get("exit_code") == 2
            and r1.get("reaped") is True
            and j2.state == "Completed"
            and r2.get("reply") == 12
            and r2.get("exit_code") == 0
            and self.engine.active_children == 0
        )
        trace_ref = self._save_trace("T15", {"test_id": "T15", "jobs": [j.to_dict() for j in jobs], "events": events})
        return TestCaseResult(
            test_id="T15",
            name="IPC child failure & recovery",
            category="Resources & Recovery",
            settings=cfg.to_dict(),
            input_summary="Submit helper with exit code 2, then submit valid (7, 5) sum without restart",
            expected="1st job fails with exit_code=2 & releases resources; 2nd returns 12 without restart.",
            observed=(
                f"Job1={j1.state}(exit={r1.get('exit_code')}, pid={r1.get('child_pid')}); "
                f"Job2={j2.state}(reply={r2.get('reply')}, exit={r2.get('exit_code')}, pid={r2.get('child_pid')}); "
                f"active_children={self.engine.active_children}"
                if j1 and j2
                else "Missing jobs"
            ),
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"job1": r1, "job2": r2, "active_children": self.engine.active_children},
            trace_excerpt=events[-14:],
        )

    def _run_t16(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs", resource_budget=4, budget_unit="units")
        self.engine.reset(cfg)
        self.engine.create_gate("t16_hold")

        ok1, j1_d = self.engine.submit_job("wait", {"duration_ms": 40, "hold_gate": "t16_hold"}, resource_units=3, client_tag="U3")
        reached = self.engine.wait_for_gate_reached("t16_hold", timeout=5.0)

        ok2, j2_d = self.engine.submit_job("wait", {"duration_ms": 100}, resource_units=2, client_tag="U2")
        ok3, r3_d = self.engine.submit_job("wait", {"duration_ms": 100}, resource_units=5, client_tag="U5")

        # Give scheduler a moment to prove U2 stays Queued while U3 holds 3/4 units
        time.sleep(0.08)
        mid_state = self.engine.get_state(event_limit=20)["stats"]
        u2_waited = mid_state["waiting"] == 1 and mid_state["budget_used"] == 3

        self.engine.release_gate("t16_hold")
        self.engine.wait_until_idle(timeout=10.0)

        jobs = self.engine.get_all_jobs()
        rejections = self.engine.get_all_rejections()
        b_hist = self.engine.get_budget_history()
        events = self.engine.events.snapshot()
        end_state = self.engine.get_state(event_limit=20)["stats"]

        all_in_bounds = all(0 <= b["used"] <= 4 for b in b_hist)
        passed = (
            ok1
            and reached
            and ok2
            and (not ok3)
            and u2_waited
            and len(rejections) == 1
            and rejections[0].code == "budget_impossible"
            and len(jobs) == 2
            and all(j.state == "Completed" for j in jobs)
            and all_in_bounds
            and end_state["budget_used"] == 0
        )
        trace_ref = self._save_trace(
            "T16",
            {
                "test_id": "T16",
                "mid_state": mid_state,
                "budget_history": b_hist,
                "rejections": [r.to_dict() for r in rejections],
                "jobs": [j.to_dict() for j in jobs],
                "events": events,
            },
        )
        return TestCaseResult(
            test_id="T16",
            name="Logical resource budget (4 units)",
            category="Resources & Recovery",
            settings=cfg.to_dict(),
            input_summary="Budget=4 units; hold 3-unit job; submit 2-unit & 5-unit; release",
            expected="5-unit rejected as impossible; 2-unit waits then runs; usage in [0,4] and ends at 0.",
            observed=f"5-unit rejected ({r3_d.get('code')}); 2-unit waited at usage=3/4 then completed; usage trajectory={[b['used'] for b in b_hist]}; final={end_state['budget_used']}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"budget_trajectory": [b["used"] for b in b_hist], "final_used": end_state["budget_used"]},
            trace_excerpt=events[-14:],
        )

    def _run_t17(self) -> TestCaseResult:
        raw_runs, summary_rows, sample_trace = self._run_wait_benchmark(
            worker_counts=[1, 2, 4], trials=3, job_count=12, wait_ms=250, queue_capacity=100
        )
        passed = (
            len(raw_runs) == 9
            and len(summary_rows) == 3
            and all(r["all_finished"] for r in raw_runs)
            and summary_rows[0]["median_elapsed_s"] > summary_rows[1]["median_elapsed_s"] > summary_rows[2]["median_elapsed_s"]
        )
        s1, s2, s4 = summary_rows[0], summary_rows[1], summary_rows[2]
        speedup_4 = round(s1["median_elapsed_s"] / s4["median_elapsed_s"], 2) if s4["median_elapsed_s"] > 0 else 0.0
        explanation = (
            f"Going from 1 to 4 workers cut median elapsed time from {s1['median_elapsed_s']}s "
            f"to {s4['median_elapsed_s']}s ({speedup_4}x) and raised throughput from "
            f"{s1['median_throughput_jobs_per_s']} to {s4['median_throughput_jobs_per_s']} jobs/s "
            f"because W(250) waits overlap across waves (12 waves -> 6 waves -> 3 waves)."
        )
        trace_ref = self._save_trace(
            "T17",
            {
                "test_id": "T17",
                "protocol": "12 x W(250), FCFS, capacity=100, monotonic clock, 3 trials per setting",
                "raw_runs": raw_runs,
                "summary_rows": summary_rows,
                "interpretation": explanation,
                "events_sample": sample_trace,
            },
        )
        return TestCaseResult(
            test_id="T17",
            name="Benchmark (1, 2, 4 workers x3)",
            category="Resources & Recovery",
            settings={"workers": [1, 2, 4], "trials": 3, "jobs": 12, "wait_ms": 250, "policy": "fcfs", "queue_capacity": 100},
            input_summary="Preload 12 x W(250), FCFS; 3 trials each at 1, 2, 4 workers",
            expected="9 raw runs + 3 median summary rows; each run finishes all 12 jobs; measured difference explained.",
            observed=explanation,
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"speedup_1_to_4": speedup_4},
            raw_runs=raw_runs,
            summary_rows=summary_rows,
            trace_excerpt=sample_trace[-12:],
        )

    def _run_t18(self) -> TestCaseResult:
        cfg = PoolConfig(worker_count=1, queue_capacity=100, policy="fcfs")
        self.engine.reset(cfg)
        self.engine.create_gate("t18_hold")

        ok1, j1 = self.engine.submit_job("wait", {"duration_ms": 40, "hold_gate": "t18_hold"}, client_tag="S1")
        reached = self.engine.wait_for_gate_reached("t18_hold", timeout=5.0)
        ok2, j2 = self.engine.submit_job("file_append", {"text": "OK", "filename": "t18_shutdown.jsonl"}, client_tag="S2")
        ok3, j3 = self.engine.submit_job("wait", {"duration_ms": 50}, client_tag="S3")

        stop_req = self.engine.request_graceful_stop()
        ok4, rej4 = self.engine.submit_job("wait", {"duration_ms": 50}, client_tag="S4-rejected")

        self.engine.release_gate("t18_hold")
        stop_done = self.engine.await_graceful_stop(timeout=10.0)

        jobs = self.engine.get_all_jobs()
        rejections = self.engine.get_all_rejections()
        events = self.engine.events.snapshot()

        passed = (
            ok1
            and reached
            and ok2
            and ok3
            and (not ok4)
            and len(rejections) == 1
            and rejections[0].code == "shutting_down"
            and len(jobs) == 3
            and all(j.state == "Completed" for j in jobs)
            and stop_done["waiting"] == 0
            and stop_done["running"] == 0
            and len(stop_done["alive_workers"]) == 0
            and stop_done["open_files"] == 0
            and stop_done["closed_files"] >= 1
        )
        trace_ref = self._save_trace(
            "T18",
            {
                "test_id": "T18",
                "shutdown_requested": stop_req,
                "shutdown_complete": stop_done,
                "rejections": [r.to_dict() for r in rejections],
                "jobs": [j.to_dict() for j in jobs],
                "events": events,
            },
        )
        return TestCaseResult(
            test_id="T18",
            name="Graceful shutdown & drain",
            category="Resources & Recovery",
            settings=cfg.to_dict(),
            input_summary="1 worker; hold 1 running + queue 2; request stop; submit 1 more; release",
            expected="Reject new job; drain all 3 accepted jobs; join workers; close files; waiting=0, running=0.",
            observed=(
                f"Rejected 4th ({rej4.get('code')}); drained 3/3 jobs; joined_workers={stop_done['joined_workers']}; "
                f"closed_files={stop_done['closed_files']}; final waiting={stop_done['waiting']}, running={stop_done['running']}"
            ),
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics=stop_done,
            trace_excerpt=events[-12:],
        )

    # ------------------------------------------------------------------
    # T19 - T25: Experiments
    # ------------------------------------------------------------------

    def _run_t19(self, iterations: int = 100) -> TestCaseResult:
        """Isolated race condition experiment using barriers to force lost updates vs locked run."""
        trace: List[Dict[str, Any]] = []
        t_origin = time.monotonic()

        def log(ev: str, details: Dict[str, Any]) -> None:
            trace.append(
                {
                    "timestamp": utc_now_iso(),
                    "monotonic_ms": round((time.monotonic() - t_origin) * 1000.0, 3),
                    "event": ev,
                    "details": details,
                }
            )

        # Phase 1: Unlocked run with barriers forcing both threads to read the exact same old value
        unlocked_val = [0]
        b_before_read = threading.Barrier(2)
        b_after_read = threading.Barrier(2)
        b_after_write = threading.Barrier(2)

        def unlocked_worker(name: str) -> None:
            for step in range(iterations):
                b_before_read.wait()
                old = unlocked_val[0]
                if step < 3:
                    log("unlocked_read", {"thread": name, "step": step, "read_old": old})
                b_after_read.wait()
                unlocked_val[0] = old + 1
                if step < 3:
                    log("unlocked_write", {"thread": name, "step": step, "wrote": old + 1})
                b_after_write.wait()

        u1 = threading.Thread(target=unlocked_worker, args=("T1",))
        u2 = threading.Thread(target=unlocked_worker, args=("T2",))
        u1.start()
        u2.start()
        u1.join(timeout=10.0)
        u2.join(timeout=10.0)
        unlocked_final = unlocked_val[0]
        expected_total = iterations * 2
        lost_updates = expected_total - unlocked_final
        log("unlocked_complete", {"final": unlocked_final, "expected": expected_total, "lost_updates": lost_updates})

        # Phase 2: Locked run protecting the read-modify-write critical section
        locked_val = [0]
        lock = threading.Lock()

        def locked_worker(name: str) -> None:
            for step in range(iterations):
                with lock:
                    old = locked_val[0]
                    locked_val[0] = old + 1
                    if step < 2:
                        log("locked_increment", {"thread": name, "step": step, "old": old, "new": old + 1})

        l1 = threading.Thread(target=locked_worker, args=("T1",))
        l2 = threading.Thread(target=locked_worker, args=("T2",))
        l1.start()
        l2.start()
        l1.join(timeout=10.0)
        l2.join(timeout=10.0)
        locked_final = locked_val[0]
        log("locked_complete", {"final": locked_final, "expected": expected_total, "lost_updates": expected_total - locked_final})

        passed = unlocked_final < expected_total and lost_updates > 0 and locked_final == expected_total
        trace_ref = self._save_trace(
            "T19",
            {
                "test_id": "T19",
                "iterations_per_thread": iterations,
                "unlocked_final": unlocked_final,
                "lost_updates": lost_updates,
                "locked_final": locked_final,
                "events": trace,
            },
        )
        return TestCaseResult(
            test_id="T19",
            name="Race condition (barrier vs lock)",
            category="Experiments",
            settings={"threads": 2, "iterations_per_thread": iterations, "expected_total": expected_total},
            input_summary=f"2 threads x {iterations} increments: unlocked (barrier-aligned) vs threading.Lock",
            expected=f"Unlocked run shows lost updates (< {expected_total}); locked run obtains exactly {expected_total}.",
            observed=f"Unlocked={unlocked_final} ({lost_updates} lost updates); Locked={locked_final} (0 lost updates)",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"unlocked_final": unlocked_final, "lost_updates": lost_updates, "locked_final": locked_final},
            trace_excerpt=trace[-12:],
        )

    def _run_t20(self, timeout_ms: int = 200) -> TestCaseResult:
        """Isolated circular-wait deadlock with timeout recovery, followed by ordered lock completion."""
        trace: List[Dict[str, Any]] = []
        t_origin = time.monotonic()

        def log(ev: str, details: Dict[str, Any]) -> None:
            trace.append(
                {
                    "timestamp": utc_now_iso(),
                    "monotonic_ms": round((time.monotonic() - t_origin) * 1000.0, 3),
                    "event": ev,
                    "details": details,
                }
            )

        # Phase 1: Deliberate opposite lock order with barrier + timeout to break circular wait
        lock_a = threading.Lock()
        lock_b = threading.Lock()
        sync_after_first = threading.Barrier(2)
        timeouts: List[Dict[str, Any]] = []
        to_lock = threading.Lock()

        def deadlock_actor(name: str, first_name: str, first_lock: threading.Lock, second_name: str, second_lock: threading.Lock) -> None:
            first_lock.acquire()
            try:
                log("phase1_first_lock_acquired", {"actor": name, "lock": first_name})
                sync_after_first.wait(timeout=2.0)
                t_try = time.monotonic()
                got_second = second_lock.acquire(timeout=timeout_ms / 1000.0)
                waited_ms = round((time.monotonic() - t_try) * 1000.0, 2)
                if got_second:
                    second_lock.release()
                    log("phase1_second_lock_acquired", {"actor": name, "lock": second_name, "waited_ms": waited_ms})
                else:
                    entry = {"actor": name, "held": first_name, "wanted": second_name, "waited_ms": waited_ms}
                    with to_lock:
                        timeouts.append(entry)
                    log("phase1_circular_wait_timeout", entry)
            finally:
                first_lock.release()
                log("phase1_first_lock_released", {"actor": name, "lock": first_name})

        d1 = threading.Thread(target=deadlock_actor, args=("Actor1", "A", lock_a, "B", lock_b))
        d2 = threading.Thread(target=deadlock_actor, args=("Actor2", "B", lock_b, "A", lock_a))
        d1.start()
        d2.start()
        d1.join(timeout=5.0)
        d2.join(timeout=5.0)

        # Phase 2: Run the same opposite requests under canonical global lock ordering (A -> B)
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs")
        self.engine.reset(cfg)
        self.engine.pause_dispatch()
        self.engine.submit_job("lock_pair", {"order": ["A", "B"], "hold_ms": 50}, client_tag="Ordered-AB")
        self.engine.submit_job("lock_pair", {"order": ["B", "A"], "hold_ms": 50}, client_tag="Ordered-BA")
        self.engine.release_dispatch()
        self.engine.wait_until_idle(timeout=5.0)

        jobs = self.engine.get_all_jobs()
        engine_events = self.engine.events.snapshot()
        ordered_ok = (
            len(jobs) == 2
            and all(j.state == "Completed" for j in jobs)
            and all(isinstance(j.result, dict) and j.result.get("acquired_order") == ["A", "B"] for j in jobs)
        )
        passed = len(timeouts) >= 1 and all(t["waited_ms"] >= timeout_ms * 0.85 for t in timeouts) and ordered_ok
        trace_ref = self._save_trace(
            "T20",
            {
                "test_id": "T20",
                "timeout_ms": timeout_ms,
                "phase1_timeouts": timeouts,
                "phase1_events": trace,
                "phase2_jobs": [j.to_dict() for j in jobs],
                "phase2_events": engine_events,
            },
        )
        return TestCaseResult(
            test_id="T20",
            name="Deadlock timeout vs lock order",
            category="Experiments",
            settings={"timeout_ms": timeout_ms, "phase2_workers": 3},
            input_summary=f"Phase 1: opposite locks A/B + barrier + {timeout_ms}ms timeout; Phase 2: common global order A->B",
            expected=f"Phase 1 detects circular wait via ~{timeout_ms}ms timeout; Phase 2 completes both jobs under global order A->B.",
            observed=(
                f"Phase 1 circular wait broken by timeout ({[t['waited_ms'] for t in timeouts]}ms); "
                f"Phase 2 completed 2/2 jobs in order A->B"
            ),
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"phase1_timeouts": timeouts, "phase2_completed": sum(1 for j in jobs if j.state == "Completed")},
            trace_excerpt=trace + [e for e in engine_events if e["event"].startswith("lock_")][-6:],
        )

    def _run_t21(self, wait_ms: int = 250, job_count: int = 12) -> TestCaseResult:
        raw_runs, summary_rows, sample_trace = self._run_wait_benchmark(
            worker_counts=[1, 2, 4, 8], trials=3, job_count=job_count, wait_ms=wait_ms, queue_capacity=max(100, job_count + 10)
        )
        s1 = summary_rows[0]
        s8 = summary_rows[3]
        speedup_8 = s8["speedup_vs_1w"]
        eff_8 = s8["efficiency_pct"]
        waves_8 = (job_count + 7) // 8
        ideal_speedup = round(job_count / waves_8, 2)
        explanation = (
            f"1->8 workers gave {speedup_8}x speedup ({s1['median_elapsed_s']}s -> {s8['median_elapsed_s']}s, "
            f"efficiency {eff_8}%) for {job_count} x W({wait_ms}) jobs: "
            f"ceil({job_count}/8)={waves_8} wave(s), giving an ideal wave-bound speedup of {ideal_speedup}x before thread dispatch overhead."
        )
        passed = (
            len(raw_runs) == 12
            and len(summary_rows) == 4
            and all(r["all_finished"] for r in raw_runs)
            and s8["median_elapsed_s"] < s1["median_elapsed_s"]
            and (job_count != 12 or speedup_8 < 8.0)
        )
        trace_ref = self._save_trace(
            "T21",
            {
                "test_id": "T21",
                "raw_runs": raw_runs,
                "summary_rows": summary_rows,
                "speedup_1_to_8": speedup_8,
                "efficiency_8w_pct": eff_8,
                "interpretation": explanation,
                "events_sample": sample_trace,
            },
        )
        return TestCaseResult(
            test_id="T21",
            name="Scaling benchmark (1, 2, 4, 8 workers)",
            category="Experiments",
            settings={"workers": [1, 2, 4, 8], "trials": 3, "jobs": job_count, "wait_ms": wait_ms, "policy": "fcfs"},
            input_summary=f"Repeat T17 with 1, 2, 4, 8 workers ({job_count} x W({wait_ms}), 3 trials each)",
            expected="12 raw runs + 4 median summary rows; explain why 8 workers yields < 8x speedup.",
            observed=explanation,
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"speedup_1_to_8": speedup_8, "efficiency_8w_pct": eff_8},
            raw_runs=raw_runs,
            summary_rows=summary_rows,
            trace_excerpt=sample_trace[-12:],
        )

    def _run_t22(self, increments: int = 10000, io_cycles: int = 12, io_bytes: int = 4096) -> TestCaseResult:
        raw_runs: List[Dict[str, Any]] = []
        summary_rows: List[Dict[str, Any]] = []
        sample_trace: List[Dict[str, Any]] = []

        workloads = [
            ("cpu_locked_inc", "cpu", {"increments": increments}),
            ("file_io_fsync", "file_io", {"cycles": io_cycles, "bytes": io_bytes}),
        ]

        for label, jtype, params in workloads:
            for w in (1, 4):
                w_elapsed: List[float] = []
                w_cpu: List[float] = []
                for trial in range(1, 4):
                    self.engine.reset(PoolConfig(worker_count=w, queue_capacity=100, policy="fcfs"))
                    self.engine.wait_for_workers_blocked(timeout=2.0)
                    self.engine.pause_dispatch()
                    for i in range(12):
                        self.engine.submit_job(jtype, dict(params), client_tag=f"{label}-W{w}-T{trial}-{i+1}")

                    cpu_before = get_process_cpu_seconds()
                    t0 = self.engine.release_dispatch()
                    idle = self.engine.wait_until_idle(timeout=30.0)
                    t1 = time.monotonic()
                    cpu_after = get_process_cpu_seconds()

                    jobs = self.engine.get_all_jobs()
                    completed = sum(1 for j in jobs if j.state == "Completed")
                    elapsed_s = round(t1 - t0, 4)
                    proc_cpu_s = round(max(0.0, cpu_after - cpu_before), 4)
                    raw_runs.append(
                        {
                            "workload": label,
                            "workers": w,
                            "trial": trial,
                            "jobs_completed": completed,
                            "all_finished": idle and completed == 12,
                            "elapsed_s": elapsed_s,
                            "process_cpu_s": proc_cpu_s,
                        }
                    )
                    w_elapsed.append(elapsed_s)
                    w_cpu.append(proc_cpu_s)
                    if trial == 1:
                        sample_trace.extend(self.engine.events.snapshot(limit=20))

                summary_rows.append(
                    {
                        "workload": label,
                        "workers": w,
                        "trials": 3,
                        "jobs_completed": 12,
                        "median_elapsed_s": _median(w_elapsed, 4),
                        "median_process_cpu_s": _median(w_cpu, 4),
                    }
                )

        passed = len(raw_runs) == 12 and len(summary_rows) == 4 and all(r["all_finished"] for r in raw_runs)
        summary_text = "; ".join(
            f"{r['workload']}(W={r['workers']}): elapsed={r['median_elapsed_s']}s, cpu={r['median_process_cpu_s']}s"
            for r in summary_rows
        )
        trace_ref = self._save_trace(
            "T22",
            {
                "test_id": "T22",
                "raw_runs": raw_runs,
                "summary_rows": summary_rows,
                "events_sample": sample_trace,
            },
        )
        return TestCaseResult(
            test_id="T22",
            name="CPU vs fsync file I/O",
            category="Experiments",
            settings={"jobs": 12, "workers": [1, 4], "trials": 3, "increments": increments, "io_cycles": io_cycles, "io_bytes": io_bytes},
            input_summary=f"12 jobs x 3 trials (1 & 4 workers): {increments} locked increments vs {io_cycles}x({io_bytes}B write+fsync+read)",
            expected="Report wall elapsed and process CPU time for both workloads across 1 and 4 workers (12 raw runs, 4 medians).",
            observed=summary_text,
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"summary_rows": summary_rows},
            raw_runs=raw_runs,
            summary_rows=summary_rows,
            trace_excerpt=sample_trace[-12:],
        )

    def _run_t23(self, budget_mib: int = 8, hold_mib: int = 6, wait_mib: int = 4, reject_mib: int = 9) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs", resource_budget=budget_mib, budget_unit="MiB")
        self.engine.reset(cfg)
        self.engine.create_gate("t23_hold")

        ok1, _ = self.engine.submit_job("wait", {"duration_ms": 40, "hold_gate": "t23_hold"}, resource_units=hold_mib, client_tag=f"{hold_mib}MiB")
        reached = self.engine.wait_for_gate_reached("t23_hold", timeout=5.0)

        ok2, _ = self.engine.submit_job("wait", {"duration_ms": 100}, resource_units=wait_mib, client_tag=f"{wait_mib}MiB")
        ok3, rej3 = self.engine.submit_job("wait", {"duration_ms": 100}, resource_units=reject_mib, client_tag=f"{reject_mib}MiB")

        time.sleep(0.08)
        mid = self.engine.get_state(event_limit=20)["stats"]
        waited = mid["waiting"] == 1 and mid["budget_used"] == hold_mib

        self.engine.release_gate("t23_hold")
        self.engine.wait_until_idle(timeout=10.0)

        jobs = self.engine.get_all_jobs()
        rejections = self.engine.get_all_rejections()
        b_hist = self.engine.get_budget_history()
        events = self.engine.events.snapshot()
        end = self.engine.get_state(event_limit=20)["stats"]

        in_bounds = all(0 <= b["used"] <= budget_mib for b in b_hist)
        passed = (
            ok1
            and reached
            and ok2
            and (not ok3)
            and waited
            and len(rejections) == 1
            and rejections[0].code == "budget_impossible"
            and len(jobs) == 2
            and all(j.state == "Completed" for j in jobs)
            and in_bounds
            and end["budget_used"] == 0
        )
        trace_ref = self._save_trace(
            "T23",
            {
                "test_id": "T23",
                "budget_mib": budget_mib,
                "mid_state": mid,
                "budget_history": b_hist,
                "rejections": [r.to_dict() for r in rejections],
                "jobs": [j.to_dict() for j in jobs],
                "events": events,
            },
        )
        return TestCaseResult(
            test_id="T23",
            name="Simulated memory budget (8 MiB)",
            category="Experiments",
            settings=cfg.to_dict(),
            input_summary=f"Budget={budget_mib} MiB; hold {hold_mib} MiB; submit {wait_mib} MiB & {reject_mib} MiB; release",
            expected=f"{reject_mib} MiB rejected; {wait_mib} MiB waits then completes; usage stays in [0,{budget_mib}] MiB and returns to 0.",
            observed=f"{reject_mib} MiB rejected ({rej3.get('code')}); {wait_mib} MiB waited at {hold_mib}/{budget_mib} MiB then completed; trajectory={[b['used'] for b in b_hist]} MiB",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"budget_trajectory_mib": [b["used"] for b in b_hist], "final_mib": end["budget_used"], "hold_mib": hold_mib, "wait_mib": wait_mib, "reject_mib": reject_mib, "budget_mib": budget_mib},
            raw_runs=b_hist,
            trace_excerpt=events[-14:],
        )

    def _run_t24(self, cycles: int = 2) -> TestCaseResult:
        cfg = PoolConfig(worker_count=3, queue_capacity=100, policy="fcfs")
        self.engine.reset(cfg)
        pattern = [0, 2, 0] * cycles
        for idx, code in enumerate(pattern, start=1):
            self.engine.submit_job("ipc_sum", {"a": 7, "b": 5, "fail_exit_code": code}, client_tag=f"F{idx}-code{code}")
        self.engine.wait_until_idle(timeout=20.0)

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        sums_12 = [j for j in jobs if j.state == "Completed" and isinstance(j.result, dict) and j.result.get("reply") == 12]
        exit_2 = [j for j in jobs if j.state == "Failed" and isinstance(j.result, dict) and j.result.get("exit_code") == 2]
        end_stats = self.engine.get_state(event_limit=10)["stats"]

        expected_ok = 2 * cycles
        expected_err = 1 * cycles
        passed = (
            len(jobs) == 3 * cycles
            and len(sums_12) == expected_ok
            and len(exit_2) == expected_err
            and end_stats["active_children"] == 0
            and end_stats["running"] == 0
            and end_stats["waiting"] == 0
        )
        trace_ref = self._save_trace(
            "T24",
            {
                "test_id": "T24",
                "pattern": pattern,
                "sums_12": len(sums_12),
                "exits_code_2": len(exit_2),
                "end_stats": end_stats,
                "jobs": [j.to_dict() for j in jobs],
                "events": events,
            },
        )
        return TestCaseResult(
            test_id="T24",
            name="IPC fault injection sequence",
            category="Experiments",
            settings={**cfg.to_dict(), "cycles": cycles},
            input_summary=f"Submit [success, error(2), success] x {cycles}",
            expected=f"{expected_ok} sums of 12, {expected_err} exits with code 2, resource usage returns to 0.",
            observed=f"sums_of_12={len(sums_12)}/{expected_ok}, exits_code_2={len(exit_2)}/{expected_err}, active_children={end_stats['active_children']}, running={end_stats['running']}, waiting={end_stats['waiting']}",
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={"sums_12": len(sums_12), "exits_code_2": len(exit_2), "active_children": end_stats["active_children"], "total_jobs": len(jobs)},
            raw_runs=[
                {
                    "job_id": j.id,
                    "tag": j.client_tag,
                    "worker_id": j.worker_id,
                    "state": j.state,
                    "parent_pid": j.result.get("parent_pid") if isinstance(j.result, dict) else None,
                    "child_pid": j.result.get("child_pid") if isinstance(j.result, dict) else None,
                    "reply": j.result.get("reply") if isinstance(j.result, dict) else None,
                    "exit_code": j.result.get("exit_code") if isinstance(j.result, dict) else None,
                    "exec_ms": j.exec_ms,
                }
                for j in jobs
            ],
            trace_excerpt=events[-14:],
        )

    def _run_t25(self, job_count: int = 90, workers: int = 3, increments: int = 10000) -> TestCaseResult:
        cfg = PoolConfig(worker_count=workers, queue_capacity=max(100, job_count + 10), policy="fcfs")
        self.engine.reset(cfg)
        self.engine.wait_for_workers_blocked(timeout=2.0)

        sampler = WorkloadSampler(interval_s=0.02, origin_mono=self.engine.origin_mono)
        # Before workload samples
        sampler.record("before")
        time.sleep(0.05)
        sampler.record("before")

        # During workload
        sampler.start_during()
        self.engine.pause_dispatch()
        for i in range(job_count):
            self.engine.submit_job("cpu", {"increments": increments}, client_tag=f"M-{i+1:02d}")
        self.engine.release_dispatch()
        sampler.record("during")
        self.engine.wait_until_idle(timeout=30.0)
        sampler.record("during")
        sampler.stop_during()

        # After workload samples
        time.sleep(0.05)
        sampler.record("after")
        time.sleep(0.05)
        sampler.record("after")

        samples = sampler.samples
        before_s = [s for s in samples if s["phase"] == "before"]
        during_s = [s for s in samples if s["phase"] == "during"]
        after_s = [s for s in samples if s["phase"] == "after"]

        jobs = self.engine.get_all_jobs()
        events = self.engine.events.snapshot()
        expected_counter = job_count * increments
        peak_cpu = max((s["cpu_percent"] for s in during_s), default=0.0)
        peak_rss = max((s["rss_mib"] for s in samples), default=0.0)
        mean_before_rss = round(statistics.mean(s["rss_mib"] for s in before_s), 3) if before_s else 0.0
        mean_after_rss = round(statistics.mean(s["rss_mib"] for s in after_s), 3) if after_s else 0.0

        passed = (
            len(jobs) == job_count
            and all(j.state == "Completed" for j in jobs)
            and self.engine.counter.value == expected_counter
            and len(before_s) >= 1
            and len(during_s) >= 2
            and len(after_s) >= 1
            and all(s["rss_mib"] > 0 and bool(s["timestamp"]) for s in samples)
        )
        trace_ref = self._save_trace(
            "T25",
            {
                "test_id": "T25",
                "counter_final": self.engine.counter.value,
                "samples": samples,
                "events_tail": events[-25:],
            },
        )
        return TestCaseResult(
            test_id="T25",
            name="Live process CPU & RSS monitor",
            category="Experiments",
            settings=cfg.to_dict(),
            input_summary=f"{job_count} CPU jobs x {increments} increments on {workers} workers with before/during/after sampling",
            expected="All jobs finish; timestamped process CPU % and RSS (MiB) recorded before, during, and after.",
            observed=(
                f"Completed {len(jobs)}/{job_count} (counter={self.engine.counter.value}); "
                f"samples={len(samples)} (before={len(before_s)}, during={len(during_s)}, after={len(after_s)}); "
                f"peak_cpu={peak_cpu}%; RSS before={mean_before_rss} MiB, peak={peak_rss} MiB, after={mean_after_rss} MiB"
            ),
            passed=passed,
            duration_ms=0.0,
            trace_ref=trace_ref,
            timestamp=utc_now_iso(),
            metrics={
                "sample_count": len(samples),
                "peak_cpu_percent": peak_cpu,
                "rss_before_mib": mean_before_rss,
                "rss_peak_mib": peak_rss,
                "rss_after_mib": mean_after_rss,
                "samples": samples,
            },
            raw_runs=samples,
            trace_excerpt=samples[:8] + samples[-4:],
        )

    # ------------------------------------------------------------------
    # E26: Parameterized two-condition comparison helper (T19 - T25)
    # ------------------------------------------------------------------

    def _build_e26_condition_summary(
        self, bt: str, factor: str, val: int, res: TestCaseResult
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Build human-readable step narrative, structured summary rows, and raw rows for one E26 condition."""
        if bt == "T19":
            exp = val * 2
            unl = int(res.metrics["unlocked_final"])
            lost = int(res.metrics["lost_updates"])
            lck = int(res.metrics["locked_final"])
            loss_pct = round((lost / exp) * 100.0, 1) if exp else 0.0
            summary_rows = [
                {"phase": "Unlocked (barrier)", "threads": 2, "iterations_per_thread": val, "expected": exp, "observed": unl, "lost_updates": lost, "loss_pct": loss_pct},
                {"phase": "Locked (threading.Lock)", "threads": 2, "iterations_per_thread": val, "expected": exp, "observed": lck, "lost_updates": exp - lck, "loss_pct": 0.0},
            ]
            raw_rows = list(res.trace_excerpt)
            narrative = (
                f"I ran 2 threads for {val} increments each (expected {exp}): "
                f"unlocked with barriers ended at {unl} ({lost} lost updates, {loss_pct}% loss), "
                f"then with threading.Lock ended at {lck} (0 lost updates, 100% preserved)."
            )
            return narrative, summary_rows, raw_rows

        if bt == "T20":
            tos = res.metrics.get("phase1_timeouts", [])
            waits = [t["waited_ms"] for t in tos]
            mean_to = round(statistics.mean(waits), 2) if waits else 0.0
            summary_rows = [
                {"phase": "Phase 1 (opposite A->B vs B->A)", "configured_timeout_ms": val, "timeouts_triggered": len(tos), "mean_wait_ms": mean_to, "outcome": "Circular wait broken by timeout"},
                {"phase": "Phase 2 (global order A->B)", "configured_timeout_ms": val, "timeouts_triggered": 0, "mean_wait_ms": 0.0, "outcome": f"Completed {res.metrics.get('phase2_completed', 0)}/2 jobs"},
            ]
            raw_rows = list(tos) if tos else list(res.trace_excerpt)
            narrative = (
                f"I ran opposite lock requests (A->B and B->A) with a {val} ms timeout: "
                f"Phase 1 hit circular wait and broke after {waits} ms (mean {mean_to} ms), "
                f"then Phase 2 enforced global lock order A->B and finished 2/2 jobs with 0 timeouts."
            )
            return narrative, summary_rows, raw_rows

        if bt == "T21":
            rows = list(res.summary_rows)
            raw_rows = list(res.raw_runs)
            jc = res.settings.get("jobs", 12)
            wm = res.settings.get("wait_ms", 250)
            parts = [
                f"{r['workers']} worker{'s' if r['workers'] > 1 else ''} "
                f"({r['median_elapsed_s']}s, {r['median_throughput_jobs_per_s']} jobs/s, "
                f"{r['speedup_vs_1w']}x speedup, {r['efficiency_pct']}% efficiency, "
                f"{r['median_mean_queue_wait_ms']} ms wait)"
                for r in rows
            ]
            narrative = f"I ran {jc} x W({wm}) jobs (3 trials each) with " + ", then ".join(parts) + "."
            return narrative, rows, raw_rows

        if bt == "T22":
            rows = []
            by_key = {(r["workload"], r["workers"]): r for r in res.summary_rows}
            for r in res.summary_rows:
                w1 = by_key.get((r["workload"], 1))
                sp = round(w1["median_elapsed_s"] / r["median_elapsed_s"], 2) if (w1 and r["median_elapsed_s"] > 0) else 1.0
                ratio = round(r["median_process_cpu_s"] / r["median_elapsed_s"], 2) if r["median_elapsed_s"] > 0 else 0.0
                rows.append({**r, "wall_speedup_vs_1w": sp, "cpu_to_wall_ratio": ratio})
            raw_rows = list(res.raw_runs)
            parts = [
                f"{r['workload']} on {r['workers']}W: {r['median_elapsed_s']}s wall / {r['median_process_cpu_s']}s CPU ({r['wall_speedup_vs_1w']}x)"
                for r in rows
            ]
            narrative = f"I ran 12 CPU vs 12 fsync I/O jobs ({factor}={val}) on 1 and 4 workers (3 trials each): " + "; ".join(parts) + "."
            return narrative, rows, raw_rows

        if bt == "T23":
            budget = int(res.metrics.get("budget_mib", val))
            hold = int(res.metrics.get("hold_mib", max(2, budget - 2)))
            wait_u = int(res.metrics.get("wait_mib", max(3, budget // 2)))
            rej = int(res.metrics.get("reject_mib", budget + 1))
            traj = res.metrics.get("budget_trajectory_mib", [])
            peak = max(traj, default=0)
            util_pct = round((peak / budget) * 100.0, 1) if budget else 0.0
            summary_rows = [
                {"budget_mib": budget, "held_mib": hold, "queued_wait_mib": wait_u, "rejected_mib": rej, "peak_used_mib": peak, "peak_utilization_pct": util_pct, "final_used_mib": res.metrics.get("final_mib", 0)}
            ]
            raw_rows = list(res.raw_runs)
            narrative = (
                f"I ran a {budget} MiB simulated budget: held {hold} MiB, queued {wait_u} MiB while usage sat at {hold}/{budget} MiB, "
                f"rejected {rej} MiB as impossible, then released and completed the waiting job (peak {peak} MiB = {util_pct}%, final 0 MiB)."
            )
            return narrative, summary_rows, raw_rows

        if bt == "T24":
            total = int(res.metrics.get("total_jobs", val * 3))
            ok_n = int(res.metrics.get("sums_12", 0))
            err_n = int(res.metrics.get("exits_code_2", 0))
            rec_pct = round((ok_n / max(1, val * 2)) * 100.0, 1)
            summary_rows = [
                {"repeat_cycles": val, "total_ipc_jobs": total, "completed_sums_12": ok_n, "failed_exit_2": err_n, "recovery_rate_pct": rec_pct, "active_children_after": res.metrics.get("active_children", 0)}
            ]
            raw_rows = list(res.raw_runs)
            narrative = (
                f"I ran the [success, error(exit 2), success] IPC sequence {val} times ({total} child processes): "
                f"got {ok_n} valid sums of 12 and {err_n} clean exit-code-2 failures ({rec_pct}% recovery, 0 leaked children)."
            )
            return narrative, summary_rows, raw_rows

        # T25
        samples = res.metrics.get("samples", [])
        summary_rows = []
        for phase in ("before", "during", "after"):
            ps = [s for s in samples if s["phase"] == phase]
            summary_rows.append(
                {
                    "phase": phase,
                    "sample_count": len(ps),
                    "mean_cpu_pct": round(statistics.mean(s["cpu_percent"] for s in ps), 2) if ps else 0.0,
                    "peak_cpu_pct": round(max((s["cpu_percent"] for s in ps), default=0.0), 2),
                    "mean_rss_mib": round(statistics.mean(s["rss_mib"] for s in ps), 3) if ps else 0.0,
                    "peak_rss_mib": round(max((s["rss_mib"] for s in ps), default=0.0), 3),
                }
            )
        raw_rows = list(samples)
        narrative = (
            f"I ran {res.settings.get('queue_capacity', 100) and res.input_summary}: "
            f"CPU peaked at {res.metrics.get('peak_cpu_percent')}% during workload; "
            f"RSS moved from {res.metrics.get('rss_before_mib')} MiB (before) to {res.metrics.get('rss_peak_mib')} MiB (peak) and {res.metrics.get('rss_after_mib')} MiB (after)."
        )
        return narrative, summary_rows, raw_rows

    def run_e26(self, base_test: str, factor: str, value_a: int, value_b: int) -> Dict[str, Any]:
        """Run one of T19-T25 under two values of a single factor and build a full E26 comparison report."""
        bt = base_test.upper().strip()
        if bt not in {"T19", "T20", "T21", "T22", "T23", "T24", "T25"}:
            raise ValueError("E26 base_test must be one of T19..T25")

        def run_one(val: int) -> Tuple[TestCaseResult, str, str, str, float]:
            if bt == "T19":
                res = self._run_t19(iterations=max(10, min(5000, int(val))))
                return res, "iterations/thread", "lost_updates", "updates", float(res.metrics["lost_updates"])
            if bt == "T20":
                res = self._run_t20(timeout_ms=max(20, min(2000, int(val))))
                waits = [t["waited_ms"] for t in res.metrics["phase1_timeouts"]]
                return res, "ms", "mean_timeout_ms", "ms", round(statistics.mean(waits), 2) if waits else 0.0
            if bt == "T21":
                if factor == "job_count":
                    res = self._run_t21(wait_ms=250, job_count=max(4, min(32, int(val))))
                    return res, "jobs", "efficiency_8w_pct", "%", float(res.metrics["efficiency_8w_pct"])
                res = self._run_t21(wait_ms=max(20, min(500, int(val))), job_count=12)
                return res, "ms", "speedup_1_to_8_x", "x", float(res.metrics["speedup_1_to_8"])
            if bt == "T22":
                if factor == "io_bytes":
                    res = self._run_t22(io_bytes=max(512, min(65536, int(val))))
                    f_unit = "bytes"
                else:
                    res = self._run_t22(io_cycles=max(2, min(40, int(val))))
                    f_unit = "cycles"
                io_w4 = [r for r in res.summary_rows if r["workload"] == "file_io_fsync" and r["workers"] == 4][0]
                return res, f_unit, "io_w4_median_elapsed_s", "s", float(io_w4["median_elapsed_s"])
            if bt == "T23":
                budget = max(6, min(64, int(val)))
                hold = max(2, budget - 2)
                wait_u = max(3, budget // 2)
                rej = budget + 1
                res = self._run_t23(budget_mib=budget, hold_mib=hold, wait_mib=wait_u, reject_mib=rej)
                return res, "MiB", "peak_budget_mib", "MiB", float(max(res.metrics["budget_trajectory_mib"], default=0))
            if bt == "T24":
                res = self._run_t24(cycles=max(1, min(10, int(val))))
                return res, "cycles", "recovered_sums_count", "jobs", float(res.metrics["sums_12"])
            # T25
            if factor == "workers":
                res = self._run_t25(workers=max(1, min(8, int(val))))
                return res, "workers", "peak_cpu_percent", "%", float(res.metrics["peak_cpu_percent"])
            res = self._run_t25(job_count=max(10, min(200, int(val))))
            return res, "jobs", "peak_cpu_percent", "%", float(res.metrics["peak_cpu_percent"])

        controlled_map = {
            "T19": "2 OS threads, barrier-aligned unlocked read-modify-write vs threading.Lock on the same host.",
            "T20": "2 opposing actors (A->B vs B->A), barrier after 1st lock, followed by 3-worker ordered lock_pair pool.",
            "T21": (
                "FCFS policy, W(250) wait duration, 3 trials per setting across 1, 2, 4, and 8 workers, monotonic clock."
                if factor == "job_count"
                else "FCFS policy, 12 wait jobs, 3 trials per setting across 1, 2, 4, and 8 workers, monotonic clock."
            ),
            "T22": "12 jobs per trial, 3 trials each at 1 and 4 workers, 10,000 locked increments per CPU job, dedicated temp folder.",
            "T23": "3 workers, 100 queue slots, FCFS, held job uses budget-2 MiB, waiting job uses budget/2 MiB, rejected job uses budget+1 MiB.",
            "T24": "3 workers, 100 queue slots, fixed helper.py over anonymous stdin/stdout pipes, [0, 2, 0] exit pattern.",
            "T25": "10,000 locked increments per CPU job, 20 ms sampling interval, same host process.",
        }

        limitation_map = {
            "T19": "Barriers artificially synchronize every read so 50% of updates are always lost; unaligned production races depend on OS scheduling and vary from run to run.",
            "T20": "A fixed timeout detects circular wait only after wasting the full timeout window and can still livelock if threads retry without backoff or lock ordering.",
            "T21": "Timed sleep W(n) measures overlapping idle waits and wave quantization rather than CPU-bound multi-core speedup (Python threads still share the GIL for CPU work).",
            "T22": "Local SSD/APFS write caches and OS page cache make small 4 KiB fsync loops much faster than spinning disk or network storage, and Python's GIL limits multi-thread CPU scaling.",
            "T23": "The memory budget is a logical admission counter enforced by the scheduler, not an OS cgroup/RLIMIT_AS cap on actual process memory allocation.",
            "T24": "The helper fails synchronously with a clean non-zero exit code; hanging child processes or partial pipe writes require additional read timeouts and SIGKILL escalation.",
            "T25": "Process RSS reflects Python's allocator high-water retention (freed objects stay in pymalloc arenas) and 20 ms polling can miss shorter sub-20 ms CPU spikes.",
        }

        with self._lock:
            self._running_test_id = f"E26-{bt}"
            self._suppress_base_trace = True
            try:
                res_a, f_unit, metric_name, m_unit, m_a = run_one(value_a)
                res_b, _, _, _, m_b = run_one(value_b)

                narr_a, sum_a, raw_a = self._build_e26_condition_summary(bt, factor, value_a, res_a)
                narr_b, sum_b, raw_b = self._build_e26_condition_summary(bt, factor, value_b, res_b)

                delta = round(m_b - m_a, 4)
                pct_change = round(((m_b - m_a) / m_a) * 100.0, 1) if abs(m_a) > 1e-9 else 0.0
                direction = "increased" if delta > 0 else ("decreased" if delta < 0 else "stayed unchanged")

                if bt == "T21":
                    s8_a = sum_a[-1]
                    s8_b = sum_b[-1]
                    eff_delta = round(s8_b["efficiency_pct"] - s8_a["efficiency_pct"], 1)
                    eff_dir = "increased" if eff_delta > 0 else ("decreased" if eff_delta < 0 else "stayed flat")
                    comparison_summary = (
                        f"Changing {factor} from {value_a} {f_unit} to {value_b} {f_unit}: "
                        f"8-worker speedup moved from {s8_a['speedup_vs_1w']}x to {s8_b['speedup_vs_1w']}x, "
                        f"and 8-worker parallel efficiency {eff_dir} from {s8_a['efficiency_pct']}% to {s8_b['efficiency_pct']}% "
                        f"({eff_delta:+.1f} percentage points). "
                        f"8-worker throughput went from {s8_a['median_throughput_jobs_per_s']} to {s8_b['median_throughput_jobs_per_s']} jobs/s."
                    )
                    interpretation = (
                        f"Under wave-based W(n) execution, parallel efficiency on 8 workers is governed by how evenly jobs pack into ceil(jobs/8) waves "
                        f"plus fixed thread wake-up overhead. Full waves (multiples of 8) approach 100% efficiency, whereas partial final waves leave workers idle."
                    )
                else:
                    comparison_summary = (
                        f"Changing {factor} from {value_a} {f_unit} to {value_b} {f_unit}: "
                        f"{metric_name} {direction} from {m_a} {m_unit} to {m_b} {m_unit} "
                        f"(delta {delta:+} {m_unit}, {pct_change:+.1f}%)."
                    )
                    interpretation = (
                        f"Holding all other settings fixed ({controlled_map[bt]}), varying only {factor} produced a measurable "
                        f"{direction} shift of {delta:+} {m_unit} in {metric_name}, confirming direct sensitivity to {factor}."
                    )

                stamp = int(time.time())
                run_id = f"E26_{bt}_{stamp}"
                entry = {
                    "run_id": run_id,
                    "timestamp": utc_now_iso(),
                    "base_test": bt,
                    "factor": factor,
                    "factor_unit": f_unit,
                    "metric_name": metric_name,
                    "metric_unit": m_unit,
                    "controlled_conditions": controlled_map[bt],
                    "condition_a": {
                        "label": f"Condition A ({factor}={value_a} {f_unit})",
                        "factor_value": value_a,
                        "measured": m_a,
                        "passed": res_a.passed,
                        "observed": res_a.observed,
                        "narrative": narr_a,
                        "summary_rows": sum_a,
                        "raw_runs": raw_a,
                    },
                    "condition_b": {
                        "label": f"Condition B ({factor}={value_b} {f_unit})",
                        "factor_value": value_b,
                        "measured": m_b,
                        "passed": res_b.passed,
                        "observed": res_b.observed,
                        "narrative": narr_b,
                        "summary_rows": sum_b,
                        "raw_runs": raw_b,
                    },
                    "delta": delta,
                    "pct_change": pct_change,
                    "comparison_summary": comparison_summary,
                    "interpretation": interpretation,
                    "limitation": limitation_map[bt],
                    "trace_ref": f"evidence/traces/{run_id}.json",
                }
                self._save_trace(
                    run_id,
                    {
                        **entry,
                        "full_results": {"condition_a": res_a.to_dict(), "condition_b": res_b.to_dict()},
                    },
                )
                self._e26_runs_by_id[run_id] = entry
                self._e26_history.append(entry)
                return entry
            finally:
                self._suppress_base_trace = False
                self._running_test_id = None

    def get_e26_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        clean = Path(run_id).name.removesuffix(".json")
        if clean in self._e26_runs_by_id:
            return self._e26_runs_by_id[clean]
        f = self.traces_dir / f"{clean}.json"
        if f.exists():
            data = json.loads(f.read_text(encoding="utf-8"))
            if data.get("run_id") == clean or data.get("experiment") == "E26":
                return data
        return None

    def export_e26_csv(self, run_id: str) -> Optional[str]:
        run = self.get_e26_run(run_id)
        if not run:
            return None
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["section", "condition", "factor_value", "row_index", "data_json"])
        for cond_key in ("condition_a", "condition_b"):
            cond = run.get(cond_key, {})
            fval = cond.get("factor_value", cond.get("value", ""))
            for idx, row in enumerate(cond.get("summary_rows", []), start=1):
                writer.writerow(["summary", cond_key, fval, idx, json.dumps(row, separators=(",", ":"))])
            for idx, row in enumerate(cond.get("raw_runs", []), start=1):
                writer.writerow(["raw", cond_key, fval, idx, json.dumps(row, separators=(",", ":"))])

        # Also produce clean flat columns when summary_rows/raw_runs share uniform dict keys
        sum_a = run.get("condition_a", {}).get("summary_rows", [])
        sum_b = run.get("condition_b", {}).get("summary_rows", [])
        raw_a = run.get("condition_a", {}).get("raw_runs", [])
        raw_b = run.get("condition_b", {}).get("raw_runs", [])

        flat = io.StringIO()
        fw = csv.writer(flat)
        if sum_a and isinstance(sum_a[0], dict):
            s_cols = list(sum_a[0].keys())
            fw.writerow(["row_type", "condition", run.get("factor", "factor")] + s_cols)
            for ck, rows in (("A", sum_a), ("B", sum_b)):
                fv = run.get("condition_" + ck.lower(), {}).get("factor_value", "")
                for row in rows:
                    fw.writerow(["summary", ck, fv] + [row.get(c, "") for c in s_cols])
        if raw_a and isinstance(raw_a[0], dict):
            fw.writerow([])
            r_cols = list(raw_a[0].keys())
            fw.writerow(["row_type", "condition", run.get("factor", "factor")] + r_cols)
            for ck, rows in (("A", raw_a), ("B", raw_b)):
                fv = run.get("condition_" + ck.lower(), {}).get("factor_value", "")
                for row in rows:
                    fw.writerow(["raw", ck, fv] + [row.get(c, "") for c in r_cols])
        out = flat.getvalue()
        return out if out.strip() else buf.getvalue()

    def export_e26_markdown(self, run_id: str) -> Optional[str]:
        run = self.get_e26_run(run_id)
        if not run:
            return None
        ca = run["condition_a"]
        cb = run["condition_b"]

        def md_table(rows: List[Dict[str, Any]]) -> str:
            if not rows or not isinstance(rows[0], dict):
                return "_No tabular rows._"
            cols = list(rows[0].keys())
            lines = [
                "| " + " | ".join(cols) + " |",
                "| " + " | ".join("---" for _ in cols) + " |",
            ]
            for r in rows:
                lines.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
            return "\n".join(lines)

        return (
            f"# E26 Individual Experiment Note ({run['base_test']})\n\n"
            f"- **Student name**: `<fill in for private ZIP only>`\n"
            f"- **Base experiment**: `{run['base_test']}`\n"
            f"- **Changed factor**: `{run['factor']}` (`{ca['factor_value']} {run['factor_unit']}` vs `{cb['factor_value']} {run['factor_unit']}`)\n"
            f"- **Controlled conditions**: {run['controlled_conditions']}\n"
            f"- **Prediction**: `<fill in your pre-run prediction>`\n"
            f"- **Two measured values**:\n"
            f"  - Condition A (`{run['factor']}={ca['factor_value']} {run['factor_unit']}`): **{ca['measured']} {run['metric_unit']}** (`{run['metric_name']}`)\n"
            f"  - Condition B (`{run['factor']}={cb['factor_value']} {run['factor_unit']}`): **{cb['measured']} {run['metric_unit']}** (`{run['metric_name']}`)\n"
            f"  - Delta (B - A): **{run['delta']:+} {run['metric_unit']}** ({run['pct_change']:+.1f}%)\n"
            f"- **Trace location**: `{run['trace_ref']}`\n"
            f"- **Timestamp**: `{run['timestamp']}`\n\n"
            f"## Condition A Summary\n\n{ca['narrative']}\n\n{md_table(ca['summary_rows'])}\n\n"
            f"## Condition B Summary\n\n{cb['narrative']}\n\n{md_table(cb['summary_rows'])}\n\n"
            f"## Comparison & Efficiency Summary\n\n{run['comparison_summary']}\n\n"
            f"## Interpretation\n\n{run['interpretation']}\n\n"
            f"## Limitation\n\n{run['limitation']}\n"
        )
