"""Writes test results to evidence/. Failures are kept, never filtered."""
import csv
import json
import os
import threading

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evidence")
_lock = threading.Lock()


def _csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def load():
    try:
        with open(os.path.join(ROOT, "results.json"), encoding="utf-8") as f:
            return {r["id"]: r for r in json.load(f)}
    except (OSError, ValueError):
        return {}


def save(result, trace):
    with _lock:
        os.makedirs(os.path.join(ROOT, "traces"), exist_ok=True)
        with open(os.path.join(ROOT, result["trace"]), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e) + "\n" for e in trace)
        for name, rows in result["tables"].items():
            if rows:
                _csv(os.path.join(ROOT, f"{result['id']}_{name}.csv"), rows)
        # results.* hold the latest run of each case; history.jsonl keeps every run.
        with open(os.path.join(ROOT, "history.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({k: result[k] for k in ("utc", "id", "passed", "checks", "error")}) + "\n")
        latest = load()
        latest[result["id"]] = result
        rows = [latest[k] for k in sorted(latest)]
        with open(os.path.join(ROOT, "results.json"), "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=1)
        _csv(os.path.join(ROOT, "results.csv"), [{
            "test_id": r["id"], "title": r["title"], "settings": r["settings"], "input": r["input"],
            "expected": r["expected"], "observed": json.dumps(r["observed"]),
            "result": "PASS" if r["passed"] else "FAIL", "trace": r["trace"], "utc": r["utc"]} for r in rows])
