"""Render an isolated provisioning copy for a future signed datasource test."""
import argparse
import re
import shutil
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "monitoring/grafana/provisioning"


def render(org, output):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", org):
        raise ValueError("invalid organization slug")
    plugin = org + "-prometheus-datasource"
    relative = "datasources/prometheus.yml"
    config = (SOURCE / relative).read_text()
    marker = "    type: prometheus\n"
    if config.count(marker) != 1:
        raise ValueError("unexpected datasource configuration")
    if SOURCE in output.resolve().parents:
        raise ValueError("choose a directory outside the source")
    shutil.copytree(SOURCE, output)
    (output / relative).write_text(config.replace(marker, f"    type: {plugin}\n"))
    return plugin


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("org")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(render(args.org, args.output))
