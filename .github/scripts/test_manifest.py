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
