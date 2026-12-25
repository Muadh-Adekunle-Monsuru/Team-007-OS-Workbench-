"""Command line: python -m src serve | test | e26 | stop | reset.

Owner: PROCESOS.
Responsibility: start and stop the service, run tests and clear local results.
Tests served: T01-T25, E26.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .testcases import register_all
from .testcenter import TestCenter

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "run"


def _post(port: int, path: str) -> bool:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60):
            return True
    except urllib.error.URLError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m src")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "stop", "reset"):
        commands.add_parser(name).add_argument("--port", type=int, default=8000)
    test = commands.add_parser("test")
    test.add_argument("ids", nargs="*", help="for example T05 T06; default: all")
    test.add_argument("--out", type=Path, default=RUN / "tests")
    e26 = commands.add_parser("e26")
    e26.add_argument("experiment", help="T19 to T25")
    e26.add_argument("value", type=int, help="value of the changed factor")
    args = parser.parse_args()

    if args.command == "serve":
        from .server import Server
        Server(RUN).serve(port=args.port)
    elif args.command == "stop":
        stopped = _post(args.port, "/api/shutdown")
        print("Stopped." if stopped else "No server is running on this port.")
    elif args.command == "reset":
        if _post(args.port, "/api/reset"):
            print("The running server started a clean run.")
        else:
            shutil.rmtree(RUN, ignore_errors=True)
            print("Deleted the run folder.")
    elif args.command == "test":
        center = register_all(TestCenter(args.out))
        try:
            results = center.run([i.upper() for i in args.ids] or None, on_result=lambda r: print(
                f"{'PASS' if r['passed'] else 'FAIL'} {r['test_id']}  {json.dumps(r['observed'])}",
                flush=True))
        except ValueError as error:
            parser.error(str(error))
        center.export_csv(str(args.out / "test_results.csv"))
        center.export_json(str(args.out / "test_results.json"))
        passed = sum(r["passed"] for r in results)
        print(f"{passed} passed, {len(results) - passed} failed")
        return 0 if passed == len(results) else 1
    elif args.command == "e26":
        from .experiments import run
        try:
            print(json.dumps(run(args.experiment.upper(), args.value, RUN / "e26"), indent=2))
        except ValueError as error:
            parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
