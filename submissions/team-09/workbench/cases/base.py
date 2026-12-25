"""What a test case is, and the tools it gets to work with."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Callable

from .. import analysis
from ..engine import Settings

CASES = {}
INPUTS = json.loads((Path(__file__).resolve().parents[2] / "inputs" / "requests.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    group: str
    points: int
    action: str
    expected: str
    settings: dict
    inputs: str
    run: Callable = field(repr=False)

    def public(self):
        return {k: v for k, v in self.__dict__.items() if k != "run"}


def case(id, title, group, points, action, expected, inputs, **settings):
    def register(function):
        CASES[id] = Case(id, title, group, points, action, expected, settings, inputs, function)
        return function
    return register


class Context:
    """Passed to every case. Collects runs, checks and observations."""

    def __init__(self, bench, label, test_id, settings, base_url):
        self.bench = bench
        self.label = label
        self.test_id = test_id
        self.settings = Settings(workers=1, capacity=20).changed(settings)
        self.base_url = base_url
        self.traces = []
        self.checks = []
        self.observed = {}
        self.tables = {}
        self.interpretation = None

    # --- runs ---------------------------------------------------------------

    def engine(self, **changes):
        engine = self.bench.new_run(self.settings.changed(changes), self.label, self.test_id)
        self.traces.append(engine.trace)
        return engine

    def experiment(self):
        trace = self.bench.new_experiment(self.label, self.test_id)
        self.traces.append(trace)
        return trace

    # --- jobs ---------------------------------------------------------------

    @staticmethod
    def request(kind, tag=None, priority=5, units=0, hold=False, **params):
        return {"type": kind, "tag": tag, "priority": priority, "units": units, "hold": hold, "params": params}

    def submit(self, engine, kind, tag=None, **options):
        status, item = engine.submit(self.request(kind, tag, **options))
        if status != "accepted":
            raise AssertionError(f"unexpected rejection of {tag or kind}: {item['reason']}")
        return item

    @staticmethod
    def submit_input(engine, name, tag=None):
        """Submit a request from inputs/requests.json."""
        status, item = engine.submit({**INPUTS[name], "tag": tag})
        if status != "accepted":
            raise AssertionError(f"unexpected rejection of {name}: {item['reason']}")
        return item

    @staticmethod
    def wait_held(engine, job):
        """Return once a held job really occupies a worker."""
        engine.trace.wait_for(lambda e: e["event"] == "job.held" and e["job_id"] == job.id)

    # --- verdict ------------------------------------------------------------

    def check(self, name, ok, detail=""):
        self.checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        return bool(ok)


def preloaded_run(ctx, requests, **changes):
    """Queue everything with dispatch closed, release, wait. Returns (engine, metrics)."""
    engine = ctx.engine(**changes)
    engine.set_dispatch(False)
    for request in requests:
        ctx.submit(engine, **request)
    engine.set_dispatch(True)
    engine.wait_idle(60)
    return engine, analysis.metrics(engine.trace.events())


def benchmark(ctx, worker_counts, trials=3, jobs=12, ms=250):
    """The published T17 protocol. Returns (raw rows, median rows)."""
    raw = []
    for workers in worker_counts:
        for trial in range(1, trials + 1):
            engine, m = preloaded_run(ctx, [{"kind": "wait", "ms": ms}] * jobs, workers=workers)
            waves = -(-jobs // workers)
            raw.append({"workers": workers, "trial": trial, "jobs_completed": m["completed"],
                        "elapsed_s": m["elapsed_s"], "throughput_jobs_per_s": m["throughput_jobs_per_s"],
                        "mean_wait_ms": m["mean_wait_ms"], "peak_running": m["peak_running"],
                        "ideal_elapsed_s": waves * ms / 1000, "trace": engine.trace.ref()})
    return raw, median_rows(raw, ["workers"], ["elapsed_s", "throughput_jobs_per_s", "mean_wait_ms"])


def median_rows(raw, keys, values):
    groups = {}
    for row in raw:
        groups.setdefault(tuple(row[k] for k in keys), []).append(row)
    return [{**dict(zip(keys, group)), "runs": len(rows),
             **{f"median_{v}": round(median(r[v] for r in rows), 4) for v in values}}
            for group, rows in groups.items()]

