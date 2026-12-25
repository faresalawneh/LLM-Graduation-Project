#!/usr/bin/env bash
# Create a new pair of overrides without starting containers or contacting a registry.
set -euo pipefail
: "${EXPECTED_SHA:?set the approved commit SHA}" "${DOCKERHUB_NAMESPACE:?set the trusted namespace}"
[[ $# == 2 ]] || { echo "usage: $0 manifest.json new-directory" >&2; exit 2; }
dir="$(dirname "$0")"
# Read once. Reject streams containing more than one JSON document.
manifest=$(jq -esc 'if length == 1 then .[0] else error("expected one release") end' < "$1")
jq -e --arg sha "$EXPECTED_SHA" --arg namespace "$DOCKERHUB_NAMESPACE" \
  -f "$dir/verify-manifest.jq" <<< "$manifest" >/dev/null
mkdir -- "$2"
jq '{services:{"llm-api":{image:.images.api.reference}}}' <<< "$manifest" > "$2/api.json"
jq '{services:{
  "nvml-exporter":{image:.images["nvml-exporter"].reference},
  prometheus:{image:.images.prometheus.reference},
  grafana:{image:.images.grafana.reference,environment:{GF_INSTALL_PLUGINS:""}}
}}' <<< "$manifest" > "$2/monitoring.json"
