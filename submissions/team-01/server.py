"""Local browser interface for the pool and the case runner."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit

from cases import CASES, GUIDED, run_case
from engine import Pool, integer

STATIC = Path(__file__).with_name("static")


class Workbench:
    def __init__(self):
        self.lock = threading.RLock()
        self.pool = Pool()
        self.saved = self.pool.settings
        self.current = None
        self.results = []
        self.task = None
        self.closing = False
        self.resetting = False
        self.session = self.pool.run
        self.checkpoint = None

    def pause_case(self, pool):
        # Wait without the workbench lock so another request can resume or cancel.
        with self.lock:
            if self.closing or self.resetting:
                pool.cancel()
                pool.check_cancelled()
            self.checkpoint = threading.Event()
            resume = self.checkpoint
            pool.log("Demo ready", case=self.current)
        resume.wait()
        with self.lock:
            self.checkpoint = None
        pool.check_cancelled()

    def publish(self, pool):
        with self.lock:
            if self.resetting or self.closing:
                pool.cancel()
                pool.check_cancelled()
            self.pool = pool

    def test(self, numbers, guided=False):
        def publish(pool):
            pool.guided = guided
            self.publish(pool)

        try:
            for n in numbers:
                with self.lock:
                    if self.closing or self.resetting:
                        break
                    self.current = n
                if guided:
                    result = run_case(n, publish, self.pause_case)
                else:
                    result = run_case(n, publish)
                with self.lock:
                    if self.resetting:
                        result.update(status="CANCELLED", error="Stopped by user")
                    self.results.append(result)
        finally:
            with self.lock:
                if self.current != 18 and not self.closing and not self.resetting:
                    self.pool = Pool(**self.saved)
                    self.session = self.pool.run
                self.current = None

    def state(self):
        with self.lock:
            latest = {}
            for index, result in enumerate(self.results):
                latest[result["test"]] = dict(index=index, status=result["status"])
            return dict(pool=self.pool.snapshot(), current=self.current, results=latest,
                        history=[(r["test"], r["status"]) for r in self.results],
                        defaults=self.saved, session=self.session, resetting=self.resetting,
                        guided_cases=GUIDED, ready=bool(self.checkpoint and not self.checkpoint.is_set()))

    def cancel_and_reset(self, session):
        with self.lock:
            if self.resetting or self.closing or session != self.session:
                raise ValueError("Run changed or already stopping")
            self.resetting = True
            pool, task = self.pool, self.task
            pool.cancel()
            if self.checkpoint:
                self.checkpoint.set()
        # A test can publish its final result while we wait. Never join under self.lock.
        try:
            if task:
                task.join()
            pool.stop()
            trace = pool.snapshot(full=True)
            replacement = Pool(**self.saved)
            with self.lock:
                self.pool = replacement
                self.session = replacement.run
                self.task = None
            return {"trace": trace}
        finally:
            with self.lock:
                self.resetting = False

    def command(self, action, data):
        if action == "cancel":
            return self.cancel_and_reset(data.get("session"))
        with self.lock:
            if action == "continue":
                if (self.resetting or self.closing or data.get("run") != self.pool.run
                        or not self.checkpoint or self.checkpoint.is_set()):
                    raise ValueError("No matching demo is waiting")
                self.checkpoint.set()
                return {}
            if self.current or self.closing or self.resetting:
                raise ValueError("Test Center is busy")
            pool = self.pool
            if action in ("submit", "dispatch", "stop", "reset", "test"):
                if data.pop("run", pool.run) != pool.run:
                    raise ValueError("This run ended")
            if action == "submit":
                allowed = {"kind", "priority", "tag", "units", "ms", "steps", "a", "b", "fail"}
                if set(data) - allowed:
                    raise ValueError("Unknown field")
                jid = pool.submit(**data)
                return {"id": jid, "reason": None if jid else pool.rejections[-1]["reason"]}
            if action == "stop":
                if pool.state == "Open":
                    pool.close_admissions()
                    self.task = threading.Thread(target=pool.stop)
                    self.task.start()
                return {}
            if action in ("manual", "step", "release-job", "automatic"):
                if data.get("run") != pool.run or pool.state != "Open":
                    raise ValueError("Run changed. Check the current pool.")
                if action == "manual":
                    pool.enable_steps()
                elif action == "step":
                    pool.step(integer(data.get("count"), 1, 32, "Step size"))
                elif action == "release-job":
                    pool.release_job(data.get("id"))
                elif pool.manual:
                    pool.release()
                return {}
            if action == "dispatch":
                with pool.cv:
                    if pool.state != "Open":
                        raise ValueError("Reset the stopped pool first")
                    if pool.manual:
                        raise ValueError("Use Run freely to leave step mode")
                    if pool.paused:
                        pool.release()
                    else:
                        pool.paused = True
                        pool.log("Dispatch paused")
                return {}
            with pool.cv:
                if pool.active or pool.queue or pool.state == "Draining":
                    raise ValueError("Finish accepted jobs before changing the run")
            if action == "reset":
                if set(data) - {"workers", "capacity", "policy", "budget"}:
                    raise ValueError("Unknown setting")
                replacement = Pool(**(self.saved | data))
                pool.stop()
                self.pool = replacement
                self.saved = replacement.settings
                self.session = replacement.run
            elif action == "test":
                n = integer(data.get("number"), 0, 25, "Case")
                last = integer(data.get("last", n), n, 25, "Last case")
                guided = data.get("guided", False)
                if type(guided) is not bool or (guided and (n not in GUIDED or last != n)):
                    raise ValueError("Choose one supported demo")
                pool.stop()
                numbers = list(range(n, last+1)) if n else list(range(1, 26))
                self.current = numbers[0]
                self.task = threading.Thread(target=self.test, args=(numbers, guided))
                self.task.start()
            else:
                raise ValueError("Unknown action")
            return {}

    def shutdown(self):
        with self.lock:
            self.closing = True
            if self.current and self.pool.guided:
                self.pool.cancel()
            if self.checkpoint:
                self.checkpoint.set()
        if self.task:
            self.task.join()
        self.pool.stop()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, code=200, mime="application/json", download=None):
        if mime == "application/json":
            data = json.dumps(data, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}.json"')
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        path = urlsplit(self.path).path
        files = {"/": ("index.html", "text/html; charset=utf-8"),
                 "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
        if path in files:
            file, mime = files[path]
            return self.reply((STATIC / file).read_bytes(), mime=mime)
        if path == "/state":
            return self.reply(app.state())
        if path == "/catalog":
            return self.reply(CASES)
        if path == "/export":
            with app.lock:
                results = app.results.copy()
            return self.reply(results, download="workbench-tests")
        if path == "/trace":
            with app.lock:
                trace = app.pool.snapshot(full=True)
            return self.reply(trace, download="workbench-run")
        if path.startswith("/result/"):
            try:
                return self.reply(app.results[int(path.split("/")[-1])])
            except (ValueError, IndexError):
                pass
        self.reply({"error": "Unknown resource"}, 404)

    def do_POST(self):
        try:
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Send JSON")
            origin = self.headers.get("Origin")
            if origin and origin not in {f"http://{host}:{self.server.server_port}"
                                         for host in ("localhost", "127.0.0.1")}:
                raise ValueError("Use the local dashboard")
            length = integer(int(self.headers.get("Content-Length", 0)), 0, 8192, "Body length")
            data = json.loads(self.rfile.read(length), parse_constant=lambda x: None)
            if not isinstance(data, dict):
                raise ValueError("Expected object")
            self.reply(app.command(self.path[1:], data))
        except (ValueError, TypeError, RecursionError) as error:
            self.reply({"error": str(error)}, 400)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8504)
    options = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", options.port), Handler) as server:
        app = Workbench()
        print(f"OS Workbench http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Draining accepted work")
        finally:
            app.shutdown()
