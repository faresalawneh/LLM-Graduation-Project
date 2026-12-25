# Phase 2 results

Runs of 2026-12-25 on the demo stack: O1 at 75 s spacing, 3 steady and 2 burst replays. All five replays were valid.
Requirement: [#34](https://github.com/faresalawneh/LLM-Graduation-Project/issues/34);
O1: [#115](https://github.com/faresalawneh/LLM-Graduation-Project/issues/115).
Objectives are defined in the [README](../README.md#measurable-objectives).

| Objective | Result |
|---|---|
| O1, request-to-dashboard delay | **MET** for the one offset tested: 10 of 10 matched, median 12.941 s, max 15.450 s, target 20 s |
| O2, telemetry coverage | **Pass** in all three steady runs: 8 of 8 required series |
| O3, steady-load latency | TTFT p95 519.56 ms, 454.09 ms and 513.60 ms, all below 1,000 ms |
| O5(a), reproducibility | **Met:** coefficient of variation of TTFT p95 over 3 steady runs 7.30 %, target at most 15 % |
| O5(b), restarts and out-of-memory | 0 in 5 runs |

## Method and versions

The runs follow the [Phase 2 runbook](PHASE2_RUNBOOK.md) and use commit `3012c64` instead of the `gp2-demo` tag, which did
not exist yet.

| Part | Value |
|---|---|
| Code | `3012c64f6f80ef5a6ab91c4bdc50a0eed6fa1f60` (verified on [#33](https://github.com/faresalawneh/LLM-Graduation-Project/issues/33)), clean clone, `git_dirty` false in every run |
| Hardware | RTX 5060 Laptop GPU (8 GB), WSL2 Ubuntu 24.04 |
| Stack | `STACK_ENV=demo`, compose project `inferscope-demo`; nvml-exporter image tag `3012c64…`; 3 of 3 Prometheus targets up; fault injection off |
| Server | vLLM `v0.9.2` @ `sha256:37cd5bd18d220a0f4c70401ce1d4a0cc588fbfe03cc210579428f2c47e6eac33`; one server start for O1, steady 1, steady 2 and both bursts, a second one for steady 3 |
| Model and tokenizer | Qwen2.5-1.5B-Instruct @ `989aa7980e4cf806f80c7fef2b1adb7bc71aa306` on server and client; client offline |
| Load generator | AIPerf 0.11.0 with the reader patch; concurrency 20 (steady), 256 (burst) |
| Tracking | MLflow experiment `inferscope-gp2-demo` |

- **Order:** O1, steady 1, steady 2, burst 1, burst 2; steady 3 after a stop and a new start of the stack.
- **Third steady run:** the session was planned with 2 steady runs. The third was added after their results were known, to
  evaluate O5(a) as the README defines it. The rule for O5(a) and for using the run was written down before it started
  ([rule](evidence/phase2/o5a_rule.txt)).
- **Clock:** Windows time synced and WSL's `systemd-timesyncd` stopped. The clock check passed right before each run
  ([log](evidence/phase2/clock_gate.log), [steady 3](evidence/phase2/clock_gate_steady3.log)) and sampled the clock during it.
- **O1 tool:** taken from this repository after `3012c64`. It only observes the running stack. One line of its page
  observer was fixed before the run ([details](evidence/o1_rerun/README.md#conditions)).

## Runs

| Run | MLflow ID | Benchmark window (UTC) | Requests / errors | TTFT p50 / p95 / p99 (ms) | Latency p95 (ms) | vLLM restarts | Max clock skew | Valid |
|---|---|---|---|---|---|---|---|---|
| Steady 1 | `335d50d7` | 09:46:36 to 10:01:26 | 72 / 0 | 250.84 / 519.56 / 562.80 | 11,343.33 | 0 | 0.0125 % | yes |
| Steady 2 | `324dfa20` | 10:02:39 to 10:17:24 | 72 / 0 | 191.81 / 454.09 / 496.12 | 11,215.06 | 0 | 0.0089 % | yes |
| Steady 3 | `3d8ef437` | 12:12:22 to 12:27:12 | 72 / 0 | 258.14 / 513.60 / 554.40 | 10,575.21 | 0 | 0.0055 % | yes |
| Burst 1 | `6228fe74` | 10:18:37 to 10:33:37 | 9,483 / 0 | 486.13 / 708.68 / 964.16 | 2,002.30 | 0 | 0.0064 % | yes |
| Burst 2 | `48effaed` | 10:34:52 to 10:49:52 | 9,483 / 0 | 486.09 / 721.68 / 954.67 | 1,990.53 | 0 | 0.0046 % | yes |

**Invalid runs:** none. No run was repeated or replaced.

**Validity.** Every condition of the [runbook, section 4](PHASE2_RUNBOOK.md#4-validity-of-each-run) was checked for each
run with [`validity.py`](evidence/phase2/tools/validity.py), written before the first replay. All passed in all five runs:
exit 0; no restart or out-of-memory kill; clock skew at most 0.5 % in every sample; 0 reader errors and 0 request errors;
record count equal to the trace; every prompt vLLM received matching the trace (72/72 and 9,483/9,483); the pinned revision
on server and client; no Hub request in the run log or `aiperf.log`; a complete MLflow run. The evidence for each check is in
the run's `validity.json`.

## O1: request-to-dashboard delay

| Measure | Matched | Median | Max |
|---|---|---|---|
| Dashboard (acceptance) | 10 of 10 | 12.941 s | 15.450 s |
| Grafana query | 10 of 10 | 2.104 s | 2.243 s |
| Prometheus counter (reference) | 10 of 10 | 1.063 s | 1.189 s |

The panel's step was 15 s. All requests completed 8.109 to 8.322 s after a 15 s mark, so the run tests one offset; another
start time can give other delays, and the [calculated range](../monitoring/O1_DELAY.md#known-limit-the-start-time-can-decide-the-result)
reaches above 20 s. Per-request values: [O1 evidence](evidence/o1_rerun/README.md).

## O2: telemetry coverage

The result is stored in each steady run's MLflow record (`o2_result`).

| Run | Result | Required series passing | Largest gap without a sample (limit 15 s) |
|---|---|---|---|
| Steady 1 | pass | 8 of 8 | 7.637 s |
| Steady 2 | pass | 8 of 8 | 5.002 s |
| Steady 3 | pass | 8 of 8 | 7.888 s |

The check counts a repeated value as a sample, so it cannot show gaps shorter than 5 minutes in the three OTel series
([limitation E1](load_test_results.md#caveats)).

## O3: steady-load latency

| | Steady 1 | Steady 2 | Steady 3 | Target |
|---|---|---|---|---|
| TTFT p95 (ms) | 519.56 | 454.09 | 513.60 | at most 1,000 |
| Request latency p95 (ms) | 11,343.33 | 11,215.06 | 10,575.21 | none set |

## O5: reproducibility

**(a)** Coefficient of variation of TTFT p95 over the 3 steady runs, sample standard deviation:

```text
mean  x̄ = (519.56 + 454.09 + 513.60) / 3                        = 495.75 ms
stdev s = sqrt( Σ (x_i − x̄)² / (n − 1) ),  n = 3                = 36.20 ms
CoV     = s / x̄ × 100                                           = 7.30 %
```

The target is at most 15 %, so O5(a) is **met**. (With the population standard deviation it would be 5.96 %.) Phase 1 runs
are not part of it.

**(b)** 0 vLLM restarts and 0 out-of-memory kills in the 5 runs.

## Burst runs side by side

| | Burst 1 | Burst 2 |
|---|---|---|
| Requests with TTFT over 1,000 ms | 72 of 9,483 (0.76 %) | 79 of 9,483 (0.83 %) |
| Largest TTFT (ms) | 1,810.57 | 1,804.21 |
| Most requests in flight | 59 | 59 |

At most 59 requests were in flight, so the cap of 256 did not limit the load.

## Limits

- O5(a) rests on 3 runs, a small sample. The third was made after the results of the first two were known and on a new
  server start.
- Commit `3012c64` is not yet tagged. The results belong to the `gp2-demo` tag only if the tag points to this commit.
- One laptop, one day.
- O1 tests one offset of the 15 s panel step.
- The demo vLLM server is not offline (`hf_hub_offline` is recorded as "unavailable"); its revision is pinned.
- The three OTel panels of burst 1 still show the last value of the steady run before it for the first minutes
  ([screenshot](evidence/phase2/burst1_6228fe74/grafana_vllm-serving.png)); see limitation E1 above.

## Evidence

- Small files and screenshots: [`docs/evidence/phase2/`](evidence/phase2/) and [`docs/evidence/o1_rerun/`](evidence/o1_rerun/).
  Computed values: [`results_summary.json`](evidence/phase2/results_summary.json).
- Raw archives: release [`evidence-2026-12-25`](https://github.com/faresalawneh/LLM-Graduation-Project/releases/tag/evidence-2026-12-25);
  sizes and checksums in the [evidence index](EVIDENCE.md#release-archives).
