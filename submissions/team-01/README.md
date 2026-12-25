# OS Workbench

Run the service on one machine. The browser submits real jobs to a bounded queue and displays the server's job records, worker activity and event log. The helper process uses the same Python interpreter as the server.

## Setup and commands

Use Python 3.10 or newer with pip. The only runtime package is psutil, pinned in requirements.txt for measuring process CPU use and resident memory. The dashboard uses local HTML, CSS and JavaScript. Commands below assume a POSIX shell in this folder.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py
```

Open [the dashboard](http://127.0.0.1:8504). The port can be changed with `--port 8505`. After installation the demo runs offline. In the prepared local course folder, the virtual environment is one level above this directory. From Project use `.venv/bin/python workbench/server.py`.

In a second terminal in the source directory, use the following commands for a fresh headless suite, selected cases, reset and graceful stop. Headless tests run in their own process. Avoid overlapping benchmarks with another run.

```sh
.venv/bin/python verify.py --out session.json
.venv/bin/python verify.py 5 6 9 10 13 15 18 --out demo.json
curl -fsS -H 'Content-Type: application/json' -d '{"workers":3,"capacity":20,"policy":"FCFS","budget":8}' http://127.0.0.1:8504/reset
curl -fsS -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8504/stop
```

The stop command closes admissions, releases paused dispatch, drains accepted work and joins the pool. The dashboard remains available for inspection. Reset starts a new pool when the previous run has finished. To exit the server, press Ctrl+C in its terminal. Export evidence first. Run history lives in memory until reset or exit. Test results survive pool resets until server exit.

## Live controls

**Stop & reset** in the top bar cancels unfinished jobs, interrupts an active test or suite and opens a clean pool with the same settings. It resets the shared counter to zero. Export previous run saves the interrupted pool's trace in this tab. Completed jobs remain recorded in that trace. Pause dispatch only prevents new starts. Graceful stop finishes all accepted work.

To watch the shared variable change, start a fresh run, choose CPU counter, set Jobs to 10 and leave Increments at 10000. Select Step mode, queue the jobs and click Fill workers. Release one worker at a time. Each completed job adds 10,000 to the same counter. Run freely finishes the batch. Live activity and Job history show the measured counter and the requested total. In Job history, Result shows each CPU job's own increments. Shared total records the value under the lock at that job's last increment. Concurrent jobs can interleave so these values may be uneven. T11 checks all ten contributions and the 100,000 total in three independent trials.

1. Choose FCFS or Priority and set the number of workers, waiting slots and resource budget directly above Live activity. Apply & start fresh starts a new run. Settings unlock when all jobs finish. Export run saves the full current trace. Export previous run is available after a reset in the current tab until the next nonempty reset or page reload.
2. For the six-request demonstration, set three workers and at least six waiting slots. Edit the six fields under Demo priorities, or click Defaults to restore the example. Click Run 6 requests together. With the defaults this preloads A through F, each a real four-second wait, with priorities 3, 1, 2, 1, 4, 2. Three workers start together and three jobs wait. FCFS starts A, B, C, D, E, F. Repeat with Priority to see B, D, C, F, A, E. Lower numbers win and ties follow arrival order. The scheduler chooses only among queued jobs. An active job keeps its worker until it finishes.
3. Try Timed wait, CPU counter, File append and Child process. The default child input is 7 and 5. Force exit code 2 exercises the error path. The helper reads JSON on standard input and returns its sum on standard output. The worker collects status with communicate().
4. Job history shows times in milliseconds measured with a monotonic clock since pool creation. Event log shows the latest 100 events. Export run saves the full trace before changing settings. The live rate counts finished jobs through the most recent finish, including failures, from the first submission or initial preload release. Mean wait uses the later of submission and initial dispatch release for each finished job.
5. A manual wait accepts 0 to 60,000 ms. CPU jobs accept 1 to 1,000,000 increments. Use synthetic data only. The server creates a fresh temporary folder for each pool and removes it on stop. File tests save parsed records or readback results in the exported evidence.

### Custom batches and timing

Set Jobs to 2 or more to display an editable priority for each job. Priority list also accepts one number for all jobs or a comma-separated list. The fields stay in sync. Choose Priority at the top and click Apply & start fresh to schedule by priority. Valid values run from 0 (highest) to 9999. FCFS records these values and uses arrival order. These controls work for all four job types. The A to F demo has its own separate inputs. For example, with one worker under Priority, set Jobs to 4 and Priority to 3,1,1,2. Jobs 2, 3, 4, 1 will start in that order. Custom tags receive a sequence suffix. The browser pauses dispatch while submitting a batch, then releases it. Requests beyond the waiting capacity are rejected. If you paused manually, click Resume dispatch when ready. Keep the tab open while loading a batch. If interrupted, inspect the queue before resuming.

Waiting is amber, running blue, completed green and failed red. Peak is the largest number of active jobs at once. Each worker retains its own completed count. Use the timeline to check whether execution intervals overlap across workers. It shows the latest 12 starts on a shared seconds axis relative to the earliest displayed start. Dispatch trace retains the full order with millisecond timestamps. Short jobs can finish between dashboard updates.

### Controlled live demonstration

Use a fresh run with three workers and 20 waiting slots. The duration field is in milliseconds. Type 5000 for five seconds per job. A 5 ms job can finish between browser updates. The event log and timeline retain completed intervals.

1. Select **Step mode** before submitting work. **Queue 6 requests** preloads six timed jobs with 5 ms of work each in this mode. You can also submit your own job type, quantity and duration.
2. Click **Fill workers**. Three workers claim jobs and three jobs wait. The blue cards show which jobs are held. These workers have reserved their resources and wait at a real condition variable before executing the job body.
3. Click **Release** on one worker. After its job finishes, the dashboard shows three waiting, two running and one completed. The worker stays idle until you allow another dispatch.
4. Click **Start one** to dispatch the next eligible job. In Priority mode lower numbers go first. A tie follows submission order.
5. Click **Run freely** to release all held workers and resume automatic dispatch. Graceful stop also releases the gates before draining accepted jobs.

The Running count measures occupied workers, including held jobs. The trace distinguishes Running, Held, Gate released and Work started. Manual timing includes the time spent explaining each step. Use fresh automatic runs for performance measurements. Pause dispatch in automatic mode only stops new dispatches. Jobs already executing continue.

## Test Center

Use the Workbook demos buttons on the live dashboard or open Test Center. Choose any case and click its Run button. You can also run T01 to T10, T11 to T18, T19 to T25 or all 25 in order. Each case uses its own settings. Finish manual jobs and export their trace first. Select a completed case to inspect the observations, choose an attempt and switch between trial traces. Export the selected attempt or use Export all JSON for the whole session.

### Showing FCFS and priority

FCFS chooses the earliest waiting job whenever a worker becomes free. With three available workers, three jobs can start almost together. T09 and T10 use one worker, 20 waiting slots and 100 ms waits so you can compare the dispatch log with the order of arrival.

1. Open [T09](http://127.0.0.1:8504/#T09) and click **Prepare demo**. A (P3), B (P1) and C (P2) wait in arrival order. Click **Release dispatch**. Check Actual dispatch order and the start and finish times. A starts first because it arrived first. B and C follow.
2. Open [T10](http://127.0.0.1:8504/#T10) and click **Prepare demo**. A (P3) already holds the worker. B (P2), C (P1) and D (P1) arrive in that order. Click **Release A**. A finishes before C starts. C precedes D because their priorities tie and C arrived earlier. B goes last.
3. Click Run T09 or Run T10 for the automatic version. Both use the same scheduler and assertions. The guided version waits for your click, so its timestamps include your presentation time.

Prepare demo also holds T06, T16, T18 and T23 at the point where the queue, admission decision or shutdown can be inspected. Release the worker to finish, or use Stop & reset to cancel. The automatic group buttons need no manual releases.

### Reading the evidence

T11 shows the initial and final counter for three trials. Choose a trace to see the ten contributions. T12 shows the parsed file. T13 shows lock acquisition and release for each round. T14, T15 and T24 show process IDs, replies and exit codes. T16, T18 and T23 show admission or shutdown events. T17 and T21 show raw timings and medians. T19 and T20 isolate the race and circular wait. T22 compares CPU and file timings. T25 records process CPU and memory samples.

The test inputs and expected outcomes are in cases.py. Tests use the same Pool implementation as manual jobs, with internal gates for repeatable timing. T08 uses two concurrent producer threads as clients of the submission method. T19 and the first phase of T20 use isolated thread pairs. The normal queue and resource locks retain their usual behavior.

A group ending with T18 or a single T18 leaves the pool stopped. A sequence starts a fresh pool for the next case. Each test starts after all manual work is finished. Testing replaces the manual trace. Use Export run first. Test Center keeps every attempt, including failures, and shows the latest result per case. Select an earlier attempt from the run menu. Export all JSON saves every attempt in this session.

Each exported test has an ID, settings, input, expected outcome, observed data, status, error and trace references. Match each reference to the run field in traces. Each trace contains jobs, rejections, settings and timestamped events. T17 and T21 include raw and median tables. T22 has raw timings per workload. T25 reports process CPU percentage over sampling intervals and RSS in MiB. The sample time is relative to pool creation.

The file `evidence/current.json` contains the browser test run with per-job counter measurements. The earlier `evidence/results.json` contains the measurements used for the benchmark discussion. Each file covers all 25 cases. Open the Test Center and run the suite to collect new measurements. The browser never loads prerecorded results as live data.

## Source map

- engine.py contains the worker loop, queue ordering, resource checks, shared-data locks and shutdown.
- helper.py is the fixed addition subprocess.
- cases.py defines the 25 experiments and the checks used to decide pass or fail.
- server.py exposes the local API and serializes administrative changes. static/ contains the dashboard.
- verify.py runs the published cases without a browser and exits nonzero if a case fails.

The project uses Python threads. In a standard CPython build, CPU-bound Python instructions contend for the interpreter lock. The waiting benchmark measures overlapping waits. Actual CPU and file performance depend on the machine and workload.
