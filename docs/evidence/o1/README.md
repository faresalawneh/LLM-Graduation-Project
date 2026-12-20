# O1: request-to-dashboard delay (#115)

Run on the RTX 5060 laptop (WSL2), dev stack, fault injection off, 2026-12-20. Evidence for
[#115](https://github.com/faresalawneh/LLM-Graduation-Project/issues/115); the write-up is Tahat's.

## Result

| Measure | Matched | Median | Max | Target 20 s |
|---|---|---|---|---|
| Grafana panel query (polled 1 s) | 2 of 10 | 2.526 s | 2.526 s | met for the 2 matched; 8 unmatched |
| Prometheus first increase (reference) | 10 of 10 | 1.548 s | 1.608 s | (reference) |

Per request: [`o1_per_request.csv`](o1_per_request.csv); summary: [`o1_summary.json`](o1_summary.json). Delay = first
poll observation that shows the completion minus the request's completion time. The dashboard refreshes every 10 s
(`refresh: "10s"`, [`vllm_dashboard.json:5`](../../../monitoring/grafana/provisioning/dashboards/vllm_dashboard.json#L5)),
so a viewer also waits up to one refresh interval; that wait is not included above.

## What was measured

| Item | Value | Source |
|---|---|---|
| Panel | "Successful Requests/s" | [`vllm_dashboard.json:134`](../../../monitoring/grafana/provisioning/dashboards/vllm_dashboard.json#L134) |
| Query | `rate(vllm:request_success_total[1m])` | [`vllm_dashboard.json:136`](../../../monitoring/grafana/provisioning/dashboards/vllm_dashboard.json#L136) |
| Prometheus scrape of vLLM | 1 s | [`prometheus.yml:27`](../../../monitoring/prometheus/prometheus.yml#L27) |
| Completion time | `request_end_ns` of each record in [`profile_export.jsonl`](profile_export.jsonl) | AIPerf 0.11.0 |

## Design (fixed before the run: [`design.txt`](design.txt))

- 10 requests, concurrency 1, constant arrivals one per 30 s (`--concurrency 1 --request-rate 0.0333333
  --arrival-pattern constant --request-count 10`), synthetic prompts of 128 tokens, 16 output tokens, seed 42,
  `--endpoint-type completions --streaming`. Command: [`tools/run_o1.sh`](tools/run_o1.sh).
- Two pollers, every 1 s ([`tools/poll.py`](tools/poll.py)):
  - Grafana: `POST /api/ds/query` with the panel's query through the dashboard's Prometheus datasource, range
    now−60 s to now, `intervalMs` 1000; the last point's value ([`poll_grafana.jsonl`](poll_grafana.jsonl)).
  - Prometheus: `GET /api/v1/query` `sum(vllm:request_success_total)`, value and sample timestamp
    ([`poll_prometheus.jsonl`](poll_prometheus.jsonl)).
- Matching ([`tools/analyse.py`](tools/analyse.py)): for completion k, the first poll started at or after it whose
  value exceeds the last value seen before it (Grafana: by at least half of one completion in a 60 s rate,
  0.5/60 s⁻¹); unmatched if none before completion k+1 (k = 10: 60 s). Observation time = when the poll response
  arrived. An empty result counts as 0 (vLLM creates the counter's series at its first completion).
- The 30 s spacing was kept by decision before the run, with the limit stated in `design.txt`: completion k enters the
  1-minute window about when completion k−2 leaves it.

## Why 8 Grafana observations are unmatched

[`grafana_value_changes.txt`](grafana_value_changes.txt) lists every change of the panel value:
- Request 1: the value stayed 0. The counter's series first appears with the first completion, so `rate()` has no
  earlier sample to show an increase.
- Requests 4 to 10: about 1.5 s after each completion the value drops from 0.033898 to 0.016949 (the request from
  60 s earlier leaves the window) and about 1 s later returns to 0.033898 (the new one enters). There is no net rise
  over the value before the completion, so the rule fixed before the run does not match them.

The three dashboard screenshots ([`screens/`](screens/)) show the same flat value of about 0.034 from the third request on.

## Versions and clock

- vLLM `vllm/vllm-openai:v0.9.2` @ `sha256:37cd5bd18d220a0f4c70401ce1d4a0cc588fbfe03cc210579428f2c47e6eac33`, model and
  tokenizer revision `989aa7980e4cf806f80c7fef2b1adb7bc71aa306`; vLLM restart count 0 before and after
  ([`pre_run_checks.txt`](pre_run_checks.txt), [`post_run_checks.txt`](post_run_checks.txt)). Client: `HF_HUB_OFFLINE=1`, `--tokenizer-revision 989aa79…`; the
  server-side `hf_hub_offline` is recorded as "unavailable" in the stack state.
- Clock (limit 0.5 %, `monitoring/scripts/clock_check.py`), after the Windows time fix and with `systemd-timesyncd`
  stopped ([`clock/`](clock/)): −2.812 % (21:53:02Z, over), +0.459 % (21:54:37Z, pass), +0.000 % (22:04:24Z, pass),
  +0.000 % (22:07:06Z, pass, immediately before the run). After the run the Windows settings were restored to the
  recorded before-state and `systemd-timesyncd` restarted; check after the revert: −2.116 % (22:16:39Z).
- Run: AIPerf 22:08:25Z to 22:13:34Z, exit 0, 10 records, 0 errors; 384 polls each, 0 poll errors
  ([`run_times.txt`](run_times.txt)).
- Two earlier start attempts sent no request (counter still empty): the first wrote to a wrong path, the second
  stopped because AIPerf's reader patch found no artifact folder.

## Limits

- Only 2 Grafana observations are matched; the median and maximum rest on those 2.
- The Grafana poll asks the data source directly; it does not render the panel in a browser.
- Completion and observation times are both WSL wall-clock times on the same machine.
