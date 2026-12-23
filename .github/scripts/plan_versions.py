"""Plan release numbers from independently verified manifests. No registry writes."""
import argparse
import json
import re
import subprocess
from urllib.request import urlopen
from pathlib import Path

from changes import classify

VALIDATOR = Path(__file__).with_name("verify-manifest.jq")
LEVELS = ("patch", "minor", "major")


def bump(version, level):
    if not isinstance(version, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version):
        raise ValueError("expected stable MAJOR.MINOR.PATCH")
    parts = list(map(int, version.split(".")))
    if level:
        index = 2 - LEVELS.index(level)
        parts[index] += 1
        parts[index + 1:] = [0] * (2 - index)
    return ".".join(map(str, parts))


def read_object(path):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj

    data = json.loads(path.read_text(), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def verified(path, sha, namespace):
    data = read_object(path)
    subprocess.run(["jq", "-e", "--arg", "sha", sha, "--arg", "namespace", namespace,
                    "-f", str(VALIDATOR)], input=json.dumps(data), text=True,
                   stdout=subprocess.DEVNULL, check=True)
    return data


def required_images(base, head):
    # Keep both paths of moves and preserve unusual filenames.
    subprocess.run(["git", "merge-base", "--is-ancestor", base, head], check=True)
    paths = subprocess.check_output([
        "git", "diff", "--no-renames", "--ignore-submodules=none",
        "--name-only", "-z", base, head, "--",
    ])
    return set(classify(paths.decode("utf-8").split("\0")[:-1])["images"])


def plan(previous, candidate, changes, required):
    images = candidate["images"]
    if previous["sha"] == candidate["sha"]:
        raise ValueError("candidate must be a new revision")
    changed = {k for k in images if previous["images"][k]["digest"] != images[k]["digest"]}
    if not changed or changed != set(changes):
        raise ValueError(f"declare one bump for each changed digest: {sorted(changed)}")
    if required - changed:
        raise ValueError(f"cannot reuse affected images: {sorted(required - changed)}")
    level = max(changes.values(), key=LEVELS.index)
    return {
        "sha": candidate["sha"],
        "version": bump(previous["version"], level),
        "images": {key: {**item, "version": bump(previous["images"][key]["version"], changes.get(key))}
                   for key, item in images.items()},
    }


VERSION_RULE = r"^v[0-9]+[.][0-9]+[.][0-9]+$"


def check_tag_protection(proposal):
    """Read public Hub metadata for verified repositories. Require a known RE2 rule."""
    for image in proposal["images"].values():
        repo = image["repository"]
        with urlopen(f"https://hub.docker.com/v2/repositories/{repo}/", timeout=15) as response:
            data = json.load(response)
        if data["namespace"] + "/" + data["name"] != repo:
            raise ValueError("unexpected Docker Hub repository")
        settings = data["immutable_tags_settings"]
        # Do not interpret arbitrary RE2 patterns as Python regular expressions.
        if settings["enabled"] is not True or settings["rules"] != [VERSION_RULE]:
            raise ValueError(f"unconfirmed version protection for {repo}, expected {VERSION_RULE}")


def preview_tags(previous, proposal, observed):
    """Compare intended service tags with an explicit registry snapshot. No writes."""
    targets = {}
    for name, image in proposal["images"].items():
        version = bump(image["version"], None)
        tag = f'{image["repository"]}:v{version}'
        if len("v" + version) > 128:
            raise ValueError("version exceeds Docker tag limit")
        targets[tag] = (image, previous["images"][name])
    if observed.keys() != targets.keys():
        raise ValueError(f"provide one registry observation per tag: {sorted(targets)}")
    create = {}
    keep = {}
    for tag, (image, prior) in targets.items():
        if observed[tag] == image["digest"]:
            keep[tag] = image["reference"]
        elif observed[tag] is None and image["digest"] != prior["digest"]:
            create[tag] = image["reference"]
        else:
            raise ValueError(f"missing unchanged tag or conflicting digest: {tag}")
    return dict(sha=proposal["sha"], version=proposal["version"], create=create, keep=keep)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previous", "candidate", "changes"):
        parser.add_argument(name, type=Path)
    for name in ("previous-sha", "candidate-sha", "namespace"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--preview-tags", type=Path, metavar="SNAPSHOT",
                        help="compare proposed Docker tags to an explicit registry snapshot")
    parser.add_argument("--check-hub", action="store_true",
                        help="require version-only protection on all public Docker Hub repositories")
    args = parser.parse_args()
    old = verified(args.previous, args.previous_sha, args.namespace)
    new = verified(args.candidate, args.candidate_sha, args.namespace)
    required = required_images(old["sha"], new["sha"])
    proposal = plan(old, new, read_object(args.changes), required)
    if args.check_hub:
        check_tag_protection(proposal)
    if args.preview_tags:
        proposal = preview_tags(old, proposal, read_object(args.preview_tags))
    print(json.dumps(proposal, indent=2, sort_keys=True))
