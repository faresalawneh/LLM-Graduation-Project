"""Exercise the real publisher with an isolated PATH and no registry access."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class TestPublish(unittest.TestCase):
    def simulate(self, fault="", namespace="example"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github").mkdir()
            (root / ".github/scripts").symlink_to(Path(__file__).resolve().parent)
            (root / "jq").symlink_to(shutil.which("jq"))
            docker = root / "docker"
            docker.write_text("""#!/bin/bash
set -eu
case "$1" in
    image)
        if [[ $FAULT == revision && ${!#} == *nvml* ]]; then echo stale
        else echo "$GITHUB_SHA"; fi ;;
    tag) exit 0 ;;
    push)
        echo "$2" >> pushes
        printf -v digest '%064d' 1
        case "$FAULT:$2" in
            fail:*prometheus:*) exit 1 ;;
            mismatch:*grafana-private:latest) printf -v digest '%064d' 2 ;;
            ambiguous:*api:*) echo "other: digest: sha256:$digest size: 42" ;;
        esac
        echo "${2##*:}: digest: sha256:$digest size: 42" ;;
    *) exit 2 ;;
esac
""")
            docker.chmod(0o700)
            result = subprocess.run(
                ["/bin/bash", ".github/scripts/publish.sh"], cwd=root,
                env=dict(PATH=tmp, FAULT=fault, GITHUB_EVENT_NAME="push",
                         GITHUB_REF="refs/heads/main", GITHUB_SHA="a"*40,
                         DOCKERHUB_USERNAME=namespace),
                capture_output=True, text=True)
            log = root / "pushes"
            pushes = log.read_text().splitlines() if log.exists() else []
            manifest = root / "manifest.json"
            if fault or namespace != "example":
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(manifest.exists())
                self.assertEqual((root / "recovery.json").exists(), fault == "mismatch")
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(json.loads(manifest.read_text())["images"]), 4)
            return pushes

    def test_preflight(self):
        self.assertEqual(self.simulate("revision"), [])
        self.assertEqual(self.simulate(namespace="other.example/user"), [])

    def test_commit_failure_stops_before_latest(self):
        for fault, count in (("fail", 3), ("ambiguous", 1)):
            pushes = self.simulate(fault)
            self.assertEqual(len(pushes), count)
            self.assertFalse(any(p.endswith(":latest") for p in pushes))

    def test_latest_mismatch_stops_promotion(self):
        self.assertEqual(len(self.simulate("mismatch")), 6)

    def test_order(self):
        pushes = self.simulate()
        self.assertEqual([p.split(":")[0] for p in pushes if "grafana" in p],
                         ["example/llm-observability-grafana-private"] * 2)
        self.assertEqual([p.split(":")[-1] for p in pushes], ["a"*40]*4 + ["latest"]*4)
