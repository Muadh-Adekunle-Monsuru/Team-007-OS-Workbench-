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
python -m pip install -r requirements.txt
```

Windows (PowerShell):

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Commands

On Windows, use `.\.venv\Scripts\python.exe` in place of `python` below. If the
launcher cannot find Python, use the full path to your installed Python 3.11
executable with `-m venv .venv`. For a standard per-user installation in PowerShell:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe" -m venv .venv
```

| Action | Command |
|---|---|
| Start | `python run.py`, then open http://127.0.0.1:8504 |
| Run all tests | `python run.py --test all` (about 50 s) |
| Run some tests | `python run.py --test T05,T06` |
| Reset | Stop the app and back up evidence first. `python run.py --reset` deletes `runtime/` and all of `results/` |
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

`results/test_results.csv` and `.json` contain the latest result for each test,
including settings, input, expected and observed results, verdict, tables and trace
reference. Each execution has its own ID, a complete record in `results/runs/`
and a trace in `results/traces/`. The suffix `#L1-L30` identifies lines 1 to 30.
Use `results/history.jsonl` to locate earlier runs, including failures. For benchmarks
use the execution ID together with `trace_run` to identify each trial.

T17, T21, T22 and T25 also export the latest raw and summary tables as separate
CSV files. A failed rerun without tables removes the previous standalone CSVs.
The earlier record retains its tables. Review evidence for personal data before
publishing. Keep `private/e26/` in the private course package only.

## Known limits

- The standard Python interpreter runs one thread of Python code at a time (the GIL). More workers do not speed up CPU jobs, as T22 shows. Waits, file I/O and child processes do overlap.
- The memory budget in T23 is a logical limit. It does not allocate memory.
- Job history is kept in memory and in the trace file. It is not reloaded after a restart.
