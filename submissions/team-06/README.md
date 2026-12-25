# OS Workbench

A concurrent job processing platform for CCIP504. Jobs wait in a bounded queue, a scheduler
dispatches them to real worker threads, and a live dashboard shows every step from real engine events.

Built and tested with Python 3.15 on an M1 Mac. Works offline after installation.

## How to run

You need Python 3 (tested with 3.15). Open a terminal in this folder, the one that contains `wb.py`.

1. Install, only the first time:

       python3 -m venv .venv
       .venv/bin/pip install -r requirements.txt

2. Start the project and leave this terminal open:

       .venv/bin/python wb.py start

3. Open http://127.0.0.1:5050 in a browser.

4. Run all 25 tests, either with **Run all** on the Tests page or in a second terminal:

       .venv/bin/python wb.py test

5. Stop the project:

       .venv/bin/python wb.py stop

## All commands

| Action | Command |
|---|---|
| Start | `.venv/bin/python wb.py start` |
| Run all 25 tests | `.venv/bin/python wb.py test` (the project must be running) |
| Run some tests | `.venv/bin/python wb.py test T05 T06` |
| Run the E26 experiments | `.venv/bin/python wb.py test E26-1 E26-2` |
| Reset the engine | `.venv/bin/python wb.py reset` (test results are kept) |
| Stop | `.venv/bin/python wb.py stop`, or Ctrl+C in the terminal where it runs |

Stopping finishes accepted jobs, joins the workers and closes files. In the dashboard, **Stop** stops only
the worker pool: the page stays open to show the final log, and **Start** starts a new pool.

Developer checks:

    .venv/bin/python -m pytest -q                 # engine, web and T01-T25
    .venv/bin/python tests/stress.py 10 5         # T01-T20 ten times, in 5 processes

## Where things are

| Path | Content |
|---|---|
| `workbench/engine/` | Queue, scheduler, workers, locks, budgets, child process helper. No Flask code |
| `workbench/testcenter/cases.py` | T01-T25 |
| `workbench/testcenter/experiments.py` | Intentionally faulty code for T19 and T20 only |
| `workbench/testcenter/e26.py` | E26 individual experiments, based on T20 and T22 |
| `workbench/web/` | HTTP API, Server-Sent Events and the dashboard |
| `evidence/` | Final test export (CSV and JSON) and the trace files it refers to |
| `data/` | Created when the app runs: latest result per test, and one trace file per test run |

## Results and report

- **Test results:** `evidence/os-workbench-results.csv` and `evidence/os-workbench-results.json`. They include the nine raw T17 benchmark runs.
- **Traces:** `evidence/traces/`. Each result names its trace file.
- **Technical report and individual E26 notes:** in the team's private ZIP, as the course rules require. They are not in this public folder.

## Design in short

- **Queue:** holds waiting jobs only. FCFS, or non-preemptive priority where a lower number runs first and ties keep arrival order.
- **Idle workers** block in `Condition.wait()`. There is no polling loop.
- **Lock order:** `A -> B -> result_file -> counter -> engine lock -> event bus lock`.
- **Budgets:** the job at the head of the queue waits until its units and MiB are free. Later jobs do not overtake it.
- **IPC:** JSON over stdin and stdout pipes to `helper.py`, a separate process.
- **Clock:** every measurement uses the engine's monotonic clock, never the browser or an animation.

## Known limits

- Python runs one thread of bytecode at a time, so more workers speed up waiting and file jobs, not counter jobs.
- Unit and memory budgets are logical limits. They do not allocate memory.
- Queued jobs and the event log are kept in memory. Restarting the server clears them, but test results stay on disk.
