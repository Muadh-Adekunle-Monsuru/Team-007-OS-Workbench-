"""Run one or all cases headlessly and write the observed JSON evidence."""
import argparse
import json
from pathlib import Path
from cases import run_case

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="*", type=int, choices=range(1, 26))
    parser.add_argument("--out", type=Path, default=Path("session.json"))
    args = parser.parse_args()
    results = []
    for n in args.cases or range(1, 26):
        result = run_case(n)
        print(result["test"], result["status"], result["error"] or "", flush=True)
        results.append(result)
    args.out.write_text(json.dumps(results, separators=(",", ":")))
    raise SystemExit(int(any(r["error"] for r in results)))
