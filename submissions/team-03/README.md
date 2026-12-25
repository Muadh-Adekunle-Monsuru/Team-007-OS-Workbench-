# OS Workbench

A bounded job queue, a pool of worker threads and a live dashboard. All tests T01-T25 run from the Test Center or the terminal.

## Requirements

Python 3.9 or newer and one package, `psutil` (memory readings in T25). No build step.

## Install

Run everything from this folder.

Linux or macOS:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Commands

| Action | Command |
|---|---|
| Start | `python run.py`, then open http://127.0.0.1:8504 |
| Run all tests | `python run.py --test all` (about 50 s) |
| Run some tests | `python run.py --test T05,T06` |
| Reset | `python run.py --reset` deletes `runtime/` and `results/` |
| Stop | `Ctrl+C`. Accepted jobs finish first, then the workers are joined |

`--port 9000` changes the port. `--quiet` prints only test results. Do not run the terminal tests while the dashboard is running a test, because both write to `results/`.

The service listens on localhost only. To listen on another address, set `WORKBENCH_PASSWORD` and use `--host`. Each browser logs in once and is remembered.

## Files

| Path | Content |
|---|---|
| `run.py` | Entry point |
| `helper.py` | Fixed child program, talks JSON over stdin/stdout pipes |
| `inputs/cases.json` | Settings, inputs and expected results of T01-T25 |
| `workbench/engine.py` | Queue, scheduling policies, worker threads, budget, shutdown |
| `workbench/jobs.py` | What each job type does |
| `workbench/cases.py` | The tests |
| `workbench/trace.py` | Event log |
| `workbench/app.py`, `server.py`, `static/` | Test runner, exports, HTTP API, dashboard |
| `workbench/e26.py` | E26 measurements. Notes go to `private/`, which git ignores |
| `results/` | Exported evidence |

Read `engine.py` first, starting with `submit`, `_pick` and `_worker`.

## How it works

1. `submit` checks the job under one lock and either puts it in the queue or rejects it with a reason. Rejected jobs get no ID.
2. An idle worker sleeps in `Condition.wait()`. A new job wakes it. There is no polling.
3. `_pick` chooses the next job: arrival order for FCFS, or lowest priority number, then arrival order. A running job is never interrupted.
4. The job runs outside the lock, so other workers continue. The result or error is stored under the lock.

Shared data:

| Data | Protection |
|---|---|
| Queue, running set, budget | one engine lock with two condition variables |
| Shared counter (T11) | `counter_lock` |
| Shared file (T12) | `file_lock` |
| Resources A and B (T13) | one lock each, always taken in the order A, B |

If the first waiting job does not fit in the free budget, later jobs do not overtake it.

## Evidence

`results/test_results.csv` and `.json` hold test ID, settings, input, expected and observed result, pass or fail, and a trace reference. `results/traces/T05.jsonl#L1-L30` means lines 1 to 30 of that file. `results/history.jsonl` keeps every run, including failed ones. T17, T21, T22 and T25 also have their own CSV files with raw runs and medians.

## Known limits

- The standard Python interpreter runs one thread of Python code at a time (the GIL). More workers do not speed up CPU jobs, as T22 shows. Waits, file I/O and child processes do overlap.
- The memory budget in T23 is a logical limit. It does not allocate memory.
- Job history is kept in memory and in the trace file. It is not reloaded after a restart.
