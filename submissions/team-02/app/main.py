"""FastAPI server: REST API for the engine plus the dashboard at http://127.0.0.1:8000/"""

import io
import json
import os
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from .core import build
from .resources import RES
from .testcenter import TESTS

eng, tc = build()
app = FastAPI(title="OS Workbench")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class JobIn(BaseModel):
    type: str
    params: dict[str, Any] = {}
    priority: int = 0
    units: int = 0
    tag: Optional[str] = None
    hold: bool = False


class ConfigIn(BaseModel):
    workers: int
    capacity: int
    policy: str
    budget: Optional[int] = None


class RunIn(BaseModel):
    tests: Optional[list[str]] = None
    opts: dict[str, Any] = {}


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/api/state")
def state():
    snap = eng.snapshot()
    snap["counter"] = RES.counter
    snap["children_active"] = RES.children_active
    return snap


@app.get("/api/events")
def events(since: int = 0, limit: int = 300):
    evs = [e for e in eng.events[-2000:] if e["n"] > since]
    return evs[-limit:]


@app.post("/api/jobs")
def submit(job: JobIn):
    return eng.submit(job.type, job.params, job.priority, job.units, job.tag, job.hold)


@app.post("/api/jobs/{job_id}/release")
def release_job(job_id: str):
    if not eng.release_job(job_id):
        raise HTTPException(404, "no such job")
    return {"released": job_id}


@app.post("/api/config")
def config(c: ConfigIn):
    try:
        if not eng.workers:
            eng.restart()
        eng.configure(c.workers, c.capacity, c.policy, c.budget)
    except (RuntimeError, ValueError) as e:
        raise HTTPException(409, str(e))
    return eng.settings()


@app.post("/api/dispatch/{action}")
def dispatch(action: str):
    if action == "hold":
        eng.hold_dispatch()
    elif action == "release":
        eng.release_dispatch()
    else:
        raise HTTPException(404)
    return {"dispatch_held": eng.dispatch_held}


@app.post("/api/stop")
def stop():
    eng.stop_graceful()
    return {"stopping": True}


@app.post("/api/reset")
def reset():
    try:
        if eng.stopping:
            eng.wait_stopped(5)
        if not eng.workers:
            eng.restart()
        eng.reset()
        RES.reset()
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"reset": True}


@app.get("/api/tests")
def tests():
    return {"tests": [{"id": k, "title": v[0]} for k, v in TESTS.items()],
            "results": tc.results, "status": tc.status}


@app.post("/api/tests/run")
def run_tests(body: RunIn):
    if tc.status["running"]:
        raise HTTPException(409, f"{tc.status['running']} is still running")
    ids = [t.upper() for t in (body.tests or list(TESTS))]
    unknown = [t for t in ids if t not in TESTS]
    if unknown:
        raise HTTPException(404, f"unknown tests {unknown}")
    if len(ids) == 1 and body.opts:
        import threading
        threading.Thread(target=tc.run, args=(ids[0],), kwargs=body.opts, daemon=True).start()
    else:
        tc.run_all_async(ids)
    return {"started": ids}


@app.get("/api/export.json")
def export_json():
    return JSONResponse(tc.export_json(),
                        headers={"Content-Disposition": "attachment; filename=test_results.json"})


@app.get("/api/export.csv")
def export_csv():
    buf = io.StringIO()
    tc.export_csv(buf)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=test_results.csv"})


@app.get("/api/trace.jsonl")
def trace():
    body = "".join(json.dumps(e, default=str) + "\n" for e in list(eng.events))
    return Response(body, media_type="application/x-ndjson",
                    headers={"Content-Disposition": "attachment; filename=trace.jsonl"})


@app.post("/api/save")
def save():
    """Write the current results and trace into results/ (same files the CLI writes)."""
    tc.save()
    return {"saved": "results/"}
