#!/usr/bin/env bash
set -euo pipefail

# One-command INFERSCOPE experiment runner.
#   ./run_experiment.sh            interactive menu
#   ./run_experiment.sh smoke      300 requests   ~30s   artifacts -> /tmp
#   ./run_experiment.sh steady      72 requests   ~15m
#   ./run_experiment.sh burst    9,483 requests   ~15m
# Options: --teardown   --no-mlflow
# STACK_ENV=dev|demo (default dev) picks the stack, as in stack_up.sh. A stack
# that is already up is reused only if it is that environment's stack.

SCENARIO="${1:-}"
[ $# -gt 0 ] && shift

TEARDOWN=0
DO_MLFLOW=1
REPLAY_OPTIONS=()
for arg in "$@"; do
  case "$arg" in
    --teardown)   TEARDOWN=1 ;;
    --experiment-fields) REPLAY_OPTIONS+=(--experiment-fields) ;;
    --no-mlflow)  DO_MLFLOW=0 ;;
    --keep-stack) TEARDOWN=0 ;;
    *) echo "unknown option: $arg" >&2; exit 1 ;;
  esac
done

if [ -z "${SCENARIO}" ]; then
  echo
  echo "  select workload:"
  echo
  echo "    1) smoke     300 requests   ~30s    artifacts -> /tmp"
  echo "    2) steady     72 requests   ~15m    arrival-rate-bound"
  echo "    3) burst   9,483 requests   ~15m    bursty arrival"
  echo "    q) quit"
  echo
  read -rp "  > " choice
  case "${choice}" in
    1|smoke)  SCENARIO="smoke"  ;;
    2|steady) SCENARIO="steady" ;;
    3|burst)  SCENARIO="burst"  ;;
    q|Q)      echo "cancelled"; exit 0 ;;
    *) echo "invalid choice: ${choice}" >&2; exit 1 ;;
  esac
  echo
fi

case "${SCENARIO}" in
  steady|burst|smoke) ;;
  *) echo "usage: $0 [steady|burst|smoke] [--teardown] [--no-mlflow]" >&2; exit 1 ;;
esac

MON_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${MON_DIR}/.." && pwd)"
SCRIPTS="${MON_DIR}/scripts"
VENV="${AIPERF_VENV:-$HOME/venvs/aiperf-env}"
STATE_FILE="${MON_DIR}/logs/stack_state.json"

# Exported so stack_up.sh starts the same environment this run checks.
export STACK_ENV="${STACK_ENV:-dev}"
COMPOSE=(docker compose)
case "${STACK_ENV}" in
  dev) ;;
  demo)
    [ "${#REPLAY_OPTIONS[@]}" -eq 0 ] || { echo "experimental fields require dev" >&2; exit 1; }
    COMPOSE+=(-f docker-compose.yml -f docker-compose.demo.yml) ;;
  *) echo "STACK_ENV must be dev or demo (got: ${STACK_ENV})" >&2; exit 1 ;;
esac
# --no-interpolate: the project name needs no .env values.
PROJECT="$(cd "${MON_DIR}" && "${COMPOSE[@]}" config --no-interpolate 2>/dev/null \
  | sed -n 's/^name: //p' | head -n1 || true)"

hr()   { printf '%s\n' "------------------------------------------------------------"; }
step() { hr; printf '  %s\n' "$1"; hr; }

if ! command -v aiperf >/dev/null 2>&1; then
  if [ -f "${VENV}/bin/activate" ]; then
    source "${VENV}/bin/activate"
  else
    echo "aiperf not found and no venv at ${VENV}" >&2
    exit 1
  fi
fi
echo "aiperf $(aiperf --version 2>/dev/null || echo '?')  |  venv: ${VIRTUAL_ENV:-system}"

# A stack that already answers on :8000 is reused, so it must be the one this
# run is meant for (#33). The vllm container must belong to STACK_ENV's compose
# project, and stack_state.json, which sets stack_env and the MLflow experiment,
# must record the same environment. Otherwise a demo run could be measured on
# the dev stack, or the reverse, and be logged under the wrong label.
check_running_stack() {
  local owner recorded
  if [ -z "${PROJECT}" ]; then
    echo "cannot read the compose project name for STACK_ENV=${STACK_ENV}" >&2
    return 1
  fi
  owner="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' vllm 2>/dev/null || true)"
  if [ -z "${owner}" ]; then
    echo "port 8000 answers, but no vllm container from a compose project is running." >&2
    echo "Stop whatever serves :8000 first." >&2
    return 1
  fi
  if [ "${owner}" != "${PROJECT}" ]; then
    echo "the running stack is compose project '${owner}', but STACK_ENV=${STACK_ENV} expects '${PROJECT}'." >&2
    echo "Bring it down first (volumes are kept):  docker compose -p ${owner} down" >&2
    return 1
  fi
  recorded="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("stack_env", ""))' \
    "${STATE_FILE}" 2>/dev/null || true)"
  if [ "${recorded}" != "${STACK_ENV}" ]; then
    echo "logs/stack_state.json records stack_env='${recorded:-missing}', but STACK_ENV=${STACK_ENV};" >&2
    echo "MLflow would log this run under the wrong environment. Restart the stack:" >&2
    echo "  docker compose -p ${owner} down && STACK_ENV=${STACK_ENV} ./stack_up.sh" >&2
    return 1
  fi
}

if curl -sf "http://localhost:8000/v1/models" >/dev/null 2>&1; then
  check_running_stack || exit 1
  step "stack already up (env: ${STACK_ENV}, project: ${PROJECT}) - skipping startup"
else
  step "starting stack"
  ( cd "${MON_DIR}" && ./stack_up.sh )
fi

BASELINE="$(docker inspect vllm --format '{{.RestartCount}}' 2>/dev/null || echo 0)"
# Refresh the baseline the MLflow logger subtracts from. stack_up.sh writes this
# only when the stack is (re)started, so across several runs on a live stack it
# goes stale and vllm_restarts_during_run reports the cumulative count instead of
# the per-run delta.
if [ -f "${STATE_FILE}" ]; then
  python3 - "${STATE_FILE}" "${BASELINE}" <<'PYEOF'
import json, sys
path, baseline = sys.argv[1], int(sys.argv[2])
with open(path) as fh:
    state = json.load(fh)
state["restart_count_at_start"] = baseline
with open(path, "w") as fh:
    json.dump(state, fh, indent=2)
PYEOF
  echo "restart baseline for this run: ${BASELINE}"
fi

if [ "${SCENARIO}" = "smoke" ]; then
  SMOKE_TRACE="/tmp/burst_smoke.csv"
  head -301 "${SCRIPTS}/burst_window.csv" > "${SMOKE_TRACE}"
  export TRACE_FILE="${SMOKE_TRACE}"
  export ARTIFACT_ROOT="/tmp/smoke_artifacts"
  # A smoke run replays as "burst", but neither the burst's value nor
  # MAX_CONCURRENCY from the environment is meant for it (#52): always 20.
  export MAX_CONCURRENCY=20
  REPLAY_ARG="burst"
  PREFIX="burst"
else
  export ARTIFACT_ROOT="${REPO_ROOT}/artifacts"
  REPLAY_ARG="${SCENARIO}"
  PREFIX="${SCENARIO}"
fi

step "running: ${SCENARIO}"
# Sample CLOCK_MONOTONIC against the Windows host every 60 s during the replay
# (#52). A problem with the sampler never stops the run; the verdict comes after.
mkdir -p "${ARTIFACT_ROOT}"
CLOCK_DIR="$(mktemp -d "${ARTIFACT_ROOT}/.clock.XXXXXX")"
CLOCK_SAMPLES="${CLOCK_DIR}/clock_samples.jsonl"
CLOCK_PID=""
stop_clock_sampler() {
  if [ -n "${CLOCK_PID}" ]; then
    kill -TERM "${CLOCK_PID}" 2>/dev/null || true
    wait "${CLOCK_PID}" 2>/dev/null || true
    CLOCK_PID=""
  fi
}
trap stop_clock_sampler EXIT
python3 "${SCRIPTS}/clock_check.py" --sample "${CLOCK_SAMPLES}" &
CLOCK_PID=$!

START_EPOCH="$(date +%s)"
# 86 is aiperf_trace_replay.py's INVALID_RUN_EXIT: the run finished but must not
# be used. It is still logged and checked, and this script then exits with 86.
INVALID_RUN_EXIT=86
REPLAY_RC=0
( cd "${SCRIPTS}" && ./run_local_replay.sh "${REPLAY_ARG}" "${REPLAY_OPTIONS[@]}" ) || REPLAY_RC=$?
if [ "${REPLAY_RC}" -ne 0 ] && [ "${REPLAY_RC}" -ne "${INVALID_RUN_EXIT}" ]; then
  exit "${REPLAY_RC}"
fi
ELAPSED=$(( $(date +%s) - START_EPOCH ))
stop_clock_sampler

RUN_DIR="$(ls -dt "${ARTIFACT_ROOT}"/${PREFIX}_*/ 2>/dev/null | head -1 || true)"
if [ -z "${RUN_DIR}" ]; then
  echo "no artifact directory found under ${ARTIFACT_ROOT}" >&2
  exit 1
fi
echo "artifacts: ${RUN_DIR}"

# 3 = a sample over the limit: the run is invalid, but still logged and checked.
# 2 = not evaluable (no Windows host, or sampling broke off): recorded as such.
CLOCK_OVER_LIMIT=3
CLOCK_RC=0
if [ -f "${CLOCK_SAMPLES}" ]; then
  mv "${CLOCK_SAMPLES}" "${RUN_DIR}"
fi
rmdir "${CLOCK_DIR}" 2>/dev/null || true
python3 "${SCRIPTS}/clock_check.py" --summary "${RUN_DIR}clock_samples.jsonl" || CLOCK_RC=$?

if [ "${DO_MLFLOW}" -eq 1 ]; then
  step "logging to MLflow"
  # Only steady runs have a coverage check.
  CHECK_ARGS=()
  if [ "${SCENARIO}" = steady ]; then CHECK_ARGS=(--o2); fi
  ( cd "${REPO_ROOT}" && python "${SCRIPTS}/mlflow_log_run.py" "${RUN_DIR}" "${CHECK_ARGS[@]}" )
fi

step "crash check"
NOW="$(docker inspect vllm --format '{{.RestartCount}}' 2>/dev/null || echo 0)"
OOM="$(docker inspect vllm --format '{{.State.OOMKilled}}' 2>/dev/null || echo unknown)"
CRASHES=$(( NOW - BASELINE ))
if [ "${CRASHES}" -gt 0 ]; then
  echo "*** vLLM restarted ${CRASHES} time(s) DURING this run - results suspect ***"
  echo "*** see ${MON_DIR}/logs/vllm_events.jsonl ***"
else
  echo "no restarts during run (count=${NOW}, oom=${OOM})"
fi

step "summary"
printf '  scenario : %s\n' "${SCENARIO}"
printf '  wall     : %dm %ds\n' $((ELAPSED / 60)) $((ELAPSED % 60))
printf '  artifacts: %s\n' "${RUN_DIR}"

CSV="${RUN_DIR}profile_export_aiperf.csv"
if [ -f "${CSV}" ]; then
  awk -F',' 'NR>1 && ($1 ~ /Time to First Token|Inter Token Latency|Request Latency|Request Count|Error/) {
    printf "  %-28s %s\n", $1, $2
  }' "${CSV}" 2>/dev/null || true
fi

nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader 2>/dev/null \
  | sed 's/^/  vram     : /' || true

if [ "${TEARDOWN}" -eq 1 ]; then
  step "teardown"
  ( cd "${MON_DIR}" && "${COMPOSE[@]}" --profile local down )
  pkill -f "docker events --filter container=vllm" 2>/dev/null || true
else
  echo
  echo "stack left running - next run skips the ~95s model load."
  echo "to stop:  docker compose -p ${PROJECT:-monitoring} down"
fi

echo
echo "view results:  ${MON_DIR}/mlflow_ui.sh"

if [ "${CLOCK_RC}" -eq "${CLOCK_OVER_LIMIT}" ]; then
  echo "*** RUN INVALID (exit ${INVALID_RUN_EXIT}): clock skew over the limit, see ${RUN_DIR}clock_summary.json ***" >&2
fi
if [ "${REPLAY_RC}" -ne 0 ]; then
  echo "*** RUN INVALID (exit ${REPLAY_RC}): see ${RUN_DIR}stall_guard.json ***" >&2
  exit "${REPLAY_RC}"
fi
if [ "${CLOCK_RC}" -eq "${CLOCK_OVER_LIMIT}" ]; then
  exit "${INVALID_RUN_EXIT}"
fi
