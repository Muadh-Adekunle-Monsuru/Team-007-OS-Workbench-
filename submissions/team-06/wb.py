#!/usr/bin/env python3
"""OS Workbench command line: start | test [T01 ...] | reset | stop"""
import json
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HOST, PORT = "127.0.0.1", 5050
URL = f"http://{HOST}:{PORT}"


def call(path, data=None):
    req = urllib.request.Request(URL + path, method="GET" if data is None else "POST",
                                 data=None if data is None else json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as exc:
        sys.exit(f"Refused: {json.load(exc).get('error', exc)}")
    except (urllib.error.URLError, ConnectionError):
        sys.exit("The server is not running. Start it with: .venv/bin/python wb.py start")


def start():
    from werkzeug.serving import WSGIRequestHandler, make_server

    from workbench.web.app import create_app

    class Quiet(WSGIRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_request(self, *args):
            pass

    asked = threading.Event()
    try:
        app = create_app(Path(__file__).with_name("data"), on_shutdown=asked.set)
        server = make_server(HOST, PORT, app, threaded=True, request_handler=Quiet)
    except (OSError, SystemExit):
        sys.exit(f"Port {PORT} is already in use. Stop the other server first: .venv/bin/python wb.py stop")

    def on_signal(*_):
        if asked.is_set():
            sys.exit("Forced exit")
        asked.set()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"OS Workbench is running at {URL}   (Ctrl+C to stop)", flush=True)
    asked.wait()
    print("Stopping: finishing accepted jobs ...", flush=True)
    clean = app.wb.shutdown()
    server.shutdown()
    print("Stopped. Workers joined and files closed." if clean else "Stopped, but some jobs were still unfinished after 30 s.", flush=True)


def test(ids):
    ids = call("/api/tests/run", {"ids": ids or "all"})["ids"]
    seen = {}
    while True:
        out = call("/api/tests")
        done = len(ids) - len([i for i in ids if i in out["status"]["pending"] or i == out["status"]["current"]])
        for t in out["tests"]:
            if t["test_id"] in ids[:done] and t["test_id"] not in seen and t["last"]:
                seen[t["test_id"]] = t["last"]["result"]
                print(f"{t['test_id']}  {t['last']['result'].upper():4}  {t['title']}", flush=True)
        if not out["status"]["active"]:
            break
        time.sleep(0.3)
    failed = [i for i, r in seen.items() if r != "pass"]
    print(f"{len(seen) - len(failed)} of {len(ids)} passed" + (f". Failed: {', '.join(failed)}" if failed else ""))
    sys.exit(bool(failed) or len(seen) != len(ids))


if __name__ == "__main__":
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if cmd == "start":
        start()
    elif cmd == "test":
        test([a.upper() for a in args])
    elif cmd == "reset":
        call("/api/reset", {})
        print("Reset: clean run with default settings. Test results are kept.")
    elif cmd == "stop":
        call("/api/shutdown", {})
        print("Stopping. Accepted jobs finish first.")
    else:
        sys.exit(__doc__)
