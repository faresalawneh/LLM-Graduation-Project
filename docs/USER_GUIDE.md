# INFERSCOPE user guide

Requirement: [#35](https://github.com/faresalawneh/LLM-Graduation-Project/issues/35) (course Guide §2.2 and §3).

This guide is for someone **operating** the system: starting it, running a load test, reading the
dashboards and calling the API. The [README](../README.md) holds the full reference (every
script, setting and known issue). Where this guide gives a short version, it links to the README
section that has the rest.

All commands run in a WSL2 (Ubuntu) shell from the repository root unless a step says otherwise.

## Contents

1. [What the system does](#1-what-the-system-does)
2. [Before you start](#2-before-you-start)
3. [Start the stack](#3-start-the-stack)
4. [Run a load test](#4-run-a-load-test)
5. [Read the dashboards](#5-read-the-dashboards)
6. [Look at past runs in MLflow](#6-look-at-past-runs-in-mlflow)
7. [Use the API](#7-use-the-api)
8. [Stop the stack](#8-stop-the-stack)
9. [When something goes wrong](#9-when-something-goes-wrong)

## 1. What the system does

INFERSCOPE serves one LLM (Qwen2.5-1.5B-Instruct on vLLM) on one GPU and shows, in one place, how the
server behaves under load:

- **Load:** AIPerf replays one of two 15-minute windows of real ChatGPT traffic from the BurstGPT
  dataset: `steady` (72 requests) or `burst` (9,483 requests).
- **Metrics:** serving metrics (time to first token, request latency, throughput, queue, KV cache) and
  GPU metrics (clocks, memory, power, temperature) all go to Prometheus.
- **Views:** two Grafana dashboards, an MLflow record of every run, and a REST API with two user roles.

The component diagram is in [Architecture](../README.md#architecture).

| Address | What it is | Login |
|---|---|---|
| `http://localhost:3000` | Grafana dashboards | `admin` / your `GRAFANA_ADMIN_PASSWORD` |
| `http://localhost:9090` | Prometheus (raw metrics, target health) | none |
| `http://localhost:5000/docs` | API, Swagger UI | `admin` or `viewer` / your API passwords |
| `http://localhost:5001` | MLflow UI, when started with `start_run.py --mlflow-ui` | none |
| `http://localhost:8000` | vLLM (OpenAI-compatible), local only | none |

## 2. Before you start

You need a machine that meets [Hardware and environment requirements](../README.md#hardware-and-environment-requirements):
an NVIDIA GPU with at least 8 GB of memory, WSL2, and Docker with GPU support.

Do the one-time setup in the README [Quickstart](../README.md#quickstart), steps 1 to 3:

1. Clone the repository and run `git lfs checkout`, so the two trace files are real CSVs.
2. Create the Python environment (`~/venvs/aiperf-env`).
3. Copy `monitoring/.env.example` to `monitoring/.env` and set `GRAFANA_ADMIN_PASSWORD`.

For the API, also copy `api/.env.example` to `api/.env` and set `JWT_SECRET`, `API_ADMIN_PASSWORD` and
`API_VIEWER_PASSWORD` ([Identity management and roles](../README.md#identity-management-and-roles)).

## 3. Start the stack

**First start.** The first start downloads the vLLM image (about 10 GB) and the model, so it can take a
while. Start it once without the version lock:

```bash
cd monitoring
./stack_up.sh
cd ..
```

Then turn on the version lock, which keeps later runs on exactly the downloaded model:

```bash
cp monitoring/docker-compose.local.yml.example monitoring/docker-compose.local.yml
```

**Every later start.** Use `start_run.py`. It checks that the machine is ready before anything starts:

```bash
python3 monitoring/scripts/start_run.py --preflight   # checks only; about 60 s for the clock check
python3 monitoring/scripts/start_run.py --up          # checks, shows a plan, starts after you type yes
```

Every check must pass; there is no way to skip one. The full list and what each one means is in
[Manual runs](../README.md#manual-runs).

**Check that it is up:**

```bash
curl -sf http://localhost:8000/v1/models   # vLLM lists the model
curl -sf http://localhost:9090/-/healthy   # Prometheus
curl -sf http://localhost:9400/metrics | head -5   # GPU exporter
```

Open `http://localhost:9090/targets`: the `vllm`, `dcgm_exporter` and `otel_collector` targets should be
**UP**.

![Prometheus target health page: dcgm_exporter, otel_collector and vllm, each 1/1 up](evidence/screenshots_req13/01_prometheus_targets.png)

## 4. Run a load test

```bash
python3 monitoring/scripts/start_run.py --type smoke --dry-run   # show the plan, run nothing
python3 monitoring/scripts/start_run.py --type smoke             # about 30 s: a quick check that everything works
python3 monitoring/scripts/start_run.py --type steady            # 72 requests over about 15 min
python3 monitoring/scripts/start_run.py --type burst             # 9,483 requests over about 15 min
python3 monitoring/scripts/start_run.py --type steady --runs 3   # three steady runs, one after another
```

Each command runs the preflight checks again, prints a plan, and waits for you to type `yes`. It starts the
stack if it is not running.

While a run is going, watch the dashboards ([section 5](#5-read-the-dashboards)). At the end the script
prints a summary from AIPerf and the GPU memory in use.

**How to tell whether a run is usable:**

| Exit code | Meaning |
|---|---|
| `0` | The run finished. Still read the crash check in the output: a vLLM restart does not change the exit code. |
| `86` | The run finished but is **invalid** and must not be used as evidence: the clock drifted over 0.5 %, the AIPerf patch was not verified, or the stall guard fired. It is still logged to MLflow, marked invalid. |
| anything else | The run failed. The output says where. |

Each run's files are written to `artifacts/<scenario>_<date>_<time>/` (smoke runs to `/tmp/smoke_artifacts/`).
[Results and artifacts](../README.md#results-and-artifacts) lists every file.

## 5. Read the dashboards

Open `http://localhost:3000`, log in, and go to **Dashboards**. Both dashboards refresh every 10 s and show
the last hour by default.

**Set the time range to the run.** The percentile and average tiles (TTFT P50, E2E P95, and the rest)
are computed over the whole time range in the top-right picker. To read one run, set the picker to that
run's start and end time. With the default "last hour", the tiles mix in whatever else ran in that hour.

### vLLM Serving Metrics

![vLLM Serving Metrics over a 15-minute burst run, time range set to the run](evidence/screenshots_req13/02_grafana_vllm_serving_burst.png)

*The dashboard over the calibration burst of 2026-12-11 (run `4ea961a4`), with the time picker set to the
run's start and end. Calibration run: advisory, not final evidence. Details in the
[screenshot README](evidence/screenshots_req13/README.md).*

| Row | Panels | What they show |
|---|---|---|
| Scenario Replay (OTel) | TTFT, Request Latency and Throughput by scenario | Values AIPerf reports, one line per scenario. See the caution below. |
| TTFT (vLLM histogram) | TTFT over time, P50, P90, P99, average | Time to first token as vLLM measures it: how long a user waits for the first word. |
| E2E Latency (vLLM histogram) | Latency over time, P50, P90, P95, P99 | Time from request arrival to the last token. |
| Tokens and Requests | Prompt vs generation tokens/s, successful requests/s | How much work the server is doing. |
| Engine State | Queue depth, running requests, KV cache usage (%) | Signs of overload: requests waiting for a slot and the KV cache filling up. |

How to read a burst run: as the burst arrives, running requests and KV cache usage rise, requests start
to wait in the queue, and TTFT and latency climb. Objective O4 asks whether queueing raises an alert
before TTFT passes 1,000 ms; the alert rule is in `monitoring/prometheus/rules/o4_alerts.yml`.

**Cautions** (details in [load test caveats](load_test_results.md#caveats)):

- **Use the vLLM histogram rows for TTFT and latency.** The three panels in the *Scenario Replay (OTel)*
  row are running averages over the run and have been seen to stay flat for minutes while vLLM's own TTFT
  changed. The cause is not known yet.
- **Queue depth can look smaller than it was.** Prometheus only sees the queue when it scrapes vLLM. In
  the Phase 1 burst, scraped every 5 s, the panel showed at most 2 waiting requests while AIPerf saw 14.
  vLLM is now scraped every second ([PR #92](https://github.com/faresalawneh/LLM-Graduation-Project/pull/92)),
  and the panel draws the highest value in each step rather than one sample
  ([PR #103](https://github.com/faresalawneh/LLM-Graduation-Project/pull/103)), so short spikes now show (up to 15
  waiting requests in the burst above). A queue shorter than one second can still be missed.

### GPU Telemetry (DCGM)

![GPU Telemetry dashboard over the same burst run](evidence/screenshots_req13/03_grafana_gpu_telemetry_burst.png)

| Panel | What it shows |
|---|---|
| SM Clock (MHz), utilization proxy | Low when idle, near maximum boost under load. Used instead of GPU utilization, which NVML does not report under WSL2. |
| GPU Memory Used (MiB) | Mostly the model and the KV cache that vLLM reserves at start (85 % of GPU memory), so it changes little during a run (about 6.4 to 6.6 GiB in the burst above). Use KV Cache Usage on the vLLM dashboard to see cache pressure. |
| Power Usage (W), GPU Temperature (C) | Reported on the project laptop. Under WSL2 some drivers do not report them, and the panels are then empty. |
| Memory Clock (MHz) | The GPU memory clock. |
| PCIe Throughput | A note, not data: this counter does not exist under WSL2. |

## 6. Look at past runs in MLflow

```bash
python3 monitoring/scripts/start_run.py --mlflow-ui   # then open http://localhost:5001
```

In the MLflow UI, switch the toggle at the top left to **Model training**, then open the `inferscope-gp2`
experiment (`inferscope-gp2-demo` for runs on the demo stack). Each run has its parameters (model and image
version, concurrency, trace), its metrics (TTFT, latency, throughput, `vllm_restarts_during_run`, the O2
and O4 results) and every file from its artifact folder. Select several runs and click **Compare** to see
them side by side.

![MLflow run list of the inferscope-gp2 experiment, with run_type, clock_result and run_validity tags](evidence/screenshots_req13/04_mlflow_inferscope_gp2_runs.png)

*The tag columns show how each run was checked: `run_type` (smoke or full), `clock_result`, and
`run_validity` (`excluded` marks a run left out of the results).*

## 7. Use the API

The API gives read access to the same Prometheus data, plus alert thresholds you can create and edit. It
needs the monitoring stack running.

```bash
docker compose -f api/docker-compose.yml up -d
curl -s http://localhost:5000/health   # {"status":"ok"}
```

### Users

| User | Can use | Gets 403 (forbidden) on |
|---|---|---|
| `admin` | Every endpoint | Nothing |
| `viewer` | Metrics summary; create, list and read thresholds | `/gpu`, `/vllm`, editing or deleting thresholds |

Without a login, only `/health`, `/docs` and `/auth/token` work; everything else returns 401.

### In the browser (Swagger UI)

1. Open `http://localhost:5000/docs`.
2. Click **Authorize**, enter `admin` or `viewer` and the password, leave client id and secret empty,
   and click **Authorize** again.
3. Open an endpoint, click **Try it out**, then **Execute**. The response appears below.

Screenshots of each step (endpoint list, the Authorized dialog, admin `/gpu` returning 200, viewer `/gpu` returning 403) are on [PR #41](https://github.com/faresalawneh/LLM-Graduation-Project/pull/41).

### From the command line

Set `API_ADMIN_PASSWORD` in your shell to the password from `api/.env` first.

```bash
TOKEN=$(curl -s -d "username=admin&password=$API_ADMIN_PASSWORD" \
  http://localhost:5000/auth/token | jq -r .access_token)

curl -s http://localhost:5000/metrics/summary -H "Authorization: Bearer $TOKEN"
curl -s http://localhost:5000/gpu             -H "Authorization: Bearer $TOKEN"
curl -s http://localhost:5000/vllm            -H "Authorization: Bearer $TOKEN"
```

A token lasts 60 minutes. A value of `null` in a response means Prometheus has no data for it (the stack is
down, no run has happened yet, or WSL2 does not report that GPU field). It is not an error.

### Alert thresholds

A threshold records a limit on one metric, for example "TTFT above 500 ms":

```bash
curl -s -X POST http://localhost:5000/thresholds \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"High TTFT","metric":"ttft_ms","operator":">","value":500}'

curl -s http://localhost:5000/thresholds -H "Authorization: Bearer $TOKEN"
```

`metric` is one of `ttft_ms`, `request_latency_ms`, `throughput_tokens_per_sec`, `gpu_temperature_c`,
`gpu_power_w`, `gpu_memory_used_mib`, `vllm_requests_waiting` and `vllm_kv_cache_usage_pct`. Thresholds
are stored in memory: they are lost when the API restarts, and the API does not yet send alerts when one
is crossed.

### API documentation

- **Interactive:** Swagger UI at `/docs`, generated from the code.
- **Exported:** [`openapi.json`](openapi.json), the same OpenAPI document as a file. It can be imported
  into Postman or any OpenAPI viewer. CI fails if it no longer matches the code; after changing a route,
  run `python export_openapi.py` in `api/` and commit the result.
- **Summary table:** [API reference](../README.md#api-reference).
- **Tests:** a Postman collection in `api/postman/` covers every endpoint for both users
  ([Test the API](../README.md#9-test-the-api-swagger-and-postman)).

## 8. Stop the stack

```bash
docker compose -f api/docker-compose.yml down         # the API, if you started it
python3 monitoring/scripts/start_run.py --down        # the monitoring stack
```

`--down` keeps the volumes, so Prometheus data, Grafana settings and the downloaded model stay for the
next start. `./run_experiment.sh <workload> --teardown` also stops the stack at the end of a run.

## 9. When something goes wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| Preflight fails | The message names the check | Fix that item; [Manual runs](../README.md#manual-runs) explains each check. `start_run.py --down` clears leftover containers. |
| A replay ends at once or reads a nonsense trace | The trace files are Git LFS pointers | `git lfs checkout`, then `wc -l monitoring/scripts/steady_window.csv` should print about 73 |
| vLLM container keeps restarting | Unpinned or wrong vLLM image | `VLLM_IMAGE` in `monitoring/.env` must be the pinned version from `.env.example` |
| Grafana does not start | No admin password | Set `GRAFANA_ADMIN_PASSWORD` in `monitoring/.env` |
| OTel panels empty during a run | AIPerf without OTel support | `pip install "aiperf[otel]"` in the run environment |
| `docker compose -f api/docker-compose.yml up` fails with a network error | The monitoring stack is not running | Start the stack first ([section 3](#3-start-the-stack)) |
| API returns 401 | No token, or it expired | Log in again at `/auth/token` |
| API returns 403 | Logged in as `viewer` | Use `admin` for `/gpu`, `/vllm` and editing thresholds |
| MLflow UI and the API both want port 5000 | Port clash | Use `start_run.py --mlflow-ui` (port 5001) or `./mlflow_ui.sh 5001` |

The full list is in [Known issues and gotchas](../README.md#known-issues-and-gotchas).
