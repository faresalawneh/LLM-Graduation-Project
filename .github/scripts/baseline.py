"""Read a pinned GitHub release manifest and list candidates for fresh scans."""
import argparse
import hashlib
import io
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from plan_versions import required_images, verified

REPO = "faresalawneh/LLM-Graduation-Project"


def api(path):
    return subprocess.check_output(["gh", "api", f"repos/{REPO}/actions/{path}"])


def baseline(run_id, sha, namespace):
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("expected approved commit")
    root = f"runs/{int(run_id)}"
    run = json.loads(api(root))
    expected = dict(id=run_id, path=".github/workflows/main.yml", event="push",
                    head_branch="main", head_sha=sha, status="completed", conclusion="success")
    if (any(run[k] != v for k, v in expected.items()) or
            run["head_repository"]["full_name"] != REPO or run["repository"]["full_name"] != REPO):
        raise ValueError("untrusted run")
    jobs = json.loads(api(root + "/jobs?per_page=100"))["jobs"]
    if [j["conclusion"] for j in jobs if j["name"] == "publish-images"] != ["success"]:
        raise ValueError("missing successful publication")
    result = json.loads(api(root + "/artifacts?name=release-manifest"))
    if result["total_count"] != 1:
        raise ValueError("expected one release manifest")
    artifact, = result["artifacts"]
    if (artifact["name"] != "release-manifest" or artifact["expired"] or
            artifact["workflow_run"]["id"] != run_id or artifact["size_in_bytes"] > 65536):
        raise ValueError("invalid artifact")
    data = api(f'artifacts/{int(artifact["id"])}/zip')
    if "sha256:" + hashlib.sha256(data).hexdigest() != artifact["digest"]:
        raise ValueError("artifact digest mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as archive, tempfile.TemporaryDirectory() as tmp:
        member, = archive.infolist()
        if member.filename != "manifest.json" or member.file_size > 65536:
            raise ValueError("invalid archive")
        path = Path(tmp, "manifest.json")
        path.write_bytes(archive.read(member))
        return verified(path, sha, namespace)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=int)
    parser.add_argument("approved_sha")
    parser.add_argument("namespace")
    args = parser.parse_args()
    manifest = baseline(args.run, args.approved_sha, args.namespace)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    rebuild = required_images(args.approved_sha, head)
    print(json.dumps(dict(base=args.approved_sha, candidate=head, rebuild=sorted(rebuild),
                          rescan={k: v["reference"] for k, v in manifest["images"].items()
                                  if k not in rebuild}), indent=2))
