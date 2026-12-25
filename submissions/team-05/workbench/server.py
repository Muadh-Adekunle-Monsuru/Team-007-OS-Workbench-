"""Threaded HTTP + SSE server for CCIP504 OS Workbench."""
from __future__ import annotations

import json
import mimetypes
import queue
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from .engine import WorkbenchEngine
from .models import PoolConfig
from .tests_runner import TestCenter


class WorkbenchHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address,
        engine: WorkbenchEngine,
        test_center: TestCenter,
        web_dir: Path,
        inputs_dir: Path,
    ) -> None:
        self.engine = engine
        self.test_center = test_center
        self.web_dir = web_dir
        self.inputs_dir = inputs_dir
        self._bg_lock = threading.Lock()
        self._bg_error: Optional[str] = None
        super().__init__(server_address, WorkbenchRequestHandler)


class WorkbenchRequestHandler(BaseHTTPRequestHandler):
    server: WorkbenchHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress noisy per-request stderr logs unless debugging
        return

    def _send_json(self, payload: Any, status: int = 200) -> None:
        raw = json.dumps(payload, indent=None, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_text(self, text: str, content_type: str, filename: Optional[str] = None, status: int = 200) -> None:
        raw = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    # ------------------------------------------------------------------
    # GET routes
    # ------------------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json({"ok": True})
            return

        if path == "/api/state":
            limit = int(qs.get("events", ["120"])[0])
            self._send_json(self.server.engine.get_state(event_limit=limit))
            return

        if path == "/api/presets":
            preset_path = self.server.inputs_dir / "sample_jobs.json"
            if preset_path.exists():
                self._send_json(json.loads(preset_path.read_text(encoding="utf-8")))
            else:
                self._send_json({"presets": []})
            return

        if path == "/api/events":
            self._handle_sse()
            return

        if path == "/api/tests":
            status = self.server.test_center.status()
            status["last_error"] = self.server._bg_error
            self._send_json(status)
            return

        if path == "/api/tests/export":
            fmt = (qs.get("format", ["json"])[0]).lower()
            if fmt == "csv":
                self._send_text(
                    self.server.test_center.export_csv_text(),
                    "text/csv; charset=utf-8",
                    filename="os_workbench_test_results.csv",
                )
                return
            if fmt in ("t17_csv", "t21_csv", "t22_csv"):
                tid = fmt.split("_")[0].upper()
                self._send_text(
                    self.server.test_center.export_benchmark_csv_text(tid),
                    "text/csv; charset=utf-8",
                    filename=f"os_workbench_{tid.lower()}_benchmark.csv",
                )
                return
            self._send_text(
                json.dumps(self.server.test_center.export_json_dict(), indent=2),
                "application/json; charset=utf-8",
                filename="os_workbench_test_results.json",
            )
            return

        if path.startswith("/api/tests/trace/"):
            name = Path(path.removeprefix("/api/tests/trace/")).name
            if not name.endswith(".json"):
                name = f"{name}.json"
            trace_file = self.server.test_center.traces_dir / name
            if trace_file.exists():
                self._send_text(trace_file.read_text(encoding="utf-8"), "application/json; charset=utf-8")
            else:
                self._send_json({"error": f"Trace '{name}' not found"}, status=404)
            return

        if path == "/api/e26/export":
            run_id = (qs.get("id", [""])[0]).strip()
            fmt = (qs.get("format", ["json"])[0]).lower()
            run = self.server.test_center.get_e26_run(run_id)
            if not run:
                self._send_json({"error": f"E26 run '{run_id}' not found"}, status=404)
                return
            safe_id = Path(run_id).name.removesuffix(".json")
            if fmt == "csv":
                csv_text = self.server.test_center.export_e26_csv(safe_id) or ""
                self._send_text(csv_text, "text/csv; charset=utf-8", filename=f"{safe_id}.csv")
                return
            if fmt in ("md", "markdown"):
                md_text = self.server.test_center.export_e26_markdown(safe_id) or ""
                self._send_text(md_text, "text/markdown; charset=utf-8", filename=f"{safe_id}_note.md")
                return
            self._send_text(
                json.dumps(run, indent=2),
                "application/json; charset=utf-8",
                filename=f"{safe_id}.json",
            )
            return

        # Static web UI
        self._serve_static(path)

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        sub = self.server.engine.events.subscribe()
        try:
            # Initial state burst
            init_payload = json.dumps({"type": "connected"})
            self.wfile.write(f"event: ready\ndata: {init_payload}\n\n".encode("utf-8"))
            self.wfile.flush()

            while True:
                try:
                    ev = sub.get(timeout=5.0)
                    data = json.dumps(ev, separators=(",", ":"))
                    self.wfile.write(f"event: trace\ndata: {data}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.server.engine.events.unsubscribe(sub)

    def _serve_static(self, path: str) -> None:
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        safe = (self.server.web_dir / rel).resolve()
        if not str(safe).startswith(str(self.server.web_dir.resolve())) or not safe.is_file():
            self._send_json({"error": "Not found"}, status=404)
            return
        ctype, _ = mimetypes.guess_type(str(safe))
        raw = safe.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    # ------------------------------------------------------------------
    # POST routes
    # ------------------------------------------------------------------

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json({"error": f"Invalid JSON body: {exc}"}, status=400)
            return

        if path == "/api/jobs":
            job_type = str(body.get("type", "wait"))
            params = body.get("params", {})
            priority = body.get("priority", 5)
            client_tag = body.get("client_tag")
            resource_units = body.get("resource_units", 0)
            ok, record = self.server.engine.submit_job(
                job_type=job_type,
                params=params,
                priority=priority,
                client_tag=client_tag,
                resource_units=resource_units,
            )
            status = 201 if ok else (429 if record.get("code") == "queue_full" else 400)
            self._send_json({"accepted": ok, "record": record}, status=status)
            return

        if path == "/api/config":
            try:
                cfg = self.server.engine.configure(
                    worker_count=body.get("worker_count"),
                    queue_capacity=body.get("queue_capacity"),
                    policy=body.get("policy"),
                    resource_budget=body.get("resource_budget"),
                    budget_unit=body.get("budget_unit"),
                )
                self._send_json({"config": cfg.to_dict()})
            except RuntimeError as exc:
                self._send_json({"error": str(exc)}, status=409)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/reset":
            cfg = None
            if any(k in body for k in ("worker_count", "queue_capacity", "policy", "resource_budget", "budget_unit")):
                cur = self.server.engine.config
                cfg = PoolConfig(
                    worker_count=int(body.get("worker_count", cur.worker_count)),
                    queue_capacity=int(body.get("queue_capacity", cur.queue_capacity)),
                    policy=str(body.get("policy", cur.policy)),
                    resource_budget=int(body.get("resource_budget", cur.resource_budget)),
                    budget_unit=str(body.get("budget_unit", cur.budget_unit)),
                )
            new_cfg = self.server.engine.reset(cfg)
            if body.get("clear_tests"):
                self.server.test_center.clear_results()
            self._send_json({"config": new_cfg.to_dict(), "reset": True})
            return

        if path == "/api/dispatch/pause":
            self.server.engine.pause_dispatch()
            self._send_json({"dispatch_paused": True})
            return

        if path == "/api/dispatch/release":
            self.server.engine.release_dispatch()
            self._send_json({"dispatch_paused": False})
            return

        if path == "/api/stop":
            summary = self.server.engine.stop_graceful()
            self._send_json({"stopped": True, "summary": summary})
            return

        if path == "/api/start":
            self.server.engine.start()
            self._send_json({"started": True, "config": self.server.engine.config.to_dict()})
            return

        if path == "/api/tests/run":
            test_id = body.get("test_id")
            test_ids = body.get("test_ids")
            if self.server.test_center.status()["running_test_id"] is not None:
                self._send_json({"error": "A test or suite is already running"}, status=409)
                return

            def _worker() -> None:
                self.server._bg_error = None
                try:
                    if test_id:
                        self.server.test_center.run_test(str(test_id))
                    else:
                        self.server.test_center.run_suite(test_ids)
                    self.server.test_center.write_evidence_files()
                except Exception as exc:
                    self.server._bg_error = f"{type(exc).__name__}: {exc}"

            threading.Thread(target=_worker, name="test-center-runner", daemon=True).start()
            self._send_json({"started": True, "target": test_id or test_ids or "ALL"}, status=202)
            return

        if path == "/api/e26/run":
            if self.server.test_center.status()["running_test_id"] is not None:
                self._send_json({"error": "Another test is already running"}, status=409)
                return
            try:
                base_test = str(body.get("base_test", "T19"))
                factor = str(body.get("factor", "iterations"))
                val_a = int(body.get("value_a", 100))
                val_b = int(body.get("value_b", 300))
            except Exception as exc:
                self._send_json({"error": f"Invalid E26 parameters: {exc}"}, status=400)
                return

            def _e26_worker() -> None:
                self.server._bg_error = None
                try:
                    self.server.test_center.run_e26(base_test, factor, val_a, val_b)
                except Exception as exc:
                    self.server._bg_error = f"{type(exc).__name__}: {exc}"

            threading.Thread(target=_e26_worker, name="e26-runner", daemon=True).start()
            self._send_json({"started": True, "base_test": base_test}, status=202)
            return

        if path == "/api/server/shutdown":
            self._send_json({"shutting_down": True})

            def _shutdown() -> None:
                self.server.engine.stop_graceful()
                self.server.shutdown()

            threading.Thread(target=_shutdown, name="server-shutdown", daemon=True).start()
            return

        self._send_json({"error": "Not found"}, status=404)
