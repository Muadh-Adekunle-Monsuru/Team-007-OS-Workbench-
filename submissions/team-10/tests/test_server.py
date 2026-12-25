"""HTTP integration tests for the real local server."""

from __future__ import annotations

import json
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from src.server import MAX_BODY, Server


@pytest.fixture
def live_server(tmp_path):
    server = Server(tmp_path / "run")
    thread = threading.Thread(
        target=server.serve,
        kwargs={"port": 0},
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 5
    while server._http is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server._http is not None, "HTTP server did not start"
    base_url = f"http://127.0.0.1:{server._http.server_address[1]}"
    try:
        yield base_url, server
    finally:
        if thread.is_alive():
            try:
                _post(base_url, "/api/shutdown", {})
            except OSError:
                if server._http is not None:
                    server._http.shutdown()
        thread.join(timeout=5)


def _post(base_url: str, path: str, payload: dict, **headers) -> tuple[int, dict]:
    request = Request(
        base_url + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def _next_sse_record(stream):
    event_id = None
    event_name = "message"
    data = []
    while True:
        line = stream.readline().decode("utf-8").rstrip("\r\n")
        if line.startswith("id:"):
            event_id = line[3:].strip()
        elif line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            payload = json.loads("\n".join(data))
            if isinstance(payload, dict):
                return event_id, event_name, payload
            event_name, data = "message", []


def test_root_state_and_job_submission(live_server):
    base_url, _server = live_server
    with urlopen(base_url + "/", timeout=5) as response:
        page = response.read().decode("utf-8")
    assert response.status == 200
    assert "Run all 25 tests" in page

    with urlopen(base_url + "/api/state", timeout=5) as response:
        state = json.load(response)
    assert state["config"]["workers"] >= 1
    assert len(state["tests"]["ids"]) == 25

    status, accepted = _post(
        base_url,
        "/api/jobs",
        {"type": "child", "params": {"a": 7, "b": 5}},
    )
    assert status == 200

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with urlopen(base_url + "/api/state", timeout=5) as response:
            state = json.load(response)
        finished = state["completed"] + state["failed"]
        job = next((item for item in finished if item["id"] == accepted["id"]), None)
        if job is not None:
            break
        time.sleep(0.02)
    assert job is not None
    assert job["state"] == "completed"
    assert job["result"] == 12


def test_api_rejects_bad_json_oversized_body_and_nonlocal_host(live_server):
    base_url, _server = live_server
    malformed = Request(
        base_url + "/api/jobs",
        data=b"{not json",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(HTTPError) as malformed_error:
        urlopen(malformed, timeout=5)
    assert malformed_error.value.code == 400

    oversized = Request(
        base_url + "/api/jobs",
        data=b"x" * (MAX_BODY + 1),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(HTTPError) as oversized_error:
        urlopen(oversized, timeout=5)
    assert oversized_error.value.code == 413

    status, error = _post(
        base_url,
        "/api/jobs",
        {"type": "wait", "params": {"ms": 1}},
        Host="attacker.invalid",
    )
    assert status == 403
    assert error["error"] == "local requests only"


def test_tests_api_runs_case_and_exposes_trace(live_server):
    base_url, _server = live_server
    status, accepted = _post(base_url, "/api/tests/run", {"ids": ["T14"]})
    assert status == 200
    assert accepted["started"] == ["T14"]

    deadline = time.monotonic() + 10
    result = None
    while time.monotonic() < deadline:
        with urlopen(base_url + "/api/state", timeout=5) as response:
            state = json.load(response)
        result = state["tests"]["results"].get("T14")
        if result is not None:
            break
        time.sleep(0.05)
    assert result is not None
    assert result["passed"] is True

    with urlopen(base_url + "/api/trace?test=T14", timeout=5) as response:
        trace = json.load(response)
    assert any(item["event"] == "child_started" for item in trace)
    assert any(item["event"] == "child_exited" for item in trace)


def test_event_stream_resumes_from_last_event_id(live_server):
    base_url, _server = live_server
    first_stream = urlopen(base_url + "/api/events", timeout=5)
    first_status, first = _post(
        base_url, "/api/jobs", {"type": "wait", "params": {"ms": 50}}
    )
    assert first_status == 200
    first_cursor = None
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        event_id, _event_name, record = _next_sse_record(first_stream)
        if record.get("event") == "queued" and record.get("job") == first["id"]:
            first_cursor = event_id
            break
    first_stream.close()
    assert first_cursor is not None

    resumed = urlopen(
        Request(
            base_url + "/api/events",
            headers={"Last-Event-ID": first_cursor},
        ),
        timeout=5,
    )
    second_status, second = _post(
        base_url, "/api/jobs", {"type": "wait", "params": {"ms": 10}}
    )
    assert second_status == 200
    observed = []
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        _event_id, _event_name, record = _next_sse_record(resumed)
        observed.append(record)
        if record.get("event") == "queued" and record.get("job") == second["id"]:
            break
    resumed.close()
    assert any(
        record.get("event") == "queued" and record.get("job") == second["id"]
        for record in observed
    )
    assert not any(
        record.get("event") == "queued" and record.get("job") == first["id"]
        for record in observed
    )
