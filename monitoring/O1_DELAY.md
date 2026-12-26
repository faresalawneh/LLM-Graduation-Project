# O1 re-run: request-to-dashboard delay

> **Status: run on 2026-12-25, result MET** for the one offset tested: 10 of 10 on the dashboard, max 15.450 s
> ([result and limits](../docs/evidence/o1_rerun/README.md)). The configuration is the one approved in [#115](https://github.com/faresalawneh/LLM-Graduation-Project/issues/115).
> The first run and its limits: [`docs/evidence/o1/`](../docs/evidence/o1/README.md).

## Measures

Each delay starts at the request's completion (`request_end_ns` in AIPerf's records).

| Measure | Ends when | Role |
|---|---|---|
| Dashboard | The panel "Successful Requests/s" is first redrawn after the open page fetched data that hold the request | **Acceptance: at most 20 s** |
| Grafana query | A once-a-second query of the same expression through Grafana (1 s step) first holds the request | Reported |
| Prometheus | The success counter, read once a second, first rises | Reference |

The dashboard is opened as provisioned: default 1 h range, its own 10 s refresh, no changes. It runs in a headless
browser, tall enough that every panel is on screen. A viewer who has not scrolled to the panel sees it later.

## Rules (fixed before the run)

- One warm-up request goes first and is not one of the 10. vLLM creates the counter at its first completion, so
  `rate()` cannot show that one (request 1 of the first run).
- Request *k* is held by a point with a timestamp between its completion and the next one, and a value of at least half
  of one completion's rate (0.5/60 per second). This needs the previous request to have left the 1-minute window, so
  requests less than 65 s apart are not evaluated.
- **MET**: 10 of 10 requests completed and matched on the dashboard, and the largest delay is at most 20 s.
  **NOT_MET**: a matched delay is over 20 s. **NOT_EVALUABLE**: anything else, including a request that was not matched.
- Requests use a fixed output length (`ignore_eos`), so all of them count on the same series.

## Known limit: the start time can decide the result

The page asks for data in steps. Grafana's data source setting "Scrape interval" defaults to 15 s
([documentation](https://grafana.com/docs/grafana/latest/datasources/prometheus/configure/)), and
[`prometheus.yml`](grafana/provisioning/datasources/prometheus.yml) does not set it. If the panel's step is 15 s with
points on 15 s marks, a request waits up to 15 s for the next point and up to 10 s for the next refresh. The estimate
is then a delay between about 2 s and 26 s, so **the 20 s target can be missed with nothing broken**. This is a
calculation, not a measurement. The run records the real step (`panel` in `o1_summary.json`).

With 75 s spacing (5 × 15 s) every request meets the 15 s marks at the same offset, so one run tests one offset. In a
simulation of 4,000 random starts under those assumptions (1 s scrape, 15 s marks, 10 s refresh), 73 % of the runs at 75 s stayed within 20 s, against 15 % at 77 s, which varies the offset.
The spacing stays at the approved 75 s unless the team changes it (`SPACING_S`).

## Running it

Laptop only: dev stack up, clock check passed ([clock procedure](../docs/PHASE2_RUNBOOK.md#1-clock-procedure-before-any-gpu-run)),
AIPerf environment active, Playwright and its browser available to `python3`.

```bash
DRY_RUN=1 monitoring/scripts/run_o1_delay.sh local/o1_dry      # observers only, about 1 minute, sends nothing
monitoring/scripts/run_o1_delay.sh local/o1_rerun              # about 15 minutes
python3 monitoring/scripts/o1_delay.py analyse local/o1_rerun  # exit 0 = MET, 1 = not met or not evaluable
```
