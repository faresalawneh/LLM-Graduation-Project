# Literature review

Requirement: [#37](https://github.com/faresalawneh/LLM-Graduation-Project/issues/37) (course Guide §2.1).

This chapter updates Chapter 2 of the GP1 report for the system as it now stands. It keeps the GP1
structure (serving engines, workloads, observability, GPU telemetry, industry context, gap) and adds
three topics the GP2 system depends on: latency metrics and their standards, alerting, and experiment
tracking. Every source was checked again for this version. [Corrections to the GP1 chapter](#corrections-to-the-gp1-chapter)
lists what changed and why, so the same fixes can be made in the report.

Numbers in brackets refer to the [References](#references).

## Contents

1. [LLM serving engines](#1-llm-serving-engines)
2. [Workloads and trace replay](#2-workloads-and-trace-replay)
3. [Latency metrics for LLM serving](#3-latency-metrics-for-llm-serving)
4. [Observability systems for LLM inference](#4-observability-systems-for-llm-inference)
5. [GPU telemetry](#5-gpu-telemetry)
6. [Alerting and early warning](#6-alerting-and-early-warning)
7. [Experiment tracking and reproducibility](#7-experiment-tracking-and-reproducibility)
8. [Industry context](#8-industry-context)
9. [Summary and gap](#9-summary-and-gap)
10. [References](#references)
11. [Corrections to the GP1 chapter](#corrections-to-the-gp1-chapter)

## 1. LLM serving engines

An LLM generates its answer one token at a time, so a request occupies the GPU for many forward passes,
and requests in the same batch finish at different times. Orca [1] showed that scheduling whole requests
wastes capacity: finished requests wait for the rest of their batch, and new arrivals wait for the batch
to end. Its answer, **iteration-level scheduling**, re-forms the batch after every forward pass, so
requests join and leave continuously. This "continuous batching" is now standard in open-source serving
engines.

Continuous batching makes GPU memory the limit. Each running request keeps a key-value (KV) cache that
grows with every token, and earlier systems reserved one contiguous block per request, sized for the
longest possible output. Kwon et al. [2] measured that in such systems only about 20–38 % of the KV
cache memory held real token state; the rest was lost to reservation and fragmentation. **PagedAttention**
stores the cache in small fixed-size blocks allocated on demand, like pages of virtual memory, and their
vLLM engine used about 96 % of the cache for token state in the same experiment. More requests fit on
the GPU at once, which is where vLLM's throughput gain comes from.

Later work treats the two phases of a request separately. **Prefill** processes the whole prompt and
produces the first token; **decode** produces the remaining tokens one per step. Sarathi-Serve [3] showed
that when a long prefill joins a batch, the decodes of every running request stall, which shows up as
tail latency under load; it splits prefills into chunks to avoid this. DistServe [4] runs the two phases
on different GPUs and optimises **goodput**: the request rate a GPU can serve while meeting targets on
both time to first token and time per output token.

An independent benchmark of vLLM against Hugging Face TGI [5] reports up to 24 times higher throughput for
vLLM under high concurrency, with TGI showing lower tail latency in single-user interactive use.

**How this project uses it.** INFERSCOPE serves one model with vLLM (v0.9.2, on its V0 engine,
`VLLM_USE_V1=0`). The reasons are the ones above (PagedAttention and continuous batching make vLLM
representative of current serving), plus one specific to observability: vLLM exports its scheduler state
on a Prometheus `/metrics` endpoint, including requests running, requests waiting and KV cache usage.
Those gauges are the engine-side signals the dashboards show and the O4 alert uses. The prefill/decode
work explains two things seen in this project: why TTFT and per-token latency move differently under the
burst window, and why queueing (requests waiting for a slot) can begin before latency is high.

## 2. Workloads and trace replay

Serving systems behave differently under real traffic than under the fixed-rate, fixed-length load that
many benchmarks generate. BurstGPT [6] is the main public evidence. Wang et al. collected 10.31 million
request traces over 213 days from regional Azure OpenAI GPT services and found bursty, changing arrival
patterns and a relationship between request and response lengths that uniform generators do not
reproduce. In their evaluation, these variations exposed drops in efficiency, stability and reliability
of serving systems that synthetic load did not. Each trace row records a timestamp and the request and
response token counts, but not the text.

**Replaying a trace is now a standard feature.** GP1 wrote its own replay script and described
timestamp-exact replay as new. Since then NVIDIA's AIPerf [7], which replaced GenAI-Perf, has added
fixed-schedule trace replay as a built-in mode, alongside other public trace formats. INFERSCOPE now uses
AIPerf for replay (`--custom-dataset-type burst_gpt_trace --fixed-schedule`). The project's contribution is
therefore not the replay itself but what is measured around it (Section 9).

**What a replay can and cannot reproduce.** A trace stores token counts, not prompts, so the replay tool
has to generate prompt text of the right length, and the model's actual output length depends on the
prompt and on whether generation is capped. A replayed window is therefore the traced *arrival pattern
and request sizes*, not the traced workload itself. The replay also depends on the client keeping up:
if the load generator falls behind, the server sees a different arrival pattern from the trace. This
project checks both effects on every run: a clock check compares the WSL clock with the Windows host
timer, and a stall guard marks the run invalid if AIPerf stops dispatching (exit code 86,
[Manual runs](../README.md#manual-runs)).

## 3. Latency metrics for LLM serving

Web services are usually judged by response time and error rate. For streamed LLM output this hides what
the user experiences, because the answer arrives as a stream of tokens. The serving literature splits
latency into **time to first token (TTFT)**, mostly prefill plus any queueing, and **time per output token
(TPOT)**, the decode speed; end-to-end latency is roughly TTFT plus TPOT times the number of output tokens
[4]. Interactive chat is most sensitive to TTFT [4]. A practitioner article [8] makes the same point for
testing: a response that starts after 400 ms and finishes after 8 s can feel faster than one returned
whole after 3 s, so load tests should track TTFT and tail latency (P95, P99) and queue wait, not only
averages. This is a blog post rather than peer-reviewed work, and it is cited here only for that framing.

These metrics are being standardised. The OpenTelemetry semantic conventions for generative AI [9] define
server-side histograms for TTFT (`gen_ai.server.time_to_first_token`), time per output token and request
duration, and client-side equivalents. The conventions are still marked as in development.

**How this project uses it.** The dashboards and objectives use TTFT and end-to-end latency, both from
vLLM's own histograms, with P50 to P99 tiles (objectives O3 and O4). AIPerf's client-side values reach
Prometheus through the OpenTelemetry Collector under the project's own names (`ttft_ms`,
`request_latency_ms`, `throughput_tokens_per_sec`), not the semantic-convention names; adopting those names
is possible future work once the conventions are stable.

## 4. Observability systems for LLM inference

**LatencyPrism** [10] is the closest published system on the latency side. It monitors LLM inference
without code changes or service restarts, at batch level and in real time, and separates latency changes
caused by the workload from anomalies caused by an underlying fault, with an F1 score of 0.98. It has run
across thousands of accelerators for more than six months. It works at the software layer: it explains
*where* in the serving pipeline time went, not what the GPU hardware was doing at that moment.

A 2026 analysis of AI observability by Sisodia [11] organises recent research into a five-layer taxonomy,
from model confidence calibration and internal-state probes through chain-of-thought monitoring to cloud
operations and inference-level tracing. It finds that each layer has matured on its own and that linking
model-level signals with infrastructure anomalies is the main open problem.

General-purpose monitoring (Prometheus, Grafana) can store and plot any metric but knows nothing about
TTFT, KV cache or batching; that knowledge has to come from the serving engine and from how the metrics
are chosen and combined.

**Position of this project.** INFERSCOPE does not decompose latency the way LatencyPrism does, and it does
not cover the model-level layers in [11]. It covers the two lowest layers for one GPU: engine state and
latency from vLLM and the load generator, and hardware state from the GPU, in one Prometheus instance and
on one Grafana time axis.

## 5. GPU telemetry

NVIDIA's Data Center GPU Manager (DCGM) [12] is the standard tool for GPU health and telemetry in
clusters. Its Prometheus exporter publishes fields such as SM clock, framebuffer memory, power and
temperature, so GPU metrics can sit next to application metrics in the same monitoring stack.

GPU telemetry depends on the platform. GP1 ran on a Tesla P40 (Pascal), where the GPU utilisation field
read zero under load, and the team used SM clock as a proxy for activity. GP2 runs on an RTX 5060 Laptop
GPU under WSL2, where NVIDIA documents a reduced `nvidia-smi` feature set [13] and DCGM does not run. The
project therefore uses its own exporter built on NVML, the library underneath both tools, which publishes
the same `DCGM_FI_DEV_*` metric names so the dashboards and queries did not change
([Known issues and gotchas](../README.md#known-issues-and-gotchas)). SM clock remains the activity proxy;
power and temperature are reported when the WSL2 driver provides them; DCGM's profiling counters are out
of scope.

The design point from GP1 still holds: hardware telemetry describes the device, not the workload. A high
SM clock or a full framebuffer does not say whether requests are queueing. Under vLLM the framebuffer
reading is dominated by the KV cache that vLLM reserves at start-up (85 % of GPU memory in this project),
so it hardly moves during a run; the engine's own KV cache usage gauge is the signal that does.

## 6. Alerting and early warning

The established practice for alerting is to alert on service level objectives (SLOs), not on raw
resource metrics. The Google SRE Workbook [14] recommends alerting on the rate at which the error budget
is consumed (burn rate), with a short and a long window, so that alerts are both fast and not noisy. An
SLO alert fires because the user-visible objective is already being missed.

Early warning asks a different question: can an internal signal announce a coming SLO breach early
enough to act on it? Serving research gives reasons to expect it can. Queueing and KV cache pressure come
before TTFT growth in the mechanisms described in Section 1, and scheduling systems such as Orca and
Sarathi-Serve act on exactly this engine state.

**How this project uses it.** Objective O4 tests one simple leading indicator. The alert
`VllmRequestsWaiting` fires when vLLM has at least one waiting request for 3 s, and the lead time is
measured against the first request whose TTFT exceeds 1,000 ms in the burst window; the steady window
must produce no firings. The rule and its thresholds were fixed before the runs ([#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52)).
Burn-rate alerting would need a longer run and a defined error budget, and acting on the warning (load
shedding, autoscaling) is out of scope for the MVP.

## 7. Experiment tracking and reproducibility

Performance results are only useful if the run that produced them can be identified and repeated. MLflow
[15] was built for this problem in machine learning: it records each run's parameters, metrics and output
files so that runs can be compared and reproduced. INFERSCOPE logs every load-test run to MLflow with the
model and image versions, the trace, the AIPerf summary, the O2/O4 results and a count of vLLM restarts
during the run, and marks runs that fail a validity check. Objective O5 uses these records to measure how
much TTFT P95 varies across repeated steady runs.

## 8. Industry context

Datadog's State of AI Engineering 2026 report [16], based on telemetry from production AI applications of
its customers, found that about 5 % of AI model requests fail in production and that nearly 60 % of those
failures are caused by capacity limits, not by the models. The report presents operational complexity as
the main barrier to running AI reliably at scale. When capacity is the main cause of failure, operators
need to see what is using capacity (queues, KV cache, GPU state), which is the view this project builds
for a single server.

## 9. Summary and gap

- Serving engines solved much of the throughput problem with continuous batching and PagedAttention, and
  expose their scheduler state as metrics [1]–[4].
- Real traces such as BurstGPT show that bursty traffic breaks assumptions behind synthetic benchmarks
  [6], and trace replay is now a built-in feature of standard benchmarking tools [7].
- TTFT and tail latency are the accepted user-facing metrics [4], [8], and are being standardised in
  OpenTelemetry [9].
- LLM observability research decomposes latency [10] and argues for linking layers [11]; DCGM-style GPU
  telemetry is mature but sees only the device [12].
- SLO alerting is established practice [14]; experiment tracking makes runs comparable [15].

What the reviewed work does not provide is a small, reproducible setup that a team can run on one GPU and
that does all of the following together: replays a real traffic trace at its recorded arrival times, puts
engine state, client-side latency and GPU telemetry on one time axis, checks each run for replay and
measurement validity, records every run for comparison, and tests in advance whether an engine-side signal
warns of TTFT degradation before it becomes severe. That combination, and the evidence of how well it
works on consumer hardware, is this project's contribution. The individual components are existing tools;
the contribution is their integration, the validity checks, and the measured objectives O1–O5.

## References

[1] G.-I. Yu, J. S. Jeong, G.-W. Kim, S. Kim, and B.-G. Chun, "Orca: A distributed serving system for
Transformer-based generative models," in *Proc. 16th USENIX Symp. Operating Systems Design and
Implementation (OSDI 22)*, Carlsbad, CA, USA, 2022, pp. 521–538. Available:
https://www.usenix.org/conference/osdi22/presentation/yu

[2] W. Kwon, Z. Li, S. Zhuang, Y. Sheng, L. Zheng, C. H. Yu, J. E. Gonzalez, H. Zhang, and I. Stoica,
"Efficient memory management for large language model serving with PagedAttention," in *Proc. 29th ACM
Symp. Operating Systems Principles (SOSP '23)*, Koblenz, Germany, 2023, doi: 10.1145/3600006.3613165.

[3] A. Agrawal, N. Kedia, A. Panwar, J. Mohan, N. Kwatra, B. S. Gulavani, A. Tumanov, and R. Ramjee,
"Taming throughput-latency tradeoff in LLM inference with Sarathi-Serve," in *Proc. 18th USENIX Symp.
Operating Systems Design and Implementation (OSDI 24)*, Santa Clara, CA, USA, 2024. Available:
https://www.usenix.org/conference/osdi24/presentation/agrawal

[4] Y. Zhong, S. Liu, J. Chen, J. Hu, Y. Zhu, X. Liu, X. Jin, and H. Zhang, "DistServe: Disaggregating
prefill and decoding for goodput-optimized large language model serving," in *Proc. 18th USENIX Symp.
Operating Systems Design and Implementation (OSDI 24)*, Santa Clara, CA, USA, 2024. Available:
https://www.usenix.org/conference/osdi24/presentation/zhong-yinmin

[5] S. Kolluru, "Comparative analysis of large language model inference serving systems: A performance
study of vLLM and HuggingFace TGI," arXiv:2511.17593, Nov. 2025. Available: https://arxiv.org/abs/2511.17593

[6] Y. Wang, Y. Chen, Z. Li, X. Kang, Y. Fang, Y. Zhou, Y. Zheng, Z. Tang, X. He, R. Guo, X. Wang,
Q. Wang, A. C. Zhou, and X. Chu, "BurstGPT: A real-world workload dataset to optimize LLM serving
systems," in *Proc. 31st ACM SIGKDD Conf. Knowledge Discovery and Data Mining (KDD 2025)*, Toronto, ON,
Canada, 2025, pp. 5831–5841. Available: https://arxiv.org/abs/2401.17644

[7] NVIDIA, "AIPerf," GitHub repository and documentation. Available: https://github.com/ai-dynamo/aiperf
and https://docs.nvidia.com/aiperf/ (project uses version 0.11.0); see also NVIDIA Technical Blog,
"Benchmarking LLM inference at scale with AIPerf." Available:
https://developer.nvidia.com/blog/benchmarking-llm-inference-at-scale-with-aiperf

[8] Gokuleswarann, "Performance engineering for AI applications: What changes, what breaks, and how to
test it right," *Medium*, May 24, 2026. Available:
https://medium.com/@gokuleswarann/performance-engineering-for-ai-applications-what-changes-what-breaks-and-how-to-test-it-right-5db8b7a56733

[9] OpenTelemetry, "Semantic conventions for generative AI metrics," status: Development. Available:
https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md

[10] Y. Du, J. Ren, X. Sun, T. Zhou, H. Zhou, R. Ma, and D. Zhang, "LatencyPrism: Online non-intrusive
latency sculpting for SLO-guaranteed LLM inference," arXiv:2601.09258, Jan. 2026. Available:
https://arxiv.org/abs/2601.09258

[11] T. Sisodia, "AI observability for large language model systems: A multi-layer analysis of
monitoring approaches …," arXiv:2604.26152, Apr. 2026. Available: https://arxiv.org/abs/2604.26152
(the title continues past this point; copy it in full from the arXiv page for the report).

[12] NVIDIA, "NVIDIA Data Center GPU Manager (DCGM)." Available: https://developer.nvidia.com/dcgm

[13] NVIDIA, "CUDA on WSL user guide." Available: https://docs.nvidia.com/cuda/wsl-user-guide/

[14] B. Beyer, N. R. Murphy, D. K. Rensin, K. Kawahara, and S. Thorne, Eds., "Alerting on SLOs," ch. 5 in
*The Site Reliability Workbook*. Sebastopol, CA, USA: O'Reilly, 2018. Available:
https://sre.google/workbook/alerting-on-slos/

[15] M. Zaharia, A. Chen, A. Davidson, A. Ghodsi, S. A. Hong, A. Konwinski, S. Murching, T. Nykodym,
P. Ogilvie, M. Parkhe, F. Xie, and C. Zumar, "Accelerating the machine learning lifecycle with MLflow,"
*IEEE Data Eng. Bull.*, vol. 41, no. 4, pp. 39–45, Dec. 2018.

[16] Datadog, "State of AI Engineering 2026," Apr. 2026. Available:
https://www.datadoghq.com/state-of-ai-engineering/

## Corrections to the GP1 chapter

Checked against the sources in December 2026. The report's Chapter 2 should take these changes.

| GP1 text | Problem | Change |
|---|---|---|
| [2] cited for "60 to 80 % of KV cache memory is wasted" and "under 4 %" | Those measurements are from the vLLM paper (Kwon et al., SOSP '23), not the vLLM-vs-TGI comparison | Cite [2] here (PagedAttention) for memory waste; keep the comparison paper for the 24× figure only |
| [2] title and missing author | Actual title is "Comparative Analysis of Large Language Model Inference Serving Systems: A Performance Study of vLLM and HuggingFace TGI", by S. Kolluru | Use [5] here |
| [3] "R. Sisodia, Multi-Layer Observability for AI Systems: A Survey of Approaches Across the Inference Stack" | Author is Twinkll Sisodia and the title differs; the paper is a five-layer taxonomy from confidence calibration to infrastructure tracing, not a survey of inference-stack monitoring | Use [11] here and describe it as in Section 4 |
| [4] "LatencyPrism: Zero-Intrusion Multi-Platform Latency Decomposition for LLM Inference" | Actual title is "LatencyPrism: Online Non-intrusive Latency Sculpting for SLO-Guaranteed LLM Inference" | Use [10] here |
| [7] "Dynamic Scheduling and Autoscaling for LLM Inference in Edge-Cloud Environments", *Sensors*, 2024, and its figures (bursts 47 % of the time, 2.3 s average) | No paper with this title, year and these figures could be found | Remove the citation and the figures |
| [8] "Adaptive Load Balancing and Request Scheduling for LLM Serving", IJSATE, 2024 (61 % improvement) | Could not be found | Remove the citation and the figure |
| "To our knowledge, no published … project … has combined BurstGPT timestamp replay with real-time GPU telemetry" | Timestamp replay is now a built-in AIPerf mode, which this project uses | State the contribution as in Section 9 |
| GPU utilisation reads 0 "because of the Pascal architecture" | Stated without a source; it was an observation on the P40 | Present it as an observation; for GP2 the reason is WSL2 (Section 5) |
| Platform: Tesla P40, vLLM v0.6.6, facebook/opt-125m, Pushgateway | GP2 runs vLLM v0.9.2 with Qwen2.5-1.5B-Instruct on an RTX 5060 Laptop GPU, and AIPerf sends metrics through the OpenTelemetry Collector | Update the platform wherever Chapter 2 refers to it |
| [9] Medium article | It exists (May 24, 2026), but it is a blog post | Keep it only for the TTFT framing, and do not use it as evidence for measured claims |
