"""Test Center: run published cases and export observed results.

Owner: OBSERVABILIDAD.
Responsibility: register test functions, run them separately or in sequence, and
export the results as CSV and JSON.
Tests served: T01-T25 (runner and export).

Each result dict has the keys: test_id, settings, input, expected, observed,
passed, trace_ref. A test function takes a CaseContext and returns a dict with
settings, input, expected, observed and passed.
"""

from __future__ import annotations

import csv
import json
import threading
from pathlib import Path
from typing import Callable

from .platform import Platform

FIELDS = ["test_id", "settings", "input", "expected", "observed", "passed", "trace_ref"]


class CaseContext:
    """Gives one test clean platforms, trace files and extra result tables."""

    def __init__(self, test_id: str, out_dir: Path, on_platform: Callable | None = None):
        self.test_id, self.out_dir, self._on_platform = test_id, out_dir, on_platform
        self._platforms: list[Platform] = []
        self.traces: list[str] = []
        for pattern in (f"{test_id}.jsonl", f"{test_id}-[0-9]*.jsonl"):
            for old in (out_dir / "traces").glob(pattern):
                old.unlink()

    def platform(self, **config) -> Platform:
        """Start a clean run. Earlier runs of this test are closed first."""
        self.close()
        number = len(self.traces) + 1
        name = f"{self.test_id}.jsonl" if number == 1 else f"{self.test_id}-{number}.jsonl"
        platform = Platform(self.test_id, self.out_dir / "traces" / name, **config)
        self._platforms.append(platform)
        self.traces.append(f"traces/{name}")
        if self._on_platform:
            self._on_platform(platform)
        return platform

    def table(self, name: str, rows: list[dict]) -> None:
        """Write an extra CSV table, such as raw benchmark runs."""
        with open(self.out_dir / name, "w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    def close(self) -> None:
        while self._platforms:
            self._platforms.pop().close()


class TestCenter:
    __test__ = False  # Not a pytest test class, despite its name.

    def __init__(self, out_dir: str | Path, on_platform: Callable | None = None):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.on_platform = on_platform
        self.current: str | None = None
        self.results: dict[str, dict] = {}
        self._tests: dict[str, Callable] = {}
        self._busy = threading.Lock()

    @property
    def ids(self) -> list[str]:
        return list(self._tests)

    def register(self, test_id: str, fn: Callable) -> None:
        self._tests[test_id] = fn

    def run(self, ids: list[str] | None = None, on_result: Callable | None = None) -> list[dict]:
        """Run the given IDs in order, or every registered test if None."""
        ids = self.ids if ids is None else ids
        unknown = [test_id for test_id in ids if test_id not in self._tests]
        if unknown:
            raise ValueError(f"unknown tests: {', '.join(map(str, unknown))}")
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("a test run is already in progress")
        try:
            finished = []
            for test_id in ids:
                self.current = test_id
                result = self._run_one(test_id)
                self.results[test_id] = result
                finished.append(result)
                if on_result:
                    on_result(result)
            return finished
        finally:
            self.current = None
            self._busy.release()

    def _run_one(self, test_id: str) -> dict:
        case = CaseContext(test_id, self.out_dir, self.on_platform)
        try:
            outcome = self._tests[test_id](case)
        except Exception as error:  # Keep the failed case visible in the export.
            outcome = {"settings": {}, "input": "", "expected": "test completes",
                       "observed": f"{error.__class__.__name__}: {error}", "passed": False}
        finally:
            case.close()
        return {"test_id": test_id, **outcome, "passed": bool(outcome["passed"]),
                "trace_ref": "; ".join(case.traces)}

    def _ordered(self) -> list[dict]:
        return [self.results[test_id] for test_id in sorted(self.results)]

    def export_csv(self, path: str):
        with open(path, "w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, FIELDS, lineterminator="\n")
            writer.writeheader()
            for result in self._ordered():
                writer.writerow({key: value if isinstance(value, (str, bool)) else json.dumps(value)
                                 for key, value in result.items()})

    def export_json(self, path: str):
        with open(path, "w", encoding="utf-8", newline="\n") as output:
            json.dump(self._ordered(), output, indent=2)
            output.write("\n")
