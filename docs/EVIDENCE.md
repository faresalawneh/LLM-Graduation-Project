# Evidence index

> **Phase 2:** the runs of 2026-12-25 on the demo stack at commit `3012c64` are in the topics `phase2` and `o1_rerun`
> and written up in [Phase 2 results](PHASE2_RESULTS.md). The `gp2-demo` tag on that commit is still open.
>
> **ADVISORY (all other topics).** The other benchmark evidence comes from Phase 1 development runs, the 2026-12-11 burst
> calibration, and CI and setup checks on one laptop (RTX 5060 Laptop GPU, WSL2). It is a reference, not
> the final evidence.

The results these files support are written up in [Load test results (Phase 1)](load_test_results.md) and
indexed in the [report index](REPORT.md).

The archived O4 files cover the retired early-warning experiment. They provide no verdicts
for the current benchmark-validity objective. The original filenames and checksums are preserved.

The project management screenshots are stored in this repository only. The earlier technical evidence is available in two places.

- **In this repository**, under [`docs/evidence/`](evidence/): small files (screenshots, summaries, check
  tables, O2 and historical alert results, clock readings, checksum lists and preflight outputs).
- **As assets of the GitHub Release
  [`evidence-2026-12-17`](https://github.com/faresalawneh/LLM-Graduation-Project/releases/tag/evidence-2026-12-17)**:
  one zip archive per topic. Each archive holds the topic's complete evidence folders, the small files
  included and unchanged, plus the raw files: vLLM logs, AIPerf logs and exports, console logs, CI logs, and
  for run topics the MLflow run folders with each run's parameters, tags and latest metrics
  (`mlflow/<run_id>/run_record.json`).

The FLLM paper's own experiment archive (Google Drive, view-only) is described in
[Paper evidence](PAPER_EVIDENCE.md).

Folder names are kept from the original evidence folders, so the run ID or timestamp in a name is the source.
Times in names end in `Z` (UTC) unless the file says otherwise. MLflow run names carry local time (UTC+3).

## Topics

| Topic (repo folder) | What | Source runs and checks | Dates | Archive |
|---|---|---|---|---|
| [`phase1_steady`](evidence/phase1_steady/) | Phase 1 steady replays: Grafana and MLflow screenshots, crash report, trace provenance and stack state per run; MLflow run-list screenshots; the setup smoke check. | MLflow `c896d6bf92ee43258f1e399e9ce5ac7b`, `f5b63687832a4ad9be7831a33b13d257`, `cd12498ef2ff4c0cb01fbdeacc5c0930` (steady); `bf4c46195bd54857b3afe86a1842e25e` (smoke, setup check); `ba4acf88da2b4c1fa1a104ec57b50873` (smoke, tagged `run_validity=excluded`, MLflow folder in the archive only) | 2026-11-27 to 2026-11-28 | `evidence-phase1_steady-2026-12-17.zip` |
| [`phase1_burst`](evidence/phase1_burst/) | Phase 1 burst replay: Grafana and MLflow screenshots, burst checks, the computed Phase 1 values (`phase1_computed_*.txt`), request-latency analysis; the first burst attempt without an MLflow run (partial AIPerf export); AIPerf reader-patch tests (`n1_tests_20261128`). | MLflow `aa90eb4e15474c28aa0398843b47de6f`; folder `burst_run1_nomlflow` (no MLflow run) | 2026-11-27 to 2026-11-28 | `evidence-phase1_burst-2026-12-17.zip` |
| [`calibration_burst`](evidence/calibration_burst/) | Burst concurrency calibration at 256: the failed start (stale Prometheus container, no request sent), the valid retry (Grafana, MLflow and Prometheus screenshots, historical alert checks, breach detail, clock samples), and the Queue Depth panel check after the panel fix (C16). | MLflow `4ea961a45dea4f4c9986ba076300b676`, benchmark 2026-12-11 15:05:07.222Z to 15:20:06.879Z; failed start `calib_burst_FAILED_20261211T145051Z` | 2026-12-11 | `evidence-calibration_burst-2026-12-17.zip` |
| [`o2_advisory`](evidence/o2_advisory/) | O2 coverage results (JSON and text) for the four Phase 1 runs, from two script versions; `SOURCE.txt` names each script commit. | Runs `c896d6bf`, `f5b63687`, `cd12498e`, `aa90eb4e`; scripts at `a4d4bbb` and `ca520bc` | 2026-11-28 | `evidence-o2_advisory-2026-12-17.zip` |
| [`phase2`](evidence/phase2/) | Phase 2 replays (O2, O3, O5): per run the validity checks, clock samples, console log, AIPerf summary, both Grafana dashboards and the MLflow page; the computed values (`results_summary.json`), the O5(a) rule fixed before steady 3 (`o5a_rule.txt`) and the checking scripts (`tools/`). | MLflow `335d50d7057a4216914df8156d201346`, `324dfa20d764414886a9284f26fec95c`, `3d8ef4373de24b3ca5ca6da91f451e35` (steady); `6228fe74a32740fe98203816f3693e29`, `48effaed40e349e69d0b6bad90b46ae3` (burst); code `3012c64` | 2026-12-25 | One `evidence-phase2_<run>-2026-12-25.zip` per run |
| [`o1_rerun`](evidence/o1_rerun/) | O1 re-run, result MET for the one offset tested: 10 requests 75 s apart, observer logs, per-request delays, offsets in the panel step, AIPerf records, clock checks, panel pictures; limits in its README. | Demo stack at `3012c64`, 2026-12-25 09:30:02Z to 09:43:55Z (#115) | 2026-12-25 | `evidence-o1_rerun-2026-12-25.zip` |
| [`o1`](evidence/o1/) | O1 request-to-dashboard delay: 10 requests 30 s apart, Grafana and Prometheus poller logs (1 s), per-request delays, AIPerf records, clock checks, dashboard screenshots; method and limits in its README. | Dev stack, AIPerf run 2026-12-20 22:08:25Z to 22:13:34Z (#115) | 2026-12-20 | Repository only |
| [`o4_sanity`](evidence/o4_sanity/) | Historical sanity check of the alert rule against the Phase 1 burst: no breach, no alert (`NOTES.txt`). | Run `aa90eb4e15474c28aa0398843b47de6f` | 2026-12-11 | `evidence-o4_sanity-2026-12-17.zip` |
| [`o4`](evidence/o4/) | O4 verdicts of the checker on the 10 archived paper runs: `v3/` (the current results: paper's collector, 10 GPU fields, full intervals), `harness/` (superseded: 13 fields, partial final interval required) and the top level (first evaluation, withdrawn telemetry setting), one JSON per run, and the clean-run tolerance; settings and derivations in [O4 validity](O4_VALIDITY.md#results). | Paper archive, session C, folders `burst_2026-08-13_0011` to `burst_2026-08-13_1540` | 2026-12-20 | Repository only |
| [`clock`](evidence/clock/) | Clock readings: WSL `CLOCK_MONOTONIC` against the Windows host, Windows time settings and offsets before and after the fix and the revert, `systemd-timesyncd` state, the clock sampler output of the 2026-11-28 burst. | 2026-11-28 burst `aa90eb4e`; 2026-12-11 pre-run checks and calibration | 2026-11-28, 2026-12-11 | `evidence-clock-2026-12-17.zip` |
| [`preflight`](evidence/preflight/) | `start_run.py --preflight` outputs, including the #83 override check (`preflight_pr83_*`, `NOTES.txt`). | Preflights of 2026-11-28 and 2026-12-11 | 2026-11-28, 2026-12-11 | `evidence-preflight-2026-12-17.zip` |
| [`ci_checks`](evidence/ci_checks/) | CI and image checks: `T1-29` (publish run 45436518566, Docker Hub tag pages), `T3-30` (CI run screenshots, local verification of `main` at `8c47738`, `4778b36`, `cc0ff1c`, `23f7550`, `7b24d33`, the intended Bandit failure run 48805998447, #87 before/after). | GitHub Actions runs named in each folder and file | 2026-11-28 to 2026-12-11 | `evidence-ci_checks-2026-12-17.zip` |
| [`screenshots_req10`](evidence/screenshots_req10/) | Project board, issue owners and milestones for #32. See the [captions](evidence/screenshots_req10/README.md). | GitHub Projects and repository milestones | 2026-12-19 | Repository only |
| [`screenshots_t33`](evidence/screenshots_t33/) | #33 demo verification at `3012c64`: Prometheus targets, both Grafana dashboards, API health and authenticated / unauthenticated metric responses; 5 of 5 checks PASS. | Demo stack (`inferscope-demo`) at `3012c64f6f80ef5a6ab91c4bdc50a0eed6fa1f60` | 2026-12-19 | Repository only |
| [`screenshots_req13`](evidence/screenshots_req13/) | The four #35 screenshots: Prometheus targets, both Grafana dashboards over the calibration window, MLflow run list. Captions in its [README](evidence/screenshots_req13/README.md). | Calibration run `4ea961a45dea4f4c9986ba076300b676`; live dev stack, no run | Captured 2026-12-17 | `evidence-screenshots_req13-2026-12-17.zip` |

## Release archives

Release: <https://github.com/faresalawneh/LLM-Graduation-Project/releases/tag/evidence-2026-12-17>. All ADVISORY.

| Archive | Size (bytes) | SHA-256 |
|---|---|---|
| [evidence-phase1_steady-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-phase1_steady-2026-12-17.zip) | 6810511 | `5f175b74fbb1759cadbcfd2d2e7111ed4905866b0da773baef63f7b157bf0cbd` |
| [evidence-phase1_burst-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-phase1_burst-2026-12-17.zip) | 55943820 | `d1b53a0a0139d58862330d6100c85ffc3601cd328f0cdca5a9eb9d86f33c5778` |
| [evidence-calibration_burst-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-calibration_burst-2026-12-17.zip) | 26665797 | `749c6dd8cf297235e047df0bbfd12124f0c631f8a1d5be88fa2904652848f760` |
| [evidence-o2_advisory-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-o2_advisory-2026-12-17.zip) | 13724 | `3c1d6fa84f6f6f186d8e51a2d5bf5f0a692269255a109dba45ad8282f4b8c407` |
| [evidence-o4_sanity-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-o4_sanity-2026-12-17.zip) | 3177 | `6d3e50402b3f880a883d7b0939103161eb5bde8ed2f9b0ca86081a3b7d209896` |
| [evidence-clock-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-clock-2026-12-17.zip) | 38260 | `a39d91a12788fbce010f32af40c81697c1fe6d82dc6c6d0a9dd5d9027d63ac0b` |
| [evidence-preflight-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-preflight-2026-12-17.zip) | 10215 | `38c806767a0c28590e2830c4ac7b4171304e7f9f4677c993a1c13e783d4e9053` |
| [evidence-ci_checks-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-ci_checks-2026-12-17.zip) | 1849872 | `b62950f83fe258cdab2286d605e7964e4c792f13fa414ce9c4edfa7667428492` |
| [evidence-screenshots_req13-2026-12-17.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-17/evidence-screenshots_req13-2026-12-17.zip) | 542852 | `cbd0b7eb7ce3df89515004de868a5ab68ad72d0292b85a7d408db8abbe8e8ade` |

Release: <https://github.com/faresalawneh/LLM-Graduation-Project/releases/tag/evidence-2026-12-25> (Phase 2 and the O1 re-run).

| Archive | Size (bytes) | SHA-256 |
|---|---|---|
| [evidence-o1_rerun-2026-12-25.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-25/evidence-o1_rerun-2026-12-25.zip) | 1271075 | `58f5fe1ddd16570fee64b2ac5289deaaf4307478295e9c763ff08cc0c6aa215e` |
| [evidence-phase2_burst1-2026-12-25.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-25/evidence-phase2_burst1-2026-12-25.zip) | 25635967 | `3b31864fab282dd4a34a70a4b0a6394b9e192611358eb4d418ee05f0825aacd0` |
| [evidence-phase2_burst2-2026-12-25.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-25/evidence-phase2_burst2-2026-12-25.zip) | 25690273 | `b58d256ca92fe11ba68f5ad5b878ed6c4c14d0f317b77f7fece391512c95f615` |
| [evidence-phase2_steady1-2026-12-25.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-25/evidence-phase2_steady1-2026-12-25.zip) | 2314712 | `c0ed16b0d5c10ec17ef121c065a628d2ca0268a4e30a75375eb437ef56e3b733` |
| [evidence-phase2_steady2-2026-12-25.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-25/evidence-phase2_steady2-2026-12-25.zip) | 2320362 | `dfdd53a0ef738480fffede3b5f9e309390cea9ab69052953e894dbc84a29117f` |
| [evidence-phase2_steady3-2026-12-25.zip](https://github.com/faresalawneh/LLM-Graduation-Project/releases/download/evidence-2026-12-25/evidence-phase2_steady3-2026-12-25.zip) | 2282169 | `d830ee488b36e68697e0ae8e117cfa67924204c1e59d7b886e66b30954d04d98` |

Inside each 2026-12-25 replay archive: `artifacts/` (the run directory), `run/` (console, vLLM log, checks, screenshots) and
`mlflow/<run_id>/run_record.json`; the O1 archive has `o1/`, `clock/` and the vLLM log. Home paths are replaced with `<home>`
and listed in `PATH_REPLACED.txt`; `SHA256SUMS_archive.txt` lists every other file.

Inside each 2026-12-17 archive: `evidence/` (the original evidence folders, unchanged), `mlflow/<run_id>/` for run
topics, and `SHA256SUMS_archive.txt` (every file in the archive).

## Verifying checksums

Release archives, after downloading them into one folder:

```bash
sha256sum -c <<'EOF'
5f175b74fbb1759cadbcfd2d2e7111ed4905866b0da773baef63f7b157bf0cbd  evidence-phase1_steady-2026-12-17.zip
d1b53a0a0139d58862330d6100c85ffc3601cd328f0cdca5a9eb9d86f33c5778  evidence-phase1_burst-2026-12-17.zip
749c6dd8cf297235e047df0bbfd12124f0c631f8a1d5be88fa2904652848f760  evidence-calibration_burst-2026-12-17.zip
3c1d6fa84f6f6f186d8e51a2d5bf5f0a692269255a109dba45ad8282f4b8c407  evidence-o2_advisory-2026-12-17.zip
6d3e50402b3f880a883d7b0939103161eb5bde8ed2f9b0ca86081a3b7d209896  evidence-o4_sanity-2026-12-17.zip
a39d91a12788fbce010f32af40c81697c1fe6d82dc6c6d0a9dd5d9027d63ac0b  evidence-clock-2026-12-17.zip
38c806767a0c28590e2830c4ac7b4171304e7f9f4677c993a1c13e783d4e9053  evidence-preflight-2026-12-17.zip
b62950f83fe258cdab2286d605e7964e4c792f13fa414ce9c4edfa7667428492  evidence-ci_checks-2026-12-17.zip
cbd0b7eb7ce3df89515004de868a5ab68ad72d0292b85a7d408db8abbe8e8ade  evidence-screenshots_req13-2026-12-17.zip
EOF
```

```bash
sha256sum -c <<'EOF'
58f5fe1ddd16570fee64b2ac5289deaaf4307478295e9c763ff08cc0c6aa215e  evidence-o1_rerun-2026-12-25.zip
3b31864fab282dd4a34a70a4b0a6394b9e192611358eb4d418ee05f0825aacd0  evidence-phase2_burst1-2026-12-25.zip
b58d256ca92fe11ba68f5ad5b878ed6c4c14d0f317b77f7fece391512c95f615  evidence-phase2_burst2-2026-12-25.zip
c0ed16b0d5c10ec17ef121c065a628d2ca0268a4e30a75375eb437ef56e3b733  evidence-phase2_steady1-2026-12-25.zip
dfdd53a0ef738480fffede3b5f9e309390cea9ab69052953e894dbc84a29117f  evidence-phase2_steady2-2026-12-25.zip
d830ee488b36e68697e0ae8e117cfa67924204c1e59d7b886e66b30954d04d98  evidence-phase2_steady3-2026-12-25.zip
EOF
```

Inside an unpacked archive, from its top folder: `sha256sum -c SHA256SUMS_archive.txt`. The checksum lists
that came with each evidence folder (`SHA256SUMS`, `SHA256SUMS.txt`, `SHA256SUMS_all.txt`) also verify there,
from that folder.

In this repository, from `docs/evidence/`: `sha256sum -c SHA256SUMS` checks every file published here. The
folders' own checksum lists do not all verify in the repository, for two reasons:

- they also list raw files that are only in the archives;
- 30 text files had the local home directory path replaced with `<home>`, and nothing else changed; they are
  listed in [`PATH_REPLACED.txt`](evidence/PATH_REPLACED.txt). Their originals are in the archives. The same was done to the Phase 2
  files listed there, in the 2026-12-25 archives as well.

## Not published

- Environment files (`.env`), their backups, drafts, the local work plan, and the AIPerf and Playwright venv.
- Files outside these topics: copies of GitHub posts and project-board snapshots, a local venv clean-up record.
- A first, incomplete screenshot attempt of 2026-12-17 (superseded by the files in `screenshots_req13`).

Run tools: [`tools/`](../tools/).
