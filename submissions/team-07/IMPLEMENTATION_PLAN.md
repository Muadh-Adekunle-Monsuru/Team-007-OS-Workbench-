# OS Workbench implementation plan

CCIP504 · Fall 2026 · Kadir Has University

Baseline is the supplied project PDF. Check the [course page](https://bbyuksel.github.io/CCIP504-OS-Workbench-2026/) for revisions and instructor dates in Istanbul time before submission. Dates and team number are pending. The milestones below are proposed for a team of 3–4.

## 1. Make one job observable end to end

Use Python 3.11+, FastAPI, Uvicorn, psutil, pytest and a local HTML/CSS/JavaScript dashboard. Pin tested versions. Run one server process on localhost with reload disabled so every request sees the same queue. Python threads suit the blocking and synchronization exercises. On standard CPython the GIL limits parallel Python CPU work. Discuss this when interpreting T22.

```text
Browser form / dashboard / Test Center
  | HTTP commands                     ^ SSE events + snapshot
  v                                   |
API + test coordinator --------> run controller + event history
                                      |
                          bounded waiting queue
                          condition + scheduler
                                      |
                            N worker threads
                         /      |      |       \
                   counter    files   waits   fixed helper
                                              stdin/stdout pipes
```

- Keep this planning document local until the team fork is ready. In the fork put all public files under submissions/team-NN/. Organize that directory into app/ (API, controller, scheduler, handlers, helper, metrics), static/, scenarios/, tests/, evidence/ and README.md. Store raw traces and private documents outside the public checkout.
- Define each accepted job with run ID, unique job ID, client tag, arrival sequence, type, parameters, priority, resource demand, state, worker ID, submission/start/finish timestamps and result or error. Use monotonic timestamps for durations and UTC timestamps for display. Record rejections separately with input and reason.
- Under one condition lock, validate admission, enforce capacity on waiting jobs only, assign sequence, enqueue and notify. Workers sleep on the condition until dispatch is enabled and work is available. Select by sequence for FCFS or (priority, sequence) for non-preemptive priority. Reserve budget and transition Queued → Running atomically. Keep a temporarily unaffordable head job queued and wake waiters on release. Reject impossible requests immediately.
- Execute outside the controller lock. In cleanup, release reservations, record Completed or Failed exactly once, update counts and notify waiters. Sequence events under the lock. Stream copies outside it. Restore a disconnected view from a snapshot and subsequent event IDs.
- First checkpoint is W(250) submitted from the form with one ID visible in the queue, worker lane, result and trace. Verify against the API history even if the browser misses a brief transition.

## 2. Build in dependency order

| Milestone | Work and exit condition |
|---|---|
| A · Controller and dashboard | Implement submit, snapshot, event stream, settings, reset and stop. Show queue occupancy, workers, peak concurrency, history, rejection reasons and resource usage. Allow configuration changes only when idle. Pass T01–T10. |
| B · Job handlers and shutdown | Add CPU, file, timed wait and child forms. Use a dedicated temporary directory per run, synthetic data and a fixed helper invoked without a shell. Implement budget accounting and graceful drain. Pass T11–T16 and T18. |
| C · Reproducible measurements | Complete Test Center batch execution, trace downloads and benchmark tables. Validate T17 calculations from exported events independently. |
| D · Experiments | Add T19–T25 with isolated faulty variants. Each student selects a distinct experiment, predicts an outcome and collects E26 evidence. |
| E · Release | Repeat the suite from a clean environment, inspect failed cases, check privacy, rehearse offline and assemble both submissions. |

Build the Test Center alongside A. Have the browser and pytest call the same scenario implementations. Provide single-case and full-suite controls, progress, assertion details and JSON export. Run scenarios serially in a coordinator outside the worker pool. Prevent manual interference during a scenario. Use events for dispatch and active-job gates, barriers for simultaneous starts and bounded waits for assertions. Always release gates on failure. Archive each run before resetting. T18 stops the pool while the API remains available for inspection and creation of a fresh pool for T19.

## 3. Acceptance checklist

Default T01–T10 to clean FCFS, one worker, 20 waiting slots and W(100) when unspecified. W(n) means milliseconds. For T11–T18 use three workers and 100 slots unless overridden, clear files and counters each time and verify at least two participating workers for T11–T13. Use a start barrier where needed.

| Case | Scenario and evidence required |
|---|---|
| T01 | W(250) has one ID, ordered timestamps and all three successful states. |
| T02 | Reject W(−1) with a reason, then complete W(100). |
| T03 | 20 W(50) yield 20 distinct IDs with one terminal record each. |
| T04 | Six W(300) on one worker finish with peak one and no overlap. |
| T05 | Repeat on three workers. All finish and peak is exactly three. |
| T06 | Hold one active job with capacity two. Accept two waiting, reject the next as full, release and complete three. |
| T07 | Trace entry into condition wait, idle for 3 s, then show wake-up and W(100) completion. Check for polling in code review. |
| T08 | Two concurrent HTTP clients each submit 50 tagged W(10) with 100 slots. Match all tags exactly once to completions. |
| T09 | Pause dispatch, enqueue A/B/C at priorities 3/1/2. FCFS dispatches A/B/C. Log priorities. |
| T10 | Hold running A(3), queue B(2), C(1), D(1). A finishes before C/D/B start in order. |
| T11 | Lock each shared increment. Run 10 × 10,000 increments three times from zero. Verify 100,000 each time. |
| T12 | Lock each complete JSON line append. Parse 30 records with ID and OK, comparing ID counts with accepted jobs. |
| T13 | Start A/B and B/A requests together, acquire in sorted order, hold both 50 ms and release in reverse. Trace locks. Both finish within 5 s in each of 10 rounds. |
| T14 | Send 7 and 5 over pipes. Reap child and log distinct PIDs, reply 12 and status 0. |
| T15 | Force exit 2, verify cleanup and failure, then repeat T14 successfully in the same service. |
| T16 | Budget 4 units. Hold 3, queue 2, reject 5, release and finish. Trace usage within 0–4 ending at zero. |
| T17 | Follow the protocol below. Export nine raw rows and three median rows. Explain a measured difference. |
| T18 | One worker holds one job with two waiting. Close admission asynchronously, reject a new job, release, drain three, join threads and close files. Final waiting and running counts are zero. |
| T19 | Two threads perform 100 increments each. Barrier after read and after write forces lost updates. Repeat with locked increments for 200. Keep barriers outside locked sections. |
| T20 | Opposite lock orders with a barrier after first acquisition and 200 ms second-lock timeout. Trace circular wait and cleanup. Repeat with common order and no first-lock barrier. Both finish. |
| T21 | Extend T17 to 1/2/4/8 workers. Export 12 trials and four median rows. Relate speedup to discrete waves and overhead. |
| T22 | For each workload run 12 jobs with 1 and 4 workers, three trials each. Compare 10,000 locked increments per job against 12 write/flush/fsync/read-back cycles of 4 KiB per job. Record elapsed and process CPU seconds for all 12 trials. |
| T23 | Simulate 8 MiB. Hold 6, queue 4, reject 9, release and finish at zero. Keep logical usage separate from RSS. |
| T24 | Repeat success/error/success twice. Verify four replies of 12, two exits of 2 and zero outstanding reservations and children. |
| T25 | Three workers execute 90 × 10,000 increments. Prime psutil CPU measurement, sample timestamped process CPU % and RSS MiB before, during and after. Verify a sample falls inside execution. |

Run T19 and T20 with private counters and locks in disposable processes with an outer watchdog. Never expose faulty modes to ordinary submissions. On helper timeout terminate and reap the child, close pipes and preserve diagnostics.

## 4. Measurements and evidence

Preload 12 W(250) under FCFS with dispatch paused. Keep machine and capacity fixed. For 1, 2 and 4 workers run three fresh trials each. Capture monotonic release time under the dispatch lock. Require all 12 completions before computing metrics.

- Elapsed seconds = last finish − release, converted to seconds.
- Throughput = 12 / elapsed seconds.
- Mean queue wait in ms = average of all 12 start times minus release, converted to ms.
- Take each metric's median independently across three trials per setting. Two workers ideally take six waves or 1.5 s. Use real measurements in the report. Overlapping waits do not establish CPU speedup.

Export test ID, run ID, settings, input, expected, observed, pass/fail and relative trace reference. Include raw and summary tables. Preserve failures and retries separately. Verify every reference resolves in the unpacked submission. Test export with a deliberately failing assertion in a fixture. Independently recompute concurrency peaks, ID counts and timings from traces.

## 5. Team execution and delivery

Suggested ownership for four people is controller and scheduling, handlers and IPC, dashboard and API, and Test Center and measurements. With three people split scenario ownership by feature and assign one integration lead. Everyone records at least 120 hands-on minutes, verifies another member's work and presents a running feature.

| First session | Target evidence |
|---|---|
| 0–25 min | Agree schema, settings, endpoints and architecture sketch. |
| 25–75 min | Connect queue, workers and dashboard. Capture overlapping waits. |
| 75–110 min | Exercise counter, file and helper. Save initial traces. |
| 110–135 min | Run available scenarios and repeat benchmark trials. Save preliminary export. |
| 135–150 min | Review failures, assign follow-up work and rehearse one finding each. |

Reserve follow-up sessions for remaining scenarios, measurements and release verification. For E26 choose different cases before collecting data. Possible factors are worker count in T21, block size in T22, budget in T23 and sampling interval in T25. Keep modified runs separate from graded defaults. Each private note includes name, prediction, one changed factor, controlled conditions, two measured values with units, trace location, interpretation and one limitation.

### Release checklist

- [ ] Test a clean installation. Document exact dependency installation, start, local URL, test, reset and stop commands. Bundle frontend assets for offline use.
- [ ] Write a 1–2 page report with diagram, synchronization rationale, measured comparison, limitation, AI usage and verification.
- [ ] Rehearse 10–12 minutes. Trace one job and architecture by minute 2. Show T05/T06 and compare T09/T10 by minute 5. Show T13 and run T15 with IPC by minute 8. Open full export and T17, then run T18 last by minute 10. Allow 30 seconds per person for contributions and E26.
- [ ] Audit public files, traces, commit metadata and PR text for names, student numbers, emails, credentials, private notes and personal paths. Include only source, dependency definitions, helper, inputs, setup and sanitized evidence in the assigned team directory.
- [ ] One member forks the course repo. Use team-NN branch and one PR titled “[Team NN] OS Workbench” targeting upstream main. Complete the checklist, leave open and push revisions to the same branch.
- [ ] Submit one private ZIP via the course channel with complete source and setup, names, contributions, time records, evidence, report, individual notes, PR URL and final commit SHA. Unpack and verify before delivery.
