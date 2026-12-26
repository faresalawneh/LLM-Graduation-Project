#!/usr/bin/env bash
# The calling job loads the scanned image archives after integration passes.
set -euo pipefail

if [[ ${GITHUB_EVENT_NAME:-} != push || ${GITHUB_REF:-} != refs/heads/main ||
      ! ${GITHUB_SHA:-} =~ ^[0-9a-f]{40}$ ]]; then
    echo "Only main pushes with a full commit SHA can publish" >&2
    exit 1
fi
: "${DOCKERHUB_USERNAME:?Docker Hub namespace is required}"
[[ $DOCKERHUB_USERNAME =~ ^[a-z0-9][a-z0-9_-]*$ ]] || {
    echo "Invalid Docker Hub namespace" >&2
    exit 1
}
services=(api grafana prometheus nvml-exporter)
declare -A repositories
for service in "${services[@]}"; do
    repositories[$service]="$DOCKERHUB_USERNAME/llm-observability-$service"
done
repositories[grafana]="$DOCKERHUB_USERNAME/llm-observability-grafana-private"

# Check the complete set before making any changes on Docker Hub.
for service in "${services[@]}"; do
    image="llm-observability-$service:ci-test"
    revision=$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")
    if [[ $revision != "$GITHUB_SHA" ]]; then
        echo "Unexpected revision for $image" >&2
        exit 1
    fi
    docker tag "$image" "${repositories[$service]}:$GITHUB_SHA"
done

push_digest() {
    local output line digest="" tag="${1##*:}"
    output=$(docker push "$1") || return 1
    echo "$output" >&2
    while IFS= read -r line; do
        [[ $line == *digest:* ]] || continue
        if [[ -n $digest || ! $line =~ ^"$tag":[[:space:]]+digest:[[:space:]]+(sha256:[a-f0-9]{64})([[:space:]]+size:[[:space:]]+[0-9]+)?$ ]]; then
            echo "Unexpected registry summary for $1" >&2
            return 1
        fi
        digest=${BASH_REMATCH[1]}
    done <<< "$output"
    [[ -n $digest ]] || { echo "Missing registry digest for $1" >&2; return 1; }
    echo "$digest"
}

# Complete all commit tags before advancing any latest tag.
manifest=$(jq -n --arg sha "$GITHUB_SHA" '{sha: $sha, images: {}}')
for service in "${services[@]}"; do
    repo="${repositories[$service]}"
    digest=$(push_digest "$repo:$GITHUB_SHA")
    manifest=$(jq --arg service "$service" --arg repo "$repo" --arg digest "$digest" \
        '.images[$service] = {repository: $repo, digest: $digest, reference: ($repo + "@" + $digest)}' <<< "$manifest")
done
jq -e --arg sha "$GITHUB_SHA" --arg namespace "$DOCKERHUB_USERNAME" \
    -f .github/scripts/verify-manifest.jq <<< "$manifest" >/dev/null

# Preserve immutable references for recovery if mutable tags only partially advance.
echo "$manifest" > recovery.json
for service in "${services[@]}"; do
    repo="${repositories[$service]}"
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
