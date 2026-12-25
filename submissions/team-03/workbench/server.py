"""HTTP API, live event stream and static page. Standard library only."""
import hmac
import json
import re
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import e26
from .app import PRIVATE, RESULTS, Busy
from .engine import Rejected

PAGE = Path(__file__).resolve().parent / "static" / "index.html"
LOGIN = PAGE.with_name("login.html")


class Handler(BaseHTTPRequestHandler):
    app = None
    password = None
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            # A browser can close a keep-alive connection between requests.
            pass

    def log_message(self, *args):
        pass  # the terminal shows the event trace instead

    def _send(self, body, type_="application/json", status=200, download=None):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        self.send_header("Content-Type", type_ + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(data)

    def _json(self, value, status=200):
        self._send(json.dumps(value), status=status)

    def _allowed(self):
        """Optional password (WORKBENCH_PASSWORD), for use outside localhost.

        A browser that logged in once keeps a cookie, so it is not asked again."""
        if not self.password:
            return True
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        given = cookies["workbench"].value if "workbench" in cookies else ""
        return hmac.compare_digest(given.encode(), self._token().encode())

    def _token(self):
        return hmac.new(self.password.encode(), b"workbench-cookie", "sha256").hexdigest()

    def _login(self, body):
        given = body.get("password")
        if not self.password or not isinstance(given, str) or not hmac.compare_digest(
                given.encode(), self.password.encode()):
            time.sleep(1)  # slows down guessing
            return self._json({"error": "wrong password"}, 403)
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        data = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Set-Cookie", f"workbench={self._token()}; Max-Age=31536000; Path=/; "
                                       f"HttpOnly; SameSite=Lax{secure}")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if not self._allowed():
            if path in ("/", "/login"):
                return self._send(LOGIN.read_bytes(), "text/html")
            return self._json({"error": "log in first"}, 401)
        if path in ("/", "/login"):
            self._send(PAGE.read_bytes(), "text/html")
        elif path == "/api/stream":
            self._stream()
        elif path == "/api/state":
            self._json(self.app.state())
        elif path == "/api/tests":
            self._json({"cases": self.app.cases, "results": self.app.results})
        elif path == "/api/e26":
            self._json({"cases": e26.describe(), "saved": e26.saved(PRIVATE / "e26"),
                        "error": self.app.e26_error})
        elif path == "/api/export.json":
            self._send(self.app.export_json(), download="test_results.json")
        elif path == "/api/export.csv":
            self._send(self.app.export_csv(), "text/csv", download="test_results.csv")
        elif re.fullmatch(r"/traces/T\d\d(?:-[a-f0-9]{32})?\.jsonl", path) and (RESULTS / path[1:]).is_file():
            self._send((RESULTS / path[1:]).read_bytes(), "text/plain")
        else:
            self._json({"error": "not found"}, 404)

    def _stream(self):
        """Server-sent events: new trace events plus a snapshot of the current run."""
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        seq = max(0, self.app.hub.seq - 300)
        try:
            while True:
                seq, events = self.app.hub.wait_after(seq, 15)
                data = json.dumps({"events": events[-1000:], "state": self.app.state()})
                self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05)  # group bursts into one update
        except OSError:
            pass  # the browser went away

    def do_POST(self):
        # A foreign web page cannot send this content type without permission (CSRF guard).
        length = int(self.headers.get("Content-Length") or 0)
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json" or length > 65536:
            self.close_connection = True
            return self._json({"error": "expected a small JSON body"}, 415)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("expected a JSON object")
            if self.path == "/api/login":
                return self._login(body)
            if not self._allowed():
                return self._json({"error": "log in first"}, 401)
            self._json(self._action(self.path, body))
        except Rejected as e:
            self._json({"error": str(e), "rejected": True}, 409)
        except Busy as e:
            self._json({"error": f"Not now: {e}."}, 409)
        except (ValueError, TypeError) as e:
            self._json({"error": str(e)}, 400)

    def _action(self, path, body):
        app = self.app
        if path == "/api/submit":
            app.show_live()
            count = body.get("count", 1)
            if type(count) is not int or not 1 <= count <= 200:
                raise ValueError("count must be between 1 and 200")
            accepted, rejected = [], []
            for _ in range(count):
                try:
                    accepted.append(app.live.submit(
                        body.get("type"), body.get("params"), body.get("priority", 5),
                        body.get("units", 0), body.get("tag") or None, body.get("hold") is True).id)
                except Rejected as e:
                    if count == 1:
                        raise
                    rejected.append(str(e))
            return {"accepted": accepted, "rejected": rejected}
        if path == "/api/settings":
            app.start_live(body)
        elif path == "/api/dispatch":
            app.show_live()
            app.live.hold_dispatch() if body.get("hold") else app.live.release_dispatch()
        elif path == "/api/release":
            app.live.release(body.get("job"))
        elif path == "/api/stop":
            app.show_live()
            app.stop_live()
        elif path == "/api/view-live":
            app.show_live()
        elif path == "/api/tests/run":
            app.run_tests(body.get("ids") or [])
        elif path == "/api/e26/run":
            app.run_e26(body.get("key"), body.get("values"), body.get("prediction"))
        else:
            raise ValueError("unknown action")
        return {"ok": True}


def serve(app, host, port, password=None):
    Handler.app, Handler.password = app, password
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="http", daemon=True).start()
    return server
