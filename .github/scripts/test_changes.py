import unittest

from changes import classify


class ChangeSelectionTests(unittest.TestCase):
    def test_image_inputs(self):
        for path, image in (
            ("api/auth.py", "api"),
            ("api/app.py", "api"),
            ("api/requirements.txt", "api"),
            ("api/Dockerfile", "api"),
            ("monitoring/grafana/provisioning/dashboards/example.json", "grafana"),
            ("docker/grafana/Dockerfile", "grafana"),
            ("monitoring/prometheus/prometheus.yml", "prometheus"),
            ("docker/prometheus/Dockerfile", "prometheus"),
            ("monitoring/exporters/nvml_exporter.py", "nvml-exporter"),
            ("monitoring/exporters/Dockerfile.nvml", "nvml-exporter"),
        ):
            with self.subTest(path=path):
                self.assertEqual(classify([path]), {"images": [image], "docs_only": False})

    def test_mixed_paths(self):
        paths = ["docker/grafana/Dockerfile", "README.md", "api/app.py", "api/auth.py"]
        self.assertEqual(classify(paths), {"images": ["api", "grafana"], "docs_only": False})

    def test_docs_only(self):
        self.assertEqual(classify(["README.md", "docs/guide.md"]),
                         {"images": [], "docs_only": True})

    def test_validation_only(self):
        for path in ("docs/openapi.json", "api/postman/local.postman_environment.json",
                     "pytest.ini", "api/test_auth.py", "monitoring/scripts/start_run.py"):
            with self.subTest(path=path):
                self.assertEqual(classify(["README.md", path]), {"images": [], "docs_only": False})

    def test_fallback(self):
        for paths in ([], [""], ["api/app.py", "unknown"], ["requirements.txt"],
                      [".github/workflows/test.yml"], [".dockerignore"]):
            with self.subTest(paths=paths):
                self.assertEqual(classify(paths), {
                    "images": ["api", "grafana", "prometheus", "nvml-exporter"],
                    "docs_only": False,
                })

    def test_offline_release_planning(self):
        files = [".github/scripts/" + name for name in
                 ("baseline.py", "plan_versions.py", "test_versions.py", "test_baseline.py")]
        self.assertEqual(classify(files + ["docs/CI_ROLLBACK.md"]),
                         {"images": [], "docs_only": False})
        for path, name in (("api/auth.py", "api"), ("docker/grafana/Dockerfile", "grafana")):
            self.assertEqual(classify(files + [path]), {"images": [name], "docs_only": False})

    def test_live_release_inputs_remain_full(self):
        for path in (".github/scripts/changes.py", ".github/scripts/publish.sh",
                     ".github/scripts/verify-manifest.jq", ".github/scripts/baseline.py.bak",
                     ".github/actions/scan/policy.jq", ".github/workflows/main.yml"):
            with self.subTest(path=path):
                self.assertEqual(classify([".github/scripts/baseline.py", path]), classify([]))
