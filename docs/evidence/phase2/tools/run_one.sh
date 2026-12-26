#!/usr/bin/env bash
# One Phase 2 run: run_one.sh steady|burst LABEL. Clock gate first (30 min), then run_experiment.sh in the clone, then validity.
set -uo pipefail
KIND=$1; L=$2; O=~/LLM-Graduation-Project/local/runs_1225; D=$O/$L; C=~/gp2-demo-verify
mkdir "$D" || exit 2
"$O/clock_gate.sh" 30 || { echo "CLOCK GATE FAILED"; exit 4; }
{ date -u +%FT%TZ; nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader; nvidia-smi --query-compute-apps=pid,name --format=csv; docker ps --format '{{.Names}} {{.Status}}'; } | tee "$D/gpu_before.txt"
before=$(docker inspect vllm --format '{{.RestartCount}}'); since=$(date -u +%FT%TZ)
cd $C/monitoring; export STACK_ENV=demo HF_HUB_OFFLINE=1 TOKENIZER_REVISION=989aa7980e4cf806f80c7fef2b1adb7bc71aa306
unset MAX_CONCURRENCY TRACE_FILE ARTIFACT_ROOT
./run_experiment.sh $KIND > "$D/console.log" 2>&1; rc=$?
docker logs --since "$since" vllm > "$D/vllm_container.log" 2>&1
rev() { docker inspect vllm --format '{{range .Config.Cmd}}{{println .}}{{end}}' | awk -v f="$1" 'p==f{print} {p=$0}'; }
cat > "$D/state.json" <<J
{"exit":$rc,"restarts_before":$before,"restarts_after":$(docker inspect vllm --format '{{.RestartCount}}'),"oom_after":"$(docker inspect vllm --format '{{.State.OOMKilled}}')","server_model_revision":"$(rev --revision)","server_tokenizer_revision":"$(rev --tokenizer-revision)","started":"$since","ended":"$(date -u +%FT%TZ)"}
J
cp logs/stack_state.json logs/vllm_events.jsonl "$D/" 2>/dev/null
art=$(sed -n 's/^artifacts: //p' "$D/console.log" | head -1); art=${art%/}; echo "$art" > "$D/artifact_dir.txt"
tail -30 "$D/console.log"; cat "$D/state.json"
python3 "$O/validity.py" $KIND "$art" "$D/vllm_container.log" "$D/console.log" "$D/state.json" $C/mlruns/mlflow.db "$D/validity.json"
