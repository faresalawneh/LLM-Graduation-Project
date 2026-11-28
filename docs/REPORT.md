# Report index

The report's sections live in this repository. Where an issue says "in the report", this index is the place to
look. It lists what is in the repository at `main` @ `04d9acd`; anything marked as not in the repository is
recorded only where its row says.

## Introduction and design

| Section | What it covers |
|---|---|
| [Problem statement](../README.md#problem-statement) | The problem the system addresses. |
| [Measurable objectives](../README.md#measurable-objectives) | O1 to O5: metric, definition, target and how each is measured. |
| [MVP scope](../README.md#mvp-scope) | What is in and out of scope. |
| [Architecture](../README.md#architecture) | Components and the data flow between them. |
| [Technology stack](tech_stack.md) | Components, versions, roles, reasons and alternatives; several team reasons are marked as gaps. |
| [Comparison criteria](tech_stack.md#comparison-criteria) | Compatibility, maintenance, security and licence per component in use. |
| [Advisory assessment](tech_stack.md#advisory-assessment) | Published advisories for the collector, MLflow, `ecdsa` and vLLM, and whether this setup meets their conditions. |
| [Identity management and roles](../README.md#identity-management-and-roles) | JWT authentication and the admin and viewer roles. |

## Running the system

| Section | What it covers |
|---|---|
| [Hardware and environment requirements](../README.md#hardware-and-environment-requirements) | GPU, host and software the stack needs. |
| [Quickstart](../README.md#quickstart) | From clone to a first replay, the API and its tests. |
| [Run procedure (Manual runs)](../README.md#manual-runs) | `start_run.py`: preflight checks, the confirmation gate and the run types. |
| [Version lock](../README.md#manual-runs) | Local lock of the model and tokenizer commit and offline mode, in the same section. |
| [Clock procedure](load_test_results.md#caveats) | What was done to the clock for the burst run. The step-by-step procedure and its scripts are not in the repository. |
| [Dev and demo environments](../README.md#dev-and-demo-environments) | How the two environments differ and how to reproduce the demo. |
| [Services and ports](../README.md#services-and-ports) | What listens where. |
| [Results and artifacts](../README.md#results-and-artifacts) | Files a run writes. |
| [Scripts reference](../README.md#scripts-reference) | Each script, its inputs and outputs. |
| [CI/CD](../README.md#cicd) | The workflow that tests, scans and publishes the images. |
| [API reference](../README.md#api-reference) | Routes and access rules. |

## Testing and results

| Section | What it covers |
|---|---|
| [Functional tests: coverage](test_coverage.md) | Every API route for each caller, with the pytest and Postman tests. |
| [Coverage gaps](test_coverage.md#gaps-no-test-in-pytest-or-postman) | The five route and caller cells without a test. |
| [Rejected-token cases](test_coverage.md#rejected-token-cases-all-expect-401) | Tokens the API must refuse. |
| [Load tests (advisory)](load_test_results.md) | Phase 1 steady and burst replays: environment, method and results. Development runs, not final evidence. |
| [O3: steady-load latency](load_test_results.md#o3-steady-load-latency) | TTFT p95 over three steady runs (advisory). |
| [O5: reproducibility](load_test_results.md#o5-reproducibility) | Variation between the steady runs, and unflagged restarts (advisory). |
| [Request latency, steady against burst](load_test_results.md#why-request-latency-is-about-11-s-in-steady-and-14-s-in-the-burst) | Reply length explains most of the gap; the slower per-token time in the burst is unexplained. |
| [O2 coverage: method](../monitoring/scripts/o2_coverage.py) | Pass rule (no gap over 15 s), required series and known limit, in the script's description. A `steady` run logs the result to its MLflow run ([Scripts reference](../README.md#scripts-reference)). |
| [O2 coverage: results (advisory)](load_test_results.md#o1-o2-and-o4) | Status of O1, O2 and O4. Its note that the O2 script is not merged is out of date ([PR #73](https://github.com/faresalawneh/LLM-Graduation-Project/pull/73)). Output of the merged script on Phase 1 is not in the repository. |

## Findings

| Finding | Where |
|---|---|
| AIPerf 0.11.0 reader race, its patch and the stall guard | [Load test caveats](load_test_results.md#caveats), [Manual runs](../README.md#manual-runs) |
| WSL monotonic clock running fast in some tests | [Load test caveats](load_test_results.md#caveats) |
| A 5 s scrape misses queueing | [Load test caveats](load_test_results.md#caveats) |
| OTel values staying flat; no `metric_expiration` | [Load test caveats](load_test_results.md#caveats), [collector config](../monitoring/otel/otel-collector-config.yml) |

## Open items

| Item | State | Tracked in |
|---|---|---|
| O4, early warning | Not started; the queue threshold, TTFT limit and time basis need agreement. | [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52#issuecomment-7244676637) |
| E1, `metric_expiration` | Team question: set a short value, or state the limit. | [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52#issuecomment-7246372804) |
| Project licence | No licence file; the [README](../README.md#license) says the university holds the IP rights. Team question. | [#36](https://github.com/faresalawneh/LLM-Graduation-Project/issues/36#issuecomment-7246371604) |
| Phase 2 evidence runs | Not run; they follow the `gp2-demo` tag ([load tests](load_test_results.md)). | [#33](https://github.com/faresalawneh/LLM-Graduation-Project/issues/33), [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52) |
| Also not built | See [Not implemented yet](../README.md#not-implemented-yet). | - |
