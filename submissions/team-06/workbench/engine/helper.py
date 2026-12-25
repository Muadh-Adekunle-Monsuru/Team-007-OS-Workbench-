"""Fixed helper program run as a child process.

It reads one JSON request from stdin (a pipe), writes one JSON reply to stdout
(another pipe) and exits. With "fault": true it exits with code 2, no reply.
"""
import json
import os
import sys

request = json.loads(sys.stdin.readline())
if request.get("fault"):
    sys.stderr.write("helper: requested fault\n")
    sys.exit(2)
sys.stdout.write(json.dumps({"sum": sum(request["numbers"]), "pid": os.getpid(), "ppid": os.getppid()}) + "\n")
sys.stdout.flush()
sys.exit(0)
