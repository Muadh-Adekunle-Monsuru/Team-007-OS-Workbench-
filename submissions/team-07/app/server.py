import json
import threading
import secrets
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .pool import Pool
from . import benchmark, phase2, experiments, e26
from .scenarios import CASES, exercise, verify

CATALOG = {**dict(enumerate(CASES, 1)), **phase2.CASES}
CATALOG[17] = "Nine FCFS trials and three median rows for 12 waits of 250 ms"
CATALOG.update(experiments.CASES)
CATALOG = dict(sorted(CATALOG.items()))
STATIC = Path(__file__).resolve().parents[1] / "static"


class Workbench(ThreadingHTTPServer):
    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.lock = threading.Lock()
        self.pool = Pool()
        self.results = []
        self.benchmark = None
        self.experiments = {}
        self.individual = {}
        self.current = None
        self.token = None

    def client(self, prefix):
        conn = HTTPConnection(*self.server_address, timeout=5)
        try:
            for i in range(50):
                conn.request("POST", "/jobs", json.dumps(dict(ms=10, tag=f"{prefix}{i}")),
                             {"Content-Type": "application/json", "X-Test": self.token})
                response = conn.getresponse()
                if "id" not in json.load(response):
                    raise RuntimeError("Client submission failed")
        finally:
            conn.close()

    def run_benchmark(self, n):
        counts = benchmark.WORKERS + ((8,) if n == 21 else ())
        rows = []
        observed = dict(runs=rows, medians=[])
        result = dict(test=f"T{n}", expected=CATALOG[n], passed=False,
                      settings=dict(workers=counts, capacity=100, policy="FCFS"),
                      inputs=dict(trials=3, jobs=12, kind="Wait", duration_ms=250),
                      observed=observed, trace="observed.runs[].trace.events")
        try:
            for workers in counts:
                for trial in range(1, 4):
                    with self.lock:
                        self.current = f"T{n} · trial {len(rows)+1}/{3*len(counts)} · workers {workers}"
                        self.pool.close()
                        self.pool = Pool(workers, 100, paused=True)
                        if not rows and n == 17:
                            self.benchmark = dict(runs=[], medians=[])
                    row = benchmark.measure(self.pool, trial)
                    rows.append(row)
                    with self.lock:
                        if n == 17:
                            self.benchmark["runs"].append({
                            k: v for k, v in row.items() if k != "trace"})
            observed["medians"] = benchmark.summarize(rows, counts)
            result["passed"] = True
        except Exception as exc:
            result["error"] = str(exc)
            observed["failed_trial"] = self.pool.snapshot()
            self.pool.release()
        finally:
            with self.lock:
                display = dict(runs=[{k: v for k, v in row.items() if k != "trace"}
                                     for row in rows], medians=observed["medians"],
                               error=result.get("error"))
                if n == 17:
                    self.benchmark = display
                else:
                    self.experiments["T21"] = display
                self.results.append(result)

    def run_cases(self, numbers):
        try:
            for n in numbers:
                if n in (17, 21):
                    self.run_benchmark(n)
                    continue
                with self.lock:
                    self.current = f"T{n:02}"
                    self.pool.close()
                    self.pool = Pool(3 if n == 5 or 11 <= n <= 16 or n >= 19 else 1,
                                     100 if n >= 11 or n == 8 else 2 if n == 6 else 20,
                                     "Priority" if n == 10 else "FCFS", n in (9, 25),
                                     budget=8 if n == 23 else 4)
                    self.token = secrets.token_hex() if n == 8 else None
                result = dict(test=self.current, expected=CATALOG[n], passed=False)
                try:
                    if n in experiments.CASES:
                        rows = []
                        experiments.run(n, self.pool, rows)
                        result["passed"] = True
                    elif n in phase2.CASES:
                        phase2.run(n, self.pool)
                        result["passed"] = True
                    else:
                        exercise(n, self.pool, self.client)
                        result["passed"] = verify(n, self.pool.snapshot())
                except Exception as exc:
                    result["error"] = str(exc)
                finally:
                    self.pool.release()
                    data = self.pool.snapshot()
                    result.update(settings=data["settings"], inputs=[
                        e for e in data["events"] if e["event"] in ("Queued", "Rejected")],
                        observed=data, trace="observed.events")
                    if n in experiments.CASES:
                        result["inputs"] = experiments.INPUTS[n]
                        data["measurements"] = rows
                        result["trace"] = "observed.measurements"
                    with self.lock:
                        if n in experiments.CASES:
                            self.experiments[result["test"]] = dict(runs=rows, error=result.get("error"))
                        self.results.append(result)
                        self.token = None
        finally:
            with self.lock:
                self.current = None

    def run_individual(self, case):
        try:
            summary = e26.run(case)
        except Exception as exc:
            summary = dict(error=str(exc))
        with self.lock:
            self.individual[case] = summary
            self.current = None

    def command(self, path, body, token):
        with self.lock:
            if self.current and not (self.token and token == self.token and path == "/jobs"):
                raise ValueError("Test in progress")
            if path == "/jobs":
                return self.pool.submit(**body)
            if path == "/stop":
                if not self.pool.closed:
                    self.pool.request_stop()
                    threading.Thread(target=self.pool.close).start()
                return {"ok": True}
            if self.pool.active or self.pool.queue:
                raise ValueError("Wait for all jobs to finish")
            if path == "/reset":
                replacement = Pool(body["workers"], body["capacity"], body["policy"], budget=body.get("budget", 4))
                self.pool.close()
                self.pool = replacement
            elif path == "/e26":
                case = body["case"]
                if not isinstance(case, str) or case not in e26.CASES:
                    raise ValueError("Invalid E26 experiment")
                self.current = f"E26 · {case}"
                threading.Thread(target=self.run_individual, args=(case,)).start()
            elif path == "/tests":
                n = body["case"]
                if type(n) is not int or n != 0 and n not in CATALOG:
                    raise ValueError("Invalid test")
                self.current = "Starting"
                threading.Thread(target=self.run_cases,
                                 args=([n] if n else list(CATALOG),)).start()
            else:
                raise ValueError("Unknown command")
            return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value, status=200, mime="application/json"):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/":
            return self.reply((STATIC / "index.html").read_bytes(), mime="text/html")
        s = self.server
        with s.lock:
            if self.path == "/export":
                data = s.results.copy()
            elif self.path == "/state":
                data = s.pool.snapshot()
                data.update(individual=s.individual.copy(), experiments=s.experiments.copy(), benchmark=s.benchmark, current=s.current, cases=CATALOG, results=[
                    {k: r[k] for k in ("test", "passed")} for r in s.results])
            else:
                return self.reply({}, 404)
        self.reply(data)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 4096 or self.headers.get_content_type() != "application/json":
                raise ValueError("Expected small JSON body")
            body = json.loads(self.rfile.read(size))
            result = self.server.command(self.path, body, self.headers.get("X-Test"))
            self.reply(result, 400 if "error" in result else 200)
        except (ValueError, KeyError, TypeError) as exc:
            self.reply(dict(error=str(exc)), 400)


if __name__ == "__main__":
    with Workbench(8000) as server:
        print("http://127.0.0.1:8000", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.pool.close()
