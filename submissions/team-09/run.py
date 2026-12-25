"""OS Workbench command line.

    python run.py                    start the dashboard
    python run.py test               run all 25 tests
    python run.py test T05 T06       run selected tests
    python run.py test --export      run all tests and write the evidence folder
    python run.py stop               stop a running dashboard
    python run.py reset              delete saved results and temporary files
"""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

try:
    import psutil  # noqa: F401
except ImportError:
    sys.exit("psutil is missing. Run: python -m pip install -r requirements.txt")

from workbench.cases import ALL
from workbench.export import write_evidence
from workbench.manager import Workbench
from workbench.server import start_server
from workbench.testcenter import TestCenter

HERE = Path(__file__).resolve().parent
RUNTIME = HERE / ".runtime"
PORT = 8504


def serve(args):
    bench = Workbench(RUNTIME)
    try:
        server = start_server(bench, TestCenter(bench), args.port)
    except OSError:
        bench.shutdown()
        sys.exit(f"Port {args.port} is in use. Is the dashboard already running? Try: python run.py --port {args.port + 1}")
    print(f"OS Workbench is running at {server.url}\nPress Ctrl+C to stop.", flush=True)
    if args.open:
        webbrowser.open(server.url)
    try:
        while not server.stopping.wait(0.5):      # short waits, so Ctrl+C works on Windows
            pass
    except KeyboardInterrupt:
        server.stop()
    print("Finishing accepted jobs. Press Ctrl+C again to quit without them.", flush=True)
    try:
        bench.shutdown()
    except KeyboardInterrupt:
        sys.exit("Quit. Jobs that were still waiting or running are lost.")
    print("Stopped.")


def test(args):
    ids = [t.upper() for t in args.tests] or list(ALL)
    unknown = [t for t in ids if t not in ALL]
    if unknown:
        sys.exit(f"Unknown test: {', '.join(unknown)}. Use T01 to T25.")
    bench = Workbench(RUNTIME)
    tests = TestCenter(bench)
    server = start_server(bench, tests)           # T08 sends real HTTP requests

    def show(result):
        print(f"{result['test_id']}  {'PASS' if result['passed'] else 'FAIL'}  {result['duration_s']:6.2f} s  "
              f"{result['title']}", flush=True)
        for check in result["checks"]:
            if not check["ok"]:
                print(f"       failed: {check['name']} ({check['detail']})")
        if result["error"]:
            print(f"       error: {result['error']}")

    results = tests.run(ids, show)
    server.stop()
    bench.shutdown()
    passed = sum(r["passed"] for r in results)
    print(f"\n{passed} of {len(results)} passed")
    if args.export:
        files = write_evidence(tests.results, HERE / "evidence")
        print(f"Wrote {len(files)} files to evidence/")
    sys.exit(0 if passed == len(results) else 1)


def stop(args):
    request = urllib.request.Request(f"http://127.0.0.1:{args.port}/api/shutdown", json.dumps({"stop": True}).encode(),
                                     {"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=5).close()
        print("Stop requested. Accepted jobs are finished first.")
    except (urllib.error.URLError, OSError):
        print(f"Nothing is running on port {args.port}.")


def reset(args):
    try:                                          # the port stays taken until the last accepted job is done
        socket.create_server(("127.0.0.1", args.port)).close()
    except OSError:
        sys.exit("The dashboard is running or finishing its last jobs. Stop it first: python run.py stop")
    shutil.rmtree(RUNTIME, ignore_errors=True)
    print("Saved results and temporary files are deleted. The evidence folder is unchanged.")


def main():
    parser = argparse.ArgumentParser(description="OS Workbench", epilog="Without a command, the dashboard starts.")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "test", "stop", "reset"])
    parser.add_argument("tests", nargs="*", metavar="TEST", help="test IDs for the test command, e.g. T05 T06")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--open", action="store_true", help="open the dashboard in the browser")
    parser.add_argument("--export", action="store_true", help="write the evidence folder after testing")
    args = parser.parse_args()
    {"serve": serve, "test": test, "stop": stop, "reset": reset}[args.command](args)


if __name__ == "__main__":
    main()
