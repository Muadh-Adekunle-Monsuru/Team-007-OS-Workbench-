# E26 - Individual Experiment Note

**Full Name:** Muadh Adekunle Monsur
**Case:** T21 - Scaling  *(one of T19-T25; different from the other members)*
**Factor varied (one):** worker count - **4 vs 8** workers
**Measurements (two):** median elapsed time and median throughput

---

## Prediction
Going from **4 to 8 workers** will yield **less than 2×** the throughput
(sub-linear), not 2×. The 12 wait-bound jobs already overlap almost perfectly
up to 4 workers, so at 8 workers the extra threads mostly add queue hand-off and
thread-scheduling overhead instead of useful overlap.

## Controlled conditions (method)
- Workload: **12 × WAIT jobs, `wait_ms = 250`**, dispatch policy **FCFS**.
- Dispatch is **paused while all 12 jobs are enqueued**, then released, so all
  jobs are queued before any worker runs (no "worker grabs job while enqueueing").
- Timing uses a **monotonic clock** (`time.perf_counter`), started at dispatch
  release and stopped at the last completion.
- **3 runs per worker setting; the median is reported.** Same machine, capacity
  100, only the worker count changes.

## Two measurements (with units)
| Workers | Median elapsed time (s) | Median throughput (jobs/s) |
|--------:|------------------------:|---------------------------:|
| **4**   | 0.753                   | 15.93                      |
| **8**   | 0.511                   | 23.49                      |

Eight workers give **23.49 / 15.93 = 1.47×** the four-worker throughput - **not**
the **2× (≈ 31.9 jobs/s)** a linear model predicts. (Full curve, for context:
1 worker = 3.97 jobs/s, 2 = 7.87, 4 = 15.93, 8 = 23.49.)

## Trace location
- `personal/Muadh Adekunle Monsur/traces/E26_T21.json` - 12 raw runs + 4 median rows (real data).
- Test Center **T21** result; `trace_ref` event range in `evidence/events.jsonl`.
- Reproduced by `app/testcenter.py::_t21`.

## Interpretation
WAIT jobs block on `sleep`, which **releases the GIL**, so workers overlap almost
perfectly up to 4 workers (3.97 → 7.87 → 15.93 jobs/s, ≈ 2× per doubling -
near-linear). At **8 workers the curve flattens** (23.49 jobs/s, only **+47 %**):
12 jobs across 8 workers is under one-and-a-half rounds, so most workers sit idle
in the second round and queue hand-off plus thread-scheduling overhead dominate.
There is **no CPU speedup to extract from sleeping jobs** - the gain comes from
overlapping waits, which saturates once workers ≈ jobs-per-round.

## One limitation
These are **wait** jobs, so the measurement reflects overlap of `sleep` calls,
not compute parallelism. Under the GIL a CPU-bound workload would scale
differently and running only 12 jobs on 8 workers leaves the second round partly
idle, which adds noise to the 8-worker point. A CPU-bound benchmark and more jobs
would be needed to separate scheduling overhead from true parallelism.