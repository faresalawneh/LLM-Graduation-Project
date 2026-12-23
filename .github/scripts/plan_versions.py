"""Plan release numbers from independently verified manifests. No registry writes."""
import argparse
import json
import re
import subprocess
from pathlib import Path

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


def verified(path, sha, namespace):
    data = json.loads(path.read_text())
    subprocess.run(["jq", "-e", "--arg", "sha", sha, "--arg", "namespace", namespace,
                    "-f", str(VALIDATOR)], input=json.dumps(data), text=True,
                   stdout=subprocess.DEVNULL, check=True)
    return data


def plan(previous, candidate, changes):
    images = candidate["images"]
    if previous["sha"] == candidate["sha"]:
        raise ValueError("candidate must be a new revision")
    changed = {k for k in images if previous["images"][k]["digest"] != images[k]["digest"]}
    if not changed or changed != set(changes):
        raise ValueError(f"declare one bump for each changed digest: {sorted(changed)}")
    level = max(changes.values(), key=LEVELS.index)
    return {
        "sha": candidate["sha"],
        "version": bump(previous["version"], level),
        "images": {key: {**item, "version": bump(previous["images"][key]["version"], changes.get(key))}
                   for key, item in images.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previous", "candidate", "changes"):
        parser.add_argument(name, type=Path)
    for name in ("previous-sha", "candidate-sha", "namespace"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    old = verified(args.previous, args.previous_sha, args.namespace)
    new = verified(args.candidate, args.candidate_sha, args.namespace)
    print(json.dumps(plan(old, new, json.loads(args.changes.read_text())), indent=2, sort_keys=True))
