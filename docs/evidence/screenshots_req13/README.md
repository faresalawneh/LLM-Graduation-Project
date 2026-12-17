# REQ-13 (#35) screenshots

Four screenshots for the User Guide (#35), taken on 2026-12-17 on the GPU laptop (RTX 5060 Laptop GPU, WSL2)
with a headless browser. Stack started with `monitoring/scripts/start_run.py --up` from `main` @ `9547d16`
(preflight 15/15 PASS, clock -0.023 %); no run was started and no request was sent. The stack was stopped
again with `start_run.py --down` (volumes kept).

Images (2) and (3) show the **calibration burst** `4ea961a45dea4f4c9986ba076300b676` of 2026-12-11. They are
**ADVISORY**: a Phase 1 / calibration run, not final evidence. Final evidence comes from the Phase 2 runs.

| File | What it shows | Source | Captured (UTC) |
|---|---|---|---|
| `01_prometheus_targets.png` | Prometheus *Target health* page; all three scrape pools expanded: `dcgm_exporter`, `otel_collector`, `vllm`, each 1/1 UP. | Live dev stack, `http://localhost:9090/targets` | 2026-12-17 15:59:29 |
| `02_grafana_vllm_serving_burst.png` | Grafana dashboard *vLLM Serving Metrics* (uid `vllm-serving`), full height, all 18 data panels with data. Queue Depth peaks at 15. | Prometheus data of calibration run `4ea961a45dea4f4c9986ba076300b676`, window 2026-12-11 15:05:07.222Z to 15:20:06.879Z (AIPerf benchmark start/end). Grafana shows the window in local time (UTC+3): 18:05:07 to 18:20:06. | 2026-12-17 15:59:29 to 15:59:47 |
| `03_grafana_gpu_telemetry_burst.png` | Grafana dashboard *GPU Telemetry* (uid `gpu-dcgm`), same window, full height. 5/5 data panels with data; the PCIe panel is a text panel that states the counters are unsupported under WSL2. | Same run and window as (2) | 2026-12-17 15:59:29 to 15:59:47 |
| `04_mlflow_inferscope_gp2_runs.png` | MLflow run list of experiment `inferscope-gp2`: 7 runs with full names, tag columns `run_type`, `clock_result`, `clock_skew_max_pct` (header cut to `clock_skew_ma`) and `run_validity`. Menus closed. | Local MLflow store (`mlruns/`, not in the repository), MLflow 3.14.0 UI | 2026-12-17 16:00:48 |

The MLflow list shows creation dates as relative ("6 days ago"). The absolute creation times (UTC), from the
MLflow store, are:

| Run name | Run ID | Created (UTC) | run_type | Tags shown |
|---|---|---|---|---|
| burst-burst_2026-12-11_1804 | `4ea961a45dea4f4c9986ba076300b676` | 2026-12-11 15:20:13 | full | `clock_result=pass` (calibration burst) |
| burst-burst_2026-11-28_1822 | `aa90eb4e15474c28aa0398843b47de6f` | 2026-11-28 15:37:34 | full | `clock_skew_max_pct=0.044` |
| steady-steady_2026-11-28_0108 | `cd12498ef2ff4c0cb01fbdeacc5c0930` | 2026-11-27 22:23:21 | full | - |
| steady-steady_2026-11-28_0053 | `f5b63687832a4ad9be7831a33b13d257` | 2026-11-27 22:08:06 | full | - |
| steady-steady_2026-11-28_0037 | `c896d6bf92ee43258f1e399e9ce5ac7b` | 2026-11-27 21:52:51 | full | - |
| burst-burst_2026-11-28_0026 | `bf4c46195bd54857b3afe86a1842e25e` | 2026-11-27 21:27:01 | smoke | - |
| burst-burst_2026-11-28_0007 | `ba4acf88da2b4c1fa1a104ec57b50873` | 2026-11-27 21:08:00 | smoke | `run_validity=excluded` |

Run names carry the local time (UTC+3) at which each run was logged. All runs listed are Phase 1 development
or calibration runs: ADVISORY.

Checksums: `SHA256SUMS` in this folder (`sha256sum -c SHA256SUMS`).
