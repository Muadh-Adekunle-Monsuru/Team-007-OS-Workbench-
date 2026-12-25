# OS Workbench · Phases 1–4

From this directory run `python3 -m app.server` with Python 3.11 or newer. No external dependencies are needed. Open http://127.0.0.1:8000 and keep the terminal open.

1. Choose workers, waiting slots, budget and policy, then select **New run**. This clears job history when idle. Priority uses lower numbers first, with arrival order breaking ties.
2. Submit timed waits (0–60000 ms). Try several 3000 ms jobs with two workers. The queue counts waiting jobs only. The dashboard reads live snapshots every 250 ms. Short jobs may finish between updates. The trace retains every transition.
3. In **Test Center**, choose a case or all 25 (T01–T25). Each replaces the current run with clean settings. Export JSON before stopping. Each result contains inputs, settings, expected outcome, pass status and observed jobs and events. Times are monotonic milliseconds relative to that run.
4. Run `python3 -m unittest discover -s tests -v` for an independent local service instance and interval checks.
5. After tests finish, press Ctrl+C in the server terminal to stop. Restart to clear all in-memory results.

## Job types and limits

- Wait sleeps for the requested milliseconds. CPU increments a shared counter 10,000 times with a lock around each update.
- File appends one JSON record under a lock in a per-run temporary directory. T12 includes the parsed records in the export. Reset or stop removes the temporary directory.
- Locks accepts AB or BA and always acquires A before B. The worker holds both for 50 ms and releases in reverse order.
- Child sends 7 and 5 to the bundled Python helper over stdin and reads stdout. Select Exit 2 to demonstrate failure. The IPC event records both PIDs, status and reply.
- Units are logical reservations, independent of memory usage. A request exceeding the budget is rejected. A request that fits only after other jobs finish waits at the head of the queue. Zero units lets timed waits use the full worker pool.

**Graceful stop** closes admission, drains accepted jobs and joins workers. The dashboard and exports remain available. T18 ends in this state. Choose **New run** to resume manual submissions.

## T17 benchmark

Choose T17 in Test Center and run it with the machine otherwise idle. Allow about 16 seconds. The live tables show nine trials and three summary rows. Export JSON to retain full precision and per-trial event traces. The latest comparison stays visible after T18.

Each trial preloads 12 waits of 250 ms under paused FCFS dispatch with 100 waiting slots. The monotonic release timestamp is recorded under the queue lock. Elapsed seconds run from release to last completion. Throughput is 12 divided by elapsed seconds. Queue wait is the mean of all 12 start times relative to release in milliseconds. Each summary column uses its own median across three trials. The automated suite recomputes these metrics from exported events.

In the local run saved in evidence/phase3.json, median elapsed time fell from 3.004 s with one worker to 0.752 s with four. Four workers can overlap four waits at a time, reducing 12 sequential waits to three waves. This explains the roughly fourfold throughput increase for this workload. CPU-bound tasks may behave differently.

## Experiments T19–T25

Select any case in Test Center. The experiment selector retains the latest measurements for each completed case. Export JSON for all attempts, including failures. T19, T20 and T22 use separate experiment threads, so the regular worker lanes can appear idle during these tests.

| Case | Method and evidence |
|---|---|
| T19 | Two threads each increment 100 times. Barriers after each read and write force lost updates. The second run locks every increment. |
| T20 | Two threads synchronize after taking opposite first locks. Each has a 200 ms deadline for the second lock. At least one times out, releasing its first lock. The ordered run acquires A then B without the barrier. Both T19 and T20 use a disposable interpreter with a six-second watchdog. |
| T21 | T17 protocol extended to eight workers. Twelve trials and four median rows are under observed.runs and observed.medians. The last wave uses only four of eight workers, so even ideal scheduling needs two 250 ms waves. |
| T22 | Three trials per workload and worker count. Each trial times an executor processing 12 jobs, including executor startup and teardown. CPU jobs make 10,000 locked increments each. Each file job performs 12 write, flush, fsync and verified read cycles of 4 KiB in a private temporary file. Process CPU time includes service activity. Read-back may use the filesystem cache. |
| T23 | Logical MiB reservations use the normal dispatcher. The 4 MiB request waits until 6 MiB is released. The 9 MiB request exceeds the entire 8 MiB budget. |
| T24 | Run success, failure, success twice. Check child status, result and outstanding units after every request. |
| T25 | Requires Linux procfs. Read resident pages from /proc/self/statm and convert to MiB. Process CPU percentage is 100 times the change in process CPU seconds divided by elapsed monotonic seconds. One fully busy core corresponds to 100%. Samples include Unix seconds and milliseconds relative to pool creation. The nominal 10 ms sampling interval can increase under load. |

Except for T21, observations are under observed.measurements. Pool-backed cases also include observed.jobs and observed.events. Run on an otherwise idle machine for comparisons. Keep exported PIDs and local traces private until reviewed for submission.

## E26 · Individual experiments

Choose one distinct case per person. A three-person team can choose any three. These are separate variations of the published tests. They leave the Test Center defaults unchanged.

Before running, record your own prediction in a private note. Use the same computer, Python environment and background load for both settings. Open **E26 · Individual experiments** below Test Center and click your member button. Wait for both measurements to appear. Each click saves a fresh JSON trace and Markdown note in `private/e26/`. The dashboard runs one experiment at a time. E26 results stay separate from the team test export.

| Member | Dashboard button | One factor changed | Measurement | Suggested prediction |
|---|---|---|---|---|
| A · T21 | A · T21 · Scaling | 3 vs 6 workers | Median elapsed seconds | Six workers should take about half as long. |
| B · T22 | B · T22 · File I/O | 4 vs 64 KiB per block | Median elapsed milliseconds | Larger transfers should take longer, though sync costs may dominate. |
| C · T23 | C · T23 · Memory budget | 8 vs 10 MiB logical budget | Second job’s queue wait in ms | At 10 MiB both jobs should start together, reducing queue wait. |
| D · T24 | D · T24 · Fault injection | 1 vs 3 injected errors | Successful replies out of six | Successful replies should drop from five to three, with recovery after each error. |

### Controls and interpretation

- **A** keeps 12 preloaded 250 ms waits, FCFS, 100 slots and three trials per setting. Compare four ideal waves with two. Sleeping jobs cannot establish CPU speedup.
- **B** keeps one worker, 12 file jobs, 12 write/flush/fsync/read-back cycles per job and three trials per setting. Compare the medians with the spread of the trials. Filesystem caching and storage latency can obscure the effect of block size.
- **C** keeps two workers and FCFS. Start a 6 MiB job behind a gate, submit a 4 MiB job and release the gate 250 ms later. Subtract submission time from start time for the second job. This is simulated admission control, not physical RAM pressure.
- **D** keeps one worker, six sequential child requests, operands 7 and 5 and the same helper. Force exit 2 on request 1 or on requests 1, 3 and 5. Check that each following request returns 12 and units return to zero. A controlled error exit does not test a hung child.

### Private hand-in

Each run creates a matching Markdown note template beside the JSON trace. Use the two `measurements[].value` entries and the file's unit. Include the matching JSON file and your completed note in the private ZIP. Keep names, personal notes and raw traces out of the public PR. Each person has 30 seconds to explain their contribution, prediction, two measured values, interpretation and one limitation. A team rehearsal does not replace each student's own measurements.
