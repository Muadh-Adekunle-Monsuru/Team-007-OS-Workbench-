"""Local web server.  python server.py [--port 8000]   |   python server.py --stop

One HTTP thread per request (ThreadingHTTPServer). Handlers only submit work or
read snapshots; jobs always run in the engine's own worker threads.
"""
import argparse
import json
import os
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import evidence
from cases import CASES, run_case
from engine import Busy, Rejected, Service

HERE = os.path.dirname(os.path.abspath(__file__))
svc = httpd = None            # created in the main block below
center = {"running": None, "todo": []}
center_lock = threading.Lock()
gate_no = iter(range(1, 10**9))


def run_center(ids):
    try:
        for i, id in enumerate(ids):
            center.update(running=id, todo=ids[i + 1:])
            svc.touch()
            evidence.save(*run_case(svc, id))
    finally:
        center.update(running=None, todo=[])
        svc.touch()


def start_center(body):
    ids = body.get("ids") or list(CASES)
    if any(i not in CASES for i in ids):
        raise ValueError("unknown test id")
    with center_lock:
        if center["running"]:
            raise Busy("a test is already running")
        if svc.engine.unfinished():
            raise Busy("finish the live jobs before running tests")
        center["running"] = ids[0]
    threading.Thread(target=run_center, args=(ids,), daemon=True).start()


def submit(body):
    gate = f"live-{next(gate_no)}" if body.get("hold") else ""
    job = svc.engine.submit(str(body.get("type")), body.get("params"), body.get("priority", 5),
                            body.get("units", 0), str(body.get("tag", ""))[:40], gate)
    return {"id": job.id}


def configure(body):
    svc.configure(**{k: body[k] for k in ("workers", "capacity", "policy", "budget") if k in body})


def stop_engine(body):
    svc.engine.request_stop()
    threading.Thread(target=svc.engine.finish_stop, args=(600,), daemon=True).start()


def quit_server(body):
    threading.Thread(target=httpd.shutdown, daemon=True).start()


ACTIONS = {"/api/jobs": submit, "/api/config": configure, "/api/stop": stop_engine,
           "/api/hold": lambda b: svc.engine.hold_dispatch(),
           "/api/release": lambda b: svc.engine.release_dispatch(),
           "/api/gates": lambda b: svc.engine.open_all_gates(),
           "/api/tests": start_center, "/api/quit": quit_server}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, code, data, kind="application/json", name=None):
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if name:
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        """Only answer pages opened from this machine."""
        if self.headers.get("Host", "").split(":")[0] in ("localhost", "127.0.0.1"):
            return True
        self.reply(403, {"error": "local use only"})

    def do_GET(self):
        if not self.local():
            return
        path, _, query = self.path.partition("?")
        if path == "/":
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self.reply(200, f.read(), "text/html")
        if path == "/api/state":
            # Long poll: sleep until something changed since version v (max 10 s).
            v = int(query[2:]) if query[:2] == "v=" and query[2:].isdigit() else -1
            with svc.changed:
                svc.changed.wait_for(lambda: svc.version != v, 10)
                version = svc.version
            return self.reply(200, {"version": version, "center": center, **svc.engine.snapshot()})
        if path == "/api/tests":
            done = evidence.load()
            return self.reply(200, [{**{k: v for k, v in c.items() if k != "fn"},
                                     "last": done.get(i)} for i, c in CASES.items()])
        files = {"/export.json": ("results.json", "application/json"),
                 "/export.csv": ("results.csv", "text/csv")}
        if path.startswith("/trace/") and path[7:] in CASES:
            files[path] = (f"traces/{path[7:]}.jsonl", "text/plain")
        if path in files:
            rel, kind = files[path]
            try:
                with open(os.path.join(evidence.ROOT, rel), "rb") as f:
                    return self.reply(200, f.read(), kind, None if "trace" in path else rel)
            except OSError:
                return self.reply(404, {"error": "run the tests first"})
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(size, 100000))
        if not self.local():
            return
        if self.path not in ACTIONS or "application/json" not in self.headers.get("Content-Type", ""):
            return self.reply(404, {"error": "not found"})
        if center["running"] and self.path not in ("/api/tests", "/api/quit"):
            return self.reply(409, {"error": "a test is running; wait for it to finish"})
        try:
            self.reply(200, ACTIONS[self.path](json.loads(raw or b"{}")) or {"ok": True})
        except Rejected as err:
            self.reply(422, {"error": f"Rejected: {err}"})
        except Busy as err:
            self.reply(409, {"error": str(err)})
        except (ValueError, TypeError, AttributeError) as err:
            self.reply(400, {"error": str(err)})


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):   # browser tab closed: normal
            super().handle_error(request, client_address)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--stop", action="store_true", help="stop a running server")
    a = ap.parse_args()
    if a.stop:
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{a.port}/api/quit", b"{}", {"Content-Type": "application/json"}))
        print("stop requested")
    else:
        try:
            httpd = Server(("127.0.0.1", a.port), Handler)
        except OSError:
            sys.exit(f"port {a.port} is in use; try: python server.py --port 8001")
        svc = Service(workers=3, capacity=20)
        print(f"OS Workbench: http://localhost:{a.port}   (Ctrl+C to stop)", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        httpd.server_close()
        svc.engine.dispose()
        print("workers joined, files closed")
