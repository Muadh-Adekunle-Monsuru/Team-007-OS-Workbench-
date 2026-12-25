# OS Workbench — Technical Report (Team 07)

## 1. Architecture

```
                        ┌─────────────────────────────────────────────┐
   Browser (dashboard)  │  FastAPI app (app/main.py)                   │
  ┌──────────────────┐  │  REST API + SSE /api/events                  │
  │ submit form      │──┤  GET  /api/state /jobs /queue /workers       │
  │ live queue       │  │  POST /api/jobs /gates /settings /tests      │
  │ worker cards     │  └───────────────┬─────────────────────────────┘
  │ history / log    │                  │
  │ Test Center      │                  ▼
  └──────────────────┘          ┌───────────────────┐
        ▲ SSE events            │      Engine       │  one Condition guards all
        │ (real backend events) │  (app/engine.py)  │  shared mutable state
        └───────────────────────│  - JobQueue       │
                                │  - WorkerPool (N) │  workers BLOCK on Condition
                                │  - Gates          │  (no polling) -> T07
                                │  - SharedState    │
                                │  - EventLog       │  append-only, global seq
                                └─────────┬─────────┘
                                          │ execute_job()
                ┌──────────┬──────────────┼──────────────┬─────────────┐
                ▼          ▼              ▼              ▼             ▼
              WAIT        CPU            FILE           CHILD        RESOURCE/MEMORY
             sleep     locked counter  locked append  helper.py     Budget (units/MiB)
                                                        (pipe IPC)
```

Every view in the browser is driven by real backend events emitted to the
`EventLog` (a global, monotonic-sequence append-only log). The dashboard
subscribes to `/api/events` (SSE) and refreshes state on each event, so the
queue, worker cards, history and Test Center all reflect actual execution.

## 2. Synchronisation choices

- **One `threading.Condition`** guards the queue, gates, running count and
  worker states. Worker threads call `cond.wait()` while idle and are woken by
  `notify()` on enqueue or gate change — a true blocking wait with **no polling
  loop** (verified in T07 by capturing worker stack traces showing
  `Condition.wait`).
- **Shared counter (T11, T22, T25):** a `threading.Lock` around the increment
  makes the update atomic; 10 × 10,000 increments yield exactly 100,000 in all
  three runs. The unsafe variant (T19) exposes the lost-update window.
- **Resource locks A/B (T13, T20):** a common global acquisition order (A then
  B) prevents deadlock; T20 demonstrates circular wait broken by a 200 ms
  timeout on the second lock, then both jobs finishing under a common order.
- **Budget (T16, T23):** `Budget.acquire()` blocks until enough room; requests
  larger than the total are rejected as `IMPOSSIBLE` at submission time. Usage
  stays within bounds and returns to zero.
- **File appender (T12):** a lock-protected, per-line flush guarantees exactly
  30 clean JSON records with no missing, duplicated or mixed lines.
- **Child IPC (T14, T15, T24):** `subprocess` with stdin/stdout pipes; the
  parent records child PID, reply and exit status, and collects the exit code
  via `communicate()`. A failed child (exit 2) does not restart the service.
- **Graceful stop (T18):** `request_stop()` rejects new work and signals workers
  to drain; `await_shutdown()` joins them and closes files, leaving zero
  waiting and zero running jobs.

## 3. Benchmark comparison (T17: 12 × W(250), FCFS, median of 3 runs)

| Workers | Median elapsed (s) | Median throughput (jobs/s) | Median mean queue wait (ms) |
|--------:|-------------------:|---------------------------:|----------------------------:|
| 1       | 3.03              | 3.96                      | 1384                        |
| 2       | 1.52              | 7.92                      | 631                         |
| 4       | 0.78              | 15.42                     | 253                         |

**One observed difference, explained:** doubling the workers roughly halves the
elapsed time and doubles throughput (1→2 workers: 3.03 s → 1.52 s; 3.96 → 7.92
jobs/s). This is because the workload is **wait-bound**: worker threads block on
`time.sleep`, releasing the GIL, so waits genuinely overlap across workers. The
2-worker result matches the published sanity check (six ideal waves of 250 ms =
1.5 s, 8 jobs/s) to within 1.5%. Scaling is near-linear here because the jobs do
no CPU work; at 8 workers (T21) gains flatten as thread-scheduling overhead and
OS thread limits dominate. This workload demonstrates overlapping waits and
**cannot establish CPU speedup**.

For T22, CPU jobs (10,000 locked increments) are lock- and GIL-bound, so they
do not speed up with more workers, while file-I/O jobs overlap on I/O waits —
illustrating the difference between CPU-bound and I/O-bound concurrency.

## 4. One limitation

The **Global Interpreter Lock** serialises true parallel CPU execution in Python.
CPU-bound jobs (locked counter increments) therefore do not benefit from extra
worker threads for raw computation; only I/O- and sleep-bound work overlaps.
This is why T17/T21 (wait jobs) scale well while T22's CPU variant does not. A
language with true parallel threads (e.g. Java, Go, C) would show CPU speedup;
for this wait-heavy workload the GIL is not a practical bottleneck.

## 5. How AI was used and verified

AI tools (OpenCode) were used to scaffold the FastAPI backend, the dashboard,
and the Test Center. Every generated component was verified independently:
- The full test suite was run via `python -m tools.run_tests --all` — **25/25
  passing**, with the T17 benchmark checked against the published sanity check.
- Worker blocking was verified by capturing live thread stacks (T07).
- The dashboard was exercised end-to-end in a browser (job submission, live
  queue/worker updates, Test Center runs, CSV/JSON export).
- Failed cases are kept visible in the exports; no test was skipped.