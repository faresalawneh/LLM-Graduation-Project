# Fail-closed experiment tooling (opt-in)

Tooling for the FLLM 2026 fail-closed benchmarking protocol. It was taken
selectively from `waqfi_experiments` (tag `archive/waqfi-experiments-fllm`,
`166d3bc`). None of it runs unless it is called explicitly. Smoke, steady,
burst, dev and demo runs behave as before.

| Piece | Switch | Default |
|---|---|---|
| `scripts/fail_closed_run.py` (protocol step) | run it | not called by anything |
| Extra NVML fields in the exporter | `NVML_EXPORTER_EXTRA_FIELDS=1` at stack start | `0` |
| Field telemetry `gpu_telemetry_fields.jsonl` | `GPU_SCRAPE_PROFILE=fail-closed` | unset |
| MLflow experiment metadata | `mlflow_log_run.py --experiment-metadata` | off |
| Aggregate recovery | `scripts/recover_aggregates.py RUN_DIR` | not called by normal runs |

## Running one step

The dev stack must already be up. To record the three extra NVML fields, start
it with `NVML_EXPORTER_EXTRA_FIELDS=1 ./stack_up.sh`; the wrapper only records
whether they were on. Then, from the repository root, with the AIPerf venv's
python (it has mlflow):

```
python3 monitoring/scripts/fail_closed_run.py plan
python3 monitoring/scripts/fail_closed_run.py run 3 --cohort C \
    --max-concurrency N --mlflow-experiment NAME
python3 monitoring/scripts/fail_closed_run.py restore   # after a crash of the wrapper
```

The wrapper refuses to run if:

- the stack is not the version-locked dev stack;
- `:8000` does not answer;
- the exporter is paused;
- vllm's restart policy is not `unless-stopped`;
- an earlier restore is pending;
- AIPerf processes are still running.

It never starts the stack itself. It runs `run_experiment.sh burst --no-mlflow`
unchanged and injects the planned fault. It cleans up even after an error or ^C,
and logs the run to MLflow exactly once.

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
  records all 13 plus exporter `up`.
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
- **No bound on a hung run.** main's stall guard arms only after AIPerf's
  completion notice. If AIPerf hangs after a kill before that point, the wrapper
  waits; ^C still cleans up.
- **The fault offset's start point.** The offset counts from when the run's
  artifact directory appears, as on the branch. That is shortly before AIPerf's
  first request.
- **Recovered aggregates are not fully validated.** On one real run (72
  records), recovered values matched AIPerf's own summary for every statistic
  that is written. These metrics did not reproduce and are not written:
  - `inter_chunk_latency`
  - `benchmark_duration`
  - `request_throughput`

  Recovered values are logged under `recovered.*` with
  `aggregates_validated=false`.
- **The MLflow duplicate-run check is untested against real mlflow.**
  `search_runs(experiment_names=..., filter_string=..., output_format="list")`
  was tested only against a stand-in. mlflow 3.14.0, pinned in
  `requirements-experiments.txt`, is not installed here.
- **The demo exporter image predates the extra fields.** The demo pulls a
  published image, which does not have them until it is rebuilt.
- **Not checked here:** the four-invariant validity checker, generation-aware
  counting, request reconciliation, verdicts and report suppression. That is
  separate work.
