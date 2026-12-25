import hashlib
import io
import json
import unittest
import zipfile
from unittest.mock import patch

from baseline import baseline, REPO


class TestBaseline(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        repo = dict(full_name=REPO)
        self.run = dict(id=1, run_attempt=1, path=".github/workflows/main.yml", event="push",
                        head_branch="main", head_sha=self.sha, status="completed",
                        conclusion="success", repository=repo, head_repository=repo)
        self.job = dict(name="publish-images", conclusion="success", head_sha=self.sha,
                        run_attempt=1, started_at="2026-01-01T00:00:00Z", completed_at="2026-01-01T00:02:00Z")
        images = {}
        for service in ("grafana", "api", "prometheus", "nvml-exporter"):
            name = "example/llm-observability-" + service
            digest = "sha256:" + "b" * 64
            images[service] = dict(repository=name, reference=name+"@"+digest, digest=digest)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("manifest.json", json.dumps(dict(sha=self.sha, images=images)))
        self.data = buf.getvalue()
        self.artifact = dict(id=2, name="release-manifest", expired=False, workflow_run=dict(id=1, head_sha=self.sha),
                             created_at="2026-01-01T00:01:00Z",
                             size_in_bytes=len(self.data), digest="sha256:"+hashlib.sha256(self.data).hexdigest())

    def read(self):
        responses = {"runs/1": json.dumps(self.run),
                     "runs/1/jobs?per_page=100": json.dumps(dict(jobs=[self.job])),
                     "runs/1/artifacts?name=release-manifest": json.dumps(
                         dict(total_count=1, artifacts=[self.artifact])),
                     "artifacts/2/zip": self.data}
        with patch("baseline.api", side_effect=responses.__getitem__):
            return baseline(1, self.sha, "example")

    def test_valid(self):
        self.assertEqual(len(self.read()["images"]), 4)

    def test_reject(self):
        for obj, key, value in (
            (self.run, "event", "pull_request"), (self.run, "head_sha", "c"*40),
            (self.run, "head_branch", "feature"), (self.job, "conclusion", "skipped"),
            (self.artifact, "name", "partial-promotion-recovery"),
            (self.run, "run_attempt", 2), (self.artifact, "created_at", "2025-12-31T23:59:00Z"),
            (self.artifact, "digest", "bad"), (self.artifact, "expired", True),
        ):
            with self.subTest(key=key), patch.dict(obj, {key: value}), self.assertRaises(ValueError):
                self.read()

    def test_first_plan(self):
        from copy import deepcopy
        from baseline import seed
        from plan_versions import plan
        manifest = self.read()
        approval = dict(sha=self.sha, version="1.0.0", images={
            name: dict(reference=image["reference"], version="0.2.0")
            for name, image in manifest["images"].items()})
        previous = seed(manifest, approval)
        self.assertNotIn("version", manifest["images"]["api"])
        candidate = deepcopy(manifest)
        candidate["sha"] = "c"*40
        api = candidate["images"]["api"]
        api["digest"] = "sha256:" + "d"*64
        api["reference"] = api["repository"] + "@" + api["digest"]
        proposal = plan(previous, candidate, {"api": "minor"}, {"api"})
        self.assertEqual(proposal["version"], "1.1.0")
        self.assertEqual(proposal["images"]["api"]["version"], "0.3.0")
        self.assertEqual(proposal["images"]["grafana"], previous["images"]["grafana"])
        for obj, key, value in (
            (approval, "sha", "c"*40), (approval, "images", {}),
            (approval, "version", "latest"), (approval["images"]["api"], "version", None),
            (approval["images"]["api"], "reference", "other@sha256:"+"b"*64),
            (manifest["images"]["api"], "version", "0.1.0"),
        ):
            with self.subTest(key=key), patch.dict(obj, {key: value}), self.assertRaises(ValueError):
                seed(manifest, approval)

    def test_duplicate_approval(self):
        from unittest.mock import Mock
        from plan_versions import read_object
        path = Mock()
        path.read_text.return_value = '{"images":{"api":1,"api":2}}'
        with self.assertRaises(ValueError):
            read_object(path)

    def test_rescan_uses_live_policy(self):
        import subprocess
        from pathlib import Path
        from baseline import rescan

        ref = self.read()["images"]["api"]["reference"]
        image_id = "sha256:" + "d"*64
        run = subprocess.run
        target = dict(Target="api")
        report = dict(ArtifactType="container_image", Metadata=dict(ImageID=image_id),
                      Results=[target])

        def simulate(command, **kwargs):
            if command[0] == "bash":
                return run(command, check=True, env=kwargs["env"], capture_output=True)
            if command == ["trivy", "--version"]:
                return subprocess.CompletedProcess(command, 0, stdout="Version: 0.69.3")
            self.assertEqual(command[-1], ref)
            if command[:2] == ["docker", "pull"]:
                return
            if command[:3] == ["docker", "image", "inspect"]:
                return subprocess.CompletedProcess(command, 0, stdout=image_id)
            self.assertEqual(command[:2], ["trivy", "image"])
            self.assertNotIn("TRIVY_SKIP_FILES", kwargs["env"])
            Path(command[command.index("--output")+1]).write_text(json.dumps(report))

        with patch.dict("os.environ", TRIVY_SKIP_FILES="*"), patch("subprocess.run", side_effect=simulate):
            self.assertEqual(rescan({"api": ref}), {"api": image_id})
            for finding in (dict(Severity="CRITICAL"), dict(Severity="HIGH", FixedVersion="2")):
                target["Vulnerabilities"] = [finding]
                with self.assertRaises(subprocess.CalledProcessError):
                    rescan({"api": ref})
            target.clear()
            target["Target"] = "api"
            report["Metadata"]["ImageID"] = "sha256:" + "f"*64
            with self.assertRaises(subprocess.CalledProcessError):
                rescan({"api": ref})

    def test_reconcile_publications(self):
        from copy import deepcopy
        from baseline import advance, handoff
        old = self.read()
        approval = dict(sha=self.sha, version="1.0.0", images={
            name: dict(reference=image["reference"], version="1.0.0")
            for name, image in old["images"].items()})
        new = deepcopy(old)
        new["sha"] = "c"*40
        api = new["images"]["api"]
        api["digest"] = "sha256:" + "d"*64
        api["reference"] = api["repository"] + "@" + api["digest"]
        args = (old, approval, 3, new["sha"], "example", {"api": "patch"})
        with patch("baseline.baseline", return_value=new) as fetch, patch(
            "baseline.required_images", return_value={"api"}
        ) as diff:
            result = advance(*args)
            fetch.assert_called_once_with(3, new["sha"], "example")
            diff.assert_called_once_with(old["sha"], new["sha"])
            self.assertEqual(result["images"]["api"]["version"], "1.0.1")
            self.assertEqual(result["images"]["grafana"]["version"], "1.0.0")
            tag = api["repository"] + ":v1.0.1"
            snapshot = {img["repository"] + ":v1.0.0": img["digest"]
                        for name, img in old["images"].items() if name != "api"}
            with patch("baseline.check_tag_protection") as check:
                with self.assertRaises(ValueError):
                    handoff(old, result, snapshot)
                check.assert_not_called()
                snapshot[tag] = None
                record = handoff(old, result, snapshot)
                check.assert_called_once_with(result)
                self.assertEqual(record["previous_sha"], self.sha)
                self.assertEqual(record["proposal"], result)
                self.assertEqual(record["tags"]["create"], {tag: api["reference"]})
                self.assertEqual(len(record["tags"]["keep"]), 3)
                check.side_effect = ValueError("unprotected")
                with self.assertRaisesRegex(ValueError, "unprotected"):
                    handoff(old, result, snapshot)
            for target in (new, api):
                with patch.dict(target, version="2.0.0"), self.assertRaises(ValueError):
                    advance(*args)

    def test_mixed_rehearsal(self):
        import subprocess
        from baseline import rehearse
        refs = {k: v["reference"] for k, v in self.read()["images"].items() if k != "api"}
        services = ("api", "prometheus", "grafana", "nvml-exporter")
        ids = {k: "sha256:" + str(i)*64 for i, k in enumerate(services)}
        info = {"Id": ids["api"], "Config": {"Labels": {
            "org.opencontainers.image.revision": self.sha,
            "org.opencontainers.image.source": "https://github.com/" + REPO}}}
        with patch("baseline.subprocess.check_output", return_value=json.dumps([info])), patch(
                "baseline.rescan", return_value=ids) as scan, patch("baseline.subprocess.run") as smoke:
            with self.assertRaises(ValueError):
                rehearse(refs, set(), self.sha)
            with self.assertRaises(ValueError):
                rehearse(refs, {"api"}, "c"*40)
            scan.assert_not_called()
            scan.side_effect = subprocess.CalledProcessError(1, "gate")
            with self.assertRaises(subprocess.CalledProcessError):
                rehearse(refs, {"api"}, self.sha)
            smoke.assert_not_called()
            scan.side_effect = None
            rehearse(refs, {"api"}, self.sha)
            scan.assert_called_with(refs, local_ids={"api": ids["api"]})
            self.assertEqual(smoke.call_args.args[0][2:], list(ids.values()))

    def test_smoke_rejects_partial_or_mutable_inputs(self):
        import subprocess
        from pathlib import Path
        script = Path(__file__).with_name("smoke.sh")
        for args in (["sha256:" + "a"*64], ["latest"]*4):
            self.assertEqual(subprocess.run(["bash", script, *args]).returncode, 2)
