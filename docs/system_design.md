# System design

Requirement: [#37](https://github.com/faresalawneh/LLM-Graduation-Project/issues/37) (course Guide §2.1).

Four diagrams of the system as it is implemented: use cases, components, the sequence of one load-test
run, and deployment. Each one is drawn from the code and configuration at `main`, and each is followed
by a table that names the file every element comes from, so a reviewer can check the diagram against the
code. When the code changes, update the diagram and its table in the same pull request.

The diagrams are written in [Mermaid](https://mermaid.js.org/), which GitHub renders in place. The
README's [Architecture](../README.md#architecture) section has the same component view in plain text,
with port and metric detail.

## Contents

1. [Use cases](#1-use-cases)
2. [Components](#2-components)
3. [Sequence: one load-test run](#3-sequence-one-load-test-run)
4. [Deployment](#4-deployment)

## 1. Use cases

Three actors. The **operator** is a team member running experiments on the GPU laptop. **Admin** and
**viewer** are the two API roles ([Identity management and roles](../README.md#identity-management-and-roles)).
Mermaid has no use-case diagram type, so actors are drawn as rectangles and use cases as rounded
nodes; an arrow means "can perform".

```mermaid
flowchart LR
    op["Operator<br/>(team member on the GPU laptop)"]
    admin["API admin"]
    viewer["API viewer"]

    subgraph sys["INFERSCOPE"]
        uc1(["Check readiness<br/>(preflight)"])
        uc2(["Start / stop the stack"])
        uc3(["Run a load test<br/>smoke · steady · burst"])
        uc4(["Watch live dashboards"])
        uc5(["Compare past runs<br/>in MLflow"])
        uc6(["Log in to the API"])
        uc7(["Read metrics summary"])
        uc8(["Read GPU and vLLM metrics"])
        uc9(["Create, list, read thresholds"])
        uc10(["Update, delete thresholds"])
    end

    op --> uc1
    op --> uc2
    op --> uc3
    op --> uc4
    op --> uc5
    uc3 -. includes .-> uc1

    viewer --> uc6
    viewer --> uc7
    viewer --> uc9

    admin --> uc6
    admin --> uc7
    admin --> uc8
    admin --> uc9
    admin --> uc10
```

| Use case | Implemented by |
|---|---|
| Check readiness | `start_run.py --preflight` ([Manual runs](../README.md#manual-runs)) |
| Start / stop the stack | `start_run.py --up` / `--down`; `stack_up.sh` |
| Run a load test (includes preflight) | `start_run.py --type smoke\|steady\|burst`, which runs every preflight check first and then calls `run_experiment.sh` |
| Watch live dashboards | Grafana, dashboards `vllm-serving` and `gpu-dcgm` (`monitoring/grafana/provisioning/dashboards/`) |
| Compare past runs | MLflow UI, `start_run.py --mlflow-ui` or `mlflow_ui.sh`; runs written by `mlflow_log_run.py` |
| Log in to the API | `POST /auth/token` (`api/app.py`, `api/auth.py`) |
| Read metrics summary | `GET /metrics/summary`, any logged-in user |
| Read GPU and vLLM metrics | `GET /gpu`, `GET /vllm`, admin only (`require_role("admin")`) |
| Create, list, read thresholds | `POST /thresholds`, `GET /thresholds`, `GET /thresholds/{id}`, any logged-in user |
| Update, delete thresholds | `PUT` and `DELETE /thresholds/{id}`, admin only |

`api/test_auth.py` checks the API part of this table (every role against every route).

## 2. Components

Solid arrows carry requests or metrics while the system runs; dashed arrows are steps after a run.
Boxes in the **Docker** group are containers on the `monitoring` network; the others are processes in the
WSL2 shell.

```mermaid
flowchart TB
    trace[("BurstGPT trace window<br/>steady_window.csv / burst_window.csv")]

    subgraph host["WSL2 host processes"]
        runner["start_run.py → run_experiment.sh<br/>→ run_local_replay.sh"]
        aiperf["AIPerf 0.11.0<br/>(aiperf_trace_replay.py)"]
        mlog["mlflow_log_run.py<br/>+ o2_coverage.py, o4_lead_time.py"]
        mlflow[("MLflow store<br/>mlruns/mlflow.db")]
        art[("Run artifacts<br/>artifacts/scenario_time/")]
    end

    subgraph docker["Docker containers (network: monitoring)"]
        vllm["vLLM v0.9.2<br/>Qwen2.5-1.5B-Instruct<br/>:8000"]
        otel["OpenTelemetry Collector<br/>:4318 in · :8889 out"]
        nvml["NVML exporter<br/>DCGM_FI_DEV_* · :9400"]
        prom["Prometheus :9090<br/>+ O4 alert rule"]
        graf["Grafana :3000<br/>2 dashboards"]
        api["FastAPI :5000<br/>JWT, admin / viewer"]
    end

    gpu[["NVIDIA GPU"]]

    trace --> aiperf
    runner --> aiperf
    aiperf -- "HTTP completions,<br/>on the trace's schedule" --> vllm
    aiperf -- "OTLP/HTTP metrics<br/>during the run" --> otel
    aiperf -- "polls /metrics" --> vllm
    vllm --- gpu
    nvml -- "NVML" --- gpu

    prom -- "scrape 1 s" --> vllm
    prom -- "scrape 5 s" --> otel
    prom -- "scrape 5 s" --> nvml
    graf -- "PromQL" --> prom
    api -- "PromQL" --> prom

    aiperf -. "exports" .-> art
    runner -.-> mlog
    mlog -. "reads" .-> art
    mlog -. "O2 / O4 queries" .-> prom
    mlog -. "logs run" .-> mlflow
```

| Element | Source |
|---|---|
| Trace windows | `monitoring/scripts/steady_window.csv`, `burst_window.csv` (Git LFS) |
| Run chain | `monitoring/scripts/start_run.py`, `monitoring/run_experiment.sh`, `monitoring/scripts/run_local_replay.sh` |
| AIPerf and its three outputs | `monitoring/scripts/aiperf_trace_replay.py`: `--url` (vLLM), `--otel-url` (collector), `--server-metrics-formats` (vLLM `/metrics` poll); version in `requirements.txt` |
| vLLM, collector, exporter, Prometheus, Grafana | `monitoring/docker-compose.yml`, services `vllm`, `otel-collector`, `nvml-exporter`, `prometheus`, `grafana` |
| Scrape intervals | `monitoring/prometheus/prometheus.yml`: `vllm` 1 s, `otel_collector` and `dcgm_exporter` 5 s |
| O4 alert rule | `monitoring/prometheus/rules/o4_alerts.yml` |
| API | `api/app.py`, `api/docker-compose.yml` (joins the `monitoring` network as an external network) |
| After-run steps | `run_experiment.sh` calls `mlflow_log_run.py` with `--o2 --o4` (steady) or `--o4` (burst) |
| MLflow store | `mlruns/mlflow.db` ([Results and artifacts](../README.md#results-and-artifacts)) |

`aiperf_trace_replay.py` also queries Prometheus every 5 s for GPU values when `ENABLE_GPU_SCRAPE=1`, which
`run_local_replay.sh` sets; that arrow is left out of the diagram for readability.

## 3. Sequence: one load-test run

One `steady` run started with `start_run.py`, with the stack already up. A `burst` run is the same except
that MLflow logging runs only the O4 check. If the stack is down, `run_experiment.sh` first starts it
with `stack_up.sh`.

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant SR as start_run.py
    participant RE as run_experiment.sh
    participant AP as AIPerf
    participant V as vLLM
    participant OC as OTel Collector
    participant P as Prometheus
    participant G as Grafana
    participant ML as mlflow_log_run.py

    Op->>SR: --type steady
    SR->>SR: preflight checks (git, GPU, image digest, model lock, clock)
    SR-->>Op: plan
    Op->>SR: yes
    SR->>RE: steady
    RE->>RE: record vLLM restart baseline, start clock sampler
    RE->>AP: aiperf profile (fixed schedule, streaming)

    loop each request at its trace arrival time
        AP->>V: POST /v1/completions (stream)
        V-->>AP: tokens
    end

    par during the run
        AP->>OC: OTLP metrics (per batch)
        P->>V: scrape /metrics every 1 s
        P->>OC: scrape :8889 every 5 s
        G->>P: PromQL every 10 s
        G-->>Op: live panels
    end

    AP-->>RE: exit code, artifact files
    RE->>RE: clock verdict
    RE->>ML: artifact dir, --o2 --o4
    ML->>P: O2 coverage and O4 alert queries
    ML->>ML: write MLflow run (params, metrics, files)
    RE->>RE: crash check (vLLM restarts, OOM)
    RE-->>Op: summary, exit 0 or 86 (invalid)
```

| Step | Source |
|---|---|
| 2–4 Preflight, plan, `yes` | `start_run.py` ([Manual runs](../README.md#manual-runs)) |
| 6 Restart baseline, clock sampler | `run_experiment.sh` (`docker inspect vllm`, `clock_check.py --sample`) |
| 7 AIPerf command | `aiperf_trace_replay.py`: `--custom-dataset-type burst_gpt_trace`, `--fixed-schedule`, `--streaming` |
| 8–9 Requests | `ENDPOINT_TYPE=completions` in `run_local_replay.sh`, so AIPerf sends OpenAI-compatible completions requests |
| 10–14 Metrics during the run | `--otel-url`; `prometheus.yml`; dashboard `refresh: 10s` |
| 16 Clock verdict | `clock_check.py --summary` |
| 17–19 MLflow and O2/O4 | `run_experiment.sh` → `mlflow_log_run.py --o2 --o4`, which calls `o2_coverage.py` and `o4_lead_time.py` |
| 20 Crash check | `run_experiment.sh`, restart count and `OOMKilled` from `docker inspect` |
| 21 Exit 86 | `INVALID_RUN_EXIT=86` in `run_experiment.sh` and `aiperf_trace_replay.py` |

## 4. Deployment

Everything runs on one laptop. The only parts off the laptop are the hosted services used to build and
deliver it; none of them serves the running system
([Cloud and serverless services](../README.md#cloud-and-serverless-services)).

```mermaid
flowchart TB
    subgraph laptop["Laptop: Windows + NVIDIA RTX 5060 Laptop GPU (8 GB)"]
        subgraph wsl["WSL2 (Ubuntu)"]
            shell["Python 3.12 venv<br/>AIPerf, run scripts, MLflow"]
            subgraph dd["Docker Desktop, WSL 2 backend, NVIDIA runtime"]
                subgraph net["bridge network: monitoring"]
                    c1["vllm<br/>127.0.0.1:8000"]
                    c2["otel-collector<br/>127.0.0.1:4318, :8889"]
                    c3["nvml-exporter :9400"]
                    c4["prometheus :9090"]
                    c5["grafana :3000"]
                    c6["llm-api :5000"]
                end
                v1[("volumes: hf_cache,<br/>prometheus_data, grafana_data")]
            end
        end
        browser["Browser<br/>Grafana, Swagger, MLflow"]
        gpu[["GPU"]]
    end

    subgraph hosted["Hosted services (build and delivery only)"]
        gh["GitHub<br/>repo + Actions CI"]
        hub["Docker Hub<br/>4 published images"]
        hf["Hugging Face Hub<br/>model, first start only"]
    end

    c1 --- gpu
    c3 --- gpu
    browser --> c5
    browser --> c6
    shell --> c1
    shell --> c2
    gh -- "push on main" --> hub
    hub -. "demo images" .-> dd
    hf -. "download once" .-> v1
```

| Element | Source |
|---|---|
| Laptop, GPU, WSL2, Docker | [Hardware and environment requirements](../README.md#hardware-and-environment-requirements) |
| Containers, ports, network, volumes | `monitoring/docker-compose.yml`, `api/docker-compose.yml`; ports bound to `127.0.0.1` since [#82](https://github.com/faresalawneh/LLM-Graduation-Project/issues/82) |
| GPU access | `deploy.resources.reservations.devices` with `driver: nvidia` on `vllm` and `nvml-exporter` |
| Host venv | Quickstart step 2 (`~/venvs/aiperf-env`) |
| GitHub Actions → Docker Hub | `.github/workflows/main.yml`, job `publish-images` ([CI/CD](../README.md#cicd)) |
| Demo images from Docker Hub | `monitoring/docker-compose.demo.yml` ([Dev and demo environments](../README.md#dev-and-demo-environments)) |
| Model download, then offline | `hf_cache` volume; `HF_HUB_OFFLINE=1` from `docker-compose.local.yml` ([Manual runs](../README.md#manual-runs)) |

The dev and demo stacks use the same layout under different compose project names, so their volumes and
network names differ (`monitoring_*` against `inferscope-demo_*`); only one runs at a time.
