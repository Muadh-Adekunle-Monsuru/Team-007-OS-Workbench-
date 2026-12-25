import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path


class Resources:
    def __init__(self):
        self.counter = 0
        self.counter_lock = threading.Lock()
        self.file_lock = threading.Lock()
        self.locks = {key: threading.Lock() for key in "AB"}
        self.directory = tempfile.TemporaryDirectory(prefix="workbench-")
        self.path = Path(self.directory.name) / "records.jsonl"

    def execute(self, job, emit):
        kind = job["type"]
        if kind == "Wait":
            time.sleep(job["ms"] / 1000)
            return f'Waited {job["ms"]} ms'
        if kind == "CPU":
            for _ in range(10000):
                with self.counter_lock:
                    self.counter += 1
            return "10,000 locked increments"
        if kind == "File":
            with self.file_lock, self.path.open("a", encoding="utf8") as output:
                print(json.dumps(dict(id=job["id"], text="OK")), file=output)
            return "Appended OK"
        if kind == "Locks":
            with ExitStack() as stack:
                for key in sorted(job["order"]):
                    stack.callback(emit, "Released", resource=key)
                    stack.enter_context(self.locks[key])
                    emit("Acquired", resource=key)
                time.sleep(0.05)
            return "Held A and B for 50 ms"
        cmd = [sys.executable, str(Path(__file__).with_name("helper.py"))]
        if job["fail"]:
            cmd.append("--fail")
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as child:
            try:
                reply, _ = child.communicate("[7,5]\n", timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                emit("IPC", parent=os.getpid(), child=child.pid, exit=child.returncode,
                     reply=None, timeout=True)
                raise RuntimeError("Helper timed out")
            emit("IPC", parent=os.getpid(), child=child.pid, exit=child.returncode,
                 reply=reply.strip(), channel="stdin/stdout pipes")
            if child.returncode:
                raise RuntimeError(f"Helper exited with code {child.returncode}")
            return int(reply)
