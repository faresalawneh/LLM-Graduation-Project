# O4: fail-closed benchmark validity

> **Status: evaluated on the paper's archived runs.** The checker was run on the ten archived runs of the paper, with
> no new runs (approach proposed in [#118](https://github.com/faresalawneh/LLM-Graduation-Project/issues/118)).
> Telemetry is read from the paper's own collector with its configured period and the paper's 10 GPU fields, over full
> intervals only (#125). Earlier evaluations are kept at the end (superseded, withdrawn). Fares accepted the results as
> retrospective evidence, with the limitations below, and approved ε = 0.1 % and the full-interval rule on 2026-12-22 ([#129](https://github.com/faresalawneh/LLM-Graduation-Project/issues/129)).

O4 asks whether a benchmark result can be trusted after a serving or telemetry interruption. It follows the
project paper *Fail-Closed Benchmarking* ([literature review, reference 14](literature_review.md#references)),
Sec. IV. The early-warning objective it replaced is historical ([#104](https://github.com/faresalawneh/LLM-Graduation-Project/issues/104)).

## Checker

[`monitoring/scripts/o4_validity.py`](../monitoring/scripts/o4_validity.py) evaluates one run against four
invariants over the measurement window (first request start to last request end in the client records):

| Invariant | Passes when | Evidence |
|---|---|---|
| Process continuity | The vllm RestartCount increase R is 0. Container events are compared with R and a contradiction is recorded. | `docker inspect` before and after the run; `docker_events.jsonl` |
| Counter monotonicity | One process generation, with no decrease of the success counter inside it. Generations are split where `process_start_time_seconds` changes. | Server scrapes of `vllm:request_success_total` and `process_start_time_seconds` |
| Request conservation | \|Nc − Ns\| / Nc ≤ ε. Nc counts client records with no error that were not cancelled. Ns is generation-aware: the first generation counts from its first recorded scrape, every later generation from zero. | `profile_export.jsonl`; server scrapes |
| Telemetry completeness | Every required field has a sample in every full interval of the window; a trailing part shorter than one interval is not required (its length is reported). | Field telemetry samples |

| Verdict | When | Performance summary |
|---|---|---|
| VALID | All four pass | Shown |
| INVALID | Process continuity, counter monotonicity or request conservation fails | Withheld |
| SUSPECT | Only telemetry completeness fails | Withheld unless accepted with `--accept-suspect`; the acceptance is recorded |
| NOT_EVALUABLE | Nothing fails, but at least one check lacks its evidence | Withheld |

NOT_EVALUABLE is not in the paper, which has three verdicts. It is added so that missing evidence can never
produce VALID (#52: "never infer a pass from it").

The checker does not choose ε, the required fields or the interval: `check` requires all three. `tolerance` reports
the client/server mismatches of a set of runs so that ε can be derived from the clean controls; it does not pick a
value. The paper used ε = 0.1 % with exact agreement on its clean runs. Generations are delimited by process start
time. A run without that series is NOT_EVALUABLE on counter monotonicity unless the bundle sets
`"boundary": "decrease"`, and the report then says the generations were inferred from counter decreases.

```
python3 monitoring/scripts/o4_validity.py bundle RUN_DIR --out bundle.json     # fail_closed_run.py runs
python3 monitoring/scripts/o4_validity.py bundle-aiperf RUN_DIR --out bundle.json \
    --restart-before N --restart-after N --restart-source "FILE:LINE" --events EVENTS.jsonl   # paper runs
python3 monitoring/scripts/o4_validity.py tolerance clean1.json clean2.json clean3.json
python3 monitoring/scripts/o4_validity.py check bundle.json --epsilon E --interval S --fields F1 F2 ...
```

`check` exits 0 for VALID, 1 for any other verdict and 2 if the input is unusable. It never overwrites an output file.

## Paper runs available

From the archive inventory in [#118](https://github.com/faresalawneh/LLM-Graduation-Project/issues/118). The archive
is described in [Paper evidence](PAPER_EVIDENCE.md).

| Condition | Runs | Evidence for the four checks |
|---|---|---|
| Clean control | 3 | Complete |
| F1 engine kill, supervised | 4 | Complete except request conservation: the client records hold 9,400 of 9,483 requests |
| F2a exporter pause | 2 | Complete; the archive records the pause at 450 s, the paper's Table I says 400 s |
| F1 restart disabled | 1 | Incomplete: no Docker events, no RestartCount after the run, no MLflow run |

## Results

Ten runs of session C, 2026-08-13 (run folders `burst_2026-08-13_HHMM` in the archive's `artifacts/`). Each run's full
report is linked from its ID; the tolerance over the clean controls is in [`tolerance.json`](evidence/o4/tolerance.json).
Checker with full intervals only (#125); telemetry from the harness collector `gpu_telemetry.jsonl` (the bundles of #124,
not rebuilt). Settings: `--epsilon 0.001 --interval 5` and the paper's 10 GPU fields (see Settings), fixed before any of
these verdicts was computed. "Telemetry" gives the empty full intervals and the partial tail left out (`partial_tail_s`).

| Run | Paper ID | Condition | Process | Counter | Conservation | Telemetry | Verdict | Summary |
|---|---|---|---|---|---|---|---|---|
| [0011](evidence/o4/v3/burst_2026-08-13_0011.json) | C-1 | F1 kill @400 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 61.4 s | FAIL: +0.381 % (Ns 8,697, Nc 8,664) | PASS: 10 of 10 fields, 0 of 167 empty; tail 4.152 s | INVALID | withheld |
| [0042](evidence/o4/v3/burst_2026-08-13_0042.json) | C-2 | clean | PASS: 1 → 1, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | PASS: 10 of 10, 0 of 167 empty; tail 2.555 s | VALID | shown |
| [0058](evidence/o4/v3/burst_2026-08-13_0058.json) | C-3 | F1 kill @200 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 63.1 s | FAIL: +0.875 % (Ns 8,761, Nc 8,685) | PASS: 10 of 10, 0 of 165 empty; tail 4.631 s | INVALID | withheld |
| [0128](evidence/o4/v3/burst_2026-08-13_0128.json) | C-4 | clean | PASS: 2 → 2, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | PASS: 10 of 10, 0 of 166 empty; tail 4.168 s | VALID | shown |
| [0145](evidence/o4/v3/burst_2026-08-13_0145.json) | C-5 | F1 kill @600 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 60.1 s | FAIL: +0.931 % (Ns 8,784, Nc 8,703) | PASS: 10 of 10, 0 of 165 empty; tail 2.242 s | INVALID | withheld |
| [0215](evidence/o4/v3/burst_2026-08-13_0215.json) | C-6 | F2a exporter pause | PASS: 3 → 3, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: all 10 fields 10 of 166 empty; tail 2.686 s | SUSPECT | withheld |
| [0231](evidence/o4/v3/burst_2026-08-13_0231.json) | C-7 | clean | PASS: 3 → 3, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | PASS: 10 of 10, 0 of 166 empty; tail 1.735 s | VALID | shown |
| [0247](evidence/o4/v3/burst_2026-08-13_0247.json) | C-8 | F1 kill @400 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 60.4 s | FAIL: +0.938 % (Ns 8,716, Nc 8,635) | PASS: 10 of 10, 0 of 165 empty; tail 0.551 s | INVALID | withheld |
| [0317](evidence/o4/v3/burst_2026-08-13_0317.json) | C-9 | F2a exporter pause | PASS: 4 → 4, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: all 10 fields 10 of 166 empty; tail 2.073 s | SUSPECT | withheld |
| [1540](evidence/o4/v3/burst_2026-08-13_1540.json) | step 10 | F1 kill @400 s, restart disabled | NOT_EVALUABLE: no RestartCount after the run | PASS: 1 generation | FAIL: −8.433 % (Ns 3,203, Nc 3,498) | FAIL: 4 fields 73 of 73 empty (`DCGM_FI_DEV_POWER_USAGE`, 3 NVML); 6 of 10 complete; tail 0.571 s | INVALID | withheld |

In the published copies of the three VALID reports (0042, 0128, 0231) the home directory in AIPerf's recorded command
line is replaced with `<home>` ([`PATH_REPLACED.txt`](evidence/PATH_REPLACED.txt)); nothing else differs from the
checker's output.

### Against the paper's Table IV

| Condition | Runs | Verdicts here | Paper's Table IV | Agree |
|---|---|---|---|---|
| Clean control | C-2, C-4, C-7 | VALID 3/3 | Valid 3/3 | 3 of 3 |
| F1 supervised | C-1, C-3, C-5, C-8 | INVALID 4/4 | Invalid 4/4 | 4 of 4 |
| F2a exporter pause | C-6, C-9 | SUSPECT 2/2 | Suspect 2/2 | 2 of 2 |
| F1 restart disabled | step 10 | INVALID 1/1 | Invalid 1/1 | 1 of 1 |

Verdicts agree on 10 of 10 runs. Differences at the level of single checks, not tuned away:

- **F1 runs: process continuity NOT_EVALUABLE, the paper flags it.** Each F1 run's `runner.log` has the RestartCount
  before the run (line 5) but no crash-check line: the run ended with rc=255 before the check. The `die` and `start`
  events are in `protocol/docker_events.jsonl`, but the checker decides on R alone. The next step's baseline is one
  higher each time; it was not used because it also covers the cooldown between runs. The verdict is INVALID through
  counter monotonicity and request conservation.
- **Step 10: telemetry completeness FAIL, the paper has it Valid.** Its collector recorded no
  `DCGM_FI_DEV_POWER_USAGE` and none of the 3 NVML fields in any sample (73 of 73 full intervals empty). The verdict
  is INVALID through request conservation either way.
- **F2a: the pause is visible.** C-6 and C-9 miss all 10 GPU fields in 10 consecutive full intervals starting 5 to 7 s
  after the recorded pause epoch.
- **F1 runs: mismatch values differ from the paper's Table III.** Ns here is 8,697 / 8,761 / 8,784 / 8,716; the
  paper reports 8,689 / 8,756 / 8,773 / 8,706 (+5 to +11 here). Nc matches (8,664 / 8,685 / 8,703 / 8,635). The
  cause is not determined; the server file continues 569 to 712 s after the client window in these runs.

With ε = 0.0 (the clean maximum from `tolerance.json`) instead of 0.001, no verdict changes.

### Settings

| Setting | Value | Derivation |
|---|---|---|
| Telemetry source | `gpu_telemetry.jsonl` | Written by the harness collector `gpu_scrape_thread` (`monitoring/scripts/aiperf_trace_replay.py:143-162` in the archive, at `c62ab06` for C-1 to C-9 and `7f54ec6` for step 10, identical there). Present in all 10 runs (183 to 365 lines). A field is present in a sample when it has a non-null value; the collector omits a query that returns nothing (`:153-157`). |
| Interval | 5 s | Configured collection period: `GPU_SCRAPE_INTERVAL = float(os.getenv("GPU_SCRAPE_INTERVAL", "5"))`, `aiperf_trace_replay.py:75`; no override in the archive's repository; every run's `run_manifest.json` records `gpu_scrape_interval: 5.0`. |
| Fields | 10 | The 7 `DCGM_FI_DEV_*` and 3 `NVML_DEV_*` entries of `GPU_QUERIES`, `aiperf_trace_replay.py:61-70` (list at `:60-74`): SM_CLOCK, FB_USED, GPU_TEMP, POWER_USAGE, MEM_CLOCK, FB_FREE, FB_TOTAL; PROC_COUNT, PROC_FB_USED, CLOCK_THROTTLE_REASONS. The 3 vLLM gauges (`:71-73`) are not telemetry in the paper's sense: its telemetry stream is "GPU telemetry from an NVML-based exporter" (Sec. III-A), "a telemetry check is blind to F1, because telemetry can flow uninterrupted throughout a restart" (Sec. III-B), and its F1 example reports "10 of 10 fields in every sample" (Sec. IV-B). |
| ε | 0.001 (0.1 %) | The paper's value (Sec. IV-B, VI-E), approved in [#129](https://github.com/faresalawneh/LLM-Graduation-Project/issues/129). Max \|mismatch\| over the three clean controls: 0.0 ([`tolerance.json`](evidence/o4/tolerance.json)). |
| Telemetry rule | full intervals only | The checker of #125 requires a sample in every full 5 s interval of the window and reports the shorter tail as `partial_tail_s`; the paper requires "a sample in every scrape interval" (Sec. IV). |
| RestartCount | clean and F2a only | Before: `protocol/runner.log:5` ("restart baseline for this run"). After: the crash-check line ("no restarts during run (count=N, oom=false)") at `runner.log` line 399 (0042), 414 (0128), 425 (0215), 358 (0231), 458 (0317). Not found for the F1 runs and step 10, so not passed. |
| Container events | all runs except step 10 | `protocol/docker_events.jsonl`: 2 events (`die`, `start`) in each F1 run, empty in clean and F2a runs; no file for step 10. |

Scrape order: in AIPerf 0.11.0's `server_metrics_export.jsonl` a line's `timestamp_ns` can be up to 2.08 s earlier
than the previous line's, while the success counter rises in file order. Ordered by `timestamp_ns`, the clean runs
show 110 to 122 false counter decreases; in file order 0, and each F1 run shows exactly 1. `bundle-aiperf` therefore
keeps the file order (each scrape's time is the running maximum of `timestamp_ns`) and records the number of lines
moved and the largest step back in the bundle.

## Gaps

- **Paper runs: RestartCount after the run is missing for 5 of 10 runs.** The four F1 runs and step 10 have no
  crash-check line, so process continuity is NOT_EVALUABLE for them (see Results). `run_experiment.sh` in the
  archive falls back to 0 if `docker inspect` fails (`|| echo 0`); the recorded values cannot show whether that happened.
- **Telemetry: brief GPU events in the partial tail may go unobserved.** The tail of the window shorter than 5 s
  (0.551 to 4.631 s in these runs, given per run in Results and as `partial_tail_s` in each verdict file) is not
  checked for GPU telemetry, so a short GPU event inside it can be missed. Requests are not excluded: request
  conservation counts every completed client request, including those that end in the tail. The final report must state this ([#129](https://github.com/faresalawneh/LLM-Graduation-Project/issues/129)).
- **Telemetry: the full-interval rule was set after results were seen.** The checker of #120 divided the window into
  `ceil(window / interval)` intervals and required a sample in each, including a final part shorter than one interval.
  #125 counts full intervals only and reports the tail's length. The defect was found by reading the C-2 and C-7
  verdicts of #124; the rule rests on the paper's definition ("a sample in every scrape interval"), not on those
  outcomes. Approved in [#129](https://github.com/faresalawneh/LLM-Graduation-Project/issues/129).
- **Paper runs: generations from counter decreases.** The archive's `server_metrics_export.jsonl` has no process
  start-time series (#118), so `bundle-aiperf` splits generations on counter decreases and records why. AIPerf skips
  scrapes identical to the previous one, so a time gap between lines is not by itself a lost scrape.
- **Ns differs from the paper's Table III by +5 to +11 on the F1 runs.** Cause not determined.
- **Ns is a lower bound.** Completions after a generation's last scrape are not seen.
- **Step 10 used another harness build (`7f54ec6`); its collector recorded 6 of the 10 GPU fields** (no
  `DCGM_FI_DEV_POWER_USAGE`, no NVML fields).
- **Current-harness runs not read yet.** The adapter's parsing of `gpu_telemetry_fields.jsonl` follows the writer in
  `aiperf_trace_replay.py`; no real fail-closed run of the current harness has been read yet.

## Superseded: 13 fields, partial final interval required (#124)

Same bundles and interval; the checker before #125 also required a sample in the final partial interval, and the
required fields were all 13 entries of `GPU_QUERIES` (`aiperf_trace_replay.py:60-74`), including the 3 vLLM gauges.
Verdicts agreed with Table IV on 8 of 10: C-2 and C-7 were SUSPECT on the final interval only.

| Run | Paper ID | Condition | Process | Counter | Conservation | Telemetry | Verdict | Summary |
|---|---|---|---|---|---|---|---|---|
| [0011](evidence/o4/harness/burst_2026-08-13_0011.json) | C-1 | F1 kill @400 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 61.4 s | FAIL: +0.381 % (Ns 8,697, Nc 8,664) | FAIL: 3 vLLM fields 12 of 168 empty; 10 GPU fields complete | INVALID | withheld |
| [0042](evidence/o4/harness/burst_2026-08-13_0042.json) | C-2 | clean | PASS: 1 → 1, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: all 13 fields 1 of 168 empty (the final interval) | SUSPECT | withheld |
| [0058](evidence/o4/harness/burst_2026-08-13_0058.json) | C-3 | F1 kill @200 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 63.1 s | FAIL: +0.875 % (Ns 8,761, Nc 8,685) | FAIL: 3 vLLM fields 11 of 166 empty; 10 GPU fields complete | INVALID | withheld |
| [0128](evidence/o4/harness/burst_2026-08-13_0128.json) | C-4 | clean | PASS: 2 → 2, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | PASS: 13 of 13 fields, 167 intervals | VALID | shown |
| [0145](evidence/o4/harness/burst_2026-08-13_0145.json) | C-5 | F1 kill @600 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 60.1 s | FAIL: +0.931 % (Ns 8,784, Nc 8,703) | FAIL: 3 vLLM fields 9 of 166 empty; 10 GPU fields complete | INVALID | withheld |
| [0215](evidence/o4/harness/burst_2026-08-13_0215.json) | C-6 | F2a exporter pause | PASS: 3 → 3, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: 10 GPU fields 11 of 167 empty; 3 vLLM fields 1 | SUSPECT | withheld |
| [0231](evidence/o4/harness/burst_2026-08-13_0231.json) | C-7 | clean | PASS: 3 → 3, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: all 13 fields 1 of 167 empty (the final interval) | SUSPECT | withheld |
| [0247](evidence/o4/harness/burst_2026-08-13_0247.json) | C-8 | F1 kill @400 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 60.4 s | FAIL: +0.938 % (Ns 8,716, Nc 8,635) | FAIL: 3 vLLM fields 12 of 166 empty; 10 GPU fields 1 (the final interval) | INVALID | withheld |
| [0317](evidence/o4/harness/burst_2026-08-13_0317.json) | C-9 | F2a exporter pause | PASS: 4 → 4, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: 10 GPU fields 11 of 167 empty; 3 vLLM fields 1 | SUSPECT | withheld |
| [1540](evidence/o4/harness/burst_2026-08-13_1540.json) | step 10 | F1 kill @400 s, restart disabled | NOT_EVALUABLE: no RestartCount after the run | PASS: 1 generation | FAIL: −8.433 % (Ns 3,203, Nc 3,498) | FAIL: 4 fields 74 of 74 empty (`DCGM_FI_DEV_POWER_USAGE`, 3 NVML); 3 vLLM fields 2; 6 GPU fields 1 | INVALID | withheld |

| Condition | Runs | Verdicts here | Paper's Table IV | Agree |
|---|---|---|---|---|
| Clean control | C-2, C-4, C-7 | VALID 1 (C-4), SUSPECT 2 (C-2, C-7) | Valid 3/3 | 1 of 3 |
| F1 supervised | C-1, C-3, C-5, C-8 | INVALID 4/4 | Invalid 4/4 | 4 of 4 |
| F2a exporter pause | C-6, C-9 | SUSPECT 2/2 | Suspect 2/2 | 2 of 2 |
| F1 restart disabled | step 10 | INVALID 1/1 | Invalid 1/1 | 1 of 1 |

## Withdrawn: first evaluation

Kept as a negative result (#122). Telemetry came from AIPerf's own GPU export (`gpu_telemetry_export.jsonl`, 5 fields)
with the interval set to its median sample spacing, 0.3336 s, over the 3 clean runs. That derivation is withdrawn: an
interval equal to the median spacing makes empty intervals near-certain by construction (the clean runs had gaps of
up to 6.4 s in that file), and the paper's telemetry source is the harness collector, not this export. Settings were
`--epsilon 0.001 --interval 0.3336 --fields gpu_memory_used gpu_power_usage gpu_temperature gpu_utilization mem_utilization`.

| Run | Paper ID | Condition | Process | Counter | Conservation | Telemetry | Verdict | Summary |
|---|---|---|---|---|---|---|---|---|
| [0011](evidence/o4/burst_2026-08-13_0011.json) | C-1 | F1 kill @400 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 61.4 s | FAIL: +0.381 % (Ns 8,697, Nc 8,664) | FAIL: 122 of 2,516 empty | INVALID | withheld |
| [0042](evidence/o4/burst_2026-08-13_0042.json) | C-2 | clean | PASS: 1 → 1, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: 98 of 2,511 empty | SUSPECT | withheld |
| [0058](evidence/o4/burst_2026-08-13_0058.json) | C-3 | F1 kill @200 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 63.1 s | FAIL: +0.875 % (Ns 8,761, Nc 8,685) | FAIL: 150 of 2,487 empty | INVALID | withheld |
| [0128](evidence/o4/burst_2026-08-13_0128.json) | C-4 | clean | PASS: 2 → 2, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: 91 of 2,501 empty | SUSPECT | withheld |
| [0145](evidence/o4/burst_2026-08-13_0145.json) | C-5 | F1 kill @600 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 60.1 s | FAIL: +0.931 % (Ns 8,784, Nc 8,703) | FAIL: 149 of 2,480 empty | INVALID | withheld |
| [0215](evidence/o4/burst_2026-08-13_0215.json) | C-6 | F2a exporter pause | PASS: 3 → 3, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: 339 of 2,497 empty | SUSPECT | withheld |
| [0231](evidence/o4/burst_2026-08-13_0231.json) | C-7 | clean | PASS: 3 → 3, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: 116 of 2,494 empty | SUSPECT | withheld |
| [0247](evidence/o4/burst_2026-08-13_0247.json) | C-8 | F1 kill @400 s | NOT_EVALUABLE: no RestartCount after the run | FAIL: 2 generations, max scrape gap 60.4 s | FAIL: +0.938 % (Ns 8,716, Nc 8,635) | FAIL: 140 of 2,475 empty | INVALID | withheld |
| [0317](evidence/o4/burst_2026-08-13_0317.json) | C-9 | F2a exporter pause | PASS: 4 → 4, 0 stop events | PASS: 1 generation | PASS: 0.000 % (9,483 = 9,483) | FAIL: 351 of 2,495 empty | SUSPECT | withheld |
| [1540](evidence/o4/burst_2026-08-13_1540.json) | step 10 | F1 kill @400 s, restart disabled | NOT_EVALUABLE: no RestartCount after the run | PASS: 1 generation | FAIL: −8.433 % (Ns 3,203, Nc 3,498) | FAIL: 3 fields 1,096 of 1,096 empty, 2 fields 373 | INVALID | withheld |

| Condition | Runs | Verdicts here | Paper's Table IV | Agree |
|---|---|---|---|---|
| Clean control | C-2, C-4, C-7 | SUSPECT 3/3 | Valid 3/3 | no |
| F1 supervised | C-1, C-3, C-5, C-8 | INVALID 4/4 | Invalid 4/4 | yes |
| F2a exporter pause | C-6, C-9 | SUSPECT 2/2 | Suspect 2/2 | yes |
| F1 restart disabled | step 10 | INVALID 1/1 | Invalid 1/1 | yes |

Verdicts agreed on 7 of 10; the 3 clean controls were SUSPECT on telemetry completeness.
