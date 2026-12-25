"""Read a pinned GitHub release manifest and list candidates for fresh scans."""
import argparse
from copy import deepcopy
import hashlib
import io
import json
import os
import sys
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from plan_versions import (bump, check_tag_protection, plan, preview_tags, read_object,
                           required_images, verified)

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
    publisher, = [j for j in jobs if j["name"] == "publish-images"]
    if (publisher["conclusion"] != "success" or publisher["head_sha"] != sha or
            publisher["run_attempt"] != run["run_attempt"]):
        raise ValueError("missing successful publication")
    result = json.loads(api(root + "/artifacts?name=release-manifest"))
    if result["total_count"] != 1:
        raise ValueError("expected one release manifest")
    artifact, = result["artifacts"]
    if (artifact["name"] != "release-manifest" or artifact["expired"] or
            artifact["workflow_run"]["head_sha"] != sha or
            not publisher["started_at"] <= artifact["created_at"] <= publisher["completed_at"] or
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


def seed(manifest, approved):
    """Only copy versions from a separately approved record for these exact images."""
    result = deepcopy(manifest)

    def assign(target, record):
        version = bump(record.get("version"), None)
        if target.get("version", version) != version:
            raise ValueError("conflicting published version")
        target["version"] = version

    if (approved.get("sha") != manifest["sha"] or
            not isinstance(approved.get("images"), dict) or
            approved["images"].keys() != manifest["images"].keys()):
        raise ValueError("approval does not cover this publication")
    assign(result, approved)
    for name, image in result["images"].items():
        record = approved["images"][name]
        if not isinstance(record, dict) or record.get("reference") != image["reference"]:
            raise ValueError(f"unapproved image: {name}")
        assign(image, record)
    return result


def advance(previous, approval, run_id, sha, namespace, changes):
    """Reconcile an approved baseline with a subsequent verified publication."""
    if previous["sha"] == sha:
        raise ValueError("expected a different publication")
    old = seed(previous, approval)
    new = baseline(run_id, sha, namespace)
    required = required_images(old["sha"], new["sha"])
    proposal = plan(old, new, changes, required)
    # A future version-aware publisher must agree with the computed versions.
    return seed(new, proposal)


def handoff(previous, proposal, observed):
    """Prepare a review record only after both registry checks succeed."""
    tags = preview_tags(previous, proposal, observed)
    check_tag_protection(proposal)
    return dict(previous_sha=previous["sha"], proposal=proposal, tags=tags)


def rescan(references, *, local_ids=None):
    """Pull immutable candidates and apply the CI policy without starting containers."""
    if not references and not local_ids:
        return {}
    gate = Path(__file__).resolve().parents[1] / "actions/scan/check.sh"
    env = {k: v for k, v in os.environ.items() if not k.startswith("TRIVY_")}
    version = subprocess.check_output(["trivy", "--version"], env=env, text=True)
    if "Version: 0.69.3" not in version.splitlines():
        raise ValueError("expected Trivy 0.69.3 to match CI")
    ids = {}
    with tempfile.TemporaryDirectory() as tmp:
        for service, reference in references.items():
            subprocess.run(["docker", "pull", "--platform=linux/amd64", reference],
                           check=True, stdout=sys.stderr)
            image_id = subprocess.check_output(
                ["docker", "image", "inspect", "--format", "{{.Id}}", reference],
                text=True).strip()
            ids[service] = image_id
        for service, image_id in (local_ids or {}).items():
            if service in ids:
                raise ValueError("cannot replace a baseline image")
            ids[service] = image_id
        for service, image_id in ids.items():
            if not re.fullmatch("sha256:[0-9a-f]{64}", image_id):
                raise ValueError("expected full image ID")
            reference = references.get(service, image_id)
            report = Path(tmp, service + ".json")
            subprocess.run(["trivy", "image", "--image-src", "docker", "--scanners", "vuln",
                            "--ignore-unfixed=false", "--format", "json", "--output",
                            str(report), reference], check=True, env=env, cwd=tmp, stdout=sys.stderr)
            subprocess.run(["bash", str(gate), str(report)], check=True, stdout=sys.stderr,
                           env={**os.environ, "EXPECTED_ID": image_id})
    return ids


def rehearse(references, rebuild, head):
    """Require complete, disjoint inputs and scan every image before integration."""
    services = ("api", "prometheus", "grafana", "nvml-exporter")
    if set(references) & rebuild or set(references) | rebuild != set(services):
        raise ValueError("invalid service partition")
    local = {}
    for service in sorted(rebuild):
        info, = json.loads(subprocess.check_output(
            ["docker", "image", "inspect", f"llm-observability-{service}:ci-test"]))
        labels = info["Config"]["Labels"]
        if (labels.get("org.opencontainers.image.revision") != head or
                labels.get("org.opencontainers.image.source") != "https://github.com/" + REPO):
            raise ValueError(f"unexpected build provenance for {service}")
        local[service] = info["Id"]
    ids = rescan(references, local_ids=local)
    smoke = Path(__file__).resolve().with_name("smoke.sh")
    subprocess.run(["bash", str(smoke), *(ids[name] for name in services)],
                   check=True, stdout=sys.stderr)
    return ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=int)
    parser.add_argument("approved_sha")
    parser.add_argument("namespace")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rehearse", action="store_true",
                      help="scan all four images and run local isolated integration")
    mode.add_argument("--rescan", action="store_true", help="pull and scan unchanged references")
    mode.add_argument("--seed", type=Path, help="approved version record for this run")
    mode.add_argument("--advance", nargs=4, metavar=("APPROVAL", "NEXT_RUN", "NEXT_SHA", "CHANGES"),
                      help="propose versions from two verified publications")
    parser.add_argument("--handoff", type=Path, metavar="SNAPSHOT",
                        help="with --advance, preview tags and require Docker Hub protection")
    args = parser.parse_args()
    if args.handoff and not args.advance:
        parser.error("--handoff requires --advance")
    manifest = baseline(args.run, args.approved_sha, args.namespace)
    if args.advance:
        approval, next_run, next_sha, changes = args.advance
        proposal = advance(manifest, read_object(Path(approval)), int(next_run), next_sha,
                           args.namespace, read_object(Path(changes)))
        if args.handoff:
            proposal = handoff(manifest, proposal, read_object(args.handoff))
        print(json.dumps(proposal, indent=2))
        raise SystemExit(0)
    if args.seed:
        print(json.dumps(seed(manifest, read_object(args.seed)), indent=2))
        raise SystemExit(0)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    rebuild = required_images(args.approved_sha, head)
    references = {k: v["reference"] for k, v in manifest["images"].items() if k not in rebuild}
    result = dict(base=args.approved_sha, candidate=head, rebuild=sorted(rebuild), rescan=references)
    if args.rehearse:
        result["scanned_ids"] = rehearse(references, rebuild, head)
    if args.rescan:
        result["scanned_ids"] = rescan(references)
    print(json.dumps(result, indent=2))
