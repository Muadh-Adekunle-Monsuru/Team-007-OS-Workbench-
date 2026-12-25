"""E26: one student, one case, one factor changed, two measurements.

The prediction is stored with a timestamp before the first measurement starts.
Notes are personal, so they go to private/ and never into the public repository.
"""
import json
import statistics
from datetime import datetime

from . import cases
from .trace import Trace, now_ms, wall


def timed(ctx, label, value, jobs):
    """Median of three runs, because a single short run is noisy."""
    raw = [cases.timed_run(ctx, f"{label}r{i}", value, jobs)["elapsed_s"] * 1000 for i in (1, 2, 3)]
    return statistics.median(raw), {"raw_ms": [round(r, 2) for r in raw]}


def m_race(ctx, label, value):
    total, _ = cases.race_run(ctx, label, value, False)
    return 2 * value - total, {"expected": 2 * value, "counter": total}


def m_deadlock(ctx, label, value):
    waits = [j.result["waited_ms"] for j in cases.deadlock_run(ctx, label, value)]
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
        e.wait_done()
    return second.started - start, {"first_job_ran_ms": round(first.finished - first.started, 1)}


def m_faults(ctx, label, value):
    with ctx.engine(label, workers=value, hold_dispatch=True) as e:
        jobs = [e.submit("child", {"a": 7, "b": 5, "exit_code": code}, units=1)
                for code in ctx.input["pattern"] * ctx.input["repeat"]]
        start = e.release_dispatch()
        e.wait_done()
    return max(j.finished for j in jobs) - start, {"states": [j.state for j in jobs]}


def m_monitor(ctx, label, value):
    rows, _, _ = cases.monitored_run(ctx, label, ctx.input["jobs"], ctx.input["increments"], value)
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
    if key not in SPECS:
        raise ValueError("unknown E26 case")
    spec = SPECS[key]
    if (not isinstance(values, list) or len(values) != 2 or values[0] == values[1]
            or not all(type(v) is int and spec[3] <= v <= spec[4] for v in values)):
        raise ValueError(f"give two different integers between {spec[3]} and {spec[4]}")
    if not isinstance(prediction, str) or len(prediction.strip()) < 10:
        raise ValueError("write your prediction first (at least 10 characters)")
    return spec


def run(app, key, spec, values, prediction, folder):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"E26-{key}-{stamp}"
    trace = Trace(app.hub, folder / f"{name}.jsonl", name)
    case = {**app.by_id[key.split("-")[0]], "id": "E26"}
    ctx = cases.Context(app._new_engine, case, trace)
    trace.emit("E26_PREDICTION", "E26", case=key, prediction=prediction.strip())
    predicted, rows = wall(), []
    for value in values:
        first = len(trace.events) + 1
        number, extra = spec[7](ctx, f"{value}", value)
        last = trace.emit("E26_MEASUREMENT", "E26", factor=spec[1], setting=value,
                          value=round(number, 2), unit=spec[5])
        rows.append({"setting": value, "value": round(number, 2), "unit": spec[5],
                     "trace": f"{name}.jsonl#L{first}-L{last['n']}", "detail": extra})
    trace.close()
    fixed = {k: v for k, v in case["settings"].items() if k not in ("workers", "budget")}
    record = {"key": key, "name": name, "question": spec[0], "factor": spec[1], "measures": spec[6],
              "prediction": prediction.strip(), "predicted_at": predicted, "rows": rows,
              "fixed_settings": fixed, "input": case["input"], "finished_ms": now_ms()}
    (folder / f"{name}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    lines = "\n".join(f"| {r['setting']} | {r['value']} {r['unit']} | {r['trace']} |" for r in rows)
    (folder / f"{name}.md").write_text(f"""# E26 note, case {key}

Name: (fill in)

Question: {spec[0]}

Prediction (written {predicted}, before the runs): {prediction.strip()}

Factor changed: {spec[1]}. Measured: {spec[6]}.

Controlled conditions: same machine, same build, {json.dumps(fixed)}, input {json.dumps(case['input'])}

| {spec[1]} | value | trace |
|---|---|---|
{lines}

Interpretation: (fill in: was the prediction right, and why did this happen?)

One limitation: (fill in)
""", encoding="utf-8")


def saved(folder):
    out = []
    for path in sorted(folder.glob("E26-*.json"), reverse=True)[:20]:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return out
