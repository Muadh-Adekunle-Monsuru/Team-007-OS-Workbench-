# OS Workbench, team-04

A concurrent job-processing service: a bounded queue, a pool of worker threads, FCFS and
non-preemptive priority dispatch, and a live dashboard driven by real engine events.

## Requirements

Python 3.9 or newer. One dependency: `psutil` (memory readings in T25). Works offline once installed.

## Commands

Run these inside this folder. On Windows use `py` instead of `python3`, and `.venv\Scripts\activate`.

| Action | Command |
|---|---|
| Install | `python3 -m venv .venv`, then `source .venv/bin/activate`, then `pip install -r requirements.txt` |
| Start | `python3 server.py`, then open http://localhost:8000 |
| Test everything | `python3 run_tests.py` (about one minute), or **Run all 25** in the Test Center |
| Test some cases | `python3 run_tests.py T05 T17` |
| Reset the live engine | **Apply and start clean** in the dashboard |
| Reset saved evidence | `python3 run_tests.py --reset` |
| Stop | `Ctrl+C`, or `python3 server.py --stop` from another terminal |

## Files

| File | Contents |
|---|---|
| `engine.py` | Queue, workers, dispatch policies, budget, gates, event log, shutdown |
| `jobs.py` | Wait, CPU, file, child-process and lock jobs |
| `helper.py` | Fixed child program: adds two integers, or exits with code 2 |
| `cases.py` | T01–T25: settings, inputs, expected results and checks |
| `experiments.py` | Benchmarks, and the isolated race and deadlock code |
| `evidence.py`, `run_tests.py` | Export and command-line runner |
| `server.py`, `index.html` | Local web server and dashboard |
| `e26.py` | Runs one experiment with one factor at two values |

## Evidence

Running tests creates `evidence/`:

- `results.csv` and `results.json`: latest run of each case, with settings, input, expected, observed, pass/fail and trace reference
- `history.jsonl`: every run, including failures
- `traces/Txx.jsonl`: complete event trace
- `T17_raw.csv` and `T17_summary.csv`: nine benchmark runs and three median rows (also for T21 and T22)
- `T25_samples.csv`: CPU and memory samples with timestamps

## Design choices worth knowing

- Capacity counts waiting jobs only. A running job does not use a slot.
- If the next job does not fit the free budget, the queue waits for it instead of skipping ahead.
- T11–T13 make two jobs meet at a barrier, which guarantees that at least two workers take part.
- The faulty code for T19 and T20 lives in `experiments.py` and never touches the engine's shared data.
