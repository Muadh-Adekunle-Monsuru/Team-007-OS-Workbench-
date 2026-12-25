"""HTTP API and SSE tests, over a real local socket."""
import json
import threading
import time
import urllib.error
import urllib.request

import pytest
from werkzeug.serving import make_server

from workbench.web.app import create_app


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    app = create_app(tmp_path_factory.mktemp("web"))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, data=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{server.port}{path}", data=None if data is None else json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read().decode()
                return r.status, json.loads(raw) if "json" in r.headers["Content-Type"] else raw
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    call.port, call.wb = server.port, app.wb
    yield call
    assert app.wb.shutdown()
    server.shutdown()


def idle(web):
    assert web.wb.engine.wait_idle(20)


class Stream:
    def __init__(self, port):
        self.r = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events", timeout=20)

    def next(self):
        kind = data = None
        while True:
            line = self.r.readline().decode().rstrip("\n")
            if line.startswith("event: "):
                kind = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
            elif not line and kind:
                return kind, data


def test_submit_view_and_reject(web):
    code, out = web("/api/jobs", {"type": "wait", "params": {"ms": 5}, "tag": "x"})
    assert code == 201
    idle(web)
    code, job = web(f"/api/jobs/{out['accepted'][0]}")
    assert job["state"] == "Completed" and [h["type"] for h in job["history"]] == ["job_queued", "job_started", "job_completed"]
    assert web("/api/jobs", {"type": "wait", "params": {"ms": -1}})[0] == 422
    assert web("/api/jobs/J9999")[0] == 404
    for bad in ({"type": "race"}, {"type": ["wait"]}, {}):
        assert web("/api/jobs", bad)[0] == 422
    for bad in ({"type": "wait", "count": 0}, {"type": "wait", "nope": 1}, [1]):
        assert web("/api/jobs", bad)[0] == 400


def test_foreign_sites_are_refused(web):
    assert web("/api/reset", {}, {"Origin": "http://evil.example"})[0] == 403
    assert web("/api/state", None, {"Host": "evil.example"})[0] == 403


def test_settings_hold_release_stop_start(web):
    assert web("/api/settings", {"workers": 2, "capacity": 2, "policy": "priority"})[0] == 200
    assert web("/api/settings", {"workers": 9})[0] == 400 and web("/api/settings", {"workers": "2"})[0] == 400
    assert web("/api/hold", {})[0] == 200
    code, out = web("/api/jobs", {"type": "wait", "params": {"ms": 5}, "count": 3})
    assert len(out["accepted"]) == 2 and out["rejected"][0]["code"] == "queue_full"
    assert web("/api/settings", {"workers": 1})[0] == 409 and web("/api/reset", {})[0] == 409
    assert web("/api/release", {})[0] == 200
    idle(web)
    assert web("/api/stop", {})[0] == 200
    assert web.wb.engine.wait_stopped(10) and web("/api/stop", {})[0] == 409
    assert web("/api/state")[1]["log"][-1]["type"] == "engine_stopped"
    assert web("/api/start", {})[0] == 200 and web("/api/reset", {})[0] == 200
    assert web("/api/state")[1]["config"]["workers"] == 3


def test_reconnect_restores_state(web):
    a = Stream(web.port)
    kind, snap = a.next()
    assert kind == "snapshot"
    a.r.close()
    web("/api/jobs", {"type": "wait", "params": {"ms": 1}, "count": 10})
    idle(web)
    b = Stream(web.port)
    kind, snap2 = b.next()
    assert kind == "snapshot" and snap2["seq"] > snap["seq"]
    assert snap2["jobs"] == web("/api/state")[1]["jobs"] and len(snap2["jobs"]) >= 10
    web("/api/jobs", {"type": "wait", "params": {"ms": 1}})
    while True:
        kind, events = b.next()
        assert kind == "events" and all(e["seq"] > snap2["seq"] for e in events)
        if any(e["type"] == "job_completed" for e in events):
            break
    b.r.close()


def test_tests_run_export_and_survive_reset(web):
    assert web("/api/tests/run", {"ids": ["T99"]})[0] == 400
    assert web("/api/tests/run", {"ids": ["T02", "T06"]})[0] == 202
    assert web("/api/reset", {})[0] == 409  # a test owns the engine
    end = time.time() + 20
    while web("/api/tests")[1]["status"]["active"] and time.time() < end:
        time.sleep(0.05)
    assert web("/api/reset", {})[0] == 200
    last = {t["test_id"]: t["last"] for t in web("/api/tests")[1]["tests"]}
    assert last["T02"]["result"] == last["T06"]["result"] == "pass" and last["T01"] is None
    assert '"type": "job_rejected"' in web("/api/traces/" + last["T06"]["trace"].split("#")[0].split("/")[1])[1]
    assert web("/api/traces/..%2Fresults.json")[0] == 404
    rows = web("/api/tests/export.json")[1]
    assert {"test_id", "settings", "input", "expected", "observed", "result", "trace"} <= set(rows["results"][0]) and len(rows["not_run"]) == 23
    csv = web("/api/tests/export.csv")[1]
    assert csv.startswith("test_id,") and "T06" in csv
