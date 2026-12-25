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
        self.assertEqual(classify(["README.md", "docs/guide.md", "docs/evidence/o1/README.md",
                                   "monitoring/FAIL_CLOSED_EXPERIMENTS.md", "tools/README.md"]),
                         {"images": [], "docs_only": True})
        for path in ("monitoring/grafana/provisioning/notes.md", "monitoring/docker-compose.yml",
                     "api/notes.md"):
            with self.subTest(path=path):
                self.assertFalse(classify([path])["docs_only"])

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

    def test_private_workflow_routing(self):
        import os
        import subprocess
        import tempfile
        import textwrap
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github/workflows/main.yml").read_text()
        script = textwrap.dedent(workflow.split("        run: |\n", 1)[1].split("\n  tests:", 1)[0])
        upstream = "faresalawneh/LLM-Graduation-Project"
        cases = (
            ("push", "feature/cicd-v2", "faresalawneh", "faresalawneh", True),
            ("push", "main", "faresalawneh", "faresalawneh", True),
            ("push", "main", "teammate", "teammate", True),
            ("pull_request", "main", "faresalawneh", "faresalawneh", False),
            ("workflow_dispatch", "main", "faresalawneh", "faresalawneh", False),
            ("pull_request", "feature/cicd-v2", "faresalawneh", "faresalawneh", False),
            ("push", "feature/cicd-v2", "other", "faresalawneh", False),
            ("push", "feature/cicd-v2", "faresalawneh", "other", False),
        )
        routes = [(upstream, private_repo, "true", *case)
                  for private_repo in ("true", "false") for case in cases]
        routes += [
            ("fork/project", "false", "true", "push", "feature/cicd-v2", "faresalawneh", "faresalawneh", False),
            ("fork/project", "false", "true", "push", "main", "other", "other", None),
            (upstream, "false", "false", "push", "main", "faresalawneh", "faresalawneh", None),
        ]
        for repo, visibility, protected, event, branch, actor, initiator, private in routes:
            with self.subTest(route=(repo, visibility, protected, event, branch, actor, initiator)), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "output"
                env = dict(os.environ, PRIVATE_REPO=visibility, GITHUB_REF_PROTECTED=protected,
                           PR_SOURCE="", PR_AUTHOR="", PR_ACTION="", GITHUB_HEAD_REF="", GITHUB_BASE_REF="",
                           GITHUB_EVENT_NAME=event, BASE="", RUNNER_TEMP=tmp,
                           GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(Path(tmp) / "summary"),
                           GITHUB_ACTOR=actor, RUN_INITIATOR=initiator, GITHUB_REF="refs/heads/" + branch,
                           GITHUB_REPOSITORY=repo)
                result = subprocess.run(["bash", "-eu", "-c", script], cwd=root, env=env,
                                        capture_output=True, text=True)
                if private is None:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Main signing requires", result.stdout)
                    continue
                self.assertEqual(result.returncode, 0, result.stderr)
                values = dict(line.split("=", 1) for line in output.read_text().splitlines())
                self.assertEqual(values["private"], str(private).lower())
                self.assertEqual(values["full"], "true")
                self.assertEqual(values["unsigned"], str(not private).lower())
                self.assertNotIn("grafana", values["images"])

        # Exercise the actual merge-ref event, including same-name fork branches.
        owner = "faresalawneh"
        for override, allowed in [
            ({}, True), ({"PR_ACTION": "opened"}, True),
            ({"PR_ACTION": "reopened"}, False), ({"PR_SOURCE": "fork/project"}, False),
            ({"GITHUB_HEAD_REF": "other"}, False), ({"GITHUB_BASE_REF": "dev"}, False),
            ({"PR_AUTHOR": "other"}, False), ({"GITHUB_ACTOR": "other"}, False),
            ({"RUN_INITIATOR": "other"}, False), ({"GITHUB_REPOSITORY": "fork/project"}, False),
            ({"GITHUB_EVENT_NAME": "pull_request_target"}, False),
        ]:
            with self.subTest(override=override), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "output"
                env = dict(os.environ, BASE="", RUNNER_TEMP=tmp, GITHUB_OUTPUT=str(output),
                           GITHUB_STEP_SUMMARY=str(Path(tmp) / "summary"), GITHUB_REPOSITORY=upstream,
                           GITHUB_REF="refs/pull/142/merge", GITHUB_EVENT_NAME="pull_request",
                           GITHUB_ACTOR=owner, RUN_INITIATOR=owner, PR_AUTHOR=owner, PR_SOURCE=upstream,
                           PR_ACTION="synchronize", GITHUB_HEAD_REF="feature/cicd-v2", GITHUB_BASE_REF="main")
                env.update(override)
                subprocess.run(["bash", "-eu", "-c", script], check=True, cwd=root, env=env)
                values = dict(line.split("=", 1) for line in output.read_text().splitlines())
                self.assertEqual(values["private"], str(allowed).lower())
                self.assertEqual(values["full"], "true")
                self.assertEqual(values["unsigned"], str(not allowed).lower())
                self.assertNotIn("grafana", values["images"])

    def test_untrusted_grafana_selection(self):
        import os
        import shutil
        import subprocess
        import tempfile
        import textwrap
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github/workflows/main.yml").read_text()
        script = textwrap.dedent(workflow.split("        run: |\n", 1)[1].split("\n  tests:", 1)[0])
        full = '["api","prometheus","nvml-exporter"]'
        zeros = "0" * 40
        for path, base, unsigned, images, docs in [
            ("monitoring/otel/otel-collector-config.yml", None, "true", full, "false"),
            ("monitoring/grafana/provisioning/x.json", None, "true", full, "false"),
            ("docker/grafana/Dockerfile", None, "false", '["grafana"]', "false"),
            ("api/app.py", None, "false", '["api"]', "false"),
            ("docs/guide.md", None, "false", "[]", "true"),
            # First push of a branch: compared with main, not treated as unknown.
            ("docs/guide.md", zeros, "false", "[]", "true"),
            ("api/app.py", zeros, "false", '["api"]', "false"),
            # An unreachable base stays fail-safe.
            ("docs/guide.md", "1" * 40, "true", full, "false"),
        ]:
            with self.subTest(path=path, base=base), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp) / "repo"
                (repo / ".github/scripts").mkdir(parents=True)
                shutil.copy(root / ".github/scripts/changes.py", repo / ".github/scripts")

                def git(*args):
                    return subprocess.run(
                        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                         "-c", "commit.gpgsign=false", *args],
                        cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
                git("init", "-q")
                git("add", ".")
                git("commit", "-qm", "base")
                start = git("rev-parse", "HEAD")
                git("update-ref", "refs/remotes/origin/main", start)
                changed = repo / path
                changed.parent.mkdir(parents=True, exist_ok=True)
                changed.write_text("change")
                git("add", ".")
                git("commit", "-qm", "change")
                output = Path(tmp) / "output"
                env = dict(os.environ, BASE=base or start, RUNNER_TEMP=tmp, GITHUB_OUTPUT=str(output),
                           GITHUB_STEP_SUMMARY=str(Path(tmp) / "summary"), GITHUB_EVENT_NAME="push",
                           GITHUB_REPOSITORY="faresalawneh/LLM-Graduation-Project",
                           GITHUB_REF="refs/heads/fix/example", GITHUB_REF_PROTECTED="false",
                           GITHUB_ACTOR="teammate", RUN_INITIATOR="teammate", PR_SOURCE="",
                           PR_AUTHOR="", PR_ACTION="", GITHUB_HEAD_REF="", GITHUB_BASE_REF="")
                subprocess.run(["bash", "-eu", "-c", script], check=True, cwd=repo, env=env)
                values = dict(line.split("=", 1) for line in output.read_text().splitlines())
                self.assertEqual(values["private"], "false")
                self.assertEqual(values["unsigned"], unsigned)
                self.assertEqual(values["images"], images)
                self.assertEqual(values["docs"], docs)

    def test_unsigned_grafana_boundary(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github/workflows/main.yml").read_text()
        steps = workflow.split("\n      - ")
        unsigned = [s for s in steps if s.startswith("name: Build and scan patched Grafana without signing")]
        self.assertEqual(len(unsigned), 1)
        self.assertIn("sign: 'false'", unsigned[0])
        self.assertNotIn("secrets.", unsigned[0])
        for name in ("Verify signed image identity", "Authorize publication"):
            step = next(s for s in steps if s.startswith("name: " + name))
            self.assertIn("needs.plan.outputs.private == 'true'", step)
            self.assertNotIn("unsigned", step)
        action = (root / ".github/actions/private-grafana/action.yml").read_text()
        self.assertIn("default: 'true'", action)
        self.assertNotIn("ALLOW_LOADING_UNSIGNED", action)

    def test_public_artifact_boundary(self):
        from pathlib import Path
        import re
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github/workflows/main.yml").read_text()
        self.assertNotIn("github.event.repository.private", workflow)
        integration = workflow.split("  integration:\n", 1)[1].split("  gate:\n", 1)[0]
        # Only release metadata may leave this job via GitHub artifact uploads.
        uploads = integration.split("uses: actions/upload-artifact@")[1:]
        self.assertEqual(len(uploads), 2)
        paths = [re.search(r"(?m)^ +path: (.+)$", step)[1] for step in uploads]
        self.assertEqual(paths, ["recovery.json", "manifest.json"])
        self.assertNotIn("actions/upload-artifact", (root / ".github/actions/private-grafana/action.yml").read_text())
        self.assertIn('archive="$RUNNER_TEMP/grafana.tar"', integration)
        self.assertLess(integration.index("check_registry.py"), integration.index("publish.sh"))
