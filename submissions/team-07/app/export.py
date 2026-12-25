"""Export test results to CSV and JSON.

Each result row carries: test ID, settings, input, expected result, observed
result, pass/fail, and a trace reference (event log seq range). Failed cases
are kept visible.
"""
from __future__ import annotations

import csv
import io
import json
from typing import Any


FIELDS = ["test_id", "settings", "input", "expected", "observed", "pass", "trace_ref"]


def to_csv(results: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore")
    writer.writeheader()
    for r in results:
        writer.writerow({
            "test_id": r.get("test_id", ""),
            "settings": json.dumps(r.get("settings", {}), ensure_ascii=False),
            "input": json.dumps(r.get("input", {}), ensure_ascii=False),
            "expected": r.get("expected", ""),
            "observed": json.dumps(r.get("observed", {}), ensure_ascii=False)
                        if isinstance(r.get("observed"), (dict, list)) else str(r.get("observed", "")),
            "pass": r.get("pass", False),
            "trace_ref": r.get("trace_ref", ""),
        })
    return buf.getvalue()


def to_json(results: list[dict]) -> list[dict]:
    out = []
    for r in results:
        out.append({
            "test_id": r.get("test_id", ""),
            "settings": r.get("settings", {}),
            "input": r.get("input", {}),
            "expected": r.get("expected", ""),
            "observed": r.get("observed", {}),
            "pass": r.get("pass", False),
            "trace_ref": r.get("trace_ref", ""),
        })
    return out