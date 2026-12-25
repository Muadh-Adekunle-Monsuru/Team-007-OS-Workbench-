# Technical report: OS Workbench, Team 10

This public version contains no names. Add names, time per person and contributions to
the copy in the private ZIP.

## Architecture

```
Browser form --HTTP--> server --> scheduler: bounded queue --> worker threads
     ^                                |                              |
     |                                v                              v
     +------ live events ------- event log <----- counter, file, locks, budget
                                                                     |
                                               child process <--stdin/stdout pipes
```

A job is Queued, then Running, then Completed or Failed. Refused submissions are
recorded separately, with a reason. The server listens on 127.0.0.1 only.

## Synchronization choices

- **Queue and history:** one lock protects them. Workers wait on a condition variable
  without a timeout, so an idle worker does not poll. In T07 the worker stayed blocked
  for 3 seconds with no wake-ups before the job arrived.
- **Dispatch:** a heap ordered by arrival (FCFS) or by priority, then arrival. A running
  job is never interrupted.
- **Shared counter:** a lock covers the whole read-add-write step. Without it, T19 lost
  100 of 200 updates.
- **Named locks:** always acquired in alphabetical order, whatever order the job asks
  for. This removes circular wait, one of the four conditions for deadlock.
- **Budget:** jobs wait on a condition variable until enough units are free. Requests
  above the total are rejected at submission. Units are released even if a job fails.
- **Child process:** the parent sends two integers over a stdin pipe, reads the reply
  over stdout and records the exit code and bounded stderr diagnostics. Startup errors
  and timeouts are traced; timed-out children are killed and reaped. A failed child
  fails only its own job.

## Benchmark comparison (T17)

12 jobs that each wait 250 ms, FCFS, 20 waiting slots. Medians of three runs:

| Workers | Elapsed (s) | Throughput (jobs/s) | Mean queue wait (ms) |
| --- | --- | --- | --- |
| 1 | 3.010 | 3.99 | 1379.5 |
| 2 | 1.507 | 7.96 | 628.3 |
| 4 | 0.756 | 15.87 | 252.5 |

Two workers cut the elapsed time by about half, because two waits overlap and 12
sequential waits become 6 waves. The workload only waits, so this shows overlap and not
CPU speedup.

T21 adds eight workers, which gave a speedup of about 6.0 times, not eight. Twelve
jobs on eight workers need two waves (8, then 4), so the ideal is 6 times.

T22 compares CPU work with file work. Going from one to four workers changed the median
elapsed time of the CPU jobs from 0.078 s to 0.075 s, and that of the file jobs from 1.843 s
to 0.371 s. In standard Python, the global interpreter lock (GIL) lets one thread run Python
code at a time, so CPU jobs gain little. File jobs overlap because Python releases the
GIL while the disk works.

## Limitation

Jobs and results are kept in memory, and a restart starts a clean run. After a crash,
unfinished jobs would be lost.

## Use of AI

An AI assistant (Claude) generated the code, the tests, this report and the project
documents from the course brief and the team's instructions. The automated checks were
the 25 published tests, run through the Test Center and through pytest.

TODO (team): state how you checked the output yourselves, for example which tests each
member ran and which code each member reviewed.
