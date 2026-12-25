# OS Workbench: Concurrent Job Processing Platform

A FastAPI service that accepts more jobs than it can run at once. Jobs wait in a bounded queue and are dispatched to a configurable pool of worker threads under FCFS or non-preemptive priority scheduling. A live dashboard shows the queue, workers, jobs and event log. The built-in Test Center runs T01–T25 against the real engine and exports the results.

**Result of the last full run: 25 passed, 0 failed** (see `results/test_results.csv`).

## Requirements

- Python 3.10 or newer (developed on 3.11 on macOS)
- `fastapi`, `uvicorn`, `psutil` (pinned in `requirements.txt`)

## Setup (run once)

```bash
cd submissions/team-02
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### Windows (PowerShell or Command Prompt)

```bat
cd submissions\team-02
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m app.run_tests
.venv\Scripts\uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Windows, replace `.venv/bin/` with `.venv\Scripts\` in every command below. Timings use `time.perf_counter()`, and concurrency checks use event order, so the tests don't depend on Windows' coarser `time.monotonic()` clock (about 15.6 ms before Python 3.13).

## Start

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000/**. The server starts with 1 worker, capacity 20 and FCFS.

## Test

- **In the browser:** open the Test Center panel at the bottom of the dashboard. Click **Run** on any test, **Run T01–T18**, or **Run all T01–T25**. Use **Export JSON**, **Export CSV** and **Trace** to download the results.
- **From the terminal (headless):** this writes every file in `results/`.

```bash
.venv/bin/python -m app.run_tests              # all 25 tests, about 50 s
.venv/bin/python -m app.run_tests T05 T06 T09  # selected tests
.venv/bin/python -m app.run_tests T19 --opt n=1000      # change one factor (E26)
.venv/bin/python -m app.run_tests T21 --opt workers=1,3,6,12
```

The exit code is 0 only when every selected test passes.

## Reset

- Click **Reset** in the header, or run `curl -X POST http://127.0.0.1:8000/api/reset`.
- Reset clears jobs, counters, gates and the temporary result files. Settings and the event log are kept.
- Every test also resets the engine and resources itself before it starts.

## Stop

- **Graceful stop:** click **Graceful stop**, or run `curl -X POST http://127.0.0.1:8000/api/stop`. New jobs are rejected, accepted jobs drain, workers are joined and files are closed. **Reset** or **Apply settings** brings the service back.
- **Stop the server:** press `Ctrl+C` in the uvicorn terminal.

## Project layout

| Path | Purpose |
|---|---|
| `app/engine.py` | Job records, bounded queue, worker pool, FCFS/priority dispatch, dispatch and per-job gates, budget, event log, graceful stop |
| `app/resources.py` | Job handlers (`wait`, `cpu`, `file`, `fileio`, `locks`, `child`, `race`, `deadlock`) and the shared resources and locks they use |
| `app/helper.py` | Fixed helper program for child jobs. It reads `a b` on stdin, replies with JSON on stdout, and `--fail` makes it exit with code 2 |
| `app/testcenter.py` | T01–T25 implementations, the benchmark runner and the CSV/JSON export |
| `app/main.py` | FastAPI routes and the dashboard |
| `app/static/index.html` | Dashboard (plain HTML and JS) |
| `app/run_tests.py` | Headless test runner |
| `results/` | Sanitized evidence from the last full run |

## Job types (submit form or `POST /api/jobs`)

| Type | Parameters (defaults) | What it does |
|---|---|---|
| `wait` | `ms` (100) | `W(ms)`: sleeps; negative values are rejected |
| `cpu` | `increments` (10000) | Increments the shared counter under `counter_lock` |
| `file` | `text` ("OK") | Appends `{"id", "text"}` as one JSON line to the shared file under `file_lock` |
| `child` | `a` (7), `b` (5), `fail` (false) | Runs `helper.py` and talks to it over stdin/stdout pipes. Records parent/child PID, reply and exit code |
| `locks` | `order` (["A","B"]), `hold_ms` (50) | Takes named locks in the global order A→B, whatever order was requested |
| `fileio` | `cycles` (12), `size` (4096) | Writes, fsyncs and reads back a block (T22) |

Every job also takes `priority` (a lower number runs first), `units` (budget units, used for T16/T23), `tag` and `hold` (a test gate that keeps the job in Running until released).

Example:

```bash
curl -X POST http://127.0.0.1:8000/api/jobs -H 'content-type: application/json' \
     -d '{"type":"wait","params":{"ms":250},"priority":1}'
```

## Synchronization design

- **Engine state:** one `threading.Lock` guards the waiting list, job records, running count, budget and gates. One `threading.Condition` built on it handles every blocking wait.
- **Idle workers** call `cond.wait()` with no timeout, so they sleep until `submit`, a dispatch release, a job finishing or a stop calls `notify_all()`. There is no polling loop (T07 shows zero wake-ups during 3 s idle).
- **Dispatch:** FCFS picks the lowest arrival sequence. Priority picks the lowest `(priority, sequence)`, so ties go to the earlier arrival. A running job is never interrupted.
- **Queue capacity** counts waiting jobs only. A full queue rejects the job with a `queue full` reason. Rejections are recorded separately from jobs.
- **Shared counter:** `RES.counter_lock` makes each `counter += 1` atomic (T11).
- **Shared file:** `RES.file_lock` gives each append exclusive access, and the whole line is written and flushed together (T12).
- **Race experiment (T19):** two jobs run on two different workers, and a barrier forces them through each of the 100 rounds together. Unlocked, both read the same old value, so one update is lost per round (final 100). Locked, the same barrier schedule is used and only the lock is added (final 200). The test also checks that two distinct, overlapping workers ran in both versions.
- **Deadlock avoidance:** named locks are always acquired in `GLOBAL_ORDER = ["A", "B"]` (T13). T20 shows the opposite order deadlocking, being broken by a 200 ms timeout, and both jobs then finishing in the global order.
- **IPC:** each child job uses anonymous pipes (`subprocess.Popen` with stdin/stdout). `communicate()` writes the request, reads the reply and reaps the child, so the exit status is always collected (T14, T15, T24).
- **Budget:** a job takes its `units` when dispatched and returns them when it finishes. A job bigger than the whole budget is rejected as impossible. A job that doesn't fit yet waits at the head of the queue (T16, T23).
- **Graceful stop:** new jobs are rejected, the dispatch hold is lifted, workers drain the queue and exit, `stop` joins them and closes files, then logs zero waiting and running (T18).

## Evidence in `results/`

| File | Contents |
|---|---|
| `test_results.csv` / `.json` | One row per test: ID, settings, input, expected, observed, pass/fail and trace reference |
| `trace.jsonl` | Every engine event. Each row's `trace_ref` (`#events-a-b`) points to the event-number range for that test |
| `benchmark_t17.csv` | 9 raw runs (1/2/4 workers × 3) plus 3 median rows |
| `benchmark_t21.csv` | 12 raw runs (1/2/4/8 workers × 3) plus 4 median rows |
| `t22_cpu_vs_io.csv` | 12 rows: CPU vs file I/O, 1 and 4 workers, 3 trials, elapsed and process CPU time |
| `t25_monitor.csv` | Timestamped CPU % and RSS (MiB) samples before, during and after the workload |

### T17 benchmark (12 × W(250), FCFS, medians of 3 runs)

| Workers | Elapsed (s) | Throughput (jobs/s) | Mean queue wait (ms) |
|---|---|---|---|
| 1 | 3.047 | 3.94 | 1395.6 |
| 2 | 1.524 | 7.88 | 633.2 |
| 4 | 0.761 | 15.78 | 252.4 |

Two workers take 1.524 s, against the 1.5 s ideal (six waves of 250 ms). Doubling the workers halves the elapsed time because the waits overlap. This workload measures overlapping waits, not CPU speedup.

## Known limitations

- CPU jobs run as Python threads under the GIL, so the `cpu` workload cannot show parallel CPU speedup (T22).
- On macOS, `os.fsync` does not force the drive cache to flush (that needs `F_FULLFSYNC`), so the file I/O times in T22 are lower than a full disk sync would be.
- The budget uses head-of-line blocking: a job that doesn't fit yet blocks smaller jobs behind it. This avoids starving large jobs but lowers utilisation.
- The dashboard polls the API every 400 ms. The workers themselves never poll.
