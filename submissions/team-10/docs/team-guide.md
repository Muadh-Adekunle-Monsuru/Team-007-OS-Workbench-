# Team guide: what we built and what we deliver

## What the project is

A small job processing system. You submit a job, it waits in a queue, a worker thread
runs it, and it ends with a result or an error. A web page shows all of this live.

Think of a kitchen: orders are jobs, the order rail is the queue, and cooks are workers.
The course wants us to show that orders are not lost, two cooks do not corrupt the same
dish, and one burnt order does not close the kitchen.

## What we deliver

| # | What | Where | Status |
| --- | --- | --- | --- |
| 1 | One public pull request with code and evidence | GitHub | Code ready; one member opens it |
| 2 | One private ZIP | Private course channel | Team prepares it |
| 3 | A live demo of 10-12 minutes | In class | Everyone presents |

**The private ZIP contains:**

- The whole `submissions/team-10` folder, without `.venv` and `run`
- The technical report, based on `docs/technical-report.md`, with its TODO completed
- One E26 note per person
- Names, time spent per person and contributions
- The pull request link and the final commit SHA

**Never put these on GitHub:** names, student numbers, personal emails or E26 notes.

## Run it in two minutes

You need Python 3.10 or later and Git. On macOS and Linux, use `python3`.

```
git clone -b team-10 https://github.com/JPtheOne/CCIP504-OS-Workbench-2026-Team10.git
cd CCIP504-OS-Workbench-2026-Team10/submissions/team-10
python -m src serve
```

Open http://127.0.0.1:8000, submit a job, then select **Run all 25 tests**. Already
cloned? Run `git pull` instead of `git clone`.

## What each role reads and explains

| Role | Read | Be ready to explain |
| --- | --- | --- |
| CORE (NUCLEO) | `src/scheduler.py` | How a job is chosen, how idle workers block, how graceful stop works |
| RESOURCES (RECURSOS) | `src/resources.py` | Why the counter needs a lock, how lock order prevents deadlock, how the budget works |
| PROCESSES (PROCESOS) | `src/jobs.py`, `helper/child_sum.py` | How parent and child talk over pipes, what happens on exit code 2 |
| OBSERVABILITY (OBSERVABILIDAD) | `src/testcenter.py`, `evidence/` | What the evidence shows, T17 numbers, CPU and memory in T25 |

## Your individual task: E26 (12 points each)

1. Choose one experiment. Each member needs a different one.
2. Write down your prediction first.
3. Run it twice, changing only one value.
4. Fill in a copy of `docs/e26-template.md`, outside the repository.

| Experiment | What you change | Example commands |
| --- | --- | --- |
| T19 Race condition | Increments per thread | `python -m src e26 T19 100` and `python -m src e26 T19 1000` |
| T20 Deadlock | Lock timeout in ms | `python -m src e26 T20 100` and `python -m src e26 T20 400` |
| T21 Scaling | Workers | `python -m src e26 T21 2` and `python -m src e26 T21 8` |
| T22 File I/O | Workers | `python -m src e26 T22 1` and `python -m src e26 T22 4` |
| T23 Memory budget | Budget in MiB | `python -m src e26 T23 8` and `python -m src e26 T23 10` |
| T24 Fault injection | Failing jobs out of 6 | `python -m src e26 T24 1` and `python -m src e26 T24 3` |
| T25 Resource monitor | Workers | `python -m src e26 T25 1` and `python -m src e26 T25 4` |

The output shows your measurement and the location of its trace.

## Demo script

| Time | Who | Show |
| --- | --- | --- |
| 0-2 min | CORE | Submit one job and follow it from the form to the worker and the result. Point out the queue |
| 2-5 min | CORE | Run T05 (three workers at once) and T06 (queue full). Open the traces of T09 and T10 and compare the order |
| 5-7 min | RESOURCES | Run T13 and open its trace: A is always locked before B |
| 7-8 min | PROCESSES | Run T15: the first child fails, the next returns 12. The channel is the stdin/stdout pipes |
| 8-10 min | OBSERVABILITY | Export the results, explain T17 with its numbers, run T18 last |
| 10-12 min | Everyone | 30 seconds each: your contribution and your E26 finding |

Run all tests once before your slot, so every trace is already available.

## Final checklist

- [ ] All four members ran the system on their own computers
- [ ] Each member has a different E26 note
- [ ] The report TODO is complete, and names and hours are in the ZIP only
- [ ] The pull request is titled `[Team 10] OS Workbench` and targets the course repository's `main`
- [ ] The pull request checklist is complete, and the pull request stays open
- [ ] The ZIP contains the pull request link and the final commit SHA
