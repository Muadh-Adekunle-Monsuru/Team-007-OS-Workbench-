# E26 Individual Experiment Note (T20)

- **Student name**: `Ameer Hamza`
- **Base experiment**: `T20`
- **Changed factor**: `timeout_ms` (`100 ms` vs `300 ms`)
- **Controlled conditions**: 2 opposing actors (A->B vs B->A), barrier after 1st lock, followed by 3-worker ordered lock_pair pool.
- **Prediction**: `raising timeout_ms from 100 ms to 300 ms will raise mean_timeout_ms by roughly 200 ms while Phase 2 stays at zero timeouts.`
- **Two measured values**:
  - Condition A (`timeout_ms=100 ms`): **100.37 ms** (`mean_timeout_ms`)
  - Condition B (`timeout_ms=300 ms`): **304.36 ms** (`mean_timeout_ms`)
  - Delta (B - A): **+203.99 ms** (+203.2%)
- **Trace location**: `evidence/traces/E26_T20_1798186103.json`
- **Timestamp**: `2026-12-25T08:08:23.630Z`

## Condition A Summary

I ran opposite lock requests (A->B and B->A) with a 100 ms timeout: Phase 1 hit circular wait and broke after [100.37] ms (mean 100.37 ms), then Phase 2 enforced global lock order A->B and finished 2/2 jobs with 0 timeouts.

| phase | configured_timeout_ms | timeouts_triggered | mean_wait_ms | outcome |
| --- | --- | --- | --- | --- |
| Phase 1 (opposite A->B vs B->A) | 100 | 1 | 100.37 | Circular wait broken by timeout |
| Phase 2 (global order A->B) | 100 | 0 | 0.0 | Completed 2/2 jobs |

## Condition B Summary

I ran opposite lock requests (A->B and B->A) with a 300 ms timeout: Phase 1 hit circular wait and broke after [304.36] ms (mean 304.36 ms), then Phase 2 enforced global lock order A->B and finished 2/2 jobs with 0 timeouts.

| phase | configured_timeout_ms | timeouts_triggered | mean_wait_ms | outcome |
| --- | --- | --- | --- | --- |
| Phase 1 (opposite A->B vs B->A) | 300 | 1 | 304.36 | Circular wait broken by timeout |
| Phase 2 (global order A->B) | 300 | 0 | 0.0 | Completed 2/2 jobs |

## Comparison & Efficiency Summary

Changing timeout_ms from 100 ms to 300 ms: mean_timeout_ms increased from 100.37 ms to 304.36 ms (delta +203.99 ms, +203.2%).

## Interpretation

Holding all other settings fixed (2 opposing actors (A->B vs B->A), barrier after 1st lock, followed by 3-worker ordered lock_pair pool.), varying only timeout_ms produced a measurable increased shift of +203.99 ms in mean_timeout_ms, confirming direct sensitivity to timeout_ms.

## Limitation

A fixed timeout detects circular wait only after wasting the full timeout window and can still livelock if threads retry without backoff or lock ordering.
