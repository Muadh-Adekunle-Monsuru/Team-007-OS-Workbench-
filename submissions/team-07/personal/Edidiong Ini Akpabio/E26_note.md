# E26 - Individual Experiment Note

**Full Name:** Edidiong Ini Akpabio
**Case:** T24 - Fault injection  *(one of T19-T25; different from the other members)*
**Factor varied (one):** injected child fault - **off (control) vs on** (`force_fail`)
**Measurements (two):** number of completed sums-of-12 and number of failed jobs exiting with code 2

---

## Prediction
Forcing the child to fail will make that job **exit with code 2** (recorded
`FAILED`) instead of completing with sum 12 and the scheduler will **isolate the
failure** so the healthy jobs still complete. **Without** injection, all jobs
complete. The control therefore proves any failures come from the injected fault,
not the harness.

## Controlled conditions (method)
- **6 × CHILD jobs** (`a = 7`, `b = 5`), 3 workers, FCFS.
- Each job spawns the **child helper over a stdin/stdout pipe**; the parent writes
  `ADD 7 5` and reads the reply.
- `force_fail` toggles the injected fault. **Treatment** pattern = `S,E,S,S,E,S`;
  **control** pattern = `S,S,S,S,S,S` (only the fault injection changes).
- Wait for idle, then read job states and child exit codes from the job history.

## Two measurements (with units)
| Injected fault              | Completed sums of 12 | Failed jobs (child exit code 2) |
|-----------------------------|---------------------:|--------------------------------:|
| **Off** (control, all success) | **6**             | **0**                           |
| **On** (`S,E,S,S,E,S`)         | **4**             | **2**                           |

(Units: counts of jobs; the sum value is 12 per successful child, exit code 2 per
forced failure.)

## Trace location
- `personal/Edidiong Ini Akpabio/traces/E26_T24.json` - treatment (real data).
- `personal/Edidiong Ini Akpabio/traces/E26_T24_control.json` - control (real data).
- Test Center **T24** result; child PID / exit status in the job history;
  `trace_ref` event range in `evidence/events.jsonl`.
- Reproduced by `app/testcenter.py::_t24`.

## Interpretation
Fault injection in the child process is **contained**. The two forced failures exit
with **code 2** and are recorded `FAILED`, while the **four healthy jobs still
complete with sum 12**. The control (no injection) confirms **all six complete**,
proving the failures come from the injected fault and not the harness. The parent
reads the child's **exit code and result over the subprocess pipe**, so a failed
child does **not crash the worker or stall the queue** - the service survives the
fault, which is the OS lesson of T24.

## One limitation
Exit code **2 is a fixed sentinel** chosen by the helper; the test checks its
**presence**, not that arbitrary exit codes or signals propagate correctly. Only
**two fault positions** are injected, so it does not measure recovery under
sustained or repeated failure, nor whether the queue degrades gracefully under a
high error rate.