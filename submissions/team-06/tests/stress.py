"""Repeat tests to find intermittent failures: python tests/stress.py [repeats] [processes]

Each process has its own engine and temporary folder, so the repeats are independent.
Verdicts are checked here. Official measurements come from the dashboard run.
"""
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
IDS = [f"T{i:02d}" for i in range(1, 21)]


def one_round(n):
    from workbench.engine import Engine
    from workbench.testcenter.runner import TestCenter
    with tempfile.TemporaryDirectory() as folder:
        engine = Engine(folder)
        center = TestCenter(engine, folder)
        out = [(i, center.run_one(i)) for i in IDS]
        engine.start_run()
        engine.request_stop()
        engine.wait_stopped(10)
        return n, [(i, r["result"], [c for c in r["checks"] if not c["ok"]]) for i, r in out]


if __name__ == "__main__":
    repeats, procs = int(sys.argv[1]) if len(sys.argv) > 1 else 10, int(sys.argv[2]) if len(sys.argv) > 2 else 5
    passed, failures = Counter(), []
    with ProcessPoolExecutor(procs) as pool:
        for n, rows in pool.map(one_round, range(1, repeats + 1)):
            for i, result, bad in rows:
                passed[i] += result == "pass"
                if bad:
                    failures.append((n, i, bad))
    print("  ".join(f"{i} {passed[i]}/{repeats}" for i in IDS))
    for f in failures:
        print("FAILED round %d %s %s" % f)
    sys.exit(bool(failures))
