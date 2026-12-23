import json
import subprocess
import unittest
from pathlib import Path

POLICY = Path(__file__).resolve().parents[1] / "actions/scan/policy.jq"
IMAGE = "sha256:" + "a"*64


class ScanPolicy(unittest.TestCase):
    def setUp(self):
        self.target = {"Target": "plugin"}
        self.report = dict(Metadata=dict(ImageID=IMAGE), ArtifactType="container_image",
                           Results=[self.target])

    def check(self, copies=1):
        return subprocess.run(["jq", "-es", "--arg", "image", IMAGE, "-f", str(POLICY)],
                              input=json.dumps(self.report)*copies, capture_output=True, text=True)

    def test_rescan(self):
        self.assertEqual(self.check().returncode, 0)
        self.report["Metadata"]["ImageID"] = "sha256:" + "b"*64
        self.assertNotEqual(self.check().returncode, 0)

    def test_invalid_reports(self):
        for count in (0, 2):
            self.assertNotEqual(self.check(count).returncode, 0)
        for results in ([], [{}], [{"Target": "plugin", "Vulnerabilities": {}}]):
            self.report["Results"] = results
            self.assertNotEqual(self.check().returncode, 0)

    def test_findings(self):
        for severity, fix, allowed in (("HIGH", "", True), ("MEDIUM", "2", True),
                                       ("HIGH", "2", False), ("CRITICAL", "", False)):
            self.target["Vulnerabilities"] = [dict(Severity=severity, FixedVersion=fix)]
            result = self.check()
            self.assertEqual(result.returncode, 0 if allowed else 1, result.stderr)
            if not allowed:
                self.assertIn('"ScanTarget": "plugin"', result.stdout)
