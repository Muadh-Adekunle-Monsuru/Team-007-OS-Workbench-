"""E26 helper: change ONE factor, take TWO measurements.

  python e26.py                 list the experiments
  python e26.py T21 4 6         run T21 with the factor set to 4, then 6

Write your prediction BEFORE running. Output goes to e26_output/ (not for GitHub).
"""
import json
import os
import statistics
import sys
import time

import experiments as ex
from engine import Service


def t20(svc, v):
    return ex.deadlock(svc.configure(workers=1), v)["elapsed_ms"]


def t23(svc, v):
    eng, _, second, _ = ex.memory_budget(svc, v)
    eng.open_all_gates()
    eng.wait_idle()
    return round(second.started_ms - second.submitted_ms, 2)


def t24(svc, v):
    eng = svc.configure(workers=v, capacity=100)
    eng.hold_dispatch()
    for f in (False, True, False) * 2:
        eng.submit("child", {"fail": f}, units=1)
    start = eng.release_dispatch()
    eng.wait_idle()
    return round(max(j.finished_ms for j in eng.jobs.values()) - start, 2)


# case: (factor you change, what is measured, function)
MENU = {
    "T19": ("increments per thread, no lock", "lost updates", lambda s, v: ex.race(s.configure(workers=1), v)["lost_updates"]),
    "T20": ("timeout on the second lock, ms", "ms until the deadlock is resolved", t20),
    "T21": ("number of workers", "median elapsed seconds for 12 x W(250)", lambda s, v: statistics.median(r["elapsed_s"] for r in ex.benchmark(s, v))),
    "T22": ("number of workers, file jobs", "median elapsed ms", lambda s, v: statistics.median(r["elapsed_ms"] for r in ex.cpu_vs_io(s, "file", v))),
    "T23": ("budget size, MiB (6 or more)", "ms the 4 MiB job waited in the queue", t23),
    "T24": ("number of workers (budget stays 4)", "ms to finish six child-process jobs", t24),
    "T25": ("increments per CPU job", "mean process CPU % during the load", lambda s, v: ex.monitor(s, increments=v)["mean_cpu_percent_during"]),
}

if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1].upper() not in MENU:
        print(__doc__)
        for k, (f, m, _) in MENU.items():
            print(f"  {k}  change: {f}\n       measure: {m}")
        sys.exit()
    case, (factor, unit, fn) = sys.argv[1].upper(), MENU[sys.argv[1].upper()]
    svc, out = Service(), []
    svc.recorder = trace = []
    for v in (int(sys.argv[2]), int(sys.argv[3])):
        out.append({"value": v, "measured": fn(svc, v)})
        print(f"{factor} = {v}:  {out[-1]['measured']}  ({unit})")
    svc.recorder = None
    svc.engine.dispose()
    os.makedirs("e26_output", exist_ok=True)
    name = f"e26_output/{case}_{time.strftime('%Y%m%d_%H%M%S')}"
    with open(name + ".json", "w") as f:
        json.dump({"case": case, "factor": factor, "measure": unit, "results": out}, f, indent=1)
    with open(name + "_trace.jsonl", "w") as f:
        f.writelines(json.dumps(e) + "\n" for e in trace)
    print("Trace location:", name + "_trace.jsonl")
