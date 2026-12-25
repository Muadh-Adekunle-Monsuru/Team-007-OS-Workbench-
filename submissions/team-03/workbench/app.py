"""Ties everything together: the live service, the Test Center runner and exports."""
import csv
import io
import itertools
import json
import os
import platform
import shutil
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from . import cases, e26
from .engine import Engine
from .trace import Hub, Trace, now_ms, wall

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime"    # dedicated temporary folder, safe to delete
RESULTS = ROOT / "results"    # exported evidence
PRIVATE = ROOT / "private"    # E26 notes, ignored by git
DEFAULTS = {"workers": 3, "capacity": 20, "policy": "FCFS", "budget": 4, "unit": "units"}
FIELDS = ["test_id", "execution_id", "title", "pass", "settings", "input", "expected", "observed", "checks",
          "trace", "started", "duration_s", "tables"]


class Busy(Exception):
    pass


class App:
    def __init__(self, live=True):
        self.hub = Hub()
        self.lock = threading.Lock()
        self.cases = json.loads((ROOT / "inputs" / "cases.json").read_text(encoding="utf-8"))
        self.by_id = {c["id"]: c for c in self.cases}
        self.results = self._load_results()
        self.revision = 0           # grows when results change, so the browser refetches
        self.current = None         # id of the test that is running now
        self.e26_error = None
        self.pending = []
        self.runner = None
        self.view = self.live = None
        self._ids = itertools.count(1)
        self._live_no = itertools.count(1)
        if live:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            self.live_trace = Trace(self.hub, RUNTIME / "logs" / f"live-{stamp}.jsonl", "live")
            self.start_live({})

    # ---- live service ---------------------------------------------------

    def start_live(self, settings):
        """Start a run with new settings. Refused while any job is unfinished."""
        settings = {k: settings.get(k, v) for k, v in DEFAULTS.items()}
        for k in ("workers", "capacity"):
            if type(settings[k]) is not int:
                raise ValueError(f"{k} must be an integer")
        if settings["budget"] is not None and type(settings["budget"]) is not int:
            raise ValueError("budget must be an integer or empty")
        with self.lock:
            self._idle_or_busy()
            if self.live is not None:
                self.live.request_stop()
                self.live.join()
            self.live = Engine(self.live_trace, f"live-{next(self._live_no)}", RUNTIME / "live",
                               ids=self._ids, **settings)
            self.view = self.live
        self.hub.poke()

    def _idle_or_busy(self):
        if self.runner is not None and self.runner.is_alive():
            raise Busy("a test is running")
        if self.live is not None and self.live.unfinished():
            raise Busy("the live service has unfinished jobs")

    def show_live(self):
        self.view = self.live
        self.hub.poke()

    def stop_live(self):
        """Graceful stop. Returns at once; a thread waits for the drain."""
        self.live.request_stop()
        threading.Thread(target=self.live.join, daemon=True).start()

    def close(self):
        """Used on Ctrl+C: drain accepted jobs, join workers, close files."""
        self.pending.clear()
        if self.runner is not None:
            self.runner.join(60)
        if self.live is not None:
            self.live.release()
            self.live.request_stop()
            self.live.join()
            self.live_trace.close()

    def state(self):
        view = self.view
        return {"view": view.snapshot() if view else None, "is_live": view is self.live,
                "current": self.current, "pending": list(self.pending),
                "revision": self.revision, "now_ms": now_ms()}

    # ---- Test Center ----------------------------------------------------

    def _new_engine(self, trace, run, **settings):
        engine = Engine(trace, run, RUNTIME / "test", prefix=f"{run.split('/')[0]}-J", **settings)
        self.view = engine
        return engine

    def run_tests(self, ids, wait=False):
        unknown = [i for i in ids if i not in self.by_id]
        if unknown or not ids:
            raise ValueError(f"unknown test {unknown}")
        self._start_runner(list(ids), self._run_test)
        if wait:
            self.runner.join()

    def _start_runner(self, items, work):
        with self.lock:
            self._idle_or_busy()
            self.pending = items

            def loop():
                while self.pending:
                    work(self.pending.pop(0))
                self.hub.poke()

            self.runner = threading.Thread(target=loop, name="test-runner", daemon=True)
            self.runner.start()

    def _run_test(self, test_id):
        case = self.by_id[test_id]
        self.current = test_id
        execution_id = f"{test_id}-{uuid4().hex}"
        trace = Trace(self.hub, RESULTS / "traces" / f"{execution_id}.jsonl", execution_id)
        ctx = cases.Context(self._new_engine, case, trace)
        started, t = wall(), now_ms()
        trace.emit("TEST_START", test_id, title=case["title"], execution_id=execution_id)
        try:
            cases.TESTS[test_id](ctx)
        except Exception as e:
            traceback.print_exc()
            ctx.check(f"no internal error ({type(e).__name__})", False)
        passed = bool(ctx.checks) and all(c["ok"] for c in ctx.checks)
        last = trace.emit("TEST_PASS" if passed else "TEST_FAIL", test_id)
        trace.close()
        result = {"test_id": test_id, "execution_id": execution_id, "title": case["title"], "pass": passed,
                  "settings": case["settings"], "input": case["input"],
                  "expected": case["expected"], "observed": ctx.observed, "checks": ctx.checks,
                  "trace": f"results/traces/{execution_id}.jsonl#L1-L{last['n']}",
                  "started": started, "duration_s": round((now_ms() - t) / 1000, 2),
                  "tables": ctx.tables}
        # JSON turns integer keys into strings; do it now so memory and file agree.
        self.results[test_id] = json.loads(json.dumps(result))
        self._save(result)
        self.current = None
        self.revision += 1
        self.hub.poke()

    # ---- E26 --------------------------------------------------------------

    def run_e26(self, key, values, prediction):
        spec = e26.check(key, values, prediction)
        self._start_runner([key], lambda _: self._run_e26(key, spec, values, prediction))

    def _run_e26(self, key, spec, values, prediction):
        self.current = f"E26 {key}"
        self.e26_error = None
        try:
            e26.run(self, key, spec, values, prediction, PRIVATE / "e26")
        except Exception:
            self.e26_error = f"{key} failed: no completed experiment was saved."
            traceback.print_exc()
        finally:
            self.current = None
            self.revision += 1
            self.hub.poke()

    # ---- export -------------------------------------------------------------

    def _load_results(self):
        try:
            rows = json.loads((RESULTS / "test_results.json").read_text(encoding="utf-8"))["results"]
            return {r["test_id"]: r for r in rows}
        except (OSError, ValueError, KeyError):
            return {}

    def export_json(self):
        rows = [self.results[c["id"]] for c in self.cases if c["id"] in self.results]
        return json.dumps({
            "exported": wall(),
            "environment": {"python": platform.python_version(), "os": platform.system(),
                            "cpu_count": os.cpu_count(),
                            "gil": getattr(sys, "_is_gil_enabled", lambda: True)()},
            "passed": sum(r["pass"] for r in rows), "failed": sum(not r["pass"] for r in rows),
            "not_run": len(self.cases) - len(rows), "results": rows}, indent=1)

    def export_csv(self):
        rows = [{**{k: r.get(k, "") if isinstance(r.get(k, ""), (str, float)) else json.dumps(r[k])
                    for k in FIELDS},
                 "pass": "PASS" if r["pass"] else "FAIL"}
                for c in self.cases if (r := self.results.get(c["id"]))]
        return to_csv(rows, FIELDS)

    def _save(self, result):
        archive = RESULTS / "runs"
        archive.mkdir(parents=True, exist_ok=True)
        execution_id = result["execution_id"]
        record = archive / f"{execution_id}.json"
        with record.open("x", encoding="utf-8") as f:
            json.dump(result, f, indent=1)
        # The latest CSVs are convenience views. Full tables remain in each archived record.
        for name in ("runs", "summary", "samples"):
            path = RESULTS / f"{result['test_id']}_{name}.csv"
            rows = result["tables"].get(name)
            if rows:
                path.write_text(to_csv(rows, list(rows[0])), encoding="utf-8")
            else:
                path.unlink(missing_ok=True)
        (RESULTS / "test_results.json").write_text(self.export_json(), encoding="utf-8")
        (RESULTS / "test_results.csv").write_text(self.export_csv(), encoding="utf-8")
        # Every run is kept here, so an earlier failure stays visible after a rerun.
        with open(RESULTS / "history.jsonl", "a", encoding="utf-8", newline="\n") as f:
            failed = [c["check"] for c in result["checks"] if not c["ok"]]
            f.write(json.dumps({"started": result["started"], "test_id": result["test_id"],
                                "execution_id": execution_id, "trace": result["trace"],
                                "record": f"results/runs/{record.name}",
                                "pass": result["pass"], "failed_checks": failed}) + "\n")


def to_csv(rows, fields):
    out = io.StringIO()
    writer = csv.DictWriter(out, fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def reset():
    """Delete temporary files and exported results. Private notes are kept."""
    for folder in (RUNTIME, RESULTS):
        shutil.rmtree(folder, ignore_errors=True)
