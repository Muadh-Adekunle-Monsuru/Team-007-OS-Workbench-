"""HTTP API and live event stream, on this computer only."""
from __future__ import annotations

import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import psutil

from . import analysis, export
from .cases.base import INPUTS
from .cases.lab import options as lab_options
from .engine import Settings
from .jobs import InvalidJob
from .manager import Busy

WEB = Path(__file__).resolve().parent.parent / "web"
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/charts.js": ("charts.js", "text/javascript"), "/run.js": ("run.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
          "/fonts/inter-tight.woff2": ("fonts/inter-tight.woff2", "font/woff2")}
MAX_BODY = 64 * 1024


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows this option would let two servers share one port, with requests going to either.
    # Elsewhere it only allows a quick restart.
    allow_reuse_address = os.name != "nt"

    def __init__(self, bench, tests, port):
        self.bench, self.tests = bench, tests
        self.stopping = threading.Event()
        super().__init__(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"
        tests.base_url = self.url
        self.hosts = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}

    def stop(self):
        self.stopping.set()
        with self.bench.hub.cv:
            self.bench.hub.cv.notify_all()
        self.shutdown()


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    wbufsize = 64 * 1024                  # send headers and body together
    timeout = 60

    def log_message(self, *_):
        pass

    # --- plumbing -----------------------------------------------------------

    def _send(self, body, content_type="application/json", status=200, download=None):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, action):
        try:
            # Another website open in the same browser must not be able to use this API.
            if self.headers.get("Host") not in self.server.hosts:
                raise ApiError(403, "this service only answers to its own local address")
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc not in self.server.hosts:
                raise ApiError(403, "requests from other websites are not allowed")
            action()
        except ApiError as problem:
            self._send({"error": str(problem)}, status=problem.status)
        except Busy as problem:
            self._send({"error": str(problem)}, status=409)
        except (InvalidJob, ValueError) as problem:
            self._send({"error": str(problem)}, status=400)
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def _body(self):
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            raise ApiError(415, "send JSON")
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_BODY:
            self.close_connection = True
            raise ApiError(413, "the request body is empty or too large")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ApiError(400, "send a JSON object")
        return data

    # --- GET ----------------------------------------------------------------

    def do_GET(self):
        self._handle(self._get)

    def _get(self):
        path = urlsplit(self.path).path
        bench, tests = self.server.bench, self.server.tests
        if path in STATIC:
            name, kind = STATIC[path]
            self._send((WEB / name).read_bytes(), kind)
        elif path == "/api/stream":
            self._stream()
        elif path == "/api/state":
            engine = bench.engine
            self._send({"owner": bench.owner, "settings": bench.settings.__dict__,
                        "engine": engine.snapshot() if engine else None})
        elif path == "/api/tests":
            self._send(tests.overview())
        elif path == "/api/lab":
            self._send(lab_options())
        elif path == "/api/sample-batch":
            self._send(INPUTS["sample_batch"])
        elif path == "/api/runs":
            self._send(self._run_summaries())
        elif path == "/api/export.csv":
            self._send(export.results_csv(tests.results), "text/csv", download="results.csv")
        elif path == "/api/export.json":
            self._send(export.results_json(tests.results), download="results.json")
        elif match := re.fullmatch(r"/api/runs/([A-Za-z0-9-]+)", path):
            self._send({"run_id": match[1], "events": self._events_of(match[1])})
        else:
            raise ApiError(404, "not found")

    def _all_runs(self):
        """{run_id: events}: runs saved with test results, then the runs of this session."""
        runs = {}
        for result in list(self.server.tests.results.values()):
            runs.update(result["traces"])
        runs.update({run_id: run["trace"].events() for run_id, run in list(self.server.bench.runs.items())})
        return runs

    def _run_summaries(self):
        summaries = []
        for run_id, events in self._all_runs().items():
            if events and events[0]["event"] == "engine.started" and analysis.named(events, "job.queued"):
                summaries.append({"run_id": run_id, "settings": events[0]["data"], **analysis.metrics(events),
                                  "dispatch_log": analysis.dispatch_log(events)})
        return sorted(summaries, key=lambda s: int(s["run_id"].rsplit("-", 1)[1]), reverse=True)

    def _events_of(self, run_id):
        runs = self._all_runs()
        if run_id not in runs:
            raise ApiError(404, "no such run")
        return runs[run_id]

    def _stream(self):
        """Server-sent events: every trace event of the current run, as it happens."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        hub, process = self.server.bench.hub, psutil.Process()
        process.cpu_percent()
        epoch, sent, tests_version = -1, 0, -1
        while not self.server.stopping.is_set():
            with hub.cv:
                changed = hub.cv.wait_for(lambda: self.server.stopping.is_set() or hub.epoch != epoch
                                          or len(hub.events) > sent or hub.tests_version != tests_version, timeout=1)
                new_run = hub.meta if hub.epoch != epoch else None
                if new_run is not None:
                    epoch, sent = hub.epoch, 0
                events = hub.events[sent:]
                sent += len(events)
                tests_changed = hub.tests_version != tests_version
                tests_version = hub.tests_version
            if new_run is not None:
                self._event("run", new_run)
            if events:
                self._event("trace", events)
            if tests_changed:
                self._event("tests", {})
            if not changed:
                self._event("process", {"cpu_percent": process.cpu_percent(),
                                        "rss_mib": round(process.memory_info().rss / 2**20, 1),
                                        "threads": process.num_threads()})
            self.wfile.flush()

    def _event(self, name, data):
        self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())

    # --- POST ---------------------------------------------------------------

    def do_POST(self):
        self._handle(self._post)

    def _post(self):
        path, data = urlsplit(self.path).path, self._body()
        bench, tests = self.server.bench, self.server.tests
        if path == "/api/jobs":
            self._submit(data)
        elif path == "/api/settings":
            self._send({"run_id": bench.configure(data).run_id})
        elif path == "/api/gate":
            self._live_engine().set_dispatch(data.get("open") is True)
            self._send({"ok": True})
        elif path == "/api/release":
            self._send({"released": self._live_engine().release(data.get("job_id"))})
        elif path == "/api/stop":
            self._live_engine().request_stop()
            self._send({"ok": True})
        elif path == "/api/tests/run":
            ids = data.get("tests")
            if not isinstance(ids, list) or not all(isinstance(t, str) for t in ids):
                raise ApiError(400, "tests must be a list of test IDs")
            tests.start(ids)
            self._send({"started": ids}, status=202)
        elif path == "/api/lab":
            self._send(tests.run_lab(data.get("test_id"), data.get("prediction")))
        elif path == "/api/evidence":
            files = export.write_evidence(tests.results, export.PROJECT / "evidence")
            self._send({"files": len(files), "folder": "evidence"})
        elif path == "/api/shutdown":
            self._send({"ok": True})
            threading.Thread(target=self.server.stop, daemon=True).start()
        else:
            raise ApiError(404, "not found")

    def _live_engine(self):
        bench = self.server.bench
        bench.require_free()
        if bench.engine is None:
            raise ApiError(409, "no run is active; start a new run first")
        return bench.engine

    def _submit(self, data):
        engine = self.server.bench.engine
        # While a test runs, only that test's own clients may add jobs to it.
        if self.server.bench.owner and self.headers.get("X-Test-Run") != (engine and engine.run_id):
            raise Busy(f"the {self.server.bench.owner} is running")
        if engine is None:
            raise ApiError(409, "no run is active; start a new run first")
        status, item = engine.submit(data)
        if status == "accepted":
            self._send({"status": status, "job": item.id}, status=201)
        else:
            self._send({"status": status, **item}, status=422)


def start_server(bench, tests, port=0):
    """Start serving on a background thread."""
    server = Server(bench, tests, port)
    if bench.engine is None:
        bench.new_run(Settings())
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="http", daemon=True).start()
    return server
