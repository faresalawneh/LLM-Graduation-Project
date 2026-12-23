from copy import deepcopy
import unittest

from plan_versions import plan


class Versions(unittest.TestCase):
    def setUp(self):
        self.old = dict(sha="a", version="1.2.3", images={
            name: dict(version="1.0.9", digest="a") for name in ("api", "grafana", "prometheus", "nvml-exporter")})
        self.new = deepcopy(self.old)
        self.new["sha"] = "b"
        self.new["images"]["api"]["digest"] = "b"

    def test_api_alone(self):
        result = plan(self.old, self.new, {"api": "patch"}, {"api"})
        self.assertEqual(result["version"], "1.2.4")
        self.assertEqual(result["images"]["api"]["version"], "1.0.10")
        self.assertEqual(result["images"]["grafana"], self.old["images"]["grafana"])

    def test_largest_change(self):
        self.new["images"]["grafana"]["digest"] = "c"
        result = plan(self.old, self.new, {"api": "minor", "grafana": "major"}, {"api"})
        self.assertEqual(result["version"], "2.0.0")
        self.assertEqual(result["images"]["api"]["version"], "1.1.0")

    def test_inconsistent_inputs(self):
        for changes in ({}, {"grafana":"major"}, {"api":"other"}, {"api":"minor","grafana":"patch"}):
            with self.assertRaises(ValueError):
                plan(self.old, self.new, changes, {"api"})
        self.old["version"] = "01.2.3"
        with self.assertRaises(ValueError):
            plan(self.old, self.new, {"api":"patch"}, {"api"})

    def test_same_revision(self):
        self.new["sha"] = "a"
        with self.assertRaises(ValueError):
            plan(self.old, self.new, {"api":"patch"}, {"api"})

    def test_stale_digest(self):
        with self.assertRaisesRegex(ValueError, "grafana"):
            plan(self.old, self.new, {"api": "patch"}, {"api", "grafana"})

    def test_move_between_services(self):
        import subprocess
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from plan_versions import required_images

        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {
            "GIT_DIR": tmp + "/.git", "GIT_WORK_TREE": tmp,
        }):
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", tmp, "-c", "user.name=test", "-c",
                     "user.email=test@example.org", *args], text=True).strip()

            git("init", "-q")
            source = Path(tmp, "api/app.py")
            source.parent.mkdir()
            source.write_text("example")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            dest = Path(tmp, "monitoring/grafana/provisioning/a\nb")
            dest.parent.mkdir(parents=True)
            source.rename(dest)
            git("add", "-A")
            git("commit", "-qm", "move")
            head = git("rev-parse", "HEAD")
            self.assertEqual(required_images(base, head), {"api", "grafana"})
            with self.assertRaises(subprocess.CalledProcessError):
                required_images(head, base)
