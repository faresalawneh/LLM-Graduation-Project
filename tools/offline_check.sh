#!/usr/bin/env bash
# Start and restart the demo stack and the API with no internet, and check them.
# Prepare online first (docs/OFFLINE_DEMO.md), then run this in a terminal:
#
#   tools/offline_check.sh [output file]
#
# It waits until you disconnect the internet. Containers are recreated; volumes
# and images are kept. Passwords are read from the .env files and never printed.
# Exit code: 0 every check passed, 1 at least one failed.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-${ROOT}/monitoring/logs/offline_check.txt}"
VLLM_WAIT="${VLLM_WAIT:-420}"
MODEL=Qwen/Qwen2.5-1.5B-Instruct
cd "${ROOT}"

env_value() { grep -E "^$2=" "$1" 2>/dev/null | tail -n1 | cut -d= -f2-; }
TAG="$(env_value monitoring/.env DEMO_IMAGE_TAG)"
GRAFANA_PW="$(env_value monitoring/.env GRAFANA_ADMIN_PASSWORD)"
[ -n "${TAG}" ] && [ -n "${GRAFANA_PW}" ] && [ -f api/.env ] \
  || { echo "monitoring/.env needs DEMO_IMAGE_TAG and GRAFANA_ADMIN_PASSWORD, and api/.env must exist" >&2; exit 1; }
[ "$(env_value monitoring/.env HF_HUB_OFFLINE)" = 1 ] \
  || { echo "set HF_HUB_OFFLINE=1 in monitoring/.env first" >&2; exit 1; }

export STACK_ENV=demo MONITORING_NETWORK=inferscope-demo_monitoring API_IMAGE_TAG="${TAG}"
MON=(docker compose -f monitoring/docker-compose.yml -f monitoring/docker-compose.demo.yml --profile local)
API=(docker compose -f api/docker-compose.yml)
mkdir -p "$(dirname "${OUT}")"
: > "${OUT}"
FAILED=0

log() { printf '%s  %s\n' "$(date -u +%H:%M:%SZ)" "$*" | tee -a "${OUT}"; }
check() { # name, expected, observed
  if [ "$2" = "$3" ]; then log "PASS  $1: $3"; else log "FAIL  $1: ${3:-no answer} (expected $2)"; FAILED=1; fi
}
code() { curl -s -m 10 -o /dev/null -w '%{http_code}' "$@"; }
grafana() { curl -s -m 10 --config <(printf 'user = "admin:%s"\n' "${GRAFANA_PW}") "$@"; }
online() { curl -s -m 5 -o /dev/null https://registry-1.docker.io/v2/ || curl -s -m 5 -o /dev/null https://grafana.com; }
wait_for() { # url, seconds
  local end=$((SECONDS + $2))
  until [ "$(code "$1")" = 200 ]; do [ "${SECONDS}" -lt "${end}" ] || return 1; sleep 3; done
}
query() { # PromQL, answered through Grafana's own data source
  grafana -G --data-urlencode "query=$1" "http://localhost:3000/api/datasources/proxy/uid/${DS}/api/v1/query" \
    | python3 -c 'import json,sys; r=json.load(sys.stdin)["data"]["result"]; print(r[0]["value"][1] if r else "")' 2>/dev/null
}

check_stack() { # label
  local uid before after
  wait_for http://localhost:3000/api/health 120
  wait_for http://localhost:8000/v1/models "${VLLM_WAIT}"
  wait_for http://localhost:5000/health 60
  sleep 15   # three scrapes
  check "$1 Grafana health" 200 "$(code http://localhost:3000/api/health)"
  check "$1 API health" 200 "$(code http://localhost:5000/health)"
  check "$1 vLLM models" 200 "$(code http://localhost:8000/v1/models)"
  for uid in vllm-serving gpu-dcgm; do
    check "$1 dashboard ${uid}" 200 "$(grafana -o /dev/null -w '%{http_code}' "http://localhost:3000/api/dashboards/uid/${uid}")"
  done
  DS="$(grafana http://localhost:3000/api/datasources | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["uid"])' 2>/dev/null)"
  for uid in vllm dcgm_exporter otel_collector; do
    check "$1 target ${uid} up" 1 "$(query "up{job=\"${uid}\"}")"
  done
  before="$(query 'sum(vllm:generation_tokens_total)')"
  curl -s -m 60 -o /dev/null -H 'Content-Type: application/json' http://localhost:8000/v1/completions \
    -d "{\"model\":\"${MODEL}\",\"prompt\":\"Hello\",\"max_tokens\":32,\"ignore_eos\":true}"
  sleep 12
  after="$(query 'sum(vllm:generation_tokens_total)')"
  check "$1 one request adds 32 tokens in Prometheus" 32 \
    "$(python3 -c 'import sys; print(int(float(sys.argv[2]) - float(sys.argv[1])))' "${before:-0}" "${after:-x}" 2>/dev/null)"
}

log "commit $(git rev-parse HEAD), image tag ${TAG}"
echo "Disconnect the internet now (flight mode). Waiting..."
until ! online; do sleep 3; done
log "offline: Docker Hub and grafana.com do not answer"

"${API[@]}" down >/dev/null 2>&1
"${MON[@]}" down >/dev/null 2>&1
"${MON[@]}" up -d >>"${OUT}" 2>&1; check "start monitoring stack, exit code" 0 "$?"
"${API[@]}" up -d >>"${OUT}" 2>&1; check "start API, exit code" 0 "$?"
check_stack start

docker restart prometheus otel-collector nvml-exporter grafana vllm llm-api >>"${OUT}" 2>&1
check "restart containers, exit code" 0 "$?"
check_stack restart

online && { log "FAIL  the internet came back during the test"; FAILED=1; }
if [ "${FAILED}" = 0 ]; then log "RESULT: every check passed"; else log "RESULT: at least one check failed"; fi
echo "Result file: ${OUT}"
exit "${FAILED}"
