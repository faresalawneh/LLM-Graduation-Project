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

    def test_api_only_release_and_rollback_cli(self):
        """Run the planner and renderer against two real commits and synthetic digests."""
        import json
        import os
        import subprocess
        import sys
        import tempfile
        from pathlib import Path

        scripts = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = dict(os.environ, GIT_DIR=str(root / ".git"), GIT_WORK_TREE=tmp,
                       DOCKERHUB_NAMESPACE="example")

            def run(*args, **kwargs):
                return subprocess.check_output(args, cwd=root, text=True,
                                               env={**env, **kwargs}).strip()

            def commit(content):
                (root / "api/app.py").write_text(content)
                run("git", "add", "api/app.py")
                run("git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                    "commit", "-qm", content)
                return run("git", "rev-parse", "HEAD")

            run("git", "init", "-q")
            (root / "api").mkdir()
            base = commit("original")
            head = commit("fix")
            old = deepcopy(self.old)
            old["sha"] = base
            for index, (service, item) in enumerate(old["images"].items()):
                repo = "example/llm-observability-" + service
                digest = "sha256:" + str(index) * 64
                item.update(repository=repo, digest=digest, reference=repo + "@" + digest)
            new = deepcopy(old)
            new["sha"] = head
            del new["version"]
            for item in new["images"].values():
                del item["version"]
            api = new["images"]["api"]
            api["digest"] = "sha256:" + "f" * 64
            api["reference"] = api["repository"] + "@" + api["digest"]
            for filename, data in (("old.json", old), ("new.json", new), ("changes.json", {"api": "patch"})):
                (root / filename).write_text(json.dumps(data))

            proposal = json.loads(run(sys.executable, scripts / "plan_versions.py", "old.json",
                                      "new.json", "changes.json", "--previous-sha", base,
                                      "--candidate-sha", head, "--namespace", "example"))
            self.assertEqual(proposal["version"], "1.2.4")
            self.assertEqual(proposal["images"]["api"]["version"], "1.0.10")
            for service in ("grafana", "prometheus", "nvml-exporter"):
                self.assertEqual(proposal["images"][service], old["images"][service])
            (root / "proposal.json").write_text(json.dumps(proposal))
            for stage, filename, sha in (("before", "old.json", base),
                                         ("upgrade", "proposal.json", head),
                                         ("rollback", "old.json", base)):
                run("bash", scripts / "render-release.sh", filename, stage, EXPECTED_SHA=sha)
                rendered = json.loads((root / stage / "api.json").read_text())
                expected = api if stage == "upgrade" else old["images"]["api"]
                self.assertEqual(rendered["services"]["llm-api"]["image"], expected["reference"])
                self.assertEqual((root / stage / "monitoring.json").read_bytes(),
                                 (root / "before/monitoring.json").read_bytes())

    def test_preview_tags(self):
        from plan_versions import preview_tags
        proposal = plan(self.old, self.new, {"api": "patch"}, {"api"})
        observed = {}
        for name, image in proposal["images"].items():
            image["repository"] = "example/llm-observability-" + name
            image["digest"] = "sha256:" + image["digest"] * 64
            self.old["images"][name]["digest"] = "sha256:" + "a"*64
            image["reference"] = image["repository"] + "@" + image["digest"]
            observed[image["repository"] + ":v" + image["version"]] = image["digest"]
        api_tag = "example/llm-observability-api:v1.0.10"
        api = proposal["images"]["api"]
        # A retry with identical registry contents must never retag anything.
        self.assertEqual(preview_tags(self.old, proposal, observed)["create"], {})
        observed[api_tag] = None
        result = preview_tags(self.old, proposal, observed)
        self.assertEqual(result["create"], {api_tag: api["reference"]})
        self.assertEqual(len(result["keep"]), 3)
        for invalid in ({}, {**observed, api_tag: "sha256:" + "c"*64},
                        {**observed, "example/llm-observability-grafana:v1.0.9": None},
                        {**observed, "extra": None}):
            with self.assertRaises(ValueError):
                preview_tags(self.old, proposal, invalid)

    def test_hub_protection(self):
        import io
        import json
        import re
        from unittest.mock import patch
        from plan_versions import VERSION_RULE, check_tag_protection
        self.assertRegex("v1.23.4", VERSION_RULE)
        for tag in ("latest", "a"*40, "v1.2", "v1x2x3"):
            self.assertIsNone(re.fullmatch(VERSION_RULE, tag))
        proposal = {"images": {k: {"repository": "example/llm-observability-" + k}
                               for k in self.old["images"]}}

        def metadata(url, timeout):
            name = url.rstrip("/").split("/")[-1]
            record = dict(namespace="example", name=name, immutable_tags_settings={
                "enabled": True, "rules": [VERSION_RULE]})
            if name.endswith("-grafana"):
                record.update(override)
            return io.BytesIO(json.dumps(record).encode())

        with patch("plan_versions.urlopen", side_effect=metadata) as fetch:
            override = {}
            check_tag_protection(proposal)
            self.assertEqual(fetch.call_count, 4)
            for override in ({"namespace": "other"},
                             {"immutable_tags_settings": {"enabled": False, "rules": [VERSION_RULE]}},
                             {"immutable_tags_settings": {"enabled": True, "rules": [".*"]}}):
                with self.assertRaises(ValueError):
                    check_tag_protection(proposal)
