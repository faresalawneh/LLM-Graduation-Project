#!/usr/bin/env bash
set -euo pipefail
[[ ${SIGNED_IMAGE_ID:-} =~ ^sha256:[a-f0-9]{64}$ && ${GITHUB_SHA:-} =~ ^[0-9a-f]{40}$ ]] || {
    echo "Missing or invalid signed image ID or commit" >&2
    exit 1
}
docker load -i "${1:?signed Grafana archive required}"
image=llm-observability-grafana:ci-test
actual=$(docker image inspect --format '{{.Id}}' "$image")
revision=$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")
if [[ $actual != "$SIGNED_IMAGE_ID" || $revision != "$GITHUB_SHA" ]]; then
    echo "Signed Grafana differs from the scanned image or expected commit" >&2
    exit 1
fi
