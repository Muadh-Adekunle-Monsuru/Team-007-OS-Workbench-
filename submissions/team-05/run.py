#!/usr/bin/env python3
"""CLI entry point for CCIP504 OS Workbench (serve, test, reset, stop, e26)."""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional

from workbench.engine import WorkbenchEngine
from workbench.models import PoolConfig
from workbench.server import WorkbenchHTTPServer
from workbench.tests_runner import TestCenter


PROJECT_DIR = Path(__file__).resolve().parent
TMP_DIR = Path(os.environ.get("WORKBENCH_TMP_DIR", str(PROJECT_DIR / ".tmp")))
EVIDENCE_DIR = PROJECT_DIR / "evidence"
WEB_DIR = PROJECT_DIR / "web"
INPUTS_DIR = PROJECT_DIR / "inputs"
PID_FILE = TMP_DIR / "server.pid"


def _post_local(host: str, port: int, path: str, payload: Optional[dict] = None) -> Optional[dict]:
    url = f"http://{host}:{port}{path}"
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def cmd_serve(args: argparse.Namespace) -> int:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    cfg = PoolConfig(
        worker_count=args.workers,
        queue_capacity=args.capacity,
        policy=args.policy,
        resource_budget=args.budget,
    )
    engine = WorkbenchEngine(tmp_dir=TMP_DIR / "runtime", config=cfg)
    engine.start()
    test_center = TestCenter(engine=engine, evidence_dir=EVIDENCE_DIR)
    server = WorkbenchHTTPServer(
        (args.host, args.port),
        engine=engine,
        test_center=test_center,
        web_dir=WEB_DIR,
        inputs_dir=INPUTS_DIR,
    )

    PID_FILE.write_text(f"{os.getpid()}\n", encoding="utf-8")

    def _handle_signal(signum, _frame) -> None:
        print(f"\nReceived signal {signum}. Draining jobs and stopping gracefully...", flush=True)
        import threading

        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    url = f"http://{args.host}:{args.port}"
    print(f"OS Workbench running at {url}")
    print(f"Pool: workers={cfg.worker_count}, capacity={cfg.queue_capacity}, policy={cfg.policy}")
    print("Press Ctrl+C or run `python3 run.py stop` to shut down cleanly.", flush=True)
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        summary = engine.stop_graceful()
        server.server_close()
        PID_FILE.unlink(missing_ok=True)
        print(f"Stopped cleanly: {json.dumps(summary)}", flush=True)
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    engine = WorkbenchEngine(tmp_dir=TMP_DIR / "test_runtime")
    engine.start()
    tc = TestCenter(engine=engine, evidence_dir=EVIDENCE_DIR)

    selected: Optional[List[str]] = None
    if args.tests:
        selected = [t.strip().upper() for t in args.tests.split(",") if t.strip()]

    try:
        results = tc.run_suite(selected)
        passed = 0
        failed = 0
        print(f"\n{'ID':<5} {'STATUS':<7} {'MS':>8}  {'NAME':<36}  OBSERVED")
        print("-" * 120)
        for r in results:
            status = "PASS" if r.passed else "FAIL"
            if r.passed:
                passed += 1
            else:
                failed += 1
            obs = r.observed if len(r.observed) <= 95 else r.observed[:92] + "..."
            print(f"{r.test_id:<5} {status:<7} {r.duration_ms:>8.1f}  {r.name:<36}  {obs}")
        print("-" * 120)
        print(f"Summary: {passed} passed, {failed} failed, {len(results)} total")

        if args.export:
            exported = tc.write_evidence_files()
            print(f"Exported sanitized evidence: {json.dumps(exported)}")

        return 0 if failed == 0 else 1
    finally:
        engine.stop_graceful()


def cmd_reset(args: argparse.Namespace) -> int:
    resp = _post_local(args.host, args.port, "/api/reset", {"clear_tests": True})
    if resp is not None:
        print(f"Reset live server at http://{args.host}:{args.port}: {json.dumps(resp)}")
    # Also clean offline temp runtime folder
    runtime_dir = TMP_DIR / "runtime"
    if runtime_dir.exists():
        import shutil

        shutil.rmtree(runtime_dir, ignore_errors=True)
    print("Temporary runtime files and shared state cleared.")
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    resp = _post_local(args.host, args.port, "/api/server/shutdown")
    if resp is not None:
        print(f"Graceful shutdown requested on http://{args.host}:{args.port}: {json.dumps(resp)}")
        return 0
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text(encoding="utf-8").strip())
            os.kill(pid, signal.SIGTERM)
            print(f"Sent SIGTERM to PID {pid}.")
            return 0
        except ProcessLookupError:
            PID_FILE.unlink(missing_ok=True)
            print("Stale PID file removed; server was not running.")
            return 0
    print("No running OS Workbench server found.")
    return 0


def cmd_e26(args: argparse.Namespace) -> int:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    engine = WorkbenchEngine(tmp_dir=TMP_DIR / "e26_runtime")
    engine.start()
    tc = TestCenter(engine=engine, evidence_dir=EVIDENCE_DIR)
    try:
        res = tc.run_e26(args.base, args.factor, args.a, args.b)
        print(json.dumps(res, indent=2))
        return 0
    finally:
        engine.stop_graceful()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="CCIP504 OS Workbench CLI")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("serve", help="Start the live OS Workbench web server and worker pool")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--workers", type=int, default=3)
    s.add_argument("--capacity", type=int, default=20)
    s.add_argument("--policy", choices=["fcfs", "priority"], default="fcfs")
    s.add_argument("--budget", type=int, default=0)
    s.set_defaults(func=cmd_serve)

    t = sub.add_parser("test", help="Run T01-T25 (or a comma-separated subset) and export results")
    t.add_argument("--tests", default="", help="Comma-separated IDs, e.g. T01,T05,T17 (default: all T01-T25)")
    t.add_argument("--export", action="store_true", default=True, help="Write sanitized CSV/JSON evidence to evidence/")
    t.add_argument("--no-export", dest="export", action="store_false")
    t.set_defaults(func=cmd_test)

    r = sub.add_parser("reset", help="Reset live server state and wipe temporary files")
    r.add_argument("--host", default="127.0.0.1")
    r.add_argument("--port", type=int, default=8080)
    r.set_defaults(func=cmd_reset)

    st = sub.add_parser("stop", help="Gracefully stop a running OS Workbench server")
    st.add_argument("--host", default="127.0.0.1")
    st.add_argument("--port", type=int, default=8080)
    st.set_defaults(func=cmd_stop)

    e = sub.add_parser("e26", help="Run a two-condition E26 experiment on one of T19-T25")
    e.add_argument("--base", required=True, choices=["T19", "T20", "T21", "T22", "T23", "T24", "T25"])
    e.add_argument("--factor", default="default")
    e.add_argument("--a", type=int, required=True)
    e.add_argument("--b", type=int, required=True)
    e.set_defaults(func=cmd_e26)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
