# Architecture and test map

```
 HTML forms → loopback HTTP → scheduler → bounded waiting queue
     ↑                            ↓           ↓ FCFS or priority
     └── SSE snapshots ← event log ← pool of persistent threads
                               ↑       ├─ shared counters and locks
 Test Center → controlled runs ┘       ├─ per-run files
     ↓                                 └─ stdin/stdout ↔ child helper
 results.jsonl + trace files → JSON and CSV downloads
```

Each accepted request has an ID formed from a fresh run directory ID and arrival number. A job records type, parameters, priority, units, client tag, state, submission time and, when available, worker ID, start and finish, duration, wait, result or error. Monotonic times are process-relative milliseconds. Event records add UTC and sequence numbers. Rejected requests have a reason and no accepted ID.

The main thread owns the queue. It checks capacity synchronously, reserves units for the head job, assigns an idle worker, and retains ownership of the record. If the head cannot fit, later jobs wait. This preserves scheduling order and can leave workers idle. A worker posts completion before declaring itself ready again. Save the trace to distinguish a short transition from a missed screen refresh.

| Cases | Source and mechanism |
|---|---|
| T01–T03 | tests/scheduling.js and core/scheduler.js handle lifecycle, validation and identity |
| T04–T08 | core/pool.js and core/worker.js implement concurrency limits, a blocking mailbox and two-client admission through server.js |
| T09–T10 | core/scheduler.js orders by arrival or by priority then arrival |
| T11–T13 | tests/resources.js, core/jobs.js, core/sync.js and core/storage.js protect counters, append records and order locks |
| T14–T15, T24 | core/ipc.js and child/helper.js capture pipe replies, child failures and status |
| T16, T23 | core/resources.js enforces logical budgets, expressed as MiB in T23 |
| T17, T21, T22 | tests/benchmarks.js measures elapsed seconds, mean wait in ms, throughput and process CPU ms |
| T18 | core/scheduler.js drains, core/pool.js joins, and file descriptors close inside jobs |
| T19–T20 | tests/experiments.js isolates conflicting updates and reversed lock acquisition |
| T25 | core/monitor.js measures CPU and RSS around 90 jobs |
| E26 | tests/runner.js validates variants. public/app.js distinguishes them from assessed runs. |

## HTTP interface

GET /api/state and /api/events provide a snapshot and event stream. GET /api/jobs, /api/jobs/:id, /api/rejections, /api/workers, /api/config and /api/metrics expose individual views. POST /api/jobs accepts type, p, priority, units and tag. The p fields are ms for wait, n for cpu, a and b for child, and none for file. POST /api/jobs/batch accepts an array of up to 100 jobs.

PUT /api/config takes workers, capacity, policy and budget. POST /api/control/ followed by pause, resume, release, reset, stop or start controls the pool. Use JSON bodies for all mutations. GET /api/tests returns the catalog. POST /api/tests/T05/run runs one case, and POST /api/tests/run-all runs the suite. POST /api/experiments/run accepts id and variant from the catalog. GET /api/tests/results, /api/benchmarks and /api/trace/ followed by a run ID provide detailed evidence. Download results.json, results.csv, benchmarks.csv or traces.json under /api/export/.
