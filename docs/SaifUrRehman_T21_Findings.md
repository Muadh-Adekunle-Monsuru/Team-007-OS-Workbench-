# E26 Individual Experiment Note (T21)

- **Student name**: `Saif Ur Rehman`
- **Base experiment**: `T21`
- **Changed factor**: `job_count` (`12 jobs` vs `16 jobs`)
- **Controlled conditions**: FCFS policy, W(250) wait duration, 3 trials per setting across 1, 2, 4, and 8 workers, monotonic clock.
- **Prediction**: `I think efficiency would increase when jobs are evenly distributed among workers and leaves no workers empty.Also Increasing number of workers for same number of jobs increases the speedup.`
- **Two measured values**:
  - Condition A (`job_count=12 jobs`): **74.9 %** (`efficiency_8w_pct`)
  - Condition B (`job_count=16 jobs`): **99.5 %** (`efficiency_8w_pct`)

## Condition A Summary

I ran 12 x W(250) jobs (3 trials each) with 1 worker (3.0422s, 3.945 jobs/s, 1.0x speedup, 100.0% efficiency, 1397.45 ms wait), then 2 workers (1.5242s, 7.873 jobs/s, 2.0x speedup, 100.0% efficiency, 634.13 ms wait), then 4 workers (0.7628s, 15.732 jobs/s, 3.99x speedup, 99.8% efficiency, 253.87 ms wait), then 8 workers (0.5081s, 23.617 jobs/s, 5.99x speedup, 74.9% efficiency, 85.39 ms wait).

| workers | trials | jobs_completed | median_elapsed_s | median_throughput_jobs_per_s | median_mean_queue_wait_ms | speedup_vs_1w | efficiency_pct |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 3 | 12 | 3.0422 | 3.945 | 1397.45 | 1.0 | 100.0 |
| 2 | 3 | 12 | 1.5242 | 7.873 | 634.13 | 2.0 | 100.0 |
| 4 | 3 | 12 | 0.7628 | 15.732 | 253.87 | 3.99 | 99.8 |
| 8 | 3 | 12 | 0.5081 | 23.617 | 85.39 | 5.99 | 74.9 |

## Condition B Summary

I ran 16 x W(250) jobs (3 trials each) with 1 worker (4.0643s, 3.937 jobs/s, 1.0x speedup, 100.0% efficiency, 1907.05 ms wait), then 2 workers (2.0318s, 7.875 jobs/s, 2.0x speedup, 100.0% efficiency, 886.8 ms wait), then 4 workers (1.0167s, 15.737 jobs/s, 4.0x speedup, 100.0% efficiency, 381.18 ms wait), then 8 workers (0.5108s, 31.323 jobs/s, 7.96x speedup, 99.5% efficiency, 127.8 ms wait).

| workers | trials | jobs_completed | median_elapsed_s | median_throughput_jobs_per_s | median_mean_queue_wait_ms | speedup_vs_1w | efficiency_pct |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 3 | 16 | 4.0643 | 3.937 | 1907.05 | 1.0 | 100.0 |
| 2 | 3 | 16 | 2.0318 | 7.875 | 886.8 | 2.0 | 100.0 |
| 4 | 3 | 16 | 1.0167 | 15.737 | 381.18 | 4.0 | 100.0 |
| 8 | 3 | 16 | 0.5108 | 31.323 | 127.8 | 7.96 | 99.5 |

## Comparison & Efficiency Summary

Changing job_count from 12 jobs to 16 jobs: 8-worker speedup moved from 5.99x to 7.96x, and 8-worker parallel efficiency increased from 74.9% to 99.5% (+24.6 percentage points). 8-worker throughput went from 23.617 to 31.323 jobs/s.

## Interpretation

Under wave-based W(n) execution, parallel efficiency on 8 workers is governed by how evenly jobs pack into ceil(jobs/8) waves plus fixed thread wake-up overhead. Full waves (multiples of 8) approach 100% efficiency, whereas partial final waves leave workers idle.

## Limitation

Timed sleep W(n) measures overlapping idle waits and wave quantization rather than CPU-bound multi-core speedup (Python threads still share the GIL for CPU work).
