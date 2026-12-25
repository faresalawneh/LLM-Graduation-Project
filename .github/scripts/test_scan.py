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

    def gate(self):
        import os
        return subprocess.run(["bash", str(POLICY.with_name("check.sh")), "-"],
                              input=json.dumps(self.report), capture_output=True, text=True,
                              env={**os.environ, "EXPECTED_ID": IMAGE})

    def test_annotations_preserve_gate(self):
        self.assertEqual(self.gate().returncode, 0)
        self.target["Vulnerabilities"] = [
            dict(Severity="HIGH", VulnerabilityID="CVE-1234-5678", PkgName="net",
                 InstalledVersion="1", FixedVersion="2%0A\n::notice::bad")
        ] * 12
        result = self.gate()
        self.assertEqual(result.returncode, 1)
        self.assertIn("blocked 12 findings", result.stdout)
        self.assertEqual(result.stdout.count("CVE-1234-5678"), 8)
        self.assertEqual(len(result.stdout.splitlines()), 9)
        self.assertNotIn("%", result.stdout)

    def test_invalid_identity_annotation(self):
        self.report["Metadata"] = {}
        result = self.gate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("validation failed", result.stdout)
        self.assertNotIn("blocked", result.stdout)
