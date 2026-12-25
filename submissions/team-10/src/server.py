"""Local HTTP server and browser interface.

Owner: PROCESOS.
Responsibility: expose scheduler state, live events, job submission and the Test
Center. Bind to 127.0.0.1 only.
Tests served: T01-T25 (live views and Test Center runs).

Routes:
    GET  /                 dashboard (src/web/index.html)
    GET  /api/state        queue, workers, history, rejections and test results
    GET  /api/events       live events (server-sent events)
    GET  /api/trace        events of one test, ?test=T09
    GET  /api/export       latest test results, ?format=csv or json
    POST /api/jobs         submit a job
    POST /api/tests/run    run tests in the background, {"ids": [...]} or all
    POST /api/config       change workers, capacity and policy
    POST /api/pause, /api/resume, /api/release    test gates
    POST /api/stop         graceful stop of the queue
    POST /api/reset        start a clean run
    POST /api/shutdown     graceful stop, then end the process
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .platform import Platform
from .scheduler import (ConfigChangeError, QueueFullError, SchedulerStoppedError,
                        ValidationError)
from .testcases import register_all
from .testcenter import TestCenter

PAGE = Path(__file__).resolve().parent / "web" / "index.html"
MAX_BODY = 64 * 1024


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse would let two servers share one port.
    allow_reuse_address = os.name != "nt"


class Server:
    def __init__(self, run_dir: str | Path):
        self.run_dir = Path(run_dir)
        self.main = self._new_run()
        self.view = self.main  # The run shown in the dashboard.
        self.center = register_all(TestCenter(self.run_dir / "tests", self._show))
        self._change = threading.Lock()
        self._http: _HTTPServer | None = None

    def _new_run(self) -> Platform:
        return Platform("Interactive queue", self.run_dir / "service.jsonl")

    def _show(self, platform: Platform) -> None:
        self.view = platform

    def serve(self, host: str = "127.0.0.1", port: int = 8000) -> None:
        """Serve until stopped. Any host other than 127.0.0.1 is refused."""
        if host != "127.0.0.1":
            raise ValueError("the server binds to 127.0.0.1 only")
        handler = type("Handler", (_Handler,), {"app": self, "port": port})
        self._http = _HTTPServer((host, port), handler)
        handler.port = self._http.server_address[1]
        print(f"OS Workbench: http://{host}:{handler.port}  (stop with Ctrl+C or: python -m src stop)",
              flush=True)
        try:
            self._http.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            self._http.server_close()
            self.main.close()
            print("Queue drained, workers joined, files closed.", flush=True)

    # Actions behind the POST routes. Each returns a JSON-ready dict.

    def submit(self, body: dict) -> dict:
        self.view = self.main
        job = self.main.scheduler.submit(body.get("type"), body.get("params", {}),
                                         body.get("priority", 0), body.get("client_tag"))
        return {"id": job.id}

    def run_tests(self, body: dict) -> dict:
        ids = body.get("ids")
        if ids is not None and (not isinstance(ids, list) or not ids
                                or any(i not in self.center.ids for i in ids)):
            raise ValueError("ids must be a list of test IDs from T01 to T25")
        if self.center.current:
            raise ConfigChangeError("a test run is already in progress")
        threading.Thread(target=self._run_tests, args=(ids,), daemon=True).start()
        return {"started": ids or self.center.ids}

    def _run_tests(self, ids: list[str] | None) -> None:
        try:
            self.center.run(ids)
        except RuntimeError:
            pass  # Another run started first; its results are shown instead.

    def configure(self, body: dict) -> dict:
        self.view = self.main
        self.main.scheduler.set_config(body.get("workers"), body.get("capacity"),
                                       body.get("policy"))
        return {}

    def pause(self, body: dict) -> dict:
        self.main.scheduler.pause_dispatch()
        return {}

    def resume(self, body: dict) -> dict:
        self.main.scheduler.resume_dispatch()
        return {}

    def release(self, body: dict) -> dict:
        self.main.ctx.gates.release("hold")
        return {}

    def stop(self, body: dict) -> dict:
        self.view = self.main
        threading.Thread(target=self.main.scheduler.graceful_stop, daemon=True).start()
        return {}

    def reset(self, body: dict) -> dict:
        with self._change:
            self.main.close()
            self.main = self.view = self._new_run()
            if not self.center.current:
                self.center.results.clear()
        return {}

    def shutdown(self, body: dict) -> dict:
        threading.Thread(target=self._http.shutdown, daemon=True).start()
        return {}

    def state(self) -> dict:
        view = self.view
        return {"view": view.label, "interactive": view is self.main,
                **view.scheduler.snapshot(),
                "budget": {"used": view.ctx.budget.usage(), "total": view.ctx.budget.total},
                "counter": view.ctx.counter.value(), "held": view.ctx.gates.held(),
                "tests": {"ids": self.center.ids, "running": self.center.current,
                          "results": dict(self.center.results)}}

    def trace(self, test_id: str) -> list[dict]:
        if test_id not in self.center.results:
            raise ValueError("this test has no results yet")
        lines = []
        for name in filter(None, self.center.results[test_id]["trace_ref"].split("; ")):
            text = (self.center.out_dir / name).read_text(encoding="utf-8")
            lines += [json.loads(line) for line in text.splitlines()]
        return lines


POST_ROUTES = {"/api/jobs": "submit", "/api/tests/run": "run_tests", "/api/config": "configure",
               "/api/pause": "pause", "/api/resume": "resume", "/api/release": "release",
               "/api/stop": "stop", "/api/reset": "reset", "/api/shutdown": "shutdown"}


class _Handler(BaseHTTPRequestHandler):
    app: Server
    port: int

    def log_message(self, *args) -> None:
        pass  # Requests are not logged; the event log is the record.

    def _send(self, status: int, body: bytes, content_type: str, **headers) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value) -> None:
        self._send(status, json.dumps(value).encode(), "application/json")

    def _local(self) -> bool:
        """Refuse requests that other websites send through the user's browser."""
        if self.headers.get("Host") in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            return True
        self._json(403, {"error": "local requests only"})
        return False

    def do_GET(self) -> None:
        if not self._local():
            return
        url = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        try:
            if url.path == "/":
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/state":
                self._json(200, self.app.state())
            elif url.path == "/api/events":
                self._stream()
            elif url.path == "/api/trace":
                self._json(200, self.app.trace(query.get("test", "")))
            elif url.path == "/api/export" and query.get("format") in ("csv", "json"):
                self._export(query["format"])
            else:
                self._json(404, {"error": "not found"})
        except ValueError as error:
            self._json(400, {"error": str(error)})
        except ConnectionError:
            pass  # The browser closed the page.

    def _export(self, kind: str) -> None:
        path = self.app.center.out_dir / f"test_results.{kind}"
        getattr(self.app.center, f"export_{kind}")(str(path))
        self._send(200, path.read_bytes(), "text/csv" if kind == "csv" else "application/json",
                   Content_Disposition=f'attachment; filename="test_results.{kind}"')

    def _stream(self) -> None:
        view = self.app.view
        seq = 0
        cursor = self.headers.get("Last-Event-ID", "").rsplit(":", 1)
        if len(cursor) == 2 and cursor[0] == str(id(view)):
            try:
                seq = int(cursor[1])
            except ValueError:
                seq = 0
            if seq > len(view.log.read_all()):
                seq = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(f"event: view\ndata: {json.dumps(view.label)}\n\n".encode())
        while True:
            if view is not self.app.view:
                view, seq = self.app.view, 0
                self.wfile.write(f"event: view\ndata: {json.dumps(view.label)}\n\n".encode())
            batch = view.log.read_after(seq, timeout=0.5)
            for item in batch:
                seq = item["seq"]
                self.wfile.write(
                    f"id: {id(view)}:{seq}\ndata: {json.dumps(item)}\n\n".encode()
                )
            if not batch:
                self.wfile.write(b": keep-alive\n\n")
            self.wfile.flush()

    def do_POST(self) -> None:
        if not self._local():
            return
        action = POST_ROUTES.get(self.path)
        if action is None:
            return self._json(404, {"error": "not found"})
        if self.headers.get_content_type() != "application/json":
            return self._json(415, {"error": "send application/json"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= MAX_BODY:
                return self._json(413, {"error": "request too large"})
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("send a JSON object")
            tag = body.get("client_tag")
            if tag is not None and not (isinstance(tag, str) and len(tag) <= 100):
                raise ValueError("client_tag must be a string of at most 100 characters")
            self._json(200, getattr(self.app, action)(body))
        except (ValidationError, ValueError) as error:
            self._json(400, {"error": str(error)})
        except (QueueFullError, SchedulerStoppedError, ConfigChangeError) as error:
            self._json(409, {"error": str(error)})
