# OS Workbench: Team 08

CCIP504, Operating Systems and System Programming

OS Workbench is a local web application. It receives jobs, puts them in a bounded queue, runs them on worker threads and records what happened.

## 1. Test evidence

| File in `evidence/sanitized/` | Contents |
|---|---|
| `results.csv`, `results.json` | T01 to T25: settings, input, expected and observed results, pass or fail, trace references |
| `benchmarks.csv` | Every benchmark trial and median, including the nine T17 runs and three summary rows |
| `traces.json` | Full event records. Each trace ID matches the results. |

These files come from one complete run on macOS: 25 passed, 0 failed. Process IDs and dates were removed.

**Known limitation:** T17 uses timed waits, so it does not prove CPU speedup.

## 2. Dependencies

| Need | Details |
|---|---|
| Node.js | Version 22 or newer. Check with `node --version`. |
| Browser | Any modern browser |
| Disk | The project folder must be writable |
| npm packages | None. Do not run `npm install`. |
| Internet, database, administrator rights | Not needed |

Tested on macOS with Node.js 24.24.0, and on Windows 11 with WSL2 (Ubuntu) and Node.js 22.24.0.

## 3. Start

Open a terminal in this folder and run:

```bash
node server.js
```

Then open **http://127.0.0.1:3000** in a browser on the same computer.

If port 3000 is busy, choose another one and open http://127.0.0.1:3100:

```bash
PORT=3100 node server.js
```

In Windows PowerShell, the same command is `$env:PORT=3100; node server.js`.

## 4. Test

**In the browser:** Test Center, then **Run all tests**.

**In a second terminal**, with the server running:

```bash
node tests/verify.js
```

- It runs T01 to T25 and prints PASS or FAIL for each one. It takes about one minute.
- If you changed the port, use `PORT=3100 node tests/verify.js`.
- To check the saved records of the last full run: `node tests/audit.js`. This rewrites `evidence/sanitized/`.

To run one test, open Test Center and run that case. You can also use its number in this command:

```bash
curl -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:3000/api/tests/T06/run
```

## 5. Reset

Reset clears the current session and creates new workers. Accepted jobs must finish first. Saved test results are kept.

**In the browser:** Dashboard, then **Reset**.

```bash
curl -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:3000/api/control/reset
```

## 6. Stop

**Stop the workers, but keep the page open:** Dashboard, then **Graceful stop**. New jobs are rejected, accepted jobs finish and the workers close.

```bash
curl -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:3000/api/control/stop
```

**Start the workers again:** Dashboard, then **Start pool**.

```bash
curl -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:3000/api/control/start
```

**Stop the whole application:** press **Ctrl+C** in the server terminal. Accepted work finishes first.

In Windows PowerShell, write `curl.exe` instead of `curl`.

## 7. Source code

| Path | What it does |
|---|---|
| `server.js` | Local web server, API and live updates |
| `core/scheduler.js` | Bounded queue, FCFS and Priority, dispatch and graceful stop |
| `core/pool.js`, `core/worker.js` | Create, wake and close the worker threads |
| `core/jobs.js` | The work done by each job type |
| `core/sync.js` | Locks and barriers |
| `core/resources.js` | Logical resource budget |
| `core/ipc.js` | Starts the helper program and talks to it through pipes |
| `core/storage.js` | File jobs |
| `core/monitor.js` | CPU and memory samples |
| `core/trace.js`, `core/export.js` | Event records and exported results |
| `child/helper.js` | Helper program |
| `tests/` | Test inputs, checks and benchmarks |
| `public/` | Web page |
| `docs/` | Architecture and OS concepts |
| `evidence/sanitized/` | Reviewed results without personal information |

The application creates `runtime/` for job files and `evidence/local/` for full traces.

## 8. Helper program

`child/helper.js` runs as a separate process with its own memory. The application starts it automatically.

- **Input:** one JSON request through standard input, for example `{"a":7,"b":5}`.
- **Output:** the sum through standard output, here `12`, with exit code 0.
- **Planned failure:** with `"fail":true`, it gives no answer and exits with code 2.

To try it alone:

```bash
echo '{"a":7,"b":5}' | node child/helper.js
echo '{"a":7,"b":5,"fail":true}' | node child/helper.js; echo "exit code: $?"
```

## 9. Test inputs

The inputs are fixed in the `tests/` folder. No extra files are needed.

| Case | Input | Expected result |
|---|---|---|
| T01 | One 250 ms wait | Queued, Running, Completed |
| T02 | Waits of -1 ms and 100 ms | First rejected, second completed |
| T03 | 20 waits of 50 ms | 20 different IDs, all completed |
| T04 | 6 waits of 300 ms, 1 worker | One job at a time |
| T05 | 6 waits of 300 ms, 3 workers | Three jobs at a time |
| T06 | 1 worker, queue size 2, 4 jobs | 3 completed, 1 rejected |
| T07 | No jobs for 3 s, then one wait | Worker sleeps, then wakes |
| T08 | 2 clients, 50 jobs each | 100 completed |
| T09 | FCFS, jobs A, B, C | Order A, B, C |
| T10 | Priorities A=3, B=2, C=1, D=1, with A running | Order A, C, D, B |
| T11 | 10 jobs of 10,000 locked increments, 3 runs | 100,000 each run |
| T12 | 30 file records | 30 correct, unique records |
| T13 | Lock requests AB and BA, 10 rounds | Both take A then B and finish |
| T14 | Child process, 7 + 5 | 12 |
| T15 | Child fails, then 7 + 5 | Exit code 2, then 12 |
| T16 | Budget 4, requests of 3, 2 and 5 units | 3 runs, 2 waits, 5 rejected |
| T17 | 12 waits of 250 ms; 1, 2 and 4 workers; 3 trials | 9 trials and 3 medians |
| T18 | Stop with 3 accepted jobs, then a new job | 3 finish, new job rejected |
| T19 | 2 jobs of 100 increments, without and with a lock | Below 200, then exactly 200 |
| T20 | Opposite lock order with 200 ms timeout, then common order | Timeout, then both complete |
| T21 | 12 waits of 250 ms; 1, 2, 4 and 8 workers; 3 trials | 12 trials and 4 medians |
| T22 | 12 CPU jobs and 12 file jobs; 1 and 4 workers; 3 trials | Elapsed and CPU time |
| T23 | Budget 8, requests of 6, 4 and 9 units | 6 runs, 4 waits, 9 rejected |
| T24 | Success, failure, success; repeated twice | Four sums and two exits with code 2 |
| T25 | 90 jobs of 10,000 increments, 3 workers | CPU and memory before, during and after |

## 10. Individual experiment options (E26)

Open **Experiments**, choose a value and click **Measure E26**. Then choose the second value and measure again. Change only one factor.

| Case | Values | Compare |
|---|---|---|
| T19 | `unsafe`, `safe` | Final counter |
| T20 | `unsafe`, `safe` | Number of timeouts |
| T20 | `200/200 ms`, `200/250 ms` | Trials where both threads gave up, out of 20 |
| T21 | 1, 2, 4 or 8 workers | Median jobs per second |
| T22 | `cpu`, `io` | CPU time |
| T22 | `lock every increment`, `lock once per job` | Median CPU time of 15 trials, 4 workers |
| T23 | 3, 4, 5 or 6 units | Queue wait of the second job |
| T24 | 1, 2 or 3 repetitions | Child failures |
| T25 | 1, 2, 3 or 4 workers | Peak CPU use |

To check one value of every case automatically, run `node tests/smoke.js` with the server idle. It replaces the current session.

## 11. If something goes wrong

- **The page does not open:** check that the server terminal is still open and that the port is the same.
- **"Local server unavailable":** the port is probably busy. Start with `PORT=3100`.
- **Nothing runs after T18:** this is expected. Click **Start pool**.
- **Reset is refused:** wait for the accepted jobs to finish.
