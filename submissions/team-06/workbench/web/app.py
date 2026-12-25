"""HTTP API and Server-Sent Events. No scheduling logic lives here."""
import json
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request, send_from_directory

from werkzeug.exceptions import HTTPException

from ..engine import Invalid
from .service import Conflict, Workbench


def sse(event, data, seq):
    return f"id: {seq}\nevent: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def create_app(data_dir, on_shutdown=None):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    wb = app.wb = Workbench(Path(data_dir))

    @app.before_request
    def local_only():
        """Refuse other host names and other websites' requests to this local server."""
        if request.host.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
            return jsonify(error="Unknown host"), 403
        origin = request.headers.get("Origin")
        if request.method != "GET" and origin and origin != f"http://{request.host}":
            return jsonify(error="Cross-site request refused"), 403

    @app.after_request
    def headers(resp):
        resp.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.errorhandler(Invalid)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(Conflict)
    def conflict(exc):
        return jsonify(error=str(exc)), 409

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return jsonify(error=exc.description), exc.code

    def body():
        data = request.get_json(silent=True) if request.content_length else {}
        if not isinstance(data, dict):
            raise Invalid("Send a JSON object")
        return data

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/state")
    def state():
        return jsonify(wb.state())

    @app.get("/api/events")
    def events():
        def stream():
            sub, snap = wb.attach()
            try:
                yield sse("snapshot", snap, snap["seq"])
                while True:
                    items, lagged = sub.take(10)
                    if sub.closed and not items:
                        return
                    if lagged:  # this browser fell behind: send the full state again
                        wb.engine.bus.unsubscribe(sub)
                        sub, snap = wb.attach()
                        yield sse("snapshot", snap, snap["seq"])
                    elif items:
                        yield sse("events", items, items[-1]["seq"])
                    else:
                        yield ": keep-alive\n\n"
            finally:
                wb.engine.bus.unsubscribe(sub)

        return Response(stream(), mimetype="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.post("/api/jobs")
    def submit():
        out = wb.submit(body())
        return jsonify(out), 201 if out["accepted"] else 422

    @app.get("/api/jobs/<job_id>")
    def job(job_id):
        found = wb.engine.job(job_id)
        return jsonify(found) if found else (jsonify(error="No such job in the current run"), 404)

    @app.post("/api/settings")
    def settings():
        wb.configure(body())
        return jsonify(ok=True)

    @app.post("/api/<action>")
    def action(action):
        calls = {"hold": wb.hold, "stop": wb.stop, "start": wb.restart, "reset": wb.reset, "release": lambda: wb.release(body().get("job"))}
        if action not in calls:
            return jsonify(error="Unknown action"), 404
        calls[action]()
        return jsonify(ok=True)

    @app.post("/api/shutdown")
    def shutdown():
        if not on_shutdown:
            return jsonify(error="Not available"), 404
        on_shutdown()
        return jsonify(ok=True)

    @app.get("/api/tests")
    def tests():
        return jsonify(tests=wb.tests.listing(), status=wb.tests.status())

    @app.post("/api/tests/run")
    def run_tests():
        return jsonify(ids=wb.run_tests(body().get("ids"))), 202

    @app.get("/api/results")
    def results():
        return jsonify(wb.tests.metrics())

    @app.get("/api/tests/export.<fmt>")
    def export(fmt):
        if fmt not in ("csv", "json"):
            return jsonify(error="Use csv or json"), 404
        text = wb.tests.export_csv() if fmt == "csv" else wb.tests.export_json()
        return Response(text, mimetype="text/csv" if fmt == "csv" else "application/json",
                        headers={"Content-Disposition": f"attachment; filename=os-workbench-results.{fmt}"})

    @app.get("/api/traces/<name>")
    def trace(name):
        return send_from_directory(wb.tests.traces.resolve(), name, mimetype="text/plain")

    return app
