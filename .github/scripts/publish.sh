#!/usr/bin/env bash
# The calling job loads the scanned image archives after integration passes.
set -euo pipefail

if [[ ${GITHUB_EVENT_NAME:-} != push || ${GITHUB_REF:-} != refs/heads/main ||
      ! ${GITHUB_SHA:-} =~ ^[0-9a-f]{40}$ ]]; then
    echo "Only main pushes with a full commit SHA can publish" >&2
    exit 1
fi
: "${DOCKERHUB_USERNAME:?Docker Hub namespace is required}"
services=(api grafana prometheus nvml-exporter)

# Check the complete set before making any changes on Docker Hub.
for service in "${services[@]}"; do
    image="llm-observability-$service:ci-test"
    revision=$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")
    if [[ $revision != "$GITHUB_SHA" ]]; then
        echo "Unexpected revision for $image" >&2
        exit 1
    fi
    docker tag "$image" "$DOCKERHUB_USERNAME/llm-observability-$service:$GITHUB_SHA"
done

push_digest() {
    local output
    output=$(docker push "$1") || return 1
    echo "$output" >&2
    if [[ $output =~ digest:[[:space:]]+(sha256:[a-f0-9]{64})[[:space:]] ]]; then
        echo "${BASH_REMATCH[1]}"
    else
        echo "Missing registry digest for $1" >&2
        return 1
    fi
}

# Complete all commit tags before advancing any latest tag.
manifest=$(jq -n --arg sha "$GITHUB_SHA" '{sha: $sha, images: {}}')
for service in "${services[@]}"; do
    repo="$DOCKERHUB_USERNAME/llm-observability-$service"
    digest=$(push_digest "$repo:$GITHUB_SHA")
    manifest=$(jq --arg service "$service" --arg repo "$repo" --arg digest "$digest" \
        '.images[$service] = {repository: $repo, digest: $digest, reference: ($repo + "@" + $digest)}' <<< "$manifest")
done
jq -e --arg sha "$GITHUB_SHA" --arg namespace "$DOCKERHUB_USERNAME" \
    -f .github/scripts/verify-manifest.jq <<< "$manifest" >/dev/null

for service in "${services[@]}"; do
    repo="$DOCKERHUB_USERNAME/llm-observability-$service"
    docker tag "$repo:$GITHUB_SHA" "$repo:latest"
    digest=$(push_digest "$repo:latest")
    if [[ $digest != "$(jq -r --arg service "$service" '.images[$service].digest' <<< "$manifest")" ]]; then
        echo "Tag digest mismatch for $repo" >&2
        exit 1
    fi
done
echo "$manifest" > manifest.json
if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then
    jq -r '.images[].reference | "- `\(.)`"' manifest.json >> "$GITHUB_STEP_SUMMARY"
fi
