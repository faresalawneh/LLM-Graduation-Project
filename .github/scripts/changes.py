"""Read repository-relative changed paths, one per line, and select images."""

import json
import re
import sys

# Markdown that no image copies. Provisioning files are deliberately not covered.
DOCS = re.compile(r"README\.md|docs/.+\.md|(?:monitoring|tools)/[^/]+\.md")

# Offline planning tools have no runtime or publication role. Keep this exact:
# selector, scanner, publisher and workflow edits must still trigger all builds.
OFFLINE_PLANNING = {
    ".github/scripts/baseline.py",
    ".github/scripts/plan_versions.py",
    ".github/scripts/test_baseline.py",
    ".github/scripts/test_versions.py",
}

# Keep these in sync with the Dockerfiles and their COPY instructions.
INPUTS = {
    "api": {"api/Dockerfile", "api/app.py", "api/auth.py", "api/requirements.txt"},
    "grafana": {"docker/grafana/Dockerfile"},
    "prometheus": {
        "docker/prometheus/Dockerfile",
        "monitoring/prometheus/prometheus.yml",
    },
    "nvml-exporter": {
        "monitoring/exporters/Dockerfile.nvml",
        "monitoring/exporters/nvml_exporter.py",
    },
}


def classify(paths):
    paths = list(paths)
    docs_only = bool(paths)
    selected = set()
    for path in paths:
        if DOCS.fullmatch(path):
            continue
        docs_only = False
        if path in OFFLINE_PLANNING:
            continue
        if path.startswith("monitoring/grafana/provisioning/"):
            selected.add("grafana")
            continue
        for image, inputs in INPUTS.items():
            if path in inputs:
                selected.add(image)
                break
        else:
            # Test and tooling changes still run validation.
            if path in {"pytest.ini", "docs/openapi.json", "api/requirements-dev.txt",
                        "api/export_openapi.py"} or path.startswith(
                ("api/postman/", "api/test_", "monitoring/scripts/", "monitoring/test_",
                 "monitoring/exporters/test_")
            ):
                continue
            # Shared inputs, workflow changes and unrecognized paths fail safe.
            return {"images": list(INPUTS), "docs_only": False}
    images = [name for name in INPUTS if name in selected] if paths else list(INPUTS)
    return {"images": images, "docs_only": docs_only}


if __name__ == "__main__":
    print(json.dumps(classify(line.rstrip("\n") for line in sys.stdin)))
