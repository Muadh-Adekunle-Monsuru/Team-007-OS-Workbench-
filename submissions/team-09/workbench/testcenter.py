"""Runs the published cases one after another and keeps their results."""
from __future__ import annotations

import json
import threading
import time
import traceback
from dataclasses import asdict
from datetime import datetime, timezone

from .cases import ALL
from .cases.base import Context
from .cases.lab import LAB, measure
from .engine import Settings


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


CLOSE_LIMIT_S = 70                    # a case that leaves more work than this behind has failed


class TestCenter:
    def __init__(self, bench):
        self.bench = bench
        self.base_url = None              # set by the server; T08 sends real HTTP requests to it
        self.results = {}
        self.running = None
        self.pending = []
        self._store = bench.runtime / "results"
        self._store.mkdir(parents=True, exist_ok=True)
        self._load()

    # --- results on disk ----------------------------------------------------

    def _load(self):
        """Bring back the last results, so a restart before the demo loses nothing."""
        for path in sorted(self._store.glob("T*.json")):
            try:
                result = json.loads(path.read_text(encoding="utf-8"))
                self.results[result["test_id"]] = result
                numbers = [int(run_id.rsplit("-", 1)[1]) for run_id in result["traces"]]
                self.bench.run_number = max([self.bench.run_number, *numbers])
            except (ValueError, KeyError, TypeError):
                continue                  # written by another version: ignore it, a new run replaces it

    def _save(self, result):
        target = self._store / f"{result['test_id']}.json"
        partial = target.with_suffix(".tmp")
        partial.write_text(json.dumps(result), encoding="utf-8")
        partial.replace(target)

    # --- running ------------------------------------------------------------

    def start(self, test_ids):
        """Run cases on a background thread."""
        self._claim(test_ids)
        threading.Thread(target=self._run_claimed, args=(test_ids,), name="test-center", daemon=True).start()

    def run(self, test_ids, on_result=None):
        """Run cases and wait for them."""
        self._claim(test_ids)
        self._run_claimed(test_ids, on_result)
        return [self.results[t] for t in test_ids]

    def _claim(self, test_ids):
        unknown = [t for t in test_ids if t not in ALL]
        if unknown or not test_ids:
            raise ValueError(f"unknown test: {', '.join(map(str, unknown)) or 'none given'}")
        self.bench.claim("Test Center")
        self.pending = list(test_ids)

    def _run_claimed(self, test_ids, on_result=None):
        try:
            for test_id in test_ids:
                self.running = test_id
                self.pending.remove(test_id)
                self.bench.hub.tests_changed()
                result = self._run_one(ALL[test_id])
                self.results[test_id] = result
                self._save(result)
                if on_result:
                    on_result(result)
        finally:
            self.running, self.pending = None, []
            self.bench.give_back()
            self.bench.hub.tests_changed()

    def _run_one(self, case):
        ctx = Context(self.bench, case.id, case.id, case.settings, self.base_url)
        began, error = time.perf_counter(), None
        try:
            case.run(ctx)
        except Exception as problem:      # a crashed case is a failed case, not a crashed Test Center
            error = f"{type(problem).__name__}: {problem}"
            traceback.print_exc()
        try:
            self.bench.close_engine(CLOSE_LIMIT_S)
        except TimeoutError as problem:
            error = error or str(problem)
        return {
            "test_id": case.id, "title": case.title, "group": case.group, "points": case.points,
            "action": case.action, "settings": asdict(ctx.settings), "input": case.inputs,
            "expected": case.expected, "observed": ctx.observed, "checks": ctx.checks,
            "passed": error is None and bool(ctx.checks) and all(c["ok"] for c in ctx.checks),
            "error": error, "interpretation": ctx.interpretation, "tables": ctx.tables,
            "trace_reference": "; ".join(t.ref() for t in ctx.traces),
            "duration_s": round(time.perf_counter() - began, 2), "finished_utc": utc_now(),
            "traces": {t.run_id: t.events() for t in ctx.traces}}

    # --- E26 ----------------------------------------------------------------

    def run_lab(self, test_id, prediction):
        if test_id not in LAB:
            raise ValueError("choose one of T19 to T25")
        prediction = prediction.strip() if isinstance(prediction, str) else ""
        if len(prediction) < 15:
            raise ValueError("write your prediction first (at least 15 characters)")
        predicted_utc = utc_now()
        self.bench.claim("E26 lab")
        try:
            ctx = Context(self.bench, f"E26{test_id}", "E26", asdict(Settings(workers=1, capacity=100)), self.base_url)
            rows = measure(ctx, test_id)
            traces = {t.run_id: t.events() for t in ctx.traces}
            self.bench.close_engine()
        finally:
            self.bench.give_back()
        question, factor, _, metric, unit, conditions, _ = LAB[test_id]
        return {"test_id": test_id, "question": question, "factor": factor, "metric": metric, "unit": unit,
                "conditions": conditions, "prediction": prediction, "predicted_utc": predicted_utc,
                "measured_utc": utc_now(), "measurements": rows, "traces": traces}

    # --- summaries ----------------------------------------------------------

    def overview(self):
        """Everything the test list needs, without the bulky traces."""
        rows = []
        for case in ALL.values():
            result = self.results.get(case.id)
            status = ("running" if self.running == case.id else "waiting" if case.id in self.pending
                      else "not run" if not result else "passed" if result["passed"] else "failed")
            rows.append({**case.public(), "status": status,
                         "result": {k: v for k, v in result.items() if k != "traces"} if result else None})
        return {"busy": self.bench.owner, "tests": rows}
