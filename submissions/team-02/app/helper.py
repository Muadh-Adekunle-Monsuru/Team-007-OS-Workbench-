"""Fixed helper program for child-process jobs.

Protocol (stdin -> stdout over a pipe):
    parent writes:  "<a> <b>\\n"
    child replies:  {"sum": a+b, "pid": <child pid>, "ppid": <parent pid>}
    exit code 0 on success.
With --fail the child reads the request, writes an error to stderr and exits with code 2.
"""

import json
import os
import sys


def main():
    line = sys.stdin.readline()
    if "--fail" in sys.argv:
        sys.stderr.write("helper: injected failure\n")
        sys.exit(2)
    try:
        a, b = (int(x) for x in line.split())
    except ValueError:
        sys.stderr.write(f"helper: bad request {line!r}\n")
        sys.exit(1)
    sys.stdout.write(json.dumps({"sum": a + b, "pid": os.getpid(), "ppid": os.getppid()}) + "\n")
    sys.stdout.flush()
    sys.exit(0)


if __name__ == "__main__":
    main()
