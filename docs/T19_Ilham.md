# E26 Individual Experiment Note (T19)

- **Student name**: `ILHAM HAMID`
- **Base experiment**: `T19`
- **Changed factor**: `iterations` (`100 iterations/thread` vs `400 iterations/thread`)
- **Controlled conditions**: 2 OS threads, barrier-aligned unlocked read-modify-write vs threading.Lock on the same host.
- **Prediction**: `<fill in your pre-run prediction>`
- **Two measured values**:
  - Condition A (`iterations=100 iterations/thread`): **100.0 updates** (`lost_updates`)
  - Condition B (`iterations=400 iterations/thread`): **400.0 updates** (`lost_updates`)
  - Delta (B - A): **+300.0 updates** (+300.0%)
- **Trace location**: `evidence/traces/E26_T19_1798183974.json`
- **Timestamp**: `2026-12-25T07:32:54.942Z`

## Condition A Summary

I ran 2 threads for 100 increments each (expected 200): unlocked with barriers ended at 100 (100 lost updates, 50.0% loss), then with threading.Lock ended at 200 (0 lost updates, 100% preserved).

| phase | threads | iterations_per_thread | expected | observed | lost_updates | loss_pct |
| --- | --- | --- | --- | --- | --- | --- |
| Unlocked (barrier) | 2 | 100 | 200 | 100 | 100 | 50.0 |
| Locked (threading.Lock) | 2 | 100 | 200 | 200 | 0 | 0.0 |

## Condition B Summary

I ran 2 threads for 400 increments each (expected 800): unlocked with barriers ended at 400 (400 lost updates, 50.0% loss), then with threading.Lock ended at 800 (0 lost updates, 100% preserved).

| phase | threads | iterations_per_thread | expected | observed | lost_updates | loss_pct |
| --- | --- | --- | --- | --- | --- | --- |
| Unlocked (barrier) | 2 | 400 | 800 | 400 | 400 | 50.0 |
| Locked (threading.Lock) | 2 | 400 | 800 | 800 | 0 | 0.0 |

## Comparison & Efficiency Summary

Changing iterations from 100 iterations/thread to 400 iterations/thread: lost_updates increased from 100.0 updates to 400.0 updates (delta +300.0 updates, +300.0%).

## Interpretation

Holding all other settings fixed (2 OS threads, barrier-aligned unlocked read-modify-write vs threading.Lock on the same host.), varying only iterations produced a measurable increased shift of +300.0 updates in lost_updates, confirming direct sensitivity to iterations.

## Limitation

Barriers artificially synchronize every read so 50% of updates are always lost; unaligned production races depend on OS scheduling and vary from run to run.
