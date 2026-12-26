#!/usr/bin/env bash
# Keep check annotations available even when report artifacts are inaccessible.
set -euo pipefail
policy="$(dirname "$0")/policy.jq"
result=$(mktemp)
trap 'rm -f "$result"' EXIT
if jq -es --arg image "${EXPECTED_ID:?}" -f "$policy" "$1" > "$result"; then
    echo "Image identity verified and vulnerability policy passed"
else
    status=$?
    if [[ $status == 1 ]]; then
        # Bound output and exclude workflow commands, newlines and percent escapes.
        jq -rs '
          def safe: tostring | gsub("[^A-Za-z0-9_./@+:-]"; "_") | .[:120];
          map(select(type == "object")) |
          "::error::Trivy blocked \(length) findings after image identity verification",
          (.[0:8][] | "::error::Trivy \(.Severity) \(.VulnerabilityID|safe) \(.PkgName|safe) installed=\(.InstalledVersion|safe) fix=\((.FixedVersion // "none")|safe) target=\(.ScanTarget|safe)")
        ' "$result"
    else
        echo "::error::Trivy report or image identity validation failed (jq exit $status)"
    fi
    exit "$status"
fi
