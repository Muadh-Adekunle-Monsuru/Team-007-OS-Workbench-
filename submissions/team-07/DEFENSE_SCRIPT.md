# 30-Second Member Defenses — Team 07

> Each member gets **30 seconds** in the live demo to state what they contributed
> and their individual E26 finding. These are the prepared scripts.
>
> **Sanitisation note:** this public package uses role labels. Full names, student
> numbers and time records are in the private ZIP submitted through the course
> channel. The role → member mapping is the team roster in `personal/`.

---

## Scheduling lead — 30 s  *(queue, policies, worker pool, gates, graceful shutdown · T01–T10, T18)*

> "I built the scheduling core: a **bounded queue**, a configurable **worker pool
> that blocks on a condition variable** instead of polling, and **non-preemptive
> FCFS and priority** dispatch. I also implemented **graceful shutdown** that
> drains accepted work before the service exits.
> My E26 experiment (**T21**) varied the **worker count**: throughput rises almost
> linearly up to **four workers**, then **flattens at eight** — wait-bound jobs
> already overlap by four, so extra workers add scheduling overhead, not speed."

## Resources & IPC lead — 30 s  *(shared counter, file appender, A/B locks, child helper, budgets · T11–T17)*

> "I built the shared-state and IPC layer: a **lock-protected shared counter**, a
> **file appender** that writes one clean JSON line per job, **A/B resource
> locks**, and the **child-process helper** that talks over a stdin/stdout pipe.
> I also implemented the resource and memory budgets.
> My E26 experiment (**T24**) **injected faults into the child process**: with the
> fault **on**, two jobs **exit with code 2** and are marked failed while the other
> four still **return 12**; the **control with no injection completes all six**. So
> a failing child is **contained over the pipe** — it does not crash the worker or
> stall the queue."

## Dashboard lead — 30 s  *(frontend, SSE event stream, Test Center UI, exports, Flow visualizations)*

> "I built the **live dashboard** and the event-driven frontend: the submission
> form, live queue and worker views, the job history, and the **Server-Sent Events
> stream** that pushes real backend events to the browser with **no polling**. I
> also built the **Test Center** UI, the **CSV/JSON export** and the **Flow visualisations**.
> My E26 experiment (**T23**) varied the **requested memory** against an 8 MiB
> budget with 6 MiB held: a **4 MiB job is admitted and waits**, then runs after
> release, while a **9 MiB job is rejected immediately as `IMPOSSIBLE`** — and
> usage returns exactly to zero. So the budget enforces **admission control**:
> infeasible requests are rejected up-front, feasible-but-contended ones wait
> instead of overcommitting."

## Experiments lead — 30 s  *(experiments, metrics, benchmarks, technical report · T19–T25)*

> "I owned the **experiments, metrics and benchmarks**: the scaling, file-I/O,
> memory-budget and fault-injection experiments, plus the **automated Test Center
> covering all 25 published tests** and the technical report.
> My E26 experiment (**T22**) compared **CPU-bound vs file-I/O** jobs at fixed
> workers: **CPU jobs are lock-bound** and burn process CPU time — the **GIL
> serialises the increments, so more workers don't help** — while **file jobs are
> I/O-bound with near-zero CPU**. That separates GIL-limited compute from
> GIL-releasing I/O. I also verified every AI-generated output by running the full
> suite (25/25 passing)."

---

## How to deliver a 30-second defense

1. **One sentence** on the component you built (name the OS concept).
2. **One sentence** on the hardest synchronization decision you made.
3. **One sentence** on your E26 finding (the variable you changed and the result).
4. **Stop.** Do not overrun — the schedule gives each member exactly 30 s.

Practice with a timer; the goal is a crisp, confident 30 seconds, not a tour.