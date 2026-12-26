#!/usr/bin/env bash
# O1 run: pollers (1 s) + AIPerf 10 requests, concurrency 1, 1 per 30 s. Outputs under local/o1/run/.
set -euo pipefail
R=~/LLM-Graduation-Project; O=$R/local/o1/run; mkdir -p $O; cd $R
source ~/venvs/aiperf-env/bin/activate
STOP=$O/STOP; mkdir -p $O/aiperf
python3 local/o1/tools/poll.py grafana $O/poll_grafana.jsonl $STOP & GP=$!
python3 local/o1/tools/poll.py prometheus $O/poll_prometheus.jsonl $STOP & PP=$!
sleep 15
echo "aiperf start $(date -u +%FT%T.%NZ)" | tee $O/run_times.txt
export HF_HUB_OFFLINE=1 TOKENIZER_REVISION=989aa7980e4cf806f80c7fef2b1adb7bc71aa306
PYTHONPATH=$R/monitoring/scripts/aiperf_hooks AIPERF_PATCH_STATUS_FILE=$O/aiperf/aiperf_patch_status.json \
aiperf profile --model Qwen/Qwen2.5-1.5B-Instruct --url http://localhost:8000 --endpoint-type completions --streaming \
  --tokenizer Qwen/Qwen2.5-1.5B-Instruct --tokenizer-revision $TOKENIZER_REVISION \
  --concurrency 1 --request-rate 0.0333333 --arrival-pattern constant --request-count 10 \
  --prompt-input-tokens-mean 128 --prompt-input-tokens-stddev 0 --prompt-output-tokens-mean 16 --random-seed 42 \
  --artifact-dir $O/aiperf > $O/aiperf_console.log 2>&1 && rc=0 || rc=$?
echo "aiperf exit=$rc" | tee -a $O/run_times.txt
echo "aiperf end $(date -u +%FT%T.%NZ)" | tee -a $O/run_times.txt
sleep 60
touch $STOP; wait $GP $PP; echo "pollers stopped $(date -u +%FT%TZ)" | tee -a $O/run_times.txt
