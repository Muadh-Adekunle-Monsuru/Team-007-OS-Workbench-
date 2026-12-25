"""Run Test Center cases headless and write results/ (JSON, CSV, trace, benchmarks).

Usage:
    python -m app.run_tests                 # all T01-T25
    python -m app.run_tests T05 T06 T09     # selected tests
    python -m app.run_tests T19 --opt n=1000   # change one factor (E26)
"""

import argparse
import sys

from .core import build
from .testcenter import TESTS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tests", nargs="*", help="test IDs (default: all)")
    ap.add_argument("--opt", action="append", default=[], help="key=value passed to the test")
    args = ap.parse_args()
    opts = dict(o.split("=", 1) for o in args.opt)
    ids = [t.upper() for t in args.tests] or list(TESTS)
    eng, tc = build()
    failed = 0
    for tid in ids:
        r = tc.run(tid, **opts)
        failed += not r["passed"]
        print(f"{'PASS' if r['passed'] else 'FAIL'}  {tid}  {r['title']:<26} {r['duration_s']:>6}s  {r['observed']}")
    out = tc.save()
    print(f"\n{len(ids) - failed} passed, {failed} failed. Results written to {out}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
