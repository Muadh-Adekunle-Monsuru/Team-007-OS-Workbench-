"""Child process program for "child" and "fail" jobs.

Owner: PROCESOS.
Responsibility: read two integers from stdin, write their sum to stdout and exit
with code 0. Exit with code 2 when the environment variable FAIL_MODE=1 is set.
Tests served: T14, T15, T24.
"""

import os
import sys


def main() -> int:
    """Return the process exit code."""
    if os.environ.get("FAIL_MODE") == "1":
        print("intentional failure requested by FAIL_MODE", file=sys.stderr)
        return 2
    a, b = map(int, sys.stdin.read().split())
    print(a + b)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
