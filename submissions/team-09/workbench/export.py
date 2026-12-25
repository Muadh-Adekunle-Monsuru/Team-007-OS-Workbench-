"""Exports test results as CSV and JSON, without details that identify a person or computer."""
from __future__ import annotations

import csv
import getpass
import io
import json
import os
import platform
import re
import socket
from pathlib import Path

from .cases import ALL

PROJECT = Path(__file__).resolve().parent.parent
COLUMNS = ["test_id", "title", "result", "settings", "input", "expected", "observed", "failed_checks",
           "trace_reference", "duration_s", "finished_utc"]


def _private_values():
    """(pattern, replacement) pairs, longest first so a path goes before the name inside it."""
    paths = {str(PROJECT): "<project>", str(Path.home()): "<home>"}
    pairs = []
    for path, label in paths.items():
        for form in {path, path.replace("\\", "/"), path.replace("\\", "\\\\")}:
            pairs.append((re.escape(form), label))
    names = {"<user>": (getpass.getuser(), os.environ.get("USERNAME", "")), "<computer>": (socket.gethostname(),)}
    for label, values in names.items():
        for value in values:
            if len(value) >= 2:
                pairs.append((rf"(?<![A-Za-z0-9_]){re.escape(value)}(?![A-Za-z0-9_])", label))
    return sorted(set(pairs), key=lambda p: -len(p[0]))


def sanitize(text):
    for pattern, label in _private_values():
        text = re.sub(pattern, lambda _: label, text, flags=re.IGNORECASE)
    return text


def environment():
    """Enough to interpret the benchmark, nothing that identifies the machine."""
    return {"python": platform.python_version(), "system": platform.system(), "logical_cpus": os.cpu_count()}


def _rows(results):
    for case in ALL.values():
        r = results.get(case.id)
        yield {
            "test_id": case.id, "title": case.title,
            "result": "not run" if r is None else "pass" if r["passed"] else "fail",
            "settings": json.dumps(r["settings"] if r else case.settings), "input": case.inputs,
            "expected": case.expected, "observed": json.dumps(r["observed"]) if r else "",
            "failed_checks": "; ".join([c["name"] for c in r["checks"] if not c["ok"]] + ([r["error"]] if r["error"] else []))
            if r else "",
            "trace_reference": r["trace_reference"] if r else "", "duration_s": r["duration_s"] if r else "",
            "finished_utc": r["finished_utc"] if r else ""}


def _csv(rows, columns=None):
    rows = list(rows)
    out = io.StringIO()
    writer = csv.DictWriter(out, columns or list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return sanitize(out.getvalue())


def results_csv(results):
    return _csv(_rows(results), COLUMNS)


def results_json(results):
    tests = [{k: v for k, v in results[c.id].items() if k != "traces"} if c.id in results
             else {"test_id": c.id, "title": c.title, "passed": None, "note": "not run"} for c in ALL.values()]
    count = [t["passed"] for t in tests]
    return sanitize(json.dumps({
        "environment": environment(),
        "totals": {"passed": count.count(True), "failed": count.count(False), "not_run": count.count(None)},
        "tests": tests}, indent=2))


def write_evidence(results, folder):
    """Write the full evidence folder. Returns the files written, relative to it."""
    folder = Path(folder)
    traces = folder / "traces"
    traces.mkdir(parents=True, exist_ok=True)
    for old in traces.glob("T*.jsonl"):           # traces of earlier exports would match no result
        old.unlink()
    files = {"results.csv": results_csv(results), "results.json": results_json(results)}
    for test_id in ("T17", "T21", "T22", "T25"):
        for name, rows in results.get(test_id, {}).get("tables", {}).items():
            files[f"{test_id}_{name}.csv"] = _csv(rows)
    for result in results.values():
        for run_id, events in result["traces"].items():
            files[f"traces/{run_id}.jsonl"] = sanitize("".join(json.dumps(e) + "\n" for e in events))
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    return list(files)
