# Report index

The report's sections live in this repository. Where an issue says "in the report", this index is the place to
look. It lists what is in the repository; anything marked as not in the repository is
recorded only where its row says.

## Project management and team roles

On 19 December 2026, the [Graduation Project 2 board](https://github.com/users/faresalawneh/projects/5)
showed seven issues across two milestones. Five were in progress, project management was Done,
and final submission and defence preparation remained in Todo. Each issue had an assignee,
status and milestone. The table summarizes GitHub assignments
across open and closed issues. Some tasks involved more than one contributor.

| Team member | Assigned responsibilities | GitHub issues |
|---|---|---|
| Fares Alawneh (@faresalawneh) | Repository management, project tracking, demo verification and release | [#28](https://github.com/faresalawneh/LLM-Graduation-Project/issues/28), [#32](https://github.com/faresalawneh/LLM-Graduation-Project/issues/32), [#33](https://github.com/faresalawneh/LLM-Graduation-Project/issues/33) |
| Mahmoud Al-Waqfi (@mahmoudalwaqfi) | Docker, CI, MLflow, testing, technology comparison, telemetry coverage and benchmark validity | [#29](https://github.com/faresalawneh/LLM-Graduation-Project/issues/29), [#30](https://github.com/faresalawneh/LLM-Graduation-Project/issues/30), [#31](https://github.com/faresalawneh/LLM-Graduation-Project/issues/31), [#34](https://github.com/faresalawneh/LLM-Graduation-Project/issues/34), [#36](https://github.com/faresalawneh/LLM-Graduation-Project/issues/36), [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52), [#104](https://github.com/faresalawneh/LLM-Graduation-Project/issues/104) |
| Abdelrahman Tahat (@aboodtahat) | Objectives, API, authentication, API testing, cloud decision, user documentation, literature review and system design | [#23](https://github.com/faresalawneh/LLM-Graduation-Project/issues/23), [#24](https://github.com/faresalawneh/LLM-Graduation-Project/issues/24), [#25](https://github.com/faresalawneh/LLM-Graduation-Project/issues/25), [#26](https://github.com/faresalawneh/LLM-Graduation-Project/issues/26), [#27](https://github.com/faresalawneh/LLM-Graduation-Project/issues/27), [#35](https://github.com/faresalawneh/LLM-Graduation-Project/issues/35), [#37](https://github.com/faresalawneh/LLM-Graduation-Project/issues/37) |
| All three members | Final deliverables and defence preparation | [#38](https://github.com/faresalawneh/LLM-Graduation-Project/issues/38) |

[GP2 demo readiness](https://github.com/faresalawneh/LLM-Graduation-Project/milestone/1) covers verification and release of the demo.
Fares owns the release and [asked Mahmoud to verify it on supported hardware](https://github.com/faresalawneh/LLM-Graduation-Project/issues/33#issuecomment-7873060147).
[GP2 final](https://github.com/faresalawneh/LLM-Graduation-Project/milestone/2) groups the remaining testing, evaluation, documentation
and submission tasks. Neither milestone had a confirmed due date.

The board shows [#32](https://github.com/faresalawneh/LLM-Graduation-Project/issues/32) as Done.
At capture time the milestone summary still counted it as open. The milestone percentages
cover only the issues assigned to each milestone.

![Milestone issues grouped by status with their assignees on 19 December 2026](evidence/screenshots_req10/01_project_board.jpg)

![Demo readiness and final delivery milestones on 19 December 2026](evidence/screenshots_req10/02_milestones.jpg)

[Contribution evidence](CONTRIBUTIONS.md) lists merged work per member; it holds the parts of Mahmoud Al-Waqfi and Abdelrahman Tahat so far.

## Introduction and design

| Section | What it covers |
|---|---|
| [Problem statement](../README.md#problem-statement) | The problem the system addresses. |
| [Measurable objectives](../README.md#measurable-objectives) | O1 to O5: metric, definition, target and how each is measured. |
| [MVP scope](../README.md#mvp-scope) | What is in and out of scope. |
| [Literature review](literature_review.md) | Serving engines, trace replay, latency metrics, LLM observability, GPU telemetry, benchmark validity and experiment tracking; the gap this project fills, with checked references and corrections to the GP1 chapter. |
| [Architecture](../README.md#architecture) | Components and the data flow between them. |
| [System design](system_design.md) | Use case, component, sequence (one load-test run) and deployment diagrams, each with a table tracing it to the code. |
| [Technology stack](tech_stack.md) | Components, versions, roles, reasons and alternatives; several team reasons are marked as gaps. |
| [Comparison criteria](tech_stack.md#comparison-criteria) | Compatibility, maintenance, security and licence per component in use. |
| [Advisory assessment](tech_stack.md#advisory-assessment) | Published advisories for the collector, MLflow, `ecdsa` and vLLM, and whether this setup meets their conditions. |
| [Identity management and roles](../README.md#identity-management-and-roles) | JWT authentication and the admin and viewer roles. |

## Running the system

| Section | What it covers |
|---|---|
| [User Guide](USER_GUIDE.md) | For operators: start the stack, run a load test, read the dashboards, look at runs in MLflow, use the API, troubleshooting. Includes the #35 screenshots. |
| [Hardware and environment requirements](../README.md#hardware-and-environment-requirements) | GPU, host and software the stack needs. |
| [Quickstart](../README.md#quickstart) | From clone to a first replay, the API and its tests. |
| [Run procedure (Manual runs)](../README.md#manual-runs) | `start_run.py`: preflight checks, the confirmation gate and the run types. |
| [Version lock](../README.md#manual-runs) | Local lock of the model and tokenizer commit and offline mode, in the same section. |
| [Clock procedure](load_test_results.md#clock-procedure) | Windows time sync, the clock measurement, the 0.5 % limit, the burst values and the earlier readings. |
| [Dev and demo environments](../README.md#dev-and-demo-environments) | How the two environments differ and how to reproduce the demo. |
| [Cloud and serverless services](../README.md#cloud-and-serverless-services) | Decision (#27): none used; why local Docker is enough, the hosted services used for development, and what a cloud deployment would look like. |
| [Services and ports](../README.md#services-and-ports) | What listens where. |
| [Results and artifacts](../README.md#results-and-artifacts) | Files a run writes. |
| [Scripts reference](../README.md#scripts-reference) | Each script, its inputs and outputs. |
| [CI/CD](../README.md#cicd) | The workflow that tests, scans and publishes the images. |
| [API reference](../README.md#api-reference) | Routes and access rules. |
| [API docs (OpenAPI export)](openapi.json) | The OpenAPI 3.1 document of the API, exported from the code and checked in CI; Swagger UI at `/docs` renders the same document. |

## Testing and results

| Section | What it covers |
|---|---|
| [Evaluation](EVALUATION.md) | The results of O1 to O5 together: setup, figures, what each one shows and does not show, threats to validity. |
| [Functional tests: coverage](test_coverage.md) | Every API route for each caller, with the pytest and Postman tests. |
| [Coverage gaps](test_coverage.md#gaps-no-test-in-pytest-or-postman) | The five route and caller cells without a test. |
| [Rejected-token cases](test_coverage.md#rejected-token-cases-all-expect-401) | Tokens the API must refuse. |
| [Phase 2 results](PHASE2_RESULTS.md) | O1, O2, O3 and O5 on the demo stack at commit `3012c64`, 2026-12-25: 3 steady and 2 burst runs, validity, limits. |
| [O1: request-to-dashboard delay](O1_DASHBOARD_DELAY.md) | Per-request delays on the rendered dashboard against 20 s, where the time goes, and why one run does not cover every start offset. |
| [O2: telemetry coverage](PHASE2_RESULTS.md#o2-telemetry-coverage) | Pass in all three steady runs, 8 of 8 required series. |
| [O3: steady-load latency](PHASE2_RESULTS.md#o3-steady-load-latency) | TTFT p95 of the three steady runs against 1,000 ms. |
| [O5: reproducibility](PHASE2_RESULTS.md#o5-reproducibility) | O5(a) met: coefficient of variation 7.30 % over 3 steady runs, target at most 15 %; O5(b) 0 restarts or out-of-memory kills in 5 runs. |
| [Load tests (advisory)](load_test_results.md) | Phase 1 steady and burst replays: environment, method and results. Development runs, not final evidence. |
| [O3 in Phase 1](load_test_results.md#o3-steady-load-latency) | TTFT p95 over three steady runs (advisory). |
| [O5 in Phase 1](load_test_results.md#o5-reproducibility) | Variation between the steady runs, and unflagged restarts (advisory). |
| [Request latency, steady against burst](load_test_results.md#why-request-latency-is-about-11-s-in-steady-and-14-s-in-the-burst) | Reply length explains most of the gap; the slower per-token time in the burst is unexplained. |
| [O2 coverage: method](../monitoring/scripts/o2_coverage.py) | Pass rule (no gap over 15 s), required series and known limit, in the script's description. A `steady` run logs the result to its MLflow run ([Scripts reference](../README.md#scripts-reference)). |
| [O2 coverage: results (advisory)](load_test_results.md#o1-o2-and-o4) | Status of O1, O2 and O4, including the merged O2 script's result on the Phase 1 steady runs. The run's output files are not in the repository. |

## Evidence

| Section | What it covers |
|---|---|
| [Evidence index](EVIDENCE.md) | Every evidence folder in the repository and every release archive: what it is, source run IDs, dates, checksums. Benchmark results are advisory. |
| [Project management (#32)](evidence/screenshots_req10/) | Board and milestone screenshots with [captions](evidence/screenshots_req10/README.md). |
| [Screenshots for the User Guide (#35)](evidence/screenshots_req13/) | Prometheus targets, both Grafana dashboards over the calibration burst, the MLflow run list, with captions ([README](evidence/screenshots_req13/README.md)). |
| [Paper evidence (FLLM 2026)](PAPER_EVIDENCE.md) | The paper's experiment archive in Google Drive (view-only links), how to restore it, and what to check before reusing it for O4. |
| [Run tools](../tools/README.md) | Local helper scripts used around the runs: evidence copy, clock sampler, Windows time fix and revert. |

## Findings

| Finding | Where |
|---|---|
| AIPerf 0.11.0 reader race, its patch and the stall guard | [Load test caveats](load_test_results.md#caveats), [Manual runs](../README.md#manual-runs) |
| WSL monotonic clock running fast in some tests | [Load test caveats](load_test_results.md#caveats), [Clock procedure](load_test_results.md#clock-procedure) |
| A 5 s scrape misses queueing | [Load test caveats](load_test_results.md#caveats) |
| OTel values staying flat; no `metric_expiration` | [Load test caveats](load_test_results.md#caveats), [collector config](../monitoring/otel/otel-collector-config.yml) |
| **Open finding:** flat OTel panels while vLLM's own TTFT changes; root cause unknown | [Load test caveats](load_test_results.md#caveats) |

## Open items

| Item | State | Tracked in |
|---|---|---|
| O1, request-to-dashboard delay | [Re-run of 2026-12-25](PHASE2_RESULTS.md#o1-request-to-dashboard-delay): MET for the one offset tested, 10 of 10 on the rendered dashboard, max 15.450 s against 20 s. [Write-up](O1_DASHBOARD_DELAY.md). [First run](evidence/o1/README.md): partly measured. [Method and tool](../monitoring/O1_DELAY.md). | [#115](https://github.com/faresalawneh/LLM-Graduation-Project/issues/115) |
| O4, fail-closed benchmark validity | [Checker and evaluation status](O4_VALIDITY.md); [dev protocol](../monitoring/FAIL_CLOSED_EXPERIMENTS.md#o4-benchmark-validity). Evaluated on the 10 archived paper runs: [results](O4_VALIDITY.md#results), verdict files in [`evidence/o4/v3/`](evidence/o4/v3/); 10 of 10 verdicts agree with the paper's Table IV. | [#129](https://github.com/faresalawneh/LLM-Graduation-Project/issues/129) |
| E1, `metric_expiration` | Decided: keep the default (5 minutes) and state it as a limitation ([load test caveats](load_test_results.md#caveats)). A repeated value counts as a sample; Phase 1 has unchanged stretches of up to about 235 s. | [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52#issuecomment-7386519212) |
| Project licence | No licence file; the [README](../README.md#license) says the university holds the IP rights. Team question. | [#36](https://github.com/faresalawneh/LLM-Graduation-Project/issues/36#issuecomment-7246371604) |
| Phase 2 evidence runs | Run on 2026-12-25 at commit `3012c64`, 3 steady and 2 burst, all valid: [results](PHASE2_RESULTS.md). Open: the `gp2-demo` tag on that commit. | [#33](https://github.com/faresalawneh/LLM-Graduation-Project/issues/33), [#34](https://github.com/faresalawneh/LLM-Graduation-Project/issues/34), [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52) |
| Also not built | See [Not implemented yet](../README.md#not-implemented-yet). | - |
