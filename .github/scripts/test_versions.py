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
        result = plan(self.old, self.new, {"api": "patch"})
        self.assertEqual(result["version"], "1.2.4")
        self.assertEqual(result["images"]["api"]["version"], "1.0.10")
        self.assertEqual(result["images"]["grafana"], self.old["images"]["grafana"])

    def test_largest_change(self):
        self.new["images"]["grafana"]["digest"] = "c"
        result = plan(self.old, self.new, {"api": "minor", "grafana": "major"})
        self.assertEqual(result["version"], "2.0.0")
        self.assertEqual(result["images"]["api"]["version"], "1.1.0")

    def test_inconsistent_inputs(self):
        for changes in ({}, {"grafana":"major"}, {"api":"other"}, {"api":"minor","grafana":"patch"}):
            with self.assertRaises(ValueError):
                plan(self.old, self.new, changes)
        self.old["version"] = "01.2.3"
        with self.assertRaises(ValueError):
            plan(self.old, self.new, {"api":"patch"})

    def test_same_revision(self):
        self.new["sha"] = "a"
        with self.assertRaises(ValueError):
            plan(self.old, self.new, {"api":"patch"})
