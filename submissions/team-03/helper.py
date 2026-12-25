"""Fixed child program used by the "child" job type.

Protocol: one JSON line on stdin  {"a": 7, "b": 5, "exit_code": 0}
          one JSON line on stdout {"sum": 12, "pid": 4242}
A non-zero "exit_code" makes the helper fail on purpose (T15, T24).
"""
import json
import os
import sys


def main():
    request = json.loads(sys.stdin.readline())
    code = int(request.get("exit_code", 0))
    if code != 0:
        print("helper: injected failure", file=sys.stderr)
        return code
    print(json.dumps({"sum": request["a"] + request["b"], "pid": os.getpid()}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
