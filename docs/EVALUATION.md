# Evaluation

This chapter answers one question for each objective in the [README](../README.md#measurable-objectives): did the
system meet the target, and how far can the measurement be trusted. The final figures come from the runs of 25 December
2026 on commit `3012c64` ([Phase 2 results](PHASE2_RESULTS.md)). Phase 1 figures are cited only as advisory.

## Summary of results

| Objective | Target | Result |
|---|---|---|
| O1, request-to-dashboard delay | at most 20 s | Met in the run made: 10 of 10 requests, median 12.941 s, maximum 15.450 s |
| O2, telemetry coverage | 100 % of required series | Met: 8 of 8 series in all three steady runs |
| O3, steady TTFT p95 | at most 1,000 ms | Met: 519.56 ms, 454.09 ms and 513.60 ms |
| O4, benchmark validity | verdicts match the independent evidence | 10 of 10 archived paper runs agree with the paper's Table IV |
| O5(a), repeatability | variation at most 15 % over 3 steady runs | Met: coefficient of variation 7.30 % |
| O5(b), unflagged restarts or out-of-memory kills | 0 | Met: 0 in 5 runs |

## Experimental setup

All measurements were taken on one laptop with an RTX 5060 GPU (8 GB) under WSL2. vLLM v0.9.2 served
Qwen2.5-1.5B-Instruct, and AIPerf 0.11.0 replayed two windows of the BurstGPT trace at their original arrival times: a
steady window of 72 requests and a burst of 9,483. The server image is pinned by digest and the model and tokenizer by
commit, so a later run uses the same versions.

Timing needed separate care. AIPerf paces requests with the Linux monotonic clock, which on this laptop ran between
0.86 % and 6.46 % fast in some tests on 28 November. Every final run therefore started only after a check against the Windows timer had
passed, and the clock was sampled again while it ran. The largest difference in the five replays was 0.0125 %, against a limit of 0.5 %.

A run counts only if it passes every [validity condition](PHASE2_RUNBOOK.md#4-validity-of-each-run), among them no
restart, no failed request, a record for every request and a prompt that matches the trace. All five replays passed. None was repeated.

## Load results

| Run | Requests / errors | TTFT p50 / p95 / p99 (ms) | Request latency p95 (ms) |
|---|---|---|---|
| Steady 1 | 72 / 0 | 250.84 / 519.56 / 562.80 | 11,343.33 |
| Steady 2 | 72 / 0 | 191.81 / 454.09 / 496.12 | 11,215.06 |
| Steady 3 | 72 / 0 | 258.14 / 513.60 / 554.40 | 10,575.21 |
| Burst 1 | 9,483 / 0 | 486.13 / 708.68 / 964.16 | 2,002.30 |
| Burst 2 | 9,483 / 0 | 486.09 / 721.68 / 954.67 | 1,990.53 |

Request latency is lower in the burst than in the steady runs, which looks wrong until the reply lengths are compared. The steady trace asks for a
median of 214 output tokens and the burst for 7. Total latency mostly follows the length of the reply, so it cannot be used to rank the two
loads. TTFT can, and it rises under the burst: p95 goes from about 0.5 s to about 0.7 s, and 72 and 79 requests waited more
than one second for their first token.

The concurrency cap of 256 was never reached. At most 59 requests were in flight, so the arrival times in the trace set the load, not the cap.

## Dashboard delay (O1)

The first attempt, on 20 December, matched only 2 of 10 requests. The panel plots a rate over one minute, and requests sent 30 s apart
overlapped inside that window. The second run spaced them 75 s apart and measured what a viewer sees: a browser kept the
unchanged dashboard open, and the delay ended when the panel was redrawn with data that held the request.

All ten requests appeared within 15.450 s. Prometheus had each of them after about one second, so most of the delay comes from the panel
itself, which asks for a point every 15 s and refreshes every 10 s. That has a consequence for the result. Every request
finished at nearly the same offset inside the 15 s step, so one offset was tested. By calculation, another offset could
take the delay to about 26 s. The target was met in this run; the run does not show that it is always met.
The per-request delays and their breakdown are in the [O1 write-up](O1_DASHBOARD_DELAY.md).

## Telemetry coverage (O2)

Each steady run was checked for a gap longer than 15 s in any of the eight required series. None was found: the longest gaps were
7.637 s, 5.002 s and 7.888 s. The check has a blind spot. The OpenTelemetry Collector can repeat a last value for up to five minutes, and a
repeated value counts as a sample. For the three series that pass through it, shorter interruptions would not be seen.

## Benchmark validity (O4)

A benchmark can finish and print a normal summary although the server restarted halfway. The checker decides whether a
summary may be shown at all. It tests four conditions: the server process did not restart, its counters did not go backwards,
client and server counted the same requests, and no telemetry interval is empty. A run that fails is INVALID or
SUSPECT and its summary is withheld. Missing evidence gives NOT_EVALUABLE, never VALID.

It was applied to the ten archived runs of the project paper, without new experiments.

| Condition | Runs | Verdict |
|---|---|---|
| Clean | 3 | VALID |
| Engine killed, restarted automatically | 4 | INVALID |
| GPU exporter paused | 2 | SUSPECT |
| Engine killed, restart disabled | 1 | INVALID |

All ten agree with the paper. The agreement was not immediate, and the path to it matters for judging it. The first
evaluation matched 7 of 10, because it read a different telemetry source and an interval derived from the data. The second matched 8,
and exposed a fault in the checker: it demanded a sample in the last, incomplete interval of a run. Both corrections
follow the paper's text, but they were made after earlier verdicts had been seen. All three evaluations are kept in the
[validity report](O4_VALIDITY.md).

Agreement on the verdict does not mean agreement on every check. Five runs have no restart count from after the run, so
that condition could not be evaluated for them. In the four supervised engine-kill runs the server count is 5 to 11 requests above
the paper's, for a reason not found.

## Repeatability (O5)

The three steady TTFT p95 values have a mean of 495.75 ms and a sample standard deviation of 36.20 ms. The coefficient of variation is
7.30 %, below the target of 15 %. The third run was not part of the original plan. It was added after the first two results were known,
because the objective is defined over three runs, and the rule for using it was [written down before it started](evidence/phase2/o5a_rule.txt).
Three Phase 1 steady runs gave 5.02 %, but they were made before the load generator was patched and on an earlier commit, and they
are not combined with the final runs. No restart or out-of-memory kill occurred in the five final replays.

## Threats to validity

- **One machine, one day.** The final runs used two server starts on one laptop. The figures describe this setup, not vLLM in general.
- **One offset for O1.** See above; the calculated worst case is over the target.
- **Three steady runs.** This is a small sample, and the third was made after the first two results were known.
- **Retrospective evidence for O4.** The checker has not judged a new fault-injection run of this system. Up to 4.631 s
  at the end of each archived run is outside the GPU telemetry check, so a brief event there could go unobserved.
  Requests in that tail are still counted.
- **Version.** The runs belong to commit `3012c64`. They describe the demonstrated system only if the `gp2-demo` tag points to it.
- **Unexplained behaviour.** In Phase 1, tokens were produced more slowly in the burst than in the steady runs. More
  requests were running at the time, but the data do not show that this was the cause.
