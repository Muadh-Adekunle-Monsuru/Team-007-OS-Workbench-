# E26 - Individual Experiment Note

**Full Name:** Chidubem Izuchukwu
**Case:** T22 - CPU vs file I/O  *(one of T19-T25; different from the other members)*
**Factor varied (one):** workload type - **CPU-bound vs file-I/O-bound** (workers held at 4)
**Measurements (two):** median elapsed time and median process CPU time

---

## Prediction
**CPU jobs** will consume far more **process CPU time** than **file jobs**, because
the increments are lock-bound integer work serialised by the GIL. **File jobs** are
I/O-bound (a short append), so they will consume **~zero CPU** and their elapsed
time is dominated by disk latency, not compute.

## Controlled conditions (method)
- **12 jobs per mode**, dispatch policy **FCFS**, **workers held constant at 4**
  (only the workload type changes).
- CPU mode: `JobType.CPU` with `increments = 10000`. File mode: `JobType.FILE`
  appending the text `"OK"` through the shared file appender.
- **Process CPU time** = `os.times()` (user + system) measured around the run;
  elapsed time from `time.perf_counter`.
- **3 trials per setting; the median is reported.** Same machine, capacity 100.

## Two measurements (with units) - at 4 workers
| Workload                         | Median elapsed time (s) | Median process CPU time (s) |
|----------------------------------|------------------------:|----------------------------:|
| **CPU** (10,000 increments/job)  | 0.1057                  | 0.0781                      |
| **File I/O** (append "OK"/job)   | 0.0208                  | 0.0000                      |

(For context at 1 worker: CPU = 0.0917 s elapsed / 0.0781 s CPU; file = 0.0207 s /
0.0000 s.)

## Trace location
- `personal/Chidubem Izuchukwu/traces/E26_T22.json` - 12 raw runs + 4 median rows (real data).
- Test Center **T22** result; `trace_ref` event range; file appender output in
  `evidence/file_jobs.jsonl`.
- Reproduced by `app/testcenter.py::_t22`.

## Interpretation
CPU jobs are **compute- and lock-bound**: the shared-counter mutex serialises the
increments, so **4 workers do not finish faster than 1** (CPU elapsed 0.0917 s at
1 worker vs **0.1057 s at 4** - slower, from lock contention; process CPU time is
**identical at 0.0781 s** for 1 and 4 workers, because the GIL serialises the
increments). File jobs are **I/O-bound**: near-zero CPU time and the **lowest
elapsed**, because appending is a short syscall that **releases the GIL**. This
cleanly separates **GIL-limited CPU work** from **GIL-releasing I/O work** - the
core OS lesson of T22.

## One limitation
10,000 increments is a **small absolute workload (~0.1 s)**, so timer resolution
(milliseconds) and `os.times()` granularity (~15 ms) make the absolute values
coarse. The CPU-vs-I/O **distinction** is robust, but the exact second values are
approximate; a larger workload and finer timing would tighten them.