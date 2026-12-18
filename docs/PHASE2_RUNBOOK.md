# Phase 2 runbook

How to run the Phase 2 evidence runs on the `gp2-demo` tag, so they can start the day the tag exists.
Phase 1 and the O4 calibration run were advisory ([load tests](load_test_results.md)); Phase 2 gives the final
numbers for O2 to O5 ([#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52), [#34](https://github.com/faresalawneh/LLM-Graduation-Project/issues/34)).
Every command below comes from the files it links; nothing here changes code.

## Preconditions

| Item | State on 2026-12-18 | Source |
|---|---|---|
| `gp2-demo` tag and release with the image digests | Not created yet | [#33](https://github.com/faresalawneh/LLM-Graduation-Project/issues/33), [Reproducing the demo](../README.md#reproducing-the-demo) |
| O4 rule for the measured runs | Open: option 1, 2 or 3 after the calibration result. Any change must be merged before the tag and disclosed as post-calibration. | [#104](https://github.com/faresalawneh/LLM-Graduation-Project/issues/104) |
| Number of measured runs | Steady: 3 (O5 compares three steady runs). Burst: not set in #52; Phase 1 and the calibration each ran one. | [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52), [load tests](load_test_results.md) |
| Machine | The RTX 5060 laptop under WSL2, as for Phase 1 | [Hardware and environment requirements](../README.md#hardware-and-environment-requirements) |

## 1. Clock procedure (before any GPU run)

AIPerf paces and times requests with `CLOCK_MONOTONIC`, which ran up to 6.46 % fast on this laptop
([Clock procedure](load_test_results.md)). The limit is 0.5 %.

1. Record the Windows time settings first, so the revert restores this machine's own state:
   `powershell.exe -NoProfile -File "$(wslpath -w tools/windows_time_state.ps1)"`.
2. Sync Windows time (UAC prompt): `tools/run_elevated.sh tools/windows_time_fix.ps1`, then read its log, because it
   can exit 0 without a real resync ([tools/README.md](../tools/README.md)).
3. Stop WSL's time service: `sudo systemctl stop systemd-timesyncd`.
4. Measure until it passes: `python3 monitoring/scripts/clock_check.py` (exit 0 = pass, 3 = over the limit,
   2 = not evaluable). On 2026-12-11 it took more than 14 minutes to pass.
5. After the last run: restore the settings recorded in step 1 (pick the revert script that matches them, see
   [tools/README.md](../tools/README.md)) and `sudo systemctl start systemd-timesyncd`.

During every run `run_experiment.sh` samples the clock every 60 s and marks the run invalid if a sample is over the
limit ([monitoring/run_experiment.sh](../monitoring/run_experiment.sh)).

## 2. Demo stack

Follow [Reproducing the demo](../README.md#reproducing-the-demo): check out `gp2-demo`, set `DEMO_IMAGE_TAG` to
`git rev-parse gp2-demo`, bring any dev stack down, then `STACK_ENV=demo ./stack_up.sh`. Runs log to the MLflow
experiment `inferscope-gp2-demo` ([Dev and demo environments](../README.md#dev-and-demo-environments)).

Before starting the demo stack, with no stack running, `python3 monitoring/scripts/start_run.py --preflight` still
checks the clock, the vLLM image digest, the model snapshot and weights, the client tokenizer and stopped
containers. Its dev-only checks (local override, running dev stack) do not apply to the demo.

## 3. Measured runs

The demo path has no preflight gate and does not set the client lock that `start_run.py` sets for dev runs
([start_run.py](../monitoring/scripts/start_run.py)). Set it on the command line, so AIPerf loads the tokenizer at
the pinned revision without contacting the Hub:

```bash
cd monitoring
export STACK_ENV=demo HF_HUB_OFFLINE=1 TOKENIZER_REVISION=989aa7980e4cf806f80c7fef2b1adb7bc71aa306
./run_experiment.sh steady    # three times: O3, O5, O4 false alarms, O2
./run_experiment.sh burst     # O4 lead time; MAX_CONCURRENCY 256 is the burst default
```

`HF_HUB_OFFLINE=1` needs the tokenizer files at that revision in the host Hugging Face cache; on a new machine,
run once without it. The burst uses 256 and steady 20 unless overridden
([run_local_replay.sh](../monitoring/scripts/run_local_replay.sh)); do not override them for measured runs.

## 4. Validity of each run

A run counts only if all of these hold (the Phase 1 rules, [load tests](load_test_results.md)):

- exit 0; no vLLM restart and no out-of-memory during the run;
- clock skew at most 0.5 % in every sample;
- 0 reader errors and 0 request errors; the record count equals the trace (72 steady, 9,483 burst);
- every prompt vLLM received matches the trace;
- model and tokenizer revision `989aa79…` on server and client; no Hugging Face Hub request in the run log or
  `aiperf.log`. The demo vLLM server is not offline (see Known gaps), so Hub requests for the pinned revision in
  its log do not invalidate a run; a different revision does;
- the MLflow run is complete, with the O2 result (steady) and the O4 result (steady and burst).

A run that fails one check is recorded as invalid and not retried silently; the reason goes into the run's MLflow tags.

## 5. Evidence

Capture the dashboards and the MLflow page per run with `tools/capture_run.py` and keep the run files with
`tools/keep_evidence.sh` ([tools/README.md](../tools/README.md)). Publish them as for Phase 1: small files under
`docs/evidence/`, raw archives as release assets, both indexed in [EVIDENCE.md](EVIDENCE.md). Prometheus keeps
15 days of data, so capture the dashboards before then.

## Known gaps

- The demo path has no automatic preflight and no client lock; section 3 sets the lock by hand.
- The vLLM server in the demo stack is not offline: the compose pins the revision, and `stack_up.sh` warns that
  `HF_HUB_OFFLINE` is off without the dev-only local override ([monitoring/stack_up.sh](../monitoring/stack_up.sh)).
- The number of measured burst runs is not set (see Preconditions).
