"""Audit the E26 individual notes against the course instruction.

Checks, per student:
  1. note file exists
  2. note contains every required section (name/case/factor header, prediction,
     controlled conditions, two measurements WITH units, trace location,
     interpretation, one limitation)
  3. the supporting trace file(s) exist and parse as JSON
  4. the four members use four DIFFERENT cases from T19-T25
  5. key measured values in the note match the trace JSON (accuracy)

Usage:  python -m tools.audit_e26
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PERSONAL = ROOT / "personal"

# student -> (case, trace files)
ASSIGN = {
    "Muadh Adekunle Monsur": ("T21", ["E26_T21.json"]),
    "Chidubem Izuchukwu": ("T22", ["E26_T22.json"]),
    "Peter Borngreat-Mensah": ("T23", ["E26_T23.json"]),
    "Edidiong Ini Akpabio": ("T24", ["E26_T24.json", "E26_T24_control.json"]),
}

REQUIRED_SECTIONS = [
    ("case header", re.compile(r"\*\*Case:\*\*\s*T\d{2}")),
    ("factor varied", re.compile(r"\*\*Factor varied")),
    ("prediction", re.compile(r"^##\s*Prediction", re.M)),
    ("controlled conditions", re.compile(r"^##\s*Controlled conditions", re.M)),
    ("two measurements", re.compile(r"^##\s*Two measurements", re.M)),
    ("trace location", re.compile(r"^##\s*Trace location", re.M)),
    ("interpretation", re.compile(r"^##\s*Interpretation", re.M)),
    ("one limitation", re.compile(r"^##\s*One limitation", re.M)),
]

# values that MUST appear verbatim in the note, pulled from the trace (accuracy)
def expected_strings(tid: str) -> list[str]:
    if tid == "T21":
        s = json.loads((PERSONAL / "Muadh Adekunle Monsur/traces/E26_T21.json").read_text())["observed"]["summary"]
        m = {r["workers"]: r for r in s}
        return [f"{m[4]['median_elapsed_s']:.3f}", f"{m[4]['median_throughput']:.2f}",
                f"{m[8]['median_elapsed_s']:.3f}", f"{m[8]['median_throughput']:.2f}"]
    if tid == "T22":
        s = json.loads((PERSONAL / "Chidubem Izuchukwu/traces/E26_T22.json").read_text())["observed"]["summary"]
        m = {(r["mode"], r["workers"]): r for r in s}
        return [f"{m[('cpu',4)]['median_elapsed_s']:.4f}", f"{m[('cpu',4)]['median_cpu_s']:.4f}",
                f"{m[('file',4)]['median_elapsed_s']:.4f}"]
    if tid == "T23":
        o = json.loads((PERSONAL / "Peter Borngreat-Mensah/traces/E26_T23.json").read_text())["observed"]
        return [o["rejected_reason"], str(o["final_usage"]["used"]), str(o["completed"])]
    if tid == "T24":
        t = json.loads((PERSONAL / "Edidiong Ini Akpabio/traces/E26_T24.json").read_text())["observed"]
        c = json.loads((PERSONAL / "Edidiong Ini Akpabio/traces/E26_T24_control.json").read_text())
        return [str(t["sums_of_12"]), str(t["exits_code_2"]), str(c["sums_of_12"]), str(c["exits_code_2"])]
    return []


def main() -> None:
    ok = True
    cases = []
    for student, (tid, traces) in ASSIGN.items():
        cases.append(tid)
        note_path = PERSONAL / student / "E26_note.md"
        note = note_path.read_text(encoding="utf-8") if note_path.exists() else ""
        print(f"\n=== {student}  ({tid}) ===")
        print(f"  note exists:            {note_path.exists()}")
        for label, rx in REQUIRED_SECTIONS:
            present = bool(rx.search(note))
            ok &= present
            print(f"  section {label:<22} {'OK' if present else 'MISSING'}")
        # units present in the measurements table?
        has_units = bool(re.search(r"\(s\)|jobs/s|MiB|exit code", note))
        ok &= has_units
        print(f"  units present:          {'OK' if has_units else 'MISSING'}")
        # traces exist + parse
        for tf in traces:
            p = PERSONAL / student / "traces" / tf
            try:
                json.loads(p.read_text())
                print(f"  trace {tf:<22} OK (valid JSON)")
            except Exception as e:
                ok = False
                print(f"  trace {tf:<22} FAIL ({e})")
        # accuracy: cited values match trace
        for val in expected_strings(tid):
            present = val in note
            ok &= present
            print(f"  value '{val}' in note:     {'OK' if present else 'MISMATCH'}")

    # four different cases, all within T19-T25
    distinct = len(set(cases)) == len(cases)
    in_range = all(19 <= int(c[1:]) <= 25 for c in cases)
    ok &= distinct and in_range
    print(f"\n=== cross-member checks ===")
    print(f"  cases: {cases}  distinct={distinct}  all in T19-T25={in_range}")

    print(f"\nAUDIT RESULT: {'PASS' if ok else 'FAIL'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()