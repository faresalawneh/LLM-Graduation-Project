# O1: request-to-dashboard delay

> **Result: met in the run made.** All 10 requests appeared on the dashboard within 15.450 s, against a target of at
> most 20 s. The run tested one start offset. By calculation, other offsets can exceed 20 s, so this does not
> show that the delay always stays under the target.

O1 asks how long an operator waits before a finished request is visible in Grafana
([objective](../README.md#measurable-objectives), [#115](https://github.com/faresalawneh/LLM-Graduation-Project/issues/115)).
Mahmoud Al-Waqfi built the measurement tool and ran it on the GPU laptop. This page reports and interprets that run.

## What was measured

| Item | Value |
|---|---|
| Run | 2026-12-25, 09:30:02Z to 09:43:55Z, demo stack at commit `3012c64` |
| Requests | 10 through AIPerf, 75 s apart, after one warm-up request that is not counted |
| Panel | "Successful Requests/s" on the vLLM dashboard |
| Query | `rate(vllm:request_success_total[1m])` |
| Start of each delay | The request's completion time in AIPerf's records (`request_end_ns`) |
| End of each delay | First redraw of the panel after the open page fetched data that hold the request |

A headless browser kept the dashboard open with its own settings: 1 h range and 10 s refresh. Two other
measures were taken for comparison: the same query sent through Grafana once a second, and the Prometheus counter read
once a second. They show when the data were available, not when a viewer could see them. The matching rules were
[fixed before the run](../monitoring/O1_DELAY.md#rules-fixed-before-the-run).

The 75 s spacing corrects a [first run on 20 December](evidence/o1/README.md). Its requests were 30 s apart and
overlapped inside the panel's one-minute rate window, so only 2 of 10 could be matched on the panel query. It did not
measure the rendered dashboard.

## Results

| Request | Dashboard (s) | Grafana query (s) | Prometheus counter (s) |
|---|---|---|---|
| 1 | 15.321 | 1.959 | 0.917 |
| 2 | 10.562 | 1.194 | 0.145 |
| 3 | 15.355 | 2.038 | 0.973 |
| 4 | 10.402 | 2.066 | 1.032 |
| 5 | 15.377 | 2.086 | 1.046 |
| 6 | 10.409 | 2.123 | 1.080 |
| 7 | 15.413 | 2.142 | 1.106 |
| 8 | 10.438 | 2.194 | 1.151 |
| 9 | 15.450 | 2.224 | 1.179 |
| 10 | 10.439 | 2.243 | 1.189 |
| **Median** | **12.941** | 2.104 | 1.063 |
| **Maximum** | **15.450** | 2.243 | 1.189 |
| Matched | 10 of 10 | 10 of 10 | 10 of 10 |

The dashboard column decides the objective. No request was unmatched.

## Where the time goes

Prometheus had each request after about one second. Almost all of the delay comes from how the panel is drawn:

| Part of the dashboard delay | Odd requests | Even requests |
|---|---|---|
| Wait for the panel's next 15 s point | 6.68 to 6.78 s | 6.74 to 6.89 s |
| Wait for the page's next refresh | 8.63 to 8.66 s | 3.65 to 3.66 s |
| Redraw | under 0.02 s | under 0.02 s |
| Total | 15.32 to 15.45 s | 10.40 to 10.56 s |

The panel plots one point every 15 s and the page refreshes every 10 s. These two cycles line up differently on
alternate requests, which moves the second wait by 5 s. The delays therefore form two groups, near 10.4 s and 15.4 s. The median
of 12.941 s falls between them, and no request had a delay close to it.

## How far the result holds

Because 75 s is a multiple of 15 s, every request finished at nearly the same place in the panel's step, 8.109 to 8.322 s after a point.
The ten requests repeat two cases, one for each refresh alignment; they are not ten independent ones.

A request that finishes just after a point waits up to 15 s for the next one, then up to 10 s for a refresh. With about 1 s
for collection, the calculated worst case is [about 26 s](../monitoring/O1_DELAY.md#known-limit-the-start-time-can-decide-the-result).
The margin here was small: with the same refresh timing, requests finishing 5 s earlier in the step would have
taken up to about 20.4 s. Both figures are calculations, not measurements.

The README first explained the 20 s target as a 5 s scrape, a 10 s refresh and a margin. That left out the panel's
15 s step, the largest single wait, so the explanation was corrected after this run. The target did not change. vLLM itself is scraped every 1 s
([`prometheus.yml`](../monitoring/prometheus/prometheus.yml)). A shorter panel step would lower the worst case, but it changes the dashboard and
would need a new run.

Two more conditions apply. The browser window was tall enough to show every panel, so a viewer who has to scroll sees the
value later. The run used one laptop with one request at a time, so it says nothing about the delay under load.

## Evidence

- [Run folder](evidence/o1_rerun/README.md): observer logs, AIPerf records, clock checks and a
  [panel picture for each request](evidence/o1_rerun/shots/).
- [`o1_per_request.csv`](evidence/o1_rerun/o1_per_request.csv) and [`o1_summary.json`](evidence/o1_rerun/o1_summary.json).
  Running the analysis again on the raw logs reproduces both files exactly.
- The split into waits comes from `dashboard.jsonl` and `profile_export.jsonl` in the same folder.
- [Method, rules and tool](../monitoring/O1_DELAY.md).
