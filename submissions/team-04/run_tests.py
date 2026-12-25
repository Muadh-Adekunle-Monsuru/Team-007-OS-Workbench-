"""python run_tests.py          run T01-T25 in sequence
python run_tests.py T05 T17   run only these
python run_tests.py --reset   delete saved evidence"""
import shutil
import sys

import evidence
from cases import CASES, run_case
from engine import Service

if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--reset"]:
        shutil.rmtree(evidence.ROOT, ignore_errors=True)
        sys.exit("evidence deleted")
    ids = [a.upper() for a in args] or list(CASES)
    if any(i not in CASES for i in ids):
        sys.exit(__doc__)
    svc, failed = Service(), 0
    for i in ids:
        result, trace = run_case(svc, i)
        evidence.save(result, trace)
        failed += not result["passed"]
        print(f"{i}  {'PASS' if result['passed'] else 'FAIL'}  {result['duration_s']:6.2f}s  {result['title']}", flush=True)
        for c in result["checks"]:
            if not c["ok"]:
                print("       failed:", c["check"])
    svc.engine.dispose()
    print(f"\n{len(ids) - failed} passed, {failed} failed. Evidence: evidence/results.csv")
    sys.exit(bool(failed))
