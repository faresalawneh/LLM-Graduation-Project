# Paper evidence (FLLM 2026)

The O4 objective now follows the project paper *Fail-Closed Benchmarking* ([literature review, reference 14](literature_review.md#references), [#52](https://github.com/faresalawneh/LLM-Graduation-Project/issues/52)).
The paper's experiments ran on the same laptop as the GP2 runs (RTX 5060 Laptop GPU, WSL2). Their archive is in
Google Drive, shared view-only with anyone who has the link:

| Folder | Link | What it holds |
|---|---|---|
| `00_START_HERE` | [Drive folder](https://drive.google.com/drive/folders/1wj9XNEJTcLlaOVPPCng5SiXs72WGBeOm) | `README.md` and `RESTORE.md` (how to restore), `restore.sh`, `SHA256SUMS` for every archived file, `docker_image_digests.txt`, `environment/` (`machine.txt`, Python environment freezes) |
| `LLM-Graduation-Project` | [Drive folder](https://drive.google.com/drive/folders/1aveZUxGfl3Aje5luq5A-HYy8UNe3UeRQ) | `LLM-Graduation-Project.tar.gz` (about 615 MB): the code, git history, experiment results, final PDF, reports and Docker telemetry for the FLLM paper and the graduation project. `_extras/`: the camera-ready PDF and the Docker volumes (Prometheus, Grafana) |

The descriptions above come from the archive's own `README.md`. The code side of the experiments is also in this
repository as the tag `archive/waqfi-experiments-fllm` (`166d3bc`); [#114](https://github.com/faresalawneh/LLM-Graduation-Project/pull/114)
took the fail-closed tooling from it ([monitoring/FAIL_CLOSED_EXPERIMENTS.md](../monitoring/FAIL_CLOSED_EXPERIMENTS.md)).

## Restoring

Download `00_START_HERE` and the `LLM-Graduation-Project` folder into one folder. In a Linux or WSL2 shell, from that
folder, check the files and extract the archive where `LLM-Graduation-Project` does not exist yet:

```bash
grep -F "  ./LLM-Graduation-Project/" 00_START_HERE/SHA256SUMS | grep -vE "G1_Project_documents|GP1_slides_recovered" | sha256sum -c -
tar -xzf LLM-Graduation-Project/LLM-Graduation-Project.tar.gz -C /path/to/new/folder
```

`restore.sh fllm` stops at its checksum step: `SHA256SUMS` still lists the GP1 documents and slides, which were removed
from the shared folder on 2026-12-25 because they hold personal data.

For the FLLM Python environment, create a venv and install `environment/python_aiperf_env_freeze.txt`.

## Before reusing it for O4

- **Inventory.** What the archive holds per condition, and what is missing, is listed in
  [O4: paper runs available](O4_VALIDITY.md#paper-runs-available) and [#118](https://github.com/faresalawneh/LLM-Graduation-Project/issues/118).
- **vLLM version label.** `RESTORE.md` lists `vllm/vllm-openai:v0.9.2`, while `docker_image_digests.txt` labels the
  pulled digest `sha256:8a69ffad…` as `v0.30.0`. The runs' own records name v0.9.2, digest `sha256:37cd5bd1…`
  ([#118](https://github.com/faresalawneh/LLM-Graduation-Project/issues/118)).
- **Same machine, different harness.** The model revision (`989aa79…`), AIPerf 0.11.0 and the laptop match GP2.
  The GP2 harness differs (AIPerf reader patch, version lock, the fault tooling from #114). Using the paper's runs
  for the O4 evaluation instead of new GP2 runs was accepted in [#129](https://github.com/faresalawneh/LLM-Graduation-Project/issues/129).
