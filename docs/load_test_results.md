# Load test results (Phase 1)

> **Advisory results.** These are development runs on one laptop. They are a reference for later work,
> not the final evidence. Final evidence comes from Phase 2 runs on the `gp2-demo` tag.

Requirement: [#34](https://github.com/faresalawneh/LLM-Graduation-Project/issues/34) (nonfunctional tests).
Objectives O1 to O5 are defined in the [README](../README.md#measurable-objectives). This document reports
O3 and O5 and states the status of the others. Runs and environment come from
[#31](https://github.com/faresalawneh/LLM-Graduation-Project/issues/31#issuecomment-7244672636);
values are read from each run's AIPerf export and MLflow record (evidence folder `T5-31`).

## Environment

| Part | Value |
|---|---|
| Hardware | RTX 5060 Laptop GPU (8 GB), WSL2 Ubuntu 24.04 |
| Server | vLLM `v0.9.2` @ `sha256:37cd5bd1…eac33`, set locally (the repository pinned `v0.6.3` then and pins `v0.9.2` now); `VLLM_USE_V1=0`; `--dtype float16 --max-model-len 4096 --gpu-memory-utilization 0.85` |
| Model | Qwen2.5-1.5B-Instruct @ `989aa7980e4cf806f80c7fef2b1adb7bc71aa306`, offline on server and client |
| Load generator | AIPerf 0.11.0, `completions` endpoint, streaming, fixed schedule, `MAX_CONCURRENCY=20` |
| Monitoring | Prometheus `v3.16.0` (5 s scrape), Grafana `13.3.1`, OpenTelemetry Collector `0.116.1` |
| Tracking | MLflow 3.14.0, experiment `inferscope-gp2` |
| Code | Steady runs at `a393d07`; burst at `457fc13` (both on `feat/31-run-cli`) |

## Method

**Load.** Two windows of the BurstGPT trace are replayed with their original arrival times.

| Trace | Requests | First to last arrival | Source file SHA-256 |
|---|---|---|---|
| `steady_window.csv` | 72 | 884 s | `48684004833fefee4176fa3f7dcfc2e8b2cc7e6761540cda01d8a864f6ada85b` |
| `burst_window.csv` | 9,483 | 899 s | `13461a66a0346b6130f9a91c0f55de6e8c2079b793a4d35c9090622151c109c5` |

**Command**, from the repository root. It checks the setup first and asks for a typed `yes`:

```bash
python3 monitoring/scripts/start_run.py --type steady --runs 3
```

```bash
python3 monitoring/scripts/start_run.py --type burst
```

The version lock uses a local compose override that is not in the repository, so a clean clone cannot
reproduce it yet (see [Discussion #54](https://github.com/faresalawneh/LLM-Graduation-Project/discussions/54)).

**A run is valid** only if all of these hold: exit code 0; no vLLM restart and no out-of-memory kill;
server and client lock values match; no request to `huggingface.co`; every request has a record, with no
errors; every prompt vLLM received matches the trace conversation AIPerf recorded; the MLflow record is
complete. The burst also had to show the reader patch active, the stall guard not fired, and no dataset
reader error. Clock skew was disclosed and was not a validity condition.

### Clock procedure

AIPerf paces and times requests with the Linux monotonic clock. On the WSL laptop that clock ran fast against
the Windows host timer in some tests, so the burst was run with this procedure. The `.ps1` scripts named here
are the team member's local tools and are not in the repository.

1. Apply `windows_time_fix.ps1` in an elevated PowerShell. It starts the Windows Time service, sets
   `time.windows.com` and `ntp.ubuntu.com` as peers and forces a resync. Wait 120 s and confirm that the Windows
   offset is within ±0.1 s.
2. In WSL, stop time synchronisation: `sudo systemctl stop systemd-timesyncd`.
3. Measure `CLOCK_MONOTONIC` against the Windows performance counter with
   [clock_check.py](../monitoring/scripts/clock_check.py): `start_run.py` runs it in preflight, and every run
   samples it every 60 s. (The readings below were taken by hand with the local tools it replaces.)
4. Run the benchmark.
5. Revert both: apply `windows_time_revert.ps1` (elevated) and
   `sudo systemctl start systemd-timesyncd`.

**Limit:** 0.5 %. Over it, preflight blocks the run, and a run with any sample over it is logged as invalid.

**Burst, 2026-11-28 (`aa90eb4e`):** over 16 intervals of 60 s covering the benchmark, `CLOCK_MONOTONIC` differed
from the Windows timer by at most +0.044 % (mean +0.009 %). It was decided beforehand that the limit would not
block this run and that the difference would be reported.

**Earlier readings the same day that exceeded the limit** (about 60 to 150 s each):

| Time (UTC) | Condition | `CLOCK_MONOTONIC` against the Windows timer |
|---|---|---|
| 13:40 | Before any change | +6.46 % |
| 14:13 to 14:21 | After `wsl --shutdown` | +4.70 %, +4.71 %, +4.74 % |
| 14:47 to 14:55 | After step 1, with `systemd-timesyncd` still running | +1.82 %, +1.72 %, +0.86 % |

## Results

All four runs were valid: 0 errors, 0 vLLM restarts, no out-of-memory kill.

| Run | MLflow ID | Benchmark (UTC) | Requests / errors | TTFT p50 / p95 / p99 (ms) | Request latency p95 (ms) |
|---|---|---|---|---|---|
| Steady 1 | `c896d6bf` | 2026-11-27 21:37:56 to 21:52:45 | 72 / 0 | 230.40 / 500.99 / 580.34 | 10,806.99 |
| Steady 2 | `f5b63687` | 2026-11-27 21:53:12 to 22:08:00 | 72 / 0 | 235.17 / 480.44 / 523.74 | 11,365.10 |
| Steady 3 | `cd12498e` | 2026-11-27 22:08:26 to 22:23:15 | 72 / 0 | 230.54 / 453.14 / 508.35 | 11,489.92 |
| Burst | `aa90eb4e` | 2026-11-28 15:22:28 to 15:37:28 | 9,483 / 0 | 479.30 / 599.24 / 741.65 | 1,430.91 |

Prompts matched: 72/72 in each steady run and 9,483/9,483 in the burst.

## O3: steady-load latency

O3 covers TTFT p95 and request latency p95 for the 72-request steady window. Its target is TTFT p95
≤ 1,000 ms, confirmed by the team on [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52#issuecomment-7386519212). It sets no target for request latency.

| | Steady 1 | Steady 2 | Steady 3 |
|---|---|---|---|
| TTFT p95 (ms) | 500.99 | 480.44 | 453.14 |
| TTFT p95 compared with 1,000 ms (computed) | below | below | below |
| Request latency p95 (ms) | 10,806.99 | 11,365.10 | 11,489.92 |

## O5: reproducibility

**(a) Coefficient of variation of TTFT p95 over the 3 steady runs** (computed, sample standard deviation):

```text
mean  x̄ = (500.99 + 480.44 + 453.14) / 3                        = 478.19 ms
stdev s = sqrt( Σ (x_i − x̄)² / (n − 1) ),  n = 3                = 24.00 ms
CoV     = s / x̄ × 100                                           = 5.02 %
```

The target is CoV ≤ 15 %; the computed value is below it. (With the population standard deviation it
would be 4.10 %.) Three runs, run back to back on one day, is a small sample.

**(b) Runs with an unflagged vLLM restart or out-of-memory kill:** 0 of the 4 runs had either one.

## Burst concurrency calibration (advisory)

On [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52#issuecomment-7386519212) the burst's
concurrency is raised so that TTFT really passes the limit. One burst at `MAX_CONCURRENCY=256` was run on 2026-12-11
to fix the value, with the rule set before it: 256 is kept if any request has a TTFT over 1,000 ms. It is not evidence for
O4, and it is not comparable with the Phase 1 burst above, which ran at 20.

| Item | Value |
|---|---|
| MLflow ID | `4ea961a4` (code `cc0ff1c`), 15:05:07 to 15:20:06 UTC |
| Validity | 9,483 requests, 0 errors, 0 vLLM restarts, prompts match, largest clock skew 0.016 % |
| TTFT p50 / p95 / p99 / max | 487.77 / 705.75 / 952.19 / 1,775.90 ms |
| Requests over 1,000 ms | 67, in 9 short groups; the first 15 arrived 1 s after the start |
| Most requests in flight | 59, so the cap of 256 did not limit the load |
| Alert `VllmRequestsWaiting` | Did not fire. The queue was at least 1 in 15 of 900 samples (1 s), never more than 2 in a row; the rule needs 3 s |
| Largest queue | 15 (1 s scrape), 27 (AIPerf, 333 ms) |
| Largest KV-cache use | 21.9 % |

**Result:** the burst runs at 256 from now on (`start_run.py`, `run_local_replay.sh`). Steady and smoke runs stay at 20.
There is no lead time from this run, because the alert did not fire. An earlier start the same day failed before any
request was sent (a stopped Prometheus container could not be started again).

## O1, O2 and O4

| Objective | Status | Why |
|---|---|---|
| O1, event-to-panel delay | **Not measured** | No measurement was made in Phase 1 |
| O2, telemetry coverage | **Not evaluable as evidence yet** | The check script is merged ([#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52), [PR #73](https://github.com/faresalawneh/LLM-Graduation-Project/pull/73)), and a `steady` run now logs the result to its own MLflow run ([PR #75](https://github.com/faresalawneh/LLM-Graduation-Project/pull/75)). Run on Phase 1 afterwards (advisory, evidence `T5-31/o2_advisory_v2`), it found all 8 required series passing in each of the 3 steady runs: no gap over 15 s without a sample. That cannot show gaps shorter than 5 minutes in the 3 OTel series (see the last caveat) |
| O4, early warning | **Not measured yet** | The alert rule, the 1 s vLLM scrape and the lead-time script are merged ([PR #92](https://github.com/faresalawneh/LLM-Graduation-Project/pull/92)). The rule (`vllm:num_requests_waiting >= 1` for 3 s) must be pre-registered on [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52) before any measured run; the measured runs follow the `gp2-demo` tag. In the [calibration run](#burst-concurrency-calibration-advisory) TTFT passed 1,000 ms but the alert did not fire. Phase 1 gives no lead time: it ran without the alert, and TTFT never crossed 1,000 ms in the burst, so there is no crossing to measure lead time from: the 1-minute p95 from vLLM's histogram peaked at 690 ms, and the slowest of the 9,483 requests had a TTFT of 868 ms |

The p95 series used for O4 above is
`histogram_quantile(0.95, sum by (le) (rate(vllm:time_to_first_token_seconds_bucket[1m])))`, in 5 s steps.

## Why request latency is about 11 s in steady and 1.4 s in the burst

Mainly because the two traces ask for very different reply lengths.

**Requested output tokens in the trace files:**

| Trace | p50 | p90 | p95 | p99 | Mean | Requests above 100 tokens |
|---|---|---|---|---|---|---|
| Steady | 214 | 643 | 701.5 | 795.3 | 272.3 | 66.7 % |
| Burst | 7 | 14 | 21 | 104 | 13.0 | 1.4 % |

**Measured per request** (computed from `profile_export.jsonl`). Replies can end before the requested
length, so measured counts are a little lower:

| Run | Output tokens p95 | Median inter-token latency (ms) | Line fit: latency − TTFT against (tokens − 1): ms per token, R² | Median output tokens of requests at or above latency p95 |
|---|---|---|---|---|
| Steady 1 | 685.2 | 15.27 | 15.55, 0.997 | 756 (4 requests) |
| Steady 2 | 700.6 | 15.31 | 15.52, 0.998 | 776 (4 requests) |
| Steady 3 | 701.5 | 15.41 | 15.67, 0.999 | 776 (4 requests) |
| Burst | 21 | 24.72 | 32.28, 0.878 | 91 (475 requests) |

- In the steady runs, time after the first token follows the number of tokens almost exactly. The slowest
  requests are the longest replies, and about 96 to 97 % of their latency comes after the first token.
  About 700 tokens at about 15.5 ms each is about 10.9 s, close to the measured p95.
- The burst's latency is lower **because its replies are short, not because tokens were produced
  faster.** Per token the burst was slower: median 24.72 ms against about 15.3 ms, with a p95 of 70.15 ms
  against at most 16.92 ms.
- **Not explained:** why tokens were slower in the burst, and the rest of its latency spread (the line
  fits less well, R² 0.878).

### Do more running requests explain the slower tokens?

Tested with the saved data of the same four runs (`vllm:num_requests_running`, read by AIPerf about every
333 ms):

| Run | Running requests, mean | Running requests, max | Mean while at least one was running | Median inter-token latency (ms) |
|---|---|---|---|---|
| Steady 1 | 0.313 | 2 | 1.06 | 15.27 |
| Steady 2 | 0.314 | 2 | 1.04 | 15.31 |
| Steady 3 | 0.332 | 2 | 1.06 | 15.41 |
| Burst | 6.632 | 20 | 11.09 | 24.72 |

Mean and max are AIPerf's own figures (`server_metrics_export.json`). The mean while running is computed
from `server_metrics_export.jsonl`, which holds a record when the metrics change; each value is held until
the next record. That method gives overall means within 0.02 of AIPerf's.

- The burst had both **more running requests and slower tokens**. This agrees with the hypothesis.
- It **does not establish it**. There are only two load conditions here, and the burst also differs from the
  steady runs in prompt and reply lengths, client patch, day and server start.
- Inside the burst, each request was matched with the mean number running between its first and last token:

  | Running requests | Up to 1.5 | 1.5 to 2.5 | 2.5 to 4.5 | 4.5 to 8.5 | Over 8.5 |
  |---|---|---|---|---|---|
  | Burst requests | 324 | 42 | 94 | 431 | 8,592 |
  | Median inter-token latency (ms) | 15.28 | 15.45 | 15.35 | 80.79 | 24.80 |

  Up to 4.5 running the median is close to the steady runs'; above that it is higher, but it does **not rise
  steadily** with the number running (rank correlation 0.23). This match is weak evidence: 80.6 % of burst
  requests produced their tokens in less than 333 ms, and a second way of matching (the records inside each
  request, or the nearest record when none is inside) gave different group medians (17.63 ms in the first
  group, 23.86 ms in the third).
- **Conclusion: still unexplained.** The data show the two occurring together. They do not show that the
  number of running requests caused the slowdown, or how much of it.

## Caveats

- **Different client code.** The steady runs ran **before** the AIPerf reader patch and the burst
  **after** it. The steady runs had 0 errors and 216/216 prompts matching, so they were kept. The burst
  also ran on a freshly started server, a day later.
- **AIPerf 0.11.0 reader race and its fix.** Lookup threads shared one memory-map cursor, so a lookup
  could read another request's bytes and fail; the missing record then stalled AIPerf. A startup patch
  reads by byte range instead, and a stall guard marks a stalled run invalid
  ([PR #68](https://github.com/faresalawneh/LLM-Graduation-Project/pull/68)). The installed package is
  unchanged. An earlier burst attempt failed on this race; none of its results are used.
- **Clock.** WSL's monotonic clock, which AIPerf uses to pace and time requests, ran 0.86 % to 6.46 %
  fast in some tests on 2026-11-28 ([clock procedure](#clock-procedure)). None of the runs reported here showed
  drift of that size.
  - Steady runs: drift of at most 0.12 %, estimated afterwards from AIPerf and vLLM timestamps. No
    reading against the Windows timer was taken during them.
  - Burst: measured against the Windows timer every 60 s, at most 0.044 %. Before it, Windows time was
    synced and WSL's `systemd-timesyncd` stopped; both were restored afterwards.
  - It is **not shown** that this procedure is what kept the clock accurate: two short readings just
    before it were already within 0.03 %.
- **A 5 s scrape misses queueing.** In the burst, Prometheus saw at most 2 waiting requests, while
  AIPerf's 333 ms samples reached 14. The Grafana "Queue Depth" panel looks flat at zero; it does not
  show that there was no queue.
- **Flat OTel values.** `ttft_ms` stayed unchanged for up to 235 s in each steady run (35 s in the
  burst) while vLLM's own TTFT series kept changing. The cause is not determined. The collector's
  [config](../monitoring/otel/otel-collector-config.yml) describes these series as running means over
  the run, and it sets no `metric_expiration`, so a last value can be exported again for up to 5 minutes
  (#52). Do not read these three panels as live per-request values.
  - **Limitation (E1, decided on [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52#issuecomment-7386519212)):** `metric_expiration` stays at its default, 5 minutes. O2
    checks that a sample exists, not that it is fresh, so a repeated OTel value counts as a sample. Phase 1
    has stretches of up to about 235 s with the value unchanged; O2 cannot show gaps shorter than 5
    minutes in the three OTel series.
  - **Open finding:** the OTel panels stay flat while vLLM's own TTFT keeps changing. The root cause is
    unknown.
