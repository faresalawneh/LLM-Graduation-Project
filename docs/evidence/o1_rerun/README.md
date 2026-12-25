# O1 re-run: request-to-dashboard delay (#115)

Run on the RTX 5060 laptop (WSL2), demo stack at commit `3012c64f6f80ef5a6ab91c4bdc50a0eed6fa1f60`, fault injection off,
2026-12-25, 09:30:02Z (warm-up) to 09:43:55Z (AIPerf exit). Method and rules, fixed before the run:
[`monitoring/O1_DELAY.md`](../../../monitoring/O1_DELAY.md). First run: [`../o1`](../o1/README.md).

## Result: MET

| Measure | Matched | Median | Max | Role |
|---|---|---|---|---|
| Dashboard (rendered panel) | 10 of 10 | 12.941 s | 15.450 s | Acceptance, at most 20 s |
| Grafana query (polled 1 s) | 10 of 10 | 2.104 s | 2.243 s | Reported |
| Prometheus counter (polled 1 s) | 10 of 10 | 1.063 s | 1.189 s | Reference |

| Request | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Dashboard delay (s) | 15.321 | 10.562 | 15.355 | 10.402 | 15.377 | 10.409 | 15.413 | 10.438 | 15.450 | 10.439 |
| Offset in the 15 s step (s) | 8.322 | 8.109 | 8.302 | 8.263 | 8.271 | 8.255 | 8.249 | 8.232 | 8.223 | 8.230 |

## Limit: one offset was tested

The panel asked for data in 15 s steps (`requested_interval_ms` 15000 in [`o1_summary.json`](o1_summary.json)) with points
on 15 s marks, and the page refreshed every 9.73 to 10.04 s ([`o1_offsets.json`](o1_offsets.json)). With 75 s spacing every
request completed at almost the same place in that step, 8.109 to 8.322 s after a mark. The result holds for that offset. A
run that starts at another offset can give other delays, and the
[calculated range](../../../monitoring/O1_DELAY.md#known-limit-the-start-time-can-decide-the-result) reaches above 20 s.

## Conditions

- vLLM `v0.9.2` @ `sha256:37cd5bd18d220a0f4c70401ce1d4a0cc588fbfe03cc210579428f2c47e6eac33`, model and tokenizer revision
  `989aa7980e4cf806f80c7fef2b1adb7bc71aa306`; restarts 0 before and after, no out-of-memory kill
  ([`o1_before.txt`](o1_before.txt), [`o1_after.txt`](o1_after.txt)).
- Clock: passed at -0.017 % right before the run; at most 0.017 % in 16 samples during it ([`clock/`](clock/)).
- Observers: 95 panel responses, 0 errors; 0 poll errors.
- Before the run the dry run saw no panel data from the real Grafana 13.3.2: it fetches `api/ds/query` without a leading
  slash and the watcher expected one. That one line of the observer was fixed, with a test; the matching and MET rules
  did not change. The dry run sent two short requests to the server before the measured run.

[`shots/`](shots/) holds the panel picture taken at each request's dashboard match.
