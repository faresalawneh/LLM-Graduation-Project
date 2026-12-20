# #33 demo verification screenshots

Taken 2026-12-19 (UTC) during the demo verification of commit
[`3012c64f6f80ef5a6ab91c4bdc50a0eed6fa1f60`](https://github.com/faresalawneh/LLM-Graduation-Project/commit/3012c64f6f80ef5a6ab91c4bdc50a0eed6fa1f60):
clean clone with Git LFS, `DEMO_IMAGE_TAG` and `API_IMAGE_TAG` set to that SHA, `STACK_ENV=demo ./stack_up.sh`, the API on
`inferscope-demo_monitoring`, fault injection off. Result posted on
[#33](https://github.com/faresalawneh/LLM-Graduation-Project/issues/33#issuecomment-7875600236): 5 of 5 checks PASS.

| File | What it shows |
|---|---|
| `01_prometheus_targets.png` | Prometheus target health: `dcgm_exporter` (nvml-exporter:9400), `otel_collector` (otel-collector:8889) and `vllm` (vllm:8000), all UP |
| `grafana_vllm-serving.png` | Grafana "vLLM Serving Metrics" over the last 15 minutes after 60 short completion requests: 15 of 18 panels with data; the 3 "Scenario Replay (OTel)" panels show No data (no AIPerf replay was run) |
| `grafana_gpu-dcgm.png` | Grafana GPU telemetry dashboard over the same window: 5 of 5 panels with data, plus the PCIe text panel |
| `04_api_health.png` | API `GET /health`: `{"status":"ok"}` |
| `05_api_auth_metrics_summary.png` | API `GET /metrics/summary` with a valid login (HTTP 200); every steady/burst value `null` |
| `05_api_auth_gpu.png` | API `GET /gpu` with a valid login (HTTP 200) |
| `05_api_auth_vllm.png` | API `GET /vllm` with a valid login (HTTP 200) |
| `06_api_noauth_metrics_summary.png`, `06_api_noauth_gpu.png`, `06_api_noauth_vllm.png` | The same three endpoints without a login: `{"detail":"Not authenticated"}` (HTTP 401) |
| `screenshots_summary.json` | The capture tool's record: window, per-panel data state, HTTP codes |

The screenshots show no URL bar, credentials or local paths; the API pages show only the response bodies.
