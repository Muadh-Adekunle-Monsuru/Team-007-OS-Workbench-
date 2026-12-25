"""Interprocess communication: JSON over stdin/stdout pipes to helper.py."""
import json
import subprocess
import sys
from pathlib import Path

HELPER = Path(__file__).with_name("helper.py")
TIMEOUT_S = 10


def call_helper(numbers, fault=False, on_start=None):
    """Run the helper once. The parent always collects the child's exit status."""
    with subprocess.Popen([sys.executable, "-I", "-S", str(HELPER)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
        if on_start:
            on_start(child.pid)
        try:
            out, err = child.communicate(json.dumps({"numbers": numbers, "fault": fault}) + "\n", timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            return {"child_pid": child.pid, "exit_code": child.returncode, "reply": None, "stderr": "helper timed out"}
    reply = json.loads(out) if out.strip() else None
    return {"child_pid": child.pid, "exit_code": child.returncode, "reply": reply, "stderr": err.strip()}
