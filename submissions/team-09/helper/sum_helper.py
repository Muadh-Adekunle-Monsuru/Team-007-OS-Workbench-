"""The fixed helper program for child-process jobs.

Reads one JSON line from standard input, writes one JSON line to standard output
and ends with the requested exit code:

    in   {"numbers": [7, 5], "exit_code": 0}
    out  {"sum": 12, "pid": 4242, "parent_pid": 4200}
"""
import json
import os
import sys


def main():
    request = json.loads(sys.stdin.readline())
    reply = {"pid": os.getpid(), "parent_pid": os.getppid()}
    exit_code = request.get("exit_code", 0)
    if exit_code == 0:
        reply["sum"] = sum(request["numbers"])
    else:
        reply["error"] = "failure requested by the caller"
    print(json.dumps(reply), flush=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
