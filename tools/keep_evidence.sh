#!/usr/bin/env bash
# Copy one run's evidence into out_dir (local tool). Copies only: never moves
# or deletes an original, and never overwrites a file already in out_dir.
# Usage: keep_evidence.sh <mlflow_run_id> <out_dir>
set -euo pipefail

[ $# -eq 2 ] || { echo "usage: $0 <mlflow_run_id> <out_dir>" >&2; exit 2; }
RUN_ID="$1"
OUT="$2"
REPO="${HOME}/LLM-Graduation-Project"
EVIDENCE="${HOME}/gp2-notes/evidence/T5-31"
mkdir -p "${OUT}"

python3 -I - "${RUN_ID}" "${OUT}" "${REPO}" "${EVIDENCE}" <<'PYEOF'
import hashlib, json, re, shutil, sqlite3, sys
from datetime import datetime
from pathlib import Path

run_id, out, repo, evidence = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
db = sqlite3.connect(f"file:{repo}/mlruns/mlflow.db?mode=ro", uri=True)
row = db.execute("select end_time from runs where run_uuid=?", (run_id,)).fetchone()
if row is None:
    sys.exit(f"no MLflow run {run_id}")
params = dict(db.execute("select key,value from params where run_uuid=?", (run_id,)))
run_dir = Path(params["artifact_dir"])
missing = []

def copy(source, name):
    target = out / name
    if not source.is_file():
        missing.append(f"{name} (not found: {source})")
    elif target.exists():
        if target.read_bytes() != source.read_bytes():
            missing.append(f"{name} (already in out_dir with different content)")
    else:
        shutil.copyfile(source, target)

copy(run_dir / "logs/aiperf.log", "aiperf.log")
copy(Path(params["trace_file"]).parent / "trace_provenance.json", "trace_provenance.json")
# The state file is shared by all runs: this is its content at copy time.
copy(repo / "monitoring/logs/stack_state.json", "stack_state_at_copy_time.json")
copy(repo / "monitoring/logs/vllm_events.jsonl", "vllm_events_full.jsonl")

# Events inside this run's window: replay start to the end of MLflow logging.
start = datetime.strptime(params["start_time"], "%Y-%m-%dT%H:%M:%S%z").timestamp()
end = row[0] / 1000
events = repo / "monitoring/logs/vllm_events.jsonl"
inside = [l for l in events.read_text().splitlines()
          if l.strip() and start <= json.loads(l)["time"] <= end + 1]
(out / "vllm_events_in_run_window.jsonl").write_text("".join(l + "\n" for l in inside))

# Crash report: the "crash check" block printed after this run's replay.
report = None
for log in sorted(evidence.glob("*.log")):
    text = log.read_text(errors="replace")
    marker = re.search(rf"^artifacts: {re.escape(str(run_dir))}/?$", text, re.M)
    if marker:
        rest = text[marker.end():]
        block = re.search(r"  crash check\n.*?(?=\n-{20,}\n  summary)", rest, re.S)
        if block:
            report = f"source: {log}\n{block.group(0)}\n"
        break
if report:
    (out / "crash_report.txt").write_text(report)
else:
    missing.append("crash_report.txt (no matching block in the console logs)")

names = ["aiperf.log", "trace_provenance.json", "stack_state_at_copy_time.json",
         "vllm_events_full.jsonl", "vllm_events_in_run_window.jsonl", "crash_report.txt"]
sums = [f"{hashlib.sha256((out / n).read_bytes()).hexdigest()}  {n}"
        for n in names if (out / n).is_file()]
(out / "SHA256SUMS.txt").write_text("".join(s + "\n" for s in sums))
print(f"run {run_id[:8]}: {len(sums)} files, events in run window: {len(inside)}")
print("\n".join(sums))
if missing:
    sys.exit("MISSING: " + "; ".join(missing))
PYEOF
(cd "${OUT}" && sha256sum -c --quiet SHA256SUMS.txt) && echo "checksums verified"
