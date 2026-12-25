"""Fixed helper program, run as a CHILD PROCESS by jobs.run_child().

IPC channel: anonymous pipes. The parent writes one JSON line to our stdin,
we write one JSON line to stdout, and the exit status is collected by the parent.
"""
import json
import os
import sys

request = json.loads(sys.stdin.readline())
if request.get("fail"):
    print("helper: asked to fail", file=sys.stderr)
    sys.exit(2)
print(json.dumps({"sum": request["a"] + request["b"],
                  "child_pid": os.getpid(), "parent_pid": os.getppid()}))
