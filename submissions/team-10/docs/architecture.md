# Architecture

```
 Browser
    | HTTP and SSE, 127.0.0.1 only
    v
 server.py --------------> testcenter.py
    |                           |
    | submit, snapshot          | runs T01-T25
    v                           v
 scheduler.py <-----------------+
    |  bounded queue, policy, worker threads
    |
    | validate(type, params), run(job, ctx)
    v
 jobs.py ---- stdin/stdout ----> helper/child_sum.py (child process)
    |
    | budget and locks (through JobContext)
    v
 resources.py

 Shared by all modules:  jobs_model.py
 Written by scheduler, jobs and resources; read by server and testcenter:
                         eventlog.py ---> JSON lines file
```

| Module | Talks to |
| --- | --- |
| `__main__.py` | server, testcenter, experiments |
| `server.py` | platform, testcenter |
| `platform.py` | Creates one clean run: scheduler, resources, eventlog |
| `testcenter.py` | platform |
| `testcases.py` | platform, monitor (cases T01-T25) |
| `experiments.py` | testcases (E26) |
| `scheduler.py` | jobs, eventlog, jobs_model |
| `jobs.py` | resources, eventlog, jobs_model, helper/child_sum.py |
| `resources.py` | eventlog |
| `eventlog.py` | log file |
| `bench/run_t17.py` | testcenter, testcases |

`jobs.py` imports `ValidationError` from `scheduler.py`, so `scheduler.py` must not
import `jobs.py` at the top level.
