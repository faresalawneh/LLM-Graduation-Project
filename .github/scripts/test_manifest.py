import json
import subprocess
import unittest
from pathlib import Path


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.images = {}
        for name in ("api", "grafana", "prometheus", "nvml-exporter"):
            repo = "example/llm-observability-" + name
            digest = "sha256:" + "a" * 64
            self.images[name] = dict(repository=repo, digest=digest, reference=repo+"@"+digest)

    def valid(self, sha="b"*40):
        result = subprocess.run(
            ["jq", "-e", "--arg", "sha", "b"*40, "--arg", "namespace", "example",
             "-f", str(Path(__file__).with_name("verify-manifest.jq"))],
            input=json.dumps(dict(sha=sha, images=self.images)), text=True, capture_output=True)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return result.returncode == 0

    def test_complete(self):
        self.assertTrue(self.valid())
        self.assertFalse(self.valid("c"*40))

    def test_wrong_services(self):
        self.images["other"] = self.images["api"]
        self.assertFalse(self.valid())
        del self.images["other"], self.images["grafana"]
        self.assertFalse(self.valid())

    def test_wrong_identity(self):
        self.images["api"] = self.images["grafana"]
        self.assertFalse(self.valid())

    def test_invalid_digest_or_tag(self):
        api = self.images["api"]
        api["reference"] = api["repository"] + ":latest"
        self.assertFalse(self.valid())
        api["digest"] = "sha256:123"
        api["reference"] = api["repository"] + "@" + api["digest"]
        self.assertFalse(self.valid())

    def test_release_and_rollback_compose(self):
        import os
        import tempfile
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            for revision in ("a", "b", "a"):
                sha = revision * 40
                for item in self.images.values():
                    item["digest"] = "sha256:" + revision * 64
                    item["reference"] = item["repository"] + "@" + item["digest"]
                manifest.write_text(json.dumps(dict(sha=sha, images=self.images)))
                out = Path(tmp) / ("rollback" if (Path(tmp) / revision).exists() else revision)
                env = dict(os.environ, EXPECTED_SHA=sha, DEMO_IMAGE_TAG=sha,
                           DOCKERHUB_NAMESPACE="example", JWT_SECRET="test-only",
                           API_ADMIN_PASSWORD="test-only", GRAFANA_ADMIN_PASSWORD="test-only",
                           MONITORING_NETWORK="inferscope-demo_monitoring")
                subprocess.run(["bash", ".github/scripts/render-release.sh", manifest, out],
                               check=True, cwd=root, env=env)
                for group in ("monitoring", "api"):
                    cmd = ["docker", "compose", "-f", f"{group}/docker-compose.yml"]
                    if group == "monitoring":
                        cmd.extend(["-f", "monitoring/docker-compose.demo.yml"])
                    cmd.extend(["-f", out / (group + ".json"), "--profile", "local",
                                "config", "--format", "json"])
                    config = json.loads(subprocess.check_output(cmd, cwd=root, env=env))
                    services = config["services"]
                    for name in (["llm-api"] if group == "api" else
                                 ["grafana", "prometheus", "nvml-exporter"]):
                        key = "api" if name == "llm-api" else name
                        self.assertEqual(services[name]["image"], self.images[key]["reference"])
                        self.assertNotIn("build", services[name])
                    if group == "monitoring":
                        self.assertFalse(services["grafana"]["environment"]["GF_INSTALL_PLUGINS"])

    def test_version_planner_checks_namespace(self):
        import tempfile
        from plan_versions import verified
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "candidate.json"
            candidate = dict(sha="a"*40, images=self.images)
            path.write_text(json.dumps(candidate))
            self.assertEqual(verified(path, "a"*40, "example"), candidate)
            with self.assertRaises(subprocess.CalledProcessError):
                verified(path, "a"*40, "other")
            with self.assertRaises(subprocess.CalledProcessError):
                verified(path, "b"*40, "example")
