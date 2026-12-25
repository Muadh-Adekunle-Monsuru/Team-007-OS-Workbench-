"""CLI test runner: run individual tests or all sequentially, export CSV/JSON.

Usage:
  python -m tools.run_tests --all
  python -m tools.run_tests --test T05
  python -m tools.run_tests --all --export evidence/export
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.engine import Engine
from app.testcenter import TestCenter
from app.export import to_csv, to_json


def main():
    parser = argparse.ArgumentParser(description="OS Workbench test runner")
    parser.add_argument("--test", help="run a single test by ID (e.g. T05)")
    parser.add_argument("--all", action="store_true", help="run all tests sequentially")
    parser.add_argument("--export", help="export prefix (writes .csv and .json)")
    args = parser.parse_args()

    engine = Engine(data_dir=str(Path(__file__).resolve().parent.parent / "evidence"))
    tc = TestCenter(engine)

    results = []
    if args.test:
        results.append(tc.run(args.test))
    elif args.all:
        results = tc.run_all()
    else:
        parser.print_help()
        return

    for r in results:
        print(f"{r['test_id']}: {'PASS' if r['pass'] else 'FAIL'}  ({r['expected']})")
        if not r["pass"]:
            print(f"  observed: {json.dumps(r['observed'], default=str)[:400]}")

    passed = sum(1 for r in results if r["pass"])
    print(f"\n{passed}/{len(results)} passed")

    if args.export:
        Path(args.export).parent.mkdir(parents=True, exist_ok=True)
        with open(args.export + ".csv", "w", encoding="utf-8") as f:
            f.write(to_csv(results))
        with open(args.export + ".json", "w", encoding="utf-8") as f:
            json.dump(to_json(results), f, indent=2, default=str)
        print(f"exported to {args.export}.csv and {args.export}.json")


if __name__ == "__main__":
    main()