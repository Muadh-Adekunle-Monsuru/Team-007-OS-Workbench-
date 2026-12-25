# OS Workbench (`submissions/team-05`)

Concurrent Job Processing Platform for CCIP504 (Operating Systems and System Programming).

Runs locally with **Python 3 standard library only** (no `pip install`, no virtual environment, no external CDN assets).

## Requirements

- Python 3.10 or newer (tested on Python 3.14)
- Any modern web browser for the live dashboard

## Project layout

```text
submissions/team-05/
├── README.md                  # Launch, test, reset, and stop instructions
├── run.py                     # CLI entry point (serve, test, reset, stop, e26)
├── workbench/
│   ├── models.py              # Job, Rejection, TraceEvent, PoolConfig, TestCaseResult models
│   ├── engine.py              # Bounded queue, worker thread pool, locks, budget, IPC, SSE log
│   ├── helper.py              # Fixed child helper process (anonymous stdin/stdout pipe IPC)
│   ├── monitor.py             # Cross-platform process CPU % and live RSS (MiB) sampler
│   ├── tests_runner.py        # Test Center for T01-T25 + E26 two-condition runner + exporters
│   └── server.py              # ThreadingHTTPServer (REST API + SSE live stream + static UI)
├── web/
│   ├── index.html             # Live Dashboard, Test Center (T01-T25), and E26 Lab
│   ├── styles.css             # Offline stylesheet
│   └── app.js                 # Live SSE client, forms, test runner, trace & benchmark inspector
├── inputs/
│   └── sample_jobs.json       # Synthetic job presets for manual submission and live demo
└── evidence/
    ├── test_results.json      # Sanitized full T01-T25 results and benchmark tables
    ├── test_results.csv       # Sanitized CSV summary with relative trace references
    ├── t17_benchmark.csv      # 9 raw runs + 3 median rows (1, 2, 4 workers)
    ├── t21_benchmark.csv      # 12 raw runs + 4 median rows (1, 2, 4, 8 workers)
    ├── t22_benchmark.csv      # 12 raw runs + 4 median rows (CPU vs fsync I/O)
    └── traces/                # Per-test sanitized JSON event traces (T01.json - T25.json)
```

## Exact commands

Run all commands from `submissions/team-05/`:

```bash
cd submissions/team-05
```

### 1. Start the live dashboard and worker pool

```bash
python3 run.py serve --host 127.0.0.1 --port 8080 --workers 3 --capacity 20 --policy fcfs
```

Open **`http://127.0.0.1:8080`** in your browser.

### 2. Run the full T01–T25 test suite and export evidence

```bash
python3 run.py test --export
```

Run a subset of tests:

```bash
python3 run.py test --tests T05,T06,T09,T10,T13,T15,T17,T18 --export
```

You can also run any single test or the entire T01–T25 suite directly from the **Test Center** tab in the browser and download JSON/CSV exports.

### 3. Reset state and temporary files

```bash
python3 run.py reset --host 127.0.0.1 --port 8080
```

Clears job history, rejections, shared counter, resource budget history, and temporary runtime files inside `.tmp/` (also available via the **Reset State** button in the dashboard).

### 4. Stop the server gracefully

```bash
python3 run.py stop --host 127.0.0.1 --port 8080
```

Rejects new submissions, drains all accepted waiting and running jobs, joins all worker threads, flushes and closes managed files, and shuts down the HTTP server (Ctrl+C in the server terminal triggers the same graceful path).

### 5. Run a two-condition E26 experiment

```bash
python3 run.py e26 --base T19 --factor iterations --a 100 --b 400
```

Supports `T19` through `T25` from both the CLI and the **E26 Experiment Lab** tab in the dashboard.

## Architecture and synchronization summary

- **Worker pool (`workbench/engine.py`)**: Fixed-size pool of OS threads (`threading.Thread`) synchronized with `threading.Condition(threading.Lock())`. Idle workers call `Condition.wait()` with no timeout and wake only when a job arrives, dispatch opens, resource budget frees, or graceful stop begins. No polling loop exists.
- **Bounded queue & scheduling**: Capacity counts waiting jobs only. Supports `fcfs` (arrival sequence order) and `priority` (non-preemptive; lower integer has higher priority; arrival sequence breaks ties). Configuration changes are rejected while any job is waiting or running.
- **Shared state protection**:
  - `SharedCounter` wraps every increment in `threading.Lock` (`SharedCounter._lock`).
  - `ManagedFileStore` serializes JSONL appends with `threading.Lock`, keeps files in the dedicated temporary directory (`.tmp/`), and flushes/closes all open handles during graceful shutdown.
  - `OrderedLockManager` sorts requested lock names into a canonical global order (`A` then `B`) before acquiring, eliminating circular wait in `T13` and `T20` phase 2.
- **IPC child jobs (`workbench/helper.py`)**: Workers spawn `helper.py` via `subprocess.Popen` over anonymous `stdin`/`stdout`/`stderr` pipes, send operands as JSON, collect the child exit status via `communicate()` (reaping the child process), and record distinct parent/child PIDs, reply, and exit code in the trace. Non-zero exit codes mark only that job `Failed` without restarting the service.
- **Resource budgets (`T16`, `T23`)**: Tracked atomically under the scheduler condition lock. Requests exceeding total budget are rejected on arrival; runnable jobs wait until sufficient units/MiB are free and release them upon completion.
- **Process telemetry (`workbench/monitor.py`)**: Reads cumulative user+system CPU time via `resource.getrusage` and live resident memory (RSS in MiB) in-process via macOS `mach_task_basic_info` or Linux `/proc/self/status` (`VmRSS`), with `ru_maxrss` fallback.

## Public vs private submission note

This public directory contains source code, helper program, synthetic inputs, launch instructions, and sanitized test evidence only. The 1–2 page technical report, member names, time logs, contributions, and individual E26 notes belong exclusively in the private team ZIP submitted through the course channel.
