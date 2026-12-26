# Fail-closed experiment tooling (opt-in)

Tooling for the FLLM 2026 fail-closed benchmarking protocol. It was taken
selectively from `waqfi_experiments` (tag `archive/waqfi-experiments-fllm`,
`166d3bc`). None of it runs unless it is called explicitly. Smoke, steady,
burst, dev and demo runs behave as before.

| Piece | Switch | Default |
|---|---|---|
| `scripts/fail_closed_run.py` (protocol step) | run it | not called by anything |
| Extra NVML fields in the exporter | `./stack_up.sh --experiment-fields` (dev only) | `0` |
| Field telemetry `gpu_telemetry_fields.jsonl` | protocol runner only | unset |
| MLflow experiment metadata | `mlflow_log_run.py --experiment-metadata` | off |
| Aggregate recovery | `scripts/recover_aggregates.py RUN_DIR` | not called by normal runs |

## O4 benchmark validity

The objective follows [the project paper, reference 14](../docs/literature_review.md#references).
The [checker](../docs/O4_VALIDITY.md) (`scripts/o4_validity.py`) is implemented. Its results on the ten archived paper
runs were accepted as retrospective evidence in [#129](https://github.com/faresalawneh/LLM-Graduation-Project/issues/129).
It has not yet judged a new fault-injection run of this system.
A completed replay or a confirmed injection alone cannot determine validity.

For each dev replay, compare the checker output with independently recorded Docker events,
restart counts, server scrapes and client records. Check process continuity, cumulative counters
within each process generation, request conservation and completeness of required telemetry.
Count server completions separately per generation before summing them. The approved
relative client/server mismatch (ε) is 0.1 %, the paper's value
([#129](https://github.com/faresalawneh/LLM-Graduation-Project/issues/129)). The three clean paper runs showed no
mismatch. No clean control of this build has been used to check it.

| Evidence | Expected verdict |
|---|---|
| Clean control satisfying all four checks | Valid |
| Confirmed restart, multiple generations or request mismatch above the approved tolerance | Invalid. Withhold the performance summary. |
| Incomplete telemetry with no evidence of an invalidating serving fault | Suspect |

Record missing inputs explicitly. If the evidence cannot establish a verdict, report the gap.
Keep the raw evidence for each run, including failed attempts. Report verdicts by condition and
verify whether every Invalid summary was withheld. The checker withholds
the summary in its own report; MLflow logging does not call it and does not enforce this.

## Running one step

The dev stack must already be up. To record the three extra NVML fields, start
it with `INFERSCOPE_COMPOSE_OVERRIDE=... ./stack_up.sh --experiment-fields`
using the existing dev version lock. This rebuilds the dev exporter. The runner
records the requested setting. Check actual field availability in the samples. Then, from the repository root, with the AIPerf venv's
python (it has mlflow):

```
python3 monitoring/scripts/fail_closed_run.py plan
python3 monitoring/scripts/fail_closed_run.py run 3 --cohort C \
    --max-concurrency N --run-timeout SECONDS --mlflow-experiment NAME
python3 monitoring/scripts/fail_closed_run.py restore   # after a crash of the wrapper
```

The wrapper refuses to run if:

- the stack is not the version-locked dev stack;
- `:8000` does not answer;
- the exporter is paused;
- vllm's restart policy is not `unless-stopped`;
- an earlier restore is pending;
- AIPerf processes are still running.

The runner checks both live Compose project labels. It refuses the demo MLflow
destination. Supply a finite positive replay timeout in seconds. No study timeout
is assumed. Replay output goes to `fail_closed_runner.log`. On Linux/WSL the
runner stops the replay process group on timeout or interruption. After any
abort, run `restore` and check its result before continuing. For an MLflow retry
the logger resumes a uniquely identified FAILED run and refuses duplicates.

Every attempt is kept in `artifacts/fail_closed/<cohort>/`, including refused
and failed ones. Each has an `outcome.json`, and `attempts.jsonl` lists them all.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | completed |
| 86 | the run finished but is invalid, as with `run_experiment.sh` |
| 1 | the step failed |
| 2 | refused |

A fault is `confirmed` only from container evidence, never from the plan:

- **F1 (vLLM kill):** a vllm `die` event after the attempt, plus a RestartCount
  increase. Under restart-disabled, it needs an exited container and no restart
  instead.
- **F2a (exporter pause):** the paused and unpaused states and events were
  observed, and the pause was held for the full time.

If evidence is missing, the result is `not_evaluable`, and the step fails.

How the evidence is captured:

- **Container events are followed live for the whole step.** The daemon replays
  past events only from a bounded buffer, and vllm's healthcheck adds events
  every 15 s. If the follower dies, a post-run replay is used instead and
  marked as such.
- **Clean and F2a runs also fail on a vllm RestartCount increase.** This check
  does not depend on events.
- **The run's settings are checked after it finishes.** The run fails unless
  the replay recorded `gpu_scrape_profile=fail-closed` and the requested
  concurrency.
- **Cleanup also runs on SIGTERM or SIGHUP.** It cannot run on SIGKILL. After
  one, run `restore`. The next step refuses to start until then.

## Decisions left to the team

Each of these is deliberately not set by the tooling.

- **F2a offset.** The paper's Table I says 400 s; the branch plan used 450 s.
  The plan leaves it `null`, so `--f2a-offset` is required.
- **Concurrency.** The paper (Sec. V) used 20; main's burst default is 256.
  `--max-concurrency` is required.
- **Restart-disabled run.** Table I has one run at 400 s. The branch plan has no
  step for it, so it is plan entry `f1-restart-disabled`, and its place in the
  sequence is open.
- **Cohort name and MLflow experiment name.** Both must be passed.
- **Telemetry field count.** The paper reports "10 of 10 fields". The branch
  collector queried 13 series: 10 GPU and 3 vLLM. That the paper's 10 are the
  10 GPU queries is an inference, not verified. `gpu_telemetry_fields.jsonl`
  records all 13 plus exporter `up`. It keeps Prometheus evaluation timestamps
  and raw request-success and process-start series from vLLM when exposed.
  Missing series and failed scrapes are recorded separately. Docker event and
  log windows use daemon time. Runs refuse to start without that clock.
  Unset `MLFLOW_RUN_ID` before logging an experiment.
- **Values with no recorded derivation, not carried over:**
  - cooldown between steps (20 min, 3 °C);
  - FB cluster boundary 6600 MiB;
  - run timeout 2400 s;
  - finalisation bound 900 s;
  - log tail length;
  - warm-up run.

## Known gaps

- **Pausing the exporter affects AIPerf's own telemetry.** AIPerf's own GPU
  telemetry (`gpu_telemetry_export.jsonl`) scrapes the same `:9400` exporter, so
  F2a also pauses it. The branch's F2 decision note did not list this.
- **The fault offset's start point.** The offset counts from when the run's
  artifact directory appears, as on the branch. That is shortly before AIPerf's
  first request.
- **Recovered aggregates are not fully validated.** On one real run (72
  records), recovered values matched AIPerf's own summary for every statistic
  that is written. These metrics did not reproduce and are not written:
  - `inter_chunk_latency`
  - `benchmark_duration`
  - `request_throughput`

  Additional native-only metrics, including request count, are listed in
  `metrics_not_recovered`. The comparison covers shared statistics only.
  Explicit errors and cancellations are excluded. Crash-run parity remains unverified.
  Recovered values are logged under `recovered.*` with
  `aggregates_validated=false`.
- **The MLflow duplicate-run check is untested against real mlflow.**
  `search_runs(experiment_names=..., filter_string=..., output_format="list")`
  was tested only against a stand-in. mlflow 3.14.0, pinned in
  `requirements-experiments.txt`, is not installed here.
- **The demo exporter image predates the extra fields.** The demo pulls a
  published image, which does not have them until it is rebuilt.
- **No verdict from the runner.** `fail_closed_run.py` only collects evidence. The
  four checks, generation-aware counting, the verdict and withholding the summary
  are in `scripts/o4_validity.py`, which has to be run separately
  ([commands](../docs/O4_VALIDITY.md#checker)).
