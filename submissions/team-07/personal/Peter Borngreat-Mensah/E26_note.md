# E26 - Individual Experiment Note

**Full Name:** Peter Borngreat-Mensah
**Case:** T23 - Memory budget  *(one of T19-T25; different from the other members)*
**Factor varied (one):** requested memory size - **4 MiB vs 9 MiB** (budget held at 8 MiB, 6 MiB occupied)
**Measurements (two):** admission outcome and final budget usage

---

## Prediction
A request **larger than the whole budget** (9 MiB > 8 MiB) will be **rejected
immediately** as `IMPOSSIBLE`, because it can never fit. A request that **fits the
budget but exceeds the currently-free slice** (4 MiB > 2 MiB free) will be
**admitted and made to wait**, then run once the held memory is released. Usage
will return to **0** once the jobs finish.

## Controlled conditions (method)
- **Memory budget = 8 MiB**, 1 worker, FCFS.
- A **6 MiB job is held**, occupying 6 of 8 MiB and leaving **2 MiB free**.
- Then a **4 MiB** job and a **9 MiB** job are submitted (only the requested size
  changes; the held occupancy is identical for both).
- The held job is **released**, the engine is waited to idle and the budget
  snapshot is sampled at the end.

## Two measurements (with units)
| Requested size            | Outcome                                   | Final budget usage |
|---------------------------|-------------------------------------------|--------------------|
| **4 MiB** (≤ 8 total, > 2 free) | admitted → **waits → runs** after release | returns to **0 MiB** (used 0, free 8) |
| **9 MiB** (> 8 total)     | **rejected immediately** (`IMPOSSIBLE`)   | unaffected (6 MiB still held)          |

Completed jobs after the sequence: **2** (the released 6 MiB job and the 4 MiB job).

## Trace location
- `personal/Peter Borngreat-Mensah/traces/E26_T23.json` - rejection reason, final usage snapshot,
  completed count (real data).
- Test Center **T23** result; `trace_ref` event range in `evidence/events.jsonl`.
- Reproduced by `app/testcenter.py::_t23` and `app/engine.py` admission check
  (`params["mib"] > self.memory_budget.total` → reject).

## Interpretation
The budget enforces **admission control** with two distinct outcomes. An
**infeasible** request (size > total) is rejected **up-front**, so it cannot block
the queue with work that will never run. A **feasible-but-contended** request
(size ≤ total but > free) is **admitted and waits**, then runs once the held memory
is released - preventing **overcommit**. After release and completion, usage
returns **exactly to 0 MiB** (used 0, free 8), proving there is **no leak** in the
budget accounting.

## One limitation
This is a **single deterministic scenario** (one fixed sequence), not a statistical
measurement, so the "values" are admission outcomes and usage in MiB rather than a
continuous quantity averaged over runs. A multi-job stress test with many concurrent
memory jobs would be needed to measure throughput and fairness under sustained
contention and to check the wait is not starvation.