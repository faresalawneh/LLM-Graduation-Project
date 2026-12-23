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
        self.run = dict(id=1, path=".github/workflows/main.yml", event="push",
                        head_branch="main", head_sha=self.sha, status="completed",
                        conclusion="success", repository=repo, head_repository=repo)
        self.job = dict(name="publish-images", conclusion="success")
        images = {}
        for service in ("grafana", "api", "prometheus", "nvml-exporter"):
            name = "example/llm-observability-" + service
            digest = "sha256:" + "b" * 64
            images[service] = dict(repository=name, reference=name+"@"+digest, digest=digest)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("manifest.json", json.dumps(dict(sha=self.sha, images=images)))
        self.data = buf.getvalue()
        self.artifact = dict(id=2, name="release-manifest", expired=False, workflow_run=dict(id=1),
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
