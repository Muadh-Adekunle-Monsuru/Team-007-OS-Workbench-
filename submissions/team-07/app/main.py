"""FastAPI application: REST API + SSE live event stream + static dashboard.

All views are backed by real backend events (the EventLog is the single source
of truth). The dashboard is served from static/.
"""
from __future__ import annotations

import asyncio
import json
import queue as _queue
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .engine import Engine
from .models import JobType, Policy
from .testcenter import TestCenter

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"

app = FastAPI(title="OS Workbench", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

engine = Engine(data_dir=str(ROOT / "evidence"))
test_center = TestCenter(engine)

# Serve static assets
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


class JobRequest(BaseModel):
    type: str
    params: dict
    priority: int = 0
    client_tag: Optional[str] = None


class SettingsRequest(BaseModel):
    worker_count: int
    capacity: int
    policy: str


class HoldRequest(BaseModel):
    job_id: str


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(str(STATIC / "index.html"))


@app.get("/api/state")
def state():
    return engine.snapshot()


@app.get("/api/jobs")
def jobs():
    return [j.to_dict() for j in engine.job_history]


@app.get("/api/rejections")
def rejections():
    return [r.to_dict() for r in engine.rejections]


@app.get("/api/queue")
def queue_state():
    snap = engine.snapshot()
    return {"queue": snap["queue"], "size": snap["queue_size"], "capacity": snap["queue_capacity"]}


@app.get("/api/workers")
def workers():
    snap = engine.snapshot()
    return {"workers": snap["workers"], "running_count": snap["running_count"],
            "peak_running": snap["peak_running"]}


@app.get("/api/settings")
def get_settings():
    return engine.settings.to_dict()


@app.patch("/api/settings")
def patch_settings(req: SettingsRequest):
    policy = Policy(req.policy)
    engine.configure(req.worker_count, req.capacity, policy)
    return engine.settings.to_dict()


@app.post("/api/jobs")
def submit(req: JobRequest):
    job_type = JobType(req.type)
    result = engine.submit(job_type, req.params, req.priority, req.client_tag)
    if hasattr(result, "to_dict"):
        return result.to_dict()
    return {"error": str(result)}


@app.post("/api/gates/pause")
def gates_pause():
    engine.pause_dispatch()
    return {"ok": True}


@app.post("/api/gates/resume")
def gates_resume():
    engine.resume_dispatch()
    return {"ok": True}


@app.post("/api/gates/hold")
def gates_hold(req: HoldRequest):
    engine.hold_job(req.job_id)
    return {"ok": True, "job_id": req.job_id}


@app.post("/api/gates/release")
def gates_release():
    engine.release_job()
    return {"ok": True}


@app.post("/api/shutdown")
def shutdown():
    engine.request_stop()
    return {"ok": True, "stopping": engine.stopping}


@app.post("/api/shutdown/await")
def shutdown_await():
    engine.await_shutdown()
    return {"ok": True, "closed": engine.closed}


@app.post("/api/reset")
def reset():
    engine.reset()
    return {"ok": True}


@app.get("/api/tests")
def list_tests():
    return test_center.list_tests()


@app.post("/api/tests/{test_id}/run")
def run_test(test_id: str):
    result = test_center.run(test_id)
    return result


@app.post("/api/tests/run-all")
def run_all():
    results = test_center.run_all()
    return {"results": results}


@app.get("/api/export.csv")
def export_csv():
    from .export import to_csv
    results = list(test_center.results.values())
    return JSONResponse(content={"csv": to_csv(results)})


@app.get("/api/export.json")
def export_json():
    from .export import to_json
    results = list(test_center.results.values())
    return JSONResponse(content={"results": to_json(results)})


@app.get("/api/events")
async def events_stream(request: Request):
    """Server-Sent Events stream of real backend events."""
    q: _queue.Queue = engine.events.subscribe()

    async def generator():
        try:
            # Send a hello event with the current seq so the client can sync.
            yield f"event: hello\ndata: {json.dumps({'seq': engine.events.current_seq()})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.to_thread(q.get, True, 1.0)
                    yield f"event: event\ndata: {json.dumps(event)}\n\n"
                except _queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            engine.events.unsubscribe(q)

    return StreamingResponse(generator(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)