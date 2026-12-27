# OS Workbench — Team 07: Muadh Adekunle Monsur, Chidubem Izuchukwu, Peter Borngreat-Mensah, Edidiong Ini Akpabio

Concurrent Job Processing Platform for **CCIP504 — Operating Systems & System
Programming** (Kadir Has University). A service that accepts more work than it
can run at once: a bounded queue, a configurable blocking worker pool, FCFS and
non-preemptive priority dispatch, four job types plus resource/memory budget
jobs, a complete job history and event log, a live browser dashboard, and an
automated Test Center covering all 25 published tests (T01–T25) with CSV/JSON
export.

> **Sanitisation note:** this public package uses role labels and team handles.
> Full names, student numbers, time records and individual E26 notes are in the
> private ZIP submitted through the course channel.

## How to run

Requirements: Python 3.11+ (tested on 3.13).

```bash
pip install -r requirements.txt
```

### Start the system

```bash
python run.py
```

Then open **http://127.0.0.1:8000** in a browser. (Equivalently: `python -m app.main`.)

### Run the tests

Individually or all sequentially, from the CLI:

```bash
python -m tools.run_tests --test T05        # one test
python -m tools.run_tests --all             # all 25, sequentially
python -m tools.run_tests --all --export evidence/export   # export CSV + JSON
```

Or use the **Test Center** tab in the browser (Run / Run all / Export CSV / Export JSON).

### Reset

- In the browser: press **Reset** (clears queue, history, counters, files, gates).
- Each Test Center run resets to its prescribed clean baseline automatically.

### Stop

- In the browser: press **Graceful stop** (rejects new work, drains queued jobs,
  joins workers, closes files). Press **Release gate** first if a job is held.
- From the terminal: `Ctrl+C`.

## Layout

```
app/            FastAPI backend (engine, queue, workers, gates, resources, executors,
                event log, test center, export, SSE API)
static/         Dashboard (submission form, live queue, worker cards, history,
                event log, Test Center) + Flow tab (animated job pipeline,
                per-job-type "what happens", FCFS-vs-Priority comparison) — no build step
helper/         helper.py — fixed child-process program (stdin/stdout pipe protocol)
tools/          run_tests.py (CLI), smoke.py (core sanity check)
evidence/       Exported test results (CSV/JSON), benchmark data
report.md       Technical report
personal/       Individual E26 notes (private ZIP)
run.py          Launcher
```

## Job types

| Type     | Parameters                                               | Behaviour                                      |
| -------- | -------------------------------------------------------- | ---------------------------------------------- |
| WAIT     | `wait_ms`                                                | Timed wait (sleeps)                            |
| CPU      | `increments`                                             | Increments a shared counter under a lock       |
| FILE     | `text`                                                   | Appends one JSON line to a shared file         |
| CHILD    | `a`, `b`, `force_fail`                                   | Runs the helper over a pipe, reads its reply   |
| RESOURCE | `units`, `hold_ms`                                       | Acquires logical units from a budget (total 4) |
| MEMORY   | `mib`, `hold_ms`                                         | Acquires MiB from a simulated budget (total 8) |
| LOCK     | `order`, `hold_ms`, `force_global_order`, `timeout_mode` | Acquires resource locks A and B                |

States: `Queued → Running → Completed/Failed`. Rejections are recorded
separately with a reason (`INVALID_PARAMS`, `QUEUE_FULL`, `IMPOSSIBLE`,
`SHUTTING_DOWN`).

## Scheduling

- **FCFS:** first-come, first-served by arrival order.
- **Priority:** non-preemptive, lowest priority number first; ties broken by
  arrival order. A running job is never interrupted.
- Workers **block on a condition variable** while idle (no polling loop).
- Settings (worker count, capacity, policy) change only between runs.

## Contributions and time (team-reported)

| Role                 | Scope                                                           | Tests owned                 | Time |
| -------------------- | --------------------------------------------------------------- | --------------------------- | ---- |
| Scheduling lead      | Queue, policies, worker pool, gates, graceful shutdown          | T01–T10, T18                | ~6 h |
| Resources & IPC lead | Shared counter, file appender, A/B locks, child helper, budgets | T11–T17                     | ~6 h |
| Dashboard lead       | Frontend, SSE event stream, Test Center UI, exports             | T08 concurrency, live views | ~6 h |
| Experiments lead     | Experiments, metrics, benchmarks, technical report              | T19–T25                     | ~6 h |

_(Adjust the time column to actuals before submission.)_

## AI use

AI tools were used to scaffold the backend, dashboard and Test Center. All
outputs were verified by running the full test suite (25/25 passing) and by
checking the T17 benchmark against the published sanity check (2 workers:
1.52 s measured vs 1.5 s theoretical; 7.92 jobs/s vs 8 jobs/s). See report.md.
