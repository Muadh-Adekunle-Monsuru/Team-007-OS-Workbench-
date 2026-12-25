# OS Workbench

A concurrent job processing platform. Jobs are accepted into a bounded queue, dispatched by a scheduling policy to a pool of worker threads, and shown on a live dashboard that is fed by real backend events. The Test Center runs the 25 published cases (T01–T25) and exports what it observed.

**Local URL:** http://127.0.0.1:8504

## Requirements

- Python 3.10 or newer (tested only with 3.13)
- A current browser
- One Python package, `psutil`, installed below. Everything else is the standard library, and the dashboard loads nothing from the internet.

## Install

Run these in this folder.

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Linux or macOS:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## Start, test, reset, stop

On Linux and macOS, use `.venv/bin/python` instead of `.venv\Scripts\python`.

| Action | Command |
|---|---|
| Start the dashboard | `.venv\Scripts\python run.py --open` |
| Run all 25 tests | `.venv\Scripts\python run.py test` |
| Run some tests | `.venv\Scripts\python run.py test T05 T06` |
| Run all tests and write `evidence/` | `.venv\Scripts\python run.py test --export` |
| Run the unit tests | `.venv\Scripts\python -m unittest discover -s tests` |
| Stop the dashboard, after all accepted jobs are finished | Ctrl+C in its window, or `.venv\Scripts\python run.py stop` |
| Delete saved results and temporary files | `.venv\Scripts\python run.py reset` |

A full test run takes about a minute. The tests can also be run from the **Test Center** page, one at a time or in sequence. If port 8504 is taken, add `--port 8600`.

## What is where

| Path | Purpose |
|---|---|
| `run.py` | Command line |
| `workbench/engine.py` | Queue, scheduling policies, worker pool, gates, budget, shutdown |
| `workbench/jobs.py` | Job types and input checks |
| `workbench/resources.py` | Shared counter, shared file, ordered locks |
| `workbench/trace.py` | Event log and live stream |
| `workbench/analysis.py` | Facts computed from the event log |
| `workbench/faulty.py` | The deliberate race and deadlock for T19 and T20, used nowhere else |
| `workbench/cases/` | T01–T25 and the E26 lab |
| `workbench/server.py`, `web/` | HTTP API and dashboard |
| `web/fonts/` | Inter Tight, the dashboard's typeface, with its SIL Open Font License |
| `helper/sum_helper.py` | The fixed child program |
| `inputs/requests.json` | Inputs for the child tests and the sample batch. Other inputs are in the `input` column of the results |
| `evidence/` | Exported results, benchmark tables and traces |

## How it works

```text
Browser ── HTTP ──► server ──► engine: bounded queue ─► policy ─► worker threads W1..Wn
   ▲                                                                │
   └────────── live event stream ◄── event log ◄────────────────────┤
                                        │                           ├─ shared counter, shared file
                                  Test Center                       ├─ locks A and B, budget
                                  verdicts, CSV, JSON               └─ child process over a pipe
```

- **States.** Accepted jobs go Queued → Running → Completed or Failed. Rejected requests are kept in a separate list with a reason.
- **Queue.** Capacity counts waiting jobs only.
- **Scheduling.** FCFS, or priority without preemption. A lower number runs first, and arrival order breaks ties.
- **Blocking.** Idle workers sleep on a condition variable without a timeout, so there is no polling.
- **Settings** can only change when no job is waiting or running. New settings start a new run with an empty queue, a zero counter and a new event log.
- **Child jobs** exchange one JSON line each way over standard input and output. The parent waits for the child and records its PID and exit code.

### Synchronization

| Shared data | Protection |
|---|---|
| Queue, running jobs, budget, gates, shutdown state | One lock with two condition variables (`Engine`) |
| Counter | One lock around each read-add-write (`SharedCounter.add`) |
| File | One lock around each whole line (`FileSink.append`) |
| Resources A and B | Always locked in the order A, B, whatever order was requested (`OrderedLocks`) |

### Choices the brief leaves open

- A job that doesn't fit in the remaining budget stays Queued, and later jobs don't overtake it. This keeps the dispatch order true to the policy and starves nobody.
- A request larger than the whole budget is rejected when it is submitted.
- Queue wait is measured from submission, or from the dispatch release if the job was submitted before it.
- T11, T12 and T25 use very short jobs. Their first jobs wait for each other on their workers, so several workers are certain to take part.
- T18 queues a file job as its third job, so there is an open file to close.

## Evidence

`evidence/results.csv` and `evidence/results.json` have one entry per test: settings, input, expected and observed result, pass or fail, and trace reference. Failed and unrun tests stay in the list. A reference such as `T13-0016#6-31` means events 6 to 31 of `evidence/traces/T13-0016.jsonl`.

`T17_raw_runs.csv` has the nine benchmark runs and `T17_summary.csv` the three median rows. T21, T22 and T25 have the same kind of files. User names, computer names and local paths are removed during export.

Most checks are computed from the event log. Some also read a value directly, such as the shared counter or file, a job's result, or a snapshot of the queue and budget. The unit tests break the service on purpose, for example by removing the counter's lock, and check that the matching published test then fails.

## Limits

- The service listens on this computer only and has no user accounts.
- Tested on Windows 11 with Python 3.13. The Linux and macOS commands have not been tried.
- Standard Python runs one thread of Python code at a time. Workers overlap when they wait for timers, files or child processes, but CPU jobs don't run in parallel.
- The budget is a logical limit. It doesn't restrict real memory.
- On Windows, CPU time is counted in steps of about 15.6 ms, so CPU figures for very short workloads are coarse.
