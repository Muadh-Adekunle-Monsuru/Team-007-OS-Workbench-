#!/usr/bin/env python3
"""Fixed child helper program for IPC jobs (T14, T15, T24).

Protocol over anonymous stdin/stdout pipes:
- Reads one JSON line (or two whitespace-separated integers) from stdin.
- If fail_exit_code != 0 (via CLI --fail-code N or JSON field), writes an error
  message to stderr and exits immediately with that non-zero exit status.
- Otherwise computes a + b, writes a JSON reply containing sum and child PID
  to stdout, flushes, and exits with status 0.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="OS Workbench IPC sum helper")
    parser.add_argument("--fail-code", type=int, default=0, help="Exit with this non-zero code")
    args = parser.parse_args()

    raw = sys.stdin.readline()
    if not raw:
        sys.stderr.write("empty stdin payload\n")
        return 1

    raw = raw.strip()
    fail_code = args.fail_code
    a: int
    b: int

    try:
        if raw.startswith("{"):
            payload = json.loads(raw)
            a = int(payload["a"])
            b = int(payload["b"])
            if "fail_exit_code" in payload and int(payload["fail_exit_code"]) != 0:
                fail_code = int(payload["fail_exit_code"])
        else:
            parts = raw.split()
            if len(parts) != 2:
                raise ValueError("expected two integers")
            a, b = int(parts[0]), int(parts[1])
    except Exception as exc:
        sys.stderr.write(f"invalid payload: {exc}\n")
        return 1

    if fail_code != 0:
        sys.stderr.write(f"intentional helper failure with exit code {fail_code} (pid={os.getpid()})\n")
        sys.stderr.flush()
        return fail_code

    reply = {
        "sum": a + b,
        "a": a,
        "b": b,
        "child_pid": os.getpid(),
        "parent_pid": os.getppid(),
    }
    sys.stdout.write(json.dumps(reply) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
