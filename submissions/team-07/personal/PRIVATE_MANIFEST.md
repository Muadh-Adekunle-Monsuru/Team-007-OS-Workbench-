# PRIVATE MANIFEST - Team 07 (private ZIP + public repo)

> This file indexes the complete team package. It ships through the private course
> submission channel and, together with the individual E26 notes, PDF reports and
> traces, in the public GitHub repo as well. Student numbers and time records are
> filled in before the private submission.

## Team roster and contributions
| Name | Student number | Role | Scope (implementation) | E26 case | Time spent |
|------|----------------|------|-------|-----------|-----------|
| Peter Borngreat-Mensah | _(fill)_ | Dashboard lead | Frontend, SSE event stream, Test Center UI, exports, Flow visualizations | **T23** memory budget | ~6 h _(adjust)_ |
| Edidiong Ini Akpabio | _(fill)_ | Resources & IPC lead | Shared counter, file appender, A/B locks, child helper, budgets | **T24** fault injection | ~6 h _(adjust)_ |
| Muadh Adekunle Monsur | _(fill)_ | Scheduling lead | Queue, policies, worker pool, gates, graceful shutdown | **T21** scaling | ~6 h _(adjust)_ |
| Chidubem Izuchukwu | _(fill)_ | Experiments lead | Experiments, metrics, benchmarks, technical report | **T22** CPU vs file I/O | ~6 h _(adjust)_ |

*(Replace student numbers and adjust time records to actuals before submitting.)*

## E26 individual notes + PDF reports (included in this private ZIP)
Each member has a **folder under `personal/`** named with their **full name**,
containing their individual note (`E26_note.md`), a **PDF report** (`E26_report.pdf`),
and the **supporting experimental traces** (real measured data, JSON). Per the E26
instruction, the four members take **four different cases from T19-T25**, each
changing **one factor** and reporting **two measurements with units**.

- `personal/Muadh Adekunle Monsur/E26_note.md` + `E26_report.pdf`
  + `personal/Muadh Adekunle Monsur/traces/E26_T21.json`
  - **T21 scaling**; factor: worker count (4 vs 8); measures median elapsed (s) and
  throughput (jobs/s). Result: sub-linear at 8 workers (1.47× not 2×).
- `personal/Chidubem Izuchukwu/E26_note.md` + `E26_report.pdf`
  + `personal/Chidubem Izuchukwu/traces/E26_T22.json`
  - **T22 CPU vs file I/O**; factor: workload type (CPU vs file, workers held at 4);
  measures median elapsed (s) and process CPU time (s). Result: CPU lock-bound,
  file I/O-bound (~0 CPU).
- `personal/Peter Borngreat-Mensah/E26_note.md` + `E26_report.pdf`
  + `personal/Peter Borngreat-Mensah/traces/E26_T23.json`
  - **T23 memory budget**; factor: requested size (4 vs 9 MiB, 8 MiB budget, 6 held);
  measures admission outcome and final usage (MiB). Result: 4 MiB waits→runs,
  9 MiB rejected `IMPOSSIBLE`, usage returns to 0.
- `personal/Edidiong Ini Akpabio/E26_note.md` + `E26_report.pdf`
  + `personal/Edidiong Ini Akpabio/traces/E26_T24.json`
  and `personal/Edidiong Ini Akpabio/traces/E26_T24_control.json`
  - **T24 fault injection**; factor: injected fault (off vs on); measures completed
  sums-of-12 and failed exits-code-2. Result: control 6/0, treatment 4/2.

Traces were generated from the real engine by `tools/e26_traces.py`
(`python -m tools.e26_traces`); every value in the notes matches the trace JSON.
Compliance is verified by `tools/audit_e26.py` (`python -m tools.audit_e26`), which
checks each note has every required section, the traces exist and parse, the four
cases are distinct and within T19-T25 and the cited values match the trace data.

## Technical report
- `report.md` - architecture diagram, synchronization choices, T17 benchmark
  comparison, one limitation (GIL) and how AI was used and verified.

## GitHub pull request (record here)
- Fork: https://github.com/Muadh-Adekunle-Monsuru/Team-007-OS-Workbench-
- Branch: `team-07`
- Submission path: `submissions/team-07/`  (initially added as `submissions/team-07-2/`, then
  consolidated by a teammate who renamed it to `team-07` and added a PDF technical report)
- Final commit SHA: `43151c86538cb851afabdf95bd0566f0932708a5`
  (latest: "upload personal contribution" - removed the last long hyphens from the
  technical report PDF; per-student E26 PDFs already carry Full Name labels and
  individual-work layout with plain hyphens; earlier commits added the E26 tools
  and role-synced scripts)
- Pull request URL: _(open from fork `team-07` → course repo `bbyuksel/CCIP504-OS-Workbench-2026` main; title `[Team 07] OS Workbench`, leave open)_
- PR title: `[Team 07] OS Workbench`
- Commit author (sanitized): `Team 07 <team-07@users.noreply.github.com>` - no names/emails in commit metadata.

## Exact commands
```bash
# start
pip install -r requirements.txt
python run.py            # http://127.0.0.1:8000

# test
python -m tools.run_tests --all
python -m tools.run_tests --test T05
python -m tools.run_tests --all --export evidence/export

# reset  (browser: Reset button; or each Test Center run resets its baseline)
# stop   (browser: Graceful stop; or Ctrl+C)
```