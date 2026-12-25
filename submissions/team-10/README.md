# OS Workbench: Team 10

## Project

Concurrent job processing platform for CCIP504. Jobs enter a bounded queue, run on
a pool of worker threads and end with a result or an error.

Status: all 25 published tests (T01-T25) pass. Results are in `evidence/`.

New to the project? Read [docs/team-guide.md](docs/team-guide.md) first.

## Team

Team code: team-10. Four members, one role each. Members are not named here because
this repository is public.

| Role | Modules | Tests |
| --- | --- | --- |
| NUCLEO | `src/jobs_model.py`, `src/scheduler.py`, `src/eventlog.py` (interface) | T01-T10, T18 |
| RECURSOS | `src/resources.py`, `src/eventlog.py` (persistence), `src/jobs.py` (wait, counter, file) | T11-T13, T16, T19, T20, T23 |
| PROCESOS | `src/server.py` and browser interface, `src/jobs.py` (child, fail), `helper/child_sum.py` | T14, T15, T24 |
| OBSERVABILIDAD | `src/testcenter.py`, `src/monitor.py`, `bench/`, result exports in `evidence/` | T17, T21, T22, T25 |

Each member also chooses a different E26 experiment from T19-T25.

## Start

Requires Python 3.10 or later. There is nothing to install: the application uses the
standard library only. Run every command from `submissions/team-10/`. On macOS and
Linux, use `python3` instead of `python`.

```
python -m src serve
```

Open http://127.0.0.1:8000. To use another port, add `--port 8080` here and to the stop
and reset commands.

## Test

Run all 25 tests (about one minute), or only some of them:

```
python -m src test
python -m src test T05 T06
```

Results and traces go to `run/tests/`. The Test Center in the dashboard runs the same
cases. To replace the submitted evidence, run `python -m src test --out evidence`.

The T17 benchmark alone: `python bench/run_t17.py`

One individual experiment (E26), here T21 with 2 workers: `python -m src e26 T21 2`

Optional pytest run:

```
python -m venv .venv
# Activate .venv, then:
python -m pip install pytest
python -m pytest tests
```

## Reset

```
python -m src reset
```

This starts a clean run if the server is running. Otherwise it deletes `run/`.

## Stop

Press Ctrl+C in the server terminal, or run this in another terminal:

```
python -m src stop
```

Both reject new jobs, finish accepted jobs, join the workers and close the files.

## Layout

| Path | Content |
| --- | --- |
| `src/` | Application modules and dashboard |
| `helper/` | Child process program |
| `tests/` | One pytest file per test ID, including the test inputs |
| `bench/` | T17 benchmark script |
| `docs/` | Team guide, technical report, architecture, job schema, E26 template |
| `evidence/` | Test results, benchmark tables and event traces |
| `run/` | Local output, not committed |
