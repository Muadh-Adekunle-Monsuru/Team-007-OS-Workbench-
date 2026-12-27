"""Generate supporting experimental traces for the E26 individual notes.

Runs the real engine for T21, T22, T23, T24 (plus an all-success T24 control)
and writes the raw observed results to personal/traces/E26_*.json. These JSON
files are the "supporting experimental traces" referenced by each E26 note.

Usage:  python -m tools.e26_traces
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.engine import Engine
from app.testcenter import TestCenter, BASELINE_RES
from app.models import JobType, JobState

# Each assigned E26 case maps to the student folder that owns it.
STUDENT_FOR = {
    "T21": "Muadh Adekunle Monsur",
    "T22": "Chidubem Izuchukwu",
    "T23": "Peter Borngreat-Mensah",
    "T24": "Edidiong Ini Akpabio",
}


def traces_dir(name: str) -> Path:
    """Return the per-student traces directory for a test id (or its control)."""
    base = name.split("_")[0]
    student = STUDENT_FOR[base]
    d = ROOT / "personal" / student / "traces"
    d.mkdir(parents=True, exist_ok=True)
    return d


def dump(name: str, payload: dict) -> None:
    path = traces_dir(name) / f"E26_{name}.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")


def main() -> None:
    engine = Engine(data_dir=str(ROOT / "evidence_e26"), persist_events=False)
    tc = TestCenter(engine)

    # ---- the four assigned E26 cases -------------------------------
    for tid in ["T21", "T22", "T23", "T24"]:
        t0 = time.perf_counter()
        r = tc.run(tid)
        r["wall_s"] = round(time.perf_counter() - t0, 3)
        dump(tid, r)
        print(f"{tid}: pass={r['pass']}  observed={list(r['observed'].keys())}")

    # ---- T24 control: all six child jobs succeed (no injected fault) --
    engine.reset(*BASELINE_RES)
    for _ in range(6):
        engine.submit(JobType.CHILD, {"a": 7, "b": 5, "force_fail": False})
    tc._wait_idle(20)
    done = [j for j in engine.job_history if j.state == JobState.COMPLETED]
    failed = [j for j in engine.job_history if j.state == JobState.FAILED]
    sums_12 = sum(1 for j in done if "reply=12" in (j.result or ""))
    exits_2 = sum(1 for j in failed if j.child_exit == 2)
    dump("T24_control", {
        "test_id": "T24-control-all-success",
        "pattern": "S,S,S,S,S,S",
        "sums_of_12": sums_12,
        "exits_code_2": exits_2,
        "completed": len(done),
        "failed": len(failed),
    })
    print(f"T24-control: sums={sums_12} exits={exits_2} completed={len(done)} failed={len(failed)}")

    engine.request_stop()
    engine.await_shutdown(10)


if __name__ == "__main__":
    main()