# Run tools (local helpers)

Helper scripts used on the GPU laptop around the Phase 1 runs and the 2026-12-11 calibration burst. They are
not part of the stack, CI or the tests. They are kept here so the evidence in [`docs/EVIDENCE.md`](../docs/EVIDENCE.md)
can be traced to the scripts that produced it. They were written for one machine: paths below are the ones
the scripts expect.

**Requirements.** Windows 11 with WSL2 (Ubuntu 24.04), the repository at `~/LLM-Graduation-Project`, Docker
Desktop with WSL integration, Python 3.12 in WSL. The Windows scripts need Windows PowerShell 5.1
(`powershell.exe`, reachable from WSL) and an administrator account.

| Tool | Purpose | Usage | Needs |
|---|---|---|---|
| `keep_evidence.sh` | Copies one run's evidence into a folder: AIPerf log, trace provenance, stack state, vLLM events (all, and those inside the run window), the crash report block from the console logs, and a `SHA256SUMS.txt`. Copies only; never moves, deletes or overwrites. | `tools/keep_evidence.sh <mlflow_run_id> <out_dir>` | WSL; the MLflow store at `~/LLM-Graduation-Project/mlruns/mlflow.db`; console logs in `~/gp2-notes/evidence/T5-31/` |
| `clock_sampler.py` | Samples WSL `CLOCK_MONOTONIC` against the Windows performance counter during a run, one JSON line per interval (skew in %, round trips). Stop it with SIGTERM. Since PR #100 `start_run.py` samples the clock itself; this is the earlier stand-alone tool used for the 2026-11-28 burst. | `python3 tools/clock_sampler.py <out.jsonl> [interval_s=60]` | WSL with `powershell.exe` on the path (Windows host) |
| `run_elevated.sh` | Runs one PowerShell script elevated from WSL (Windows UAC prompt) and prints `ELEVATED_EXIT=<code>` or `ELEVATION_FAILED`. | `tools/run_elevated.sh <script.ps1>` | WSL; Windows PowerShell at `C:\Windows\System32\WindowsPowerShell\v1.0\`; `iconv`, `base64` |
| `windows_time_fix.ps1` | Card P1: sets `w32time` to Automatic and starts it, sets the peers `time.windows.com` and `ntp.ubuntu.com`, forces a resync, logs `w32tm /query /status` to `%TEMP%\gp2_time_fix.log`. Exit 1 on any failure. It can exit 0 without a real resync: read the log. | `tools/run_elevated.sh tools/windows_time_fix.ps1` | Elevated Windows PowerShell |
| `windows_time_revert.ps1` | Restores the before-state recorded on 2026-11-28 (service Stopped, StartType Manual, `NtpServer` `time.windows.com,0x9`, `Type` `NTP`). Log in `%TEMP%\gp2_time_revert.log`. | `tools/run_elevated.sh tools/windows_time_revert.ps1` | Elevated Windows PowerShell |
| `windows_time_revert_20261211T150319Z.ps1` | Restores the before-state recorded on 2026-12-11 (service Running, StartType Manual, same `NtpServer` and `Type`). | `tools/run_elevated.sh tools/windows_time_revert_20261211T150319Z.ps1` | Elevated Windows PowerShell |
| `capture_run.py` | Screenshots both Grafana dashboards over a run's AIPerf benchmark window (full height, with a per-panel data check) and the run's MLflow page until every version-lock parameter has been on screen; writes `panels.json` (or `mlflow_capture.json` with `--mlflow-only`). Never overwrites a file. The Grafana password is read from `monitoring/.env` at run time and sent only in the login request body; it is never printed or passed on a command line. | `python3 tools/capture_run.py <mlflow_run_id> <out_dir> [--mlflow-only]` | WSL; the dev stack up (Grafana); MLflow store at `~/LLM-Graduation-Project/mlruns/`; Python with `playwright`. It sets `PLAYWRIGHT_BROWSERS_PATH=tools/ms-playwright` and adds `tools/libs/usr/lib/x86_64-linux-gnu` to `LD_LIBRARY_PATH` (Chromium and its libraries were unpacked there locally; neither is in the repository) |
| `windows_time_state.ps1` | Read-only: prints the Windows time settings in a fixed order (`w32tm` configuration, source and status, the service, the two registry values), so two captures can be compared. | `powershell.exe -NoProfile -File "$(wslpath -w tools/windows_time_state.ps1)"` | Windows PowerShell (no elevation) |

Check which revert script matches the machine's own before-state first: the two record different service states.
The full clock procedure, including stopping and starting `systemd-timesyncd` in WSL, is in
[Clock procedure](../docs/load_test_results.md#clock-procedure).
