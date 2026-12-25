"""Fixed helper program for child jobs.

Protocol (one line over stdin):
  ADD <a> <b>   -> print a+b on stdout, exit 0
  FAIL          -> exit 2 (no stdout), used for the failure path

The parent (ChildRunner / executors) passes data over a pipe and reads the
reply, recording the child PID, response and exit status in the trace.
"""
from __future__ import annotations

import sys


def main() -> int:
    line = sys.stdin.readline().strip()
    if line == "FAIL":
        sys.stderr.write("forced failure\n")
        return 2
    parts = line.split()
    if len(parts) == 3 and parts[0] == "ADD":
        try:
            a = int(parts[1])
            b = int(parts[2])
        except ValueError:
            sys.stderr.write(f"bad integers: {line}\n")
            return 1
        print(a + b)
        sys.stdout.flush()
        return 0
    sys.stderr.write(f"bad command: {line}\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())