#!/usr/bin/env bash
# O1 run (#115): one warm-up request, then 10 requests SPACING_S apart, with three observers.
# Usage: run_o1_delay.sh NEW_RUN_DIR     (stack up, clock check passed, AIPerf venv active)
#        SPACING_S=75 by default; DRY_RUN=1 runs only the observers for 40 s and sends nothing.
set -euo pipefail
RUN=${1:?usage: run_o1_delay.sh NEW_RUN_DIR}
SPACING_S=${SPACING_S:-75}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
MODEL=Qwen/Qwen2.5-1.5B-Instruct
export HF_HUB_OFFLINE=1 TOKENIZER_REVISION=989aa7980e4cf806f80c7fef2b1adb7bc71aa306

[[ $SPACING_S =~ ^[0-9]+$ ]] && (( SPACING_S >= 65 )) ||
  { echo "SPACING_S must be a whole number >= 65 (the panel's window is 60 s)" >&2; exit 2; }
mkdir "$RUN" "$RUN/aiperf"            # fails if the run directory exists
RUN=$(cd "$RUN" && pwd)
STOP=$RUN/STOP
stamp() { echo "$1 $(date -u +%FT%T.%NZ)" | tee -a "$RUN/run_times.txt"; }

pids=()
cleanup() { touch "$STOP"; for p in "${pids[@]}"; do wait "$p" || echo "observer $p failed" >&2; done; }
trap cleanup EXIT
python3 "$HERE/o1_delay.py" poll-prometheus "$RUN/prometheus.jsonl" "$STOP" & pids+=($!)
python3 "$HERE/o1_delay.py" poll-grafana "$RUN/grafana.jsonl" "$STOP" & pids+=($!)
python3 "$HERE/o1_delay.py" watch-dashboard "$RUN/dashboard.jsonl" "$STOP" --shots "$RUN/shots" & pids+=($!)
sleep 40
for p in "${pids[@]}"; do kill -0 "$p" 2>/dev/null || { echo "an observer stopped early" >&2; exit 1; }; done
grep -q '"kind": "data"' "$RUN/dashboard.jsonl" || { echo "the dashboard fetched no panel data in 40 s" >&2; exit 1; }
if [[ ${DRY_RUN:-0} == 1 ]]; then stamp "dry run ok"; exit 0; fi

# Warm-up: vLLM creates the success counter at its first completion, so rate() cannot show that one.
# Same token limit as the measured requests; not one of the 10.
curl -sf http://localhost:8000/v1/completions -H 'Content-Type: application/json' \
  -d "{\"model\":\"$MODEL\",\"prompt\":\"warm up\",\"max_tokens\":16,\"ignore_eos\":true}" > "$RUN/warmup.json"
date +%s.%N > "$RUN/warmup_end.txt"
stamp "warm-up done"
sleep "$SPACING_S"

grep -q '"kind": "paint"' "$RUN/dashboard.jsonl" ||
  { echo "the panel was never drawn after the warm-up" >&2; exit 1; }
stamp "aiperf start, spacing ${SPACING_S} s"
rc=0
PYTHONPATH=$HERE/aiperf_hooks AIPERF_PATCH_STATUS_FILE=$RUN/aiperf/aiperf_patch_status.json \
aiperf profile --model "$MODEL" --url http://localhost:8000 --endpoint-type completions --streaming \
  --tokenizer "$MODEL" --tokenizer-revision "$TOKENIZER_REVISION" \
  --concurrency 1 --request-rate "$(python3 -c "print(1/$SPACING_S)")" --arrival-pattern constant --request-count 10 \
  --extra-inputs ignore_eos:true --prompt-input-tokens-mean 128 --prompt-input-tokens-stddev 0 --prompt-output-tokens-mean 16 --random-seed 42 \
  --artifact-dir "$RUN/aiperf" > "$RUN/aiperf_console.log" 2>&1 || rc=$?
stamp "aiperf exit=$rc"
sleep 76
exit "$rc"
