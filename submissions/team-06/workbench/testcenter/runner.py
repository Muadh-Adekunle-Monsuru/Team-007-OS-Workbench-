"""Test Center: runs published cases through the real engine and records evidence.

A case never decides its own verdict in words. It records checks, and the case
passes only if every check is true. Unexpected errors and timeouts are failures.
"""
import csv
import io
import json
import threading
import time
import traceback
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from ..engine import Config

FIELDS = ("test_id", "title", "settings", "input", "expected", "observed", "result", "trace", "run_at", "duration_ms")


class CaseTimeout(Exception):
    pass


class T:
    """Tools given to one test case."""

    def __init__(self, engine, defaults):
        self.engine = engine
        self.defaults = defaults
        self.settings = []
        self.checks = []
        self.metrics = {}

    def clean(self, **changes):
        """Start a clean run: new pool, empty queue, counters and files cleared."""
        cfg = Config(**{**self.defaults, **changes})
        self.engine.start_run(cfg, label=self.defaults_label)
        view = asdict(cfg)
        if view not in self.settings:
            self.settings.append(view)

    defaults_label = ""

    def submit(self, type_, params=None, **kw):
        """Submit a job that must be accepted. Returns its ID."""
        status, rec = self.engine.submit(type_, params, **kw)
        if status != "accepted":
            raise AssertionError(f"job was rejected: {rec['reason']}")
        return rec.id

    def W(self, ms=100, **kw):
        return self.submit("wait", {"ms": ms}, **kw)

    def reject(self, type_, params=None, **kw):
        """Submit a job that should be rejected. Returns the rejection or None."""
        status, rec = self.engine.submit(type_, params, **kw)
        return rec if status == "rejected" else None

    def wait(self, predicate, timeout, what):
        if not self.engine.wait_for(predicate, timeout):
            raise CaseTimeout(f"timed out after {timeout} s waiting for {what}")

    def running(self, *ids, timeout=5):
        jobs = self.engine._jobs
        self.wait(lambda: all(jobs[i].state == "Running" for i in ids), timeout, "held jobs to start")

    def finish(self, timeout=30):
        if not self.engine.wait_idle(timeout):
            raise CaseTimeout(f"timed out after {timeout} s waiting for jobs to finish")

    def jobs(self, ids=None):
        return [self.engine.job(i) for i in ids] if ids is not None else self.engine.snapshot()["jobs"]

    def two_at_once(self, submit_all):
        """Test gate: hold the first two jobs until two different workers run them.

        `submit_all(hold)` submits every job, passing hold=True for the first two.
        """
        self.engine.hold_dispatch()
        ids = submit_all()
        self.engine.release_dispatch()
        self.running(*ids[:2])
        self.engine.release_jobs(*ids[:2])
        self.finish()
        return ids

    def events(self, *types):
        """Trace events of the current clean run only (never a previous run's workers)."""
        run = self.engine.run
        return [e for e in self.engine.bus.since(self.first_seq) if e["run"] == run and (not types or e["type"] in types)]

    first_seq = 0

    def check(self, name, ok, observed):
        self.checks.append({"name": name, "ok": bool(ok), "observed": str(observed)})
        return bool(ok)


class Busy(RuntimeError):
    pass


class TestCenter:
    def __init__(self, engine, data_dir, cases=None):
        from .cases import CASES
        from .e26 import E26
        self.engine = engine
        self.cases = cases or {**CASES, **E26}
        self.published = [i for i in self.cases if i.startswith("T")]  # what "Run all" runs
        self.folder = Path(data_dir)
        self.traces = self.folder / "traces"
        self.traces.mkdir(parents=True, exist_ok=True)
        self._latest = self.folder / "results.json"
        self._lock = threading.Lock()
        self.results = self._load()
        self.active = False
        self.current = None
        self.pending = []
        self._thread = None

    def _load(self):
        try:
            saved = json.loads(self._latest.read_text(encoding="utf-8"))
            return {k: v for k, v in saved.items() if k in self.cases}
        except (OSError, ValueError):
            return {}

    # --------------------------------------------------------------- running

    def start(self, ids):
        """Run cases in the background, in the given order."""
        with self._lock:
            if self.active:
                raise Busy("A test run is already in progress")
            if self.engine.unfinished:
                raise Busy("Jobs are unfinished. Release or wait for them first")
            self.active = True
            self.pending = list(ids)
        self._thread = threading.Thread(target=self._run_all, name="test-center", daemon=True)
        self._thread.start()

    def _run_all(self):
        try:
            while self.pending:
                self.run_one(self.pending.pop(0))
        finally:
            self.active, self.current, self.pending = False, None, []
            self.engine.bus.publish("tests_idle", run=self.engine.run, view={"tests": self.status()})

    def run_one(self, test_id):
        case = self.cases[test_id]
        bus = self.engine.bus
        self.current = test_id
        t = T(self.engine, case.defaults)
        t.defaults_label = test_id
        begin = bus.publish("test_started", run=self.engine.run, data={"test": test_id, "title": case.title},
                            view={"tests": self.status()})
        t.first_seq = begin["seq"]
        at, clock = datetime.now().astimezone(), time.monotonic()
        error = None
        try:
            with self.engine.experiment(case.handlers):
                case.func(t)
        except (CaseTimeout, AssertionError) as exc:
            error = str(exc)
        except Exception:
            error = traceback.format_exc(limit=4)
        if error:
            t.check("Run finished without an error", False, error)
        if not self._recover():
            t.check("Engine returned to idle", False, "jobs were still unfinished after 15 s")
        duration = round((time.monotonic() - clock) * 1000, 1)
        passed = bool(t.checks) and all(c["ok"] for c in t.checks)
        end = bus.publish("test_verdict", run=self.engine.run, data={"test": test_id, "result": "pass" if passed else "fail"})
        trace = self._save_trace(test_id, at, begin["seq"], end["seq"])
        result = {
            "test_id": test_id, "title": case.title, "settings": t.settings, "input": case.action, "expected": case.expected,
            "observed": "; ".join(f"{c['name']}: {c['observed']}" for c in t.checks), "result": "pass" if passed else "fail",
            "trace": trace, "run_at": at.isoformat(timespec="seconds"), "duration_ms": duration,
            "checks": t.checks, "metrics": t.metrics}
        self.results = {**self.results, test_id: result}
        self._save_results()
        self.current = None
        bus.publish("test_finished", run=self.engine.run, data={"test": test_id, "result": result["result"]},
                    view={"tests": self.status(), "result": self.brief(result)})
        return result

    def _recover(self):
        """Whatever happened in a case, leave no held or unfinished job behind."""
        self.engine.release_all()
        return self.engine.wait_idle(15)

    def _save_trace(self, test_id, at, first, last):
        name = f"{test_id}-{at:%Y%m%d-%H%M%S-%f}.jsonl"
        with open(self.traces / name, "w", encoding="utf-8") as fh:
            for e in self.engine.bus.since(first - 1, last):
                fh.write(json.dumps(e) + "\n")
        return f"traces/{name}#{first}-{last}"

    def _save_results(self):
        tmp = self._latest.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.results, indent=1), encoding="utf-8")
        tmp.replace(self._latest)

    # --------------------------------------------------------------- reading

    @staticmethod
    def brief(result):
        return {k: v for k, v in result.items() if k not in ("metrics",)}

    def status(self):
        return {"active": self.active, "current": self.current, "pending": list(self.pending)}

    def listing(self):
        return [{"test_id": i, "title": c.title, "group": c.group, "input": c.action, "expected": c.expected,
                 "last": self.brief(self.results[i]) if i in self.results else None} for i, c in self.cases.items()]

    def metrics(self):
        return {i: {"metrics": r["metrics"], "result": r["result"], "run_at": r["run_at"], "trace": r["trace"]}
                for i, r in self.results.items() if r["metrics"]}

    def export_json(self):
        rows = [self.results[i] for i in self.cases if i in self.results]
        return json.dumps({"exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                           "not_run": [i for i in self.published if i not in self.results], "results": rows}, indent=2)

    def export_csv(self):
        """One row per test, then the raw benchmark runs and their summary rows."""
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(FIELDS)
        for i in self.cases:
            if i in self.results:
                r = self.results[i]
                w.writerow([json.dumps(r[f]) if f == "settings" else r[f] for f in FIELDS])
        for i, r in self.results.items():
            for kind in ("raw", "summary"):
                rows = r["metrics"].get(kind)
                if rows:
                    w.writerow([])
                    w.writerow([f"{i} {kind}"])
                    w.writerow(rows[0].keys())
                    w.writerows(row.values() for row in rows)
        return out.getvalue()
