"""E26: one student, one case, one factor changed, two measurements.

The prediction is stored with a timestamp before the first measurement starts.
Notes are personal, so they go to private/ and never into the public repository.
"""
import json
import math
import statistics
from uuid import uuid4

from . import cases
from .trace import Hub, Trace, now_ms


def timed(ctx, label, value, jobs):
    """Median of three runs, because a single short run is noisy."""
    raw = [cases.timed_run(ctx, f"{label}r{i}", value, jobs)["elapsed_s"] * 1000 for i in (1, 2, 3)]
    return statistics.median(raw), {"raw_ms": raw}


def m_race(ctx, label, value):
    total, completed = cases.race_run(ctx, label, value, False)
    if not completed or not 0 <= total <= 2 * value:
        raise ValueError("incomplete race or invalid counter")
    return 2 * value - total, {"expected": 2 * value, "counter": total}


def m_deadlock(ctx, label, value):
    jobs = cases.deadlock_run(ctx, label, value)
    timeouts = ctx.trace.select("LOCK_TIMEOUT", run=f"E26/{label}")
    if len(timeouts) != 2 or {ev["job"] for ev in timeouts} != {j.id for j in jobs}:
        raise ValueError("missing lock timeout evidence")
    if len(jobs) != 2 or not all(j.state == cases.FAILED and "circular wait" in j.error
                                 for j in jobs):
        raise ValueError("both jobs must reach the expected lock timeout")
    waits = [j.result["waited_ms"] for j in jobs]
    if not all(math.isfinite(w) and w >= value - 5 for w in waits):
        raise ValueError("invalid lock timeout measurement")
    return statistics.mean(waits), {"waited_ms": waits}


def m_scaling(ctx, label, value):
    return timed(ctx, label, value, [ctx.input["job"]] * ctx.input["jobs"])


def m_cpu(ctx, label, value):
    return timed(ctx, label, value, [{"type": "cpu", "params": ctx.input["cpu"]}] * 12)


def m_fileio(ctx, label, value):
    return timed(ctx, label, value, [{"type": "fileio", "params": ctx.input["fileio"]}] * 12)


def m_memory(ctx, label, value):
    """Hold 6 MiB for 500 ms and measure how long the 4 MiB job stays in the queue."""
    with ctx.engine(label, budget=value, hold_dispatch=True) as e:
        first = e.submit("wait", {"ms": 500}, units=6)
        second = e.submit("wait", {"ms": 100}, units=4)
        start = e.release_dispatch()
        if not e.wait_done() or not cases.all_completed([first, second]) or e.used:
            raise ValueError("memory workload did not complete and release its budget")
    return second.started - start, {"first_job_ran_ms": first.finished - first.started}


def m_faults(ctx, label, value):
    with ctx.engine(label, workers=value, hold_dispatch=True) as e:
        codes = ctx.input["pattern"] * ctx.input["repeat"]
        jobs = [e.submit("child", {"a": 7, "b": 5, "exit_code": code}, units=1) for code in codes]
        start = e.release_dispatch()
        if not e.wait_done() or e.used or len(jobs) != 6:
            raise ValueError("child batch did not finish and release its resources")
        for job, code in zip(jobs, codes):
            result = job.result or {}
            expected = cases.COMPLETED if code == 0 else cases.FAILED
            if (job.state != expected or result.get("exit_code") != code
                    or (code == 0 and result.get("reply") != 12)):
                raise ValueError("unexpected child outcome")
    return max(j.finished for j in jobs) - start, {"states": [j.state for j in jobs]}


def m_monitor(ctx, label, value):
    rows, jobs, engine = cases.monitored_run(ctx, label, ctx.input["jobs"], ctx.input["increments"], value)
    if len(jobs) != 90 or not cases.all_completed(jobs) or engine.counter != 900000:
        raise ValueError("incomplete monitoring workload")
    during = cases.phase_summary(rows)[1]
    return during["mean_cpu_percent"], during


# key: (question, factor, suggested values, lowest, highest, unit, what is measured, function)
SPECS = {
    "T19": ("How many updates are lost?", "rounds per thread", [100, 500], 1, 5000,
            "lost updates", "expected total minus final counter, unlocked run", m_race),
    "T20": ("How long until the deadlock is broken?", "lock timeout (ms)", [200, 400], 10, 5000,
            "ms", "mean time blocked on the second lock", m_deadlock),
    "T21": ("How does the pool scale?", "workers", [4, 8], 1, 16,
            "ms", "elapsed time for 12 W(250) jobs, median of 3", m_scaling),
    "T22-cpu": ("Do more threads speed up CPU work?", "workers", [1, 4], 1, 16,
                "ms", "elapsed time for 12 CPU jobs, median of 3", m_cpu),
    "T22-fileio": ("Do more threads speed up file I/O?", "workers", [1, 4], 1, 16,
                   "ms", "elapsed time for 12 file I/O jobs, median of 3", m_fileio),
    "T23": ("How long does the 4 MiB job wait?", "budget (MiB)", [8, 10], 6, 64,
            "ms", "queue wait of the 4 MiB job while 6 MiB is held for 500 ms", m_memory),
    "T24": ("How fast is a batch with failing children?", "workers", [1, 3], 1, 16,
            "ms", "elapsed time for 6 child jobs, two of them failing", m_faults),
    "T25": ("How much CPU does the process use?", "workers", [1, 3], 1, 16,
            "% CPU", "mean process CPU during 90 CPU jobs", m_monitor),
}


def describe():
    return [{"key": k, "question": s[0], "factor": s[1], "values": s[2], "low": s[3], "high": s[4],
             "unit": s[5], "measures": s[6]} for k, s in SPECS.items()]


def check(key, values, prediction):
    if not isinstance(key, str) or key not in SPECS:
        raise ValueError("unknown E26 case")
    spec = SPECS[key]
    if (not isinstance(values, list) or len(values) != 2 or values[0] == values[1]
            or not all(type(v) is int and spec[3] <= v <= spec[4] for v in values)):
        raise ValueError(f"give two different integers between {spec[3]} and {spec[4]}")
    if not isinstance(prediction, str) or len(prediction.strip()) < 10:
        raise ValueError("write your prediction first (at least 10 characters)")
    return spec


def controls(key, case):
    """Record the effective workload, excluding only the experimental factor."""
    fixed = {"budget": None, "unit": "units", **case["settings"]}
    fixed["experimental"] = key in ("T19", "T20")
    fixed["hold_dispatch"] = key in ("T21", "T22-cpu", "T22-fileio", "T23", "T24")
    inputs = dict(case["input"])
    if key == "T19":
        inputs.pop("rounds")
        inputs["locked"] = False
    elif key == "T20":
        inputs.pop("timeout_ms")
    elif key == "T23":
        fixed.pop("budget")
        inputs = {"jobs": [{"units": 6, "ms": 500}, {"units": 4, "ms": 100}]}
    else:
        fixed.pop("workers")
    if key.startswith("T22-"):
        kind = key.split("-")[1]
        inputs = {"jobs": inputs["jobs"], "trials": inputs["trials"], "type": kind,
                  "params": inputs[kind]}
    return fixed, inputs


def run(app, key, spec, values, prediction, folder):
    if check(key, values, prediction) != spec:
        raise ValueError("experiment specification does not match the case")
    name = f"E26-{key}-{uuid4().hex}"
    case = {**app.by_id[key.split("-")[0]], "id": "E26"}
    fixed, inputs = controls(key, case)
    # Keep personal predictions and measurements out of the shared live event stream.
    trace = Trace(Hub(), folder / f"{name}.jsonl", name)
    rows = []
    try:
        ctx = cases.Context(app._new_engine, case, trace)
        predicted = trace.emit("E26_PREDICTION", "E26", case=key, prediction=prediction.strip(),
                               fixed_settings=fixed, input=inputs)["wall"]
        for value in values:
            first = len(trace.events) + 1
            number, extra = spec[7](ctx, str(value), value)
            if type(number) not in (float, int) or not math.isfinite(number) or number < 0:
                raise ValueError("invalid experiment measurement")
            events = trace.events[first - 1:]
            if not events or events[0]["event"] != "ENGINE_START" or events[-1]["event"] != "ENGINE_STOPPED":
                raise ValueError("incomplete measurement trace")
            last = trace.emit("E26_MEASUREMENT", "E26", factor=spec[1], setting=value,
                              value=number, unit=spec[5])
            rows.append({"setting": value, "value": number, "unit": spec[5],
                         "trace": f"{name}.jsonl#L{first}-L{last['n']}", "detail": extra})
    finally:
        trace.close()
    record = {"key": key, "name": name, "question": spec[0], "factor": spec[1], "measures": spec[6],
              "prediction": prediction.strip(), "predicted_at": predicted, "rows": rows,
              "fixed_settings": fixed, "input": inputs, "finished_ms": now_ms()}
    lines = "\n".join(f"| {r['setting']} | {r['value']:.2f} {r['unit']} | {r['trace']} |" for r in rows)
    (folder / f"{name}.md").write_text(f"""# E26 note, case {key}

Name: (fill in)

Question: {spec[0]}

Prediction (written {predicted}, before the runs): {prediction.strip()}

Factor changed: {spec[1]}. Measured: {spec[6]}.

Controlled conditions: same machine, same build, {json.dumps(fixed)}, input {json.dumps(inputs)}

| {spec[1]} | value | trace |
|---|---|---|
{lines}

Interpretation: (fill in: was the prediction right, and why did this happen?)

One limitation: (fill in)
""", encoding="utf-8")
    # Publish a completed experiment only after the trace and note are safely closed.
    pending = folder / f"{name}.tmp"
    try:
        pending.write_text(json.dumps(record, indent=1, allow_nan=False), encoding="utf-8")
        pending.replace(folder / f"{name}.json")
    finally:
        pending.unlink(missing_ok=True)


def saved(folder):
    out = []
    paths = sorted(folder.glob("E26-*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for path in paths[:20]:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return out
