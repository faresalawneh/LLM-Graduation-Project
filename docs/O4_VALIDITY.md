# O4: fail-closed benchmark validity

> **Status: checker built, evaluation pending.** The checker and its tests are in the repository. It has not yet
> been run on the paper's archived runs, so this page has no verdicts. The approach (evaluate O4 on the paper's
> existing runs, no new runs) is proposed in [#118](https://github.com/faresalawneh/LLM-Graduation-Project/issues/118)
> and awaits the team's agreement.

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
| Telemetry completeness | Every required field has a sample in every interval of the window. | Field telemetry samples |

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

Pending. Each row will give the run ID, the condition, the result of each check with its evidence, the verdict and
whether the summary was withheld.

| Run | Condition | Process | Counter | Conservation | Telemetry | Verdict | Summary |
|---|---|---|---|---|---|---|---|

## Gaps

- **Paper runs: restart evidence comes from outside AIPerf.** `bundle-aiperf` reads what AIPerf 0.11.0 writes
  (`profile_export.jsonl`, `server_metrics_export.jsonl`, `gpu_telemetry_export.jsonl`, the summary). The formats were
  read from the aiperf 0.11.0 package, not from an archived run. RestartCount values and container events must be
  passed in with their source; without them process continuity is NOT_EVALUABLE.
- **Paper runs: generations from counter decreases.** The archive's `server_metrics_export.jsonl` has no process
  start-time series (#118), so `bundle-aiperf` splits generations on counter decreases and records why. AIPerf skips
  scrapes identical to the previous one, so a time gap between lines is not by itself a lost scrape.
- **Paper runs: telemetry fields.** `bundle-aiperf` takes telemetry from AIPerf's own GPU export. During F2a that
  export pauses too ([fail-closed tooling, known gaps](../monitoring/FAIL_CLOSED_EXPERIMENTS.md#known-gaps)).
  Whether this is the paper's "10 of 10 fields" source is not verified.
- **ε, the required fields and the interval are open.** The paper reports "10 of 10 fields"; which fields those are is
  not verified ([fail-closed tooling, decisions](../monitoring/FAIL_CLOSED_EXPERIMENTS.md#decisions-left-to-the-team)).
- **Ns is a lower bound.** Completions after a generation's last scrape are not seen.
- **Tested on synthetic inputs and one real AIPerf file only.** The adapter's parsing of `gpu_telemetry_fields.jsonl`
  follows the writer in `aiperf_trace_replay.py`; no real fail-closed run of the current harness has been read yet.
