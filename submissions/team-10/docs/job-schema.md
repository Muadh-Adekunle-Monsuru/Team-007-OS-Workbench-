# Job schema

The code definition is in `src/jobs_model.py`.

## States

| State | Meaning |
| --- | --- |
| QUEUED | Accepted and waiting for a worker |
| RUNNING | Executing on a worker thread |
| COMPLETED | Finished with a result |
| FAILED | Finished with an error |

Transitions: QUEUED -> RUNNING -> COMPLETED or FAILED. Refused submissions are not
jobs. They are stored separately as `Rejection` records.

## Job fields

| Field | Type | Notes |
| --- | --- | --- |
| id | str | Unique |
| type | str | wait, counter, file, child or fail |
| params | dict | See Job types |
| priority | int | Default 0. Lower numbers run first |
| seq | int | Arrival order; breaks priority ties |
| client_tag | str or None | Set by the client |
| state | JobState | See States |
| worker_id | int or None | None until dispatched |
| submitted_at | float | Set on acceptance |
| started_at | float or None | None until dispatched |
| finished_at | float or None | None until finished |
| result | object or None | Set when completed |
| error | str or None | Set when failed |

## Rejection fields

| Field | Type |
| --- | --- |
| reason | str |
| submitted_at | float |
| client_tag | str or None |

## Job types

| Type | Params | Action |
| --- | --- | --- |
| wait | ms | Wait |
| counter | increments | Increment the shared counter |
| file | text | Append one JSON line to a shared file |
| file_io | cycles, bytes | Write, sync and read back a block |
| child | a, b | Add two integers in a child process |
| fail | none | Run the child helper with `FAIL_MODE=1`, so it exits with code 2 |

Every type also accepts these optional params:

| Param | Meaning |
| --- | --- |
| units | Budget units held while the job runs |
| locks | List of lock names (`A`, `B`) held while the handler runs |
| gate | Name of a gate where the running job waits until it is released |

## Defaults

| Setting | Default |
| --- | --- |
| Workers | 1 |
| Waiting slots | 20 (running jobs do not count) |
| Policy | FCFS (`"fcfs"`) |

## Rejection rules

A submission is rejected, with a recorded reason, in these cases:

- The type or a parameter is invalid, for example a negative wait.
- The job asks for more units than the total budget.
- All waiting slots are in use.
- A graceful stop was requested.
