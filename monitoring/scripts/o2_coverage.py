#!/usr/bin/env python3
"""O2 telemetry coverage for one run window (#52).

O2 (README, "Measurable objectives"): the share of required series that have
at least 1 sample per 15 s throughout a steady run. The required series are the
ones #52 lists.

Samples are read with a range selector (name[Ns] evaluated at the window end),
which returns the raw scraped samples. A stepped range query is not used: it
carries the last value forward for up to Prometheus's lookback and would hide
gaps.

Pass rule: a series passes if the window has no gap over 15 s without a sample,
counting the stretches before the first and after the last sample. The share of
full 15 s blocks, counted from the window start, that hold a sample is printed
for information only; it does not change the result.

Known limit (#52, not decided): the OTel collector sets no metric_expiration, so
it re-exposes the last ttft_ms, request_latency_ms and throughput values for up
to 5 minutes. Those count as samples here, so a shorter gap in AIPerf's stream
cannot be seen. The longest stretch with an unchanged value is printed for
information only.

Exit code: 0 every required series passes, 1 any does not, 2 the check could
not run.

The command does not write to MLflow. Decided for #52: results go into the
benchmark's own MLflow run for Phase 2 steady runs, and Phase 1 runs stay
unchanged. run_experiment.sh therefore passes --o2 to mlflow_log_run.py for
steady runs only; it calls log_to_mlflow() inside the run it has just opened.

Usage:
    python o2_coverage.py --run-id ID --mlflow-db mlruns/mlflow.db
    python o2_coverage.py --export DIR/profile_export_aiperf.json --scenario steady
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import requests

INTERVAL_SECONDS = 15.0
GAP_RULE = "no gap over 15 s without a sample"
# The OTel metrics carry a scenario label; only the run's own scenario counts.
SCENARIO_SERIES = ("ttft_ms", "request_latency_ms", "throughput_tokens_per_sec")
REQUIRED_SERIES = SCENARIO_SERIES + (
    "vllm:num_requests_waiting",
    "vllm:num_requests_running",
    "vllm:gpu_cache_usage_perc",
    "DCGM_FI_DEV_SM_CLOCK",
    "DCGM_FI_DEV_FB_USED",
)
SCENARIOS = ("steady", "burst")
Fetch = Callable[[str, float, float], list]


class CoverageError(RuntimeError):
    """The check cannot be run as defined."""


@dataclass(frozen=True)
class Window:
    """The benchmark window, in epoch seconds."""

    start: float
    end: float
    scenario: str


@dataclass(frozen=True)
class SeriesResult:
    """Coverage of one required series."""

    name: str
    selector: str
    samples: int
    intervals_covered: int
    intervals_total: int
    coverage_pct: float
    max_gap_s: float
    longest_unchanged_s: float
    result: str  # "pass" or "fail"


def selector(name: str, scenario: str) -> str:
    """Return the PromQL selector for a required series."""
    if name in SCENARIO_SERIES:
        return f'{name}{{scenario="{scenario}"}}'
    return name


def evaluate(
    name: str, query: str, samples: Sequence[tuple[float, str]], window: Window,
) -> SeriesResult:
    """Judge one series from its raw samples.

    Args:
        name: Required series name.
        query: Selector the samples came from.
        samples: (timestamp, value) pairs, from any label sets of the series.
        window: The benchmark window.

    Returns:
        The coverage figures. Samples outside the window are ignored.
    """
    inside = sorted((t, v) for t, v in samples if window.start <= t <= window.end)
    times = [t for t, _ in inside]
    total = int((window.end - window.start) // INTERVAL_SECONDS)
    hit = {int((t - window.start) // INTERVAL_SECONDS) for t in times}
    covered = sum(index in hit for index in range(total))
    edges = [window.start, *times, window.end]
    max_gap = max(later - earlier for earlier, later in zip(edges, edges[1:]))
    unchanged, since = 0.0, 0
    for index in range(1, len(inside)):
        if inside[index][1] != inside[since][1]:
            since = index
        unchanged = max(unchanged, inside[index][0] - inside[since][0])
    result = "pass" if max_gap <= INTERVAL_SECONDS else "fail"
    return SeriesResult(
        name, query, len(times), covered, total, round(100 * covered / total, 2),
        round(max_gap, 3), round(unchanged, 1), result)


def check(window: Window, fetch: Fetch) -> dict:
    """Run the check for every required series.

    Raises:
        CoverageError: If the window is shorter than one interval.
    """
    if window.end - window.start < INTERVAL_SECONDS:
        raise CoverageError("the window is shorter than one 15 s interval")
    results = []
    for name in REQUIRED_SERIES:
        query = selector(name, window.scenario)
        results.append(evaluate(
            name, query, fetch(query, window.start, window.end), window))
    passing = sum(r.result == "pass" for r in results)
    return {
        "objective": "O2",
        "scenario": window.scenario,
        # O2 is defined for the steady run; other windows are information only.
        "o2_window": window.scenario == "steady",
        "window_start_utc": _utc(window.start),
        "window_end_utc": _utc(window.end),
        "interval_seconds": INTERVAL_SECONDS,
        "pass_rule": GAP_RULE,
        "required_series": len(results),
        "series_passing": passing,
        "series_failing": len(results) - passing,
        "overall_pct": round(100 * passing / len(results), 2),
        "all_required_pass": passing == len(results),
        "series": [asdict(r) for r in results],
    }


def prometheus_fetch(base_url: str, session: Optional[requests.Session] = None) -> Fetch:
    """Return a function that reads raw samples from a Prometheus server."""
    http = session or requests.Session()

    def fetch(query: str, start: float, end: float) -> list:
        span = math.ceil(end - start) + 1
        try:
            response = http.get(
                f"{base_url.rstrip('/')}/api/v1/query",
                params={"query": f"{query}[{span}s]", "time": end}, timeout=60)
            response.raise_for_status()
            body = response.json()
            if body.get("status") != "success" or body["data"]["resultType"] != "matrix":
                raise CoverageError(f"unexpected Prometheus reply for {query}")
            return [(float(t), v) for series in body["data"]["result"]
                    for t, v in series["values"]]
        except (requests.RequestException, ValueError, KeyError) as exc:
            raise CoverageError(f"Prometheus query failed for {query}: {exc}") from exc

    return fetch


def window_from_export(export_path: Path, scenario: str) -> Window:
    """Read the benchmark window from an AIPerf export.

    AIPerf 0.11 writes start_time and end_time as local time without an offset.
    The offset is taken from the same run's run_manifest.json, never assumed.

    Raises:
        CoverageError: If a file, field or offset is missing, or the scenario
            is not steady or burst.
    """
    if scenario not in SCENARIOS:
        raise CoverageError(f"scenario must be one of {SCENARIOS}, got {scenario!r}")
    try:
        export = json.loads(export_path.read_text())
        start, end = (datetime.fromisoformat(export[k]) for k in ("start_time", "end_time"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CoverageError(f"cannot read the window from {export_path}: {exc!r}") from exc
    if start.tzinfo is None or end.tzinfo is None:
        manifest = export_path.parent / "run_manifest.json"
        try:
            stamp = json.loads(manifest.read_text())["start_time"]
            offset = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S%z").tzinfo
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CoverageError(
                f"the export has no UTC offset and {manifest} does not give one: "
                f"{exc!r}") from exc
        start, end = start.replace(tzinfo=offset), end.replace(tzinfo=offset)
    if end <= start:
        raise CoverageError("end_time is not after start_time")
    return Window(start.timestamp(), end.timestamp(), scenario)


def window_from_mlflow(database: Path, run_id: str) -> Window:
    """Find a run's AIPerf export through the MLflow SQLite store (read-only).

    Raises:
        CoverageError: If the store or run cannot be read, or the run has no
            scenario parameter.
    """
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise CoverageError("--run-id must be a full 32-character MLflow run ID")
    if not database.is_file():
        raise CoverageError(f"no MLflow database at {database}")
    connection = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)
    try:
        run = connection.execute(
            "select artifact_uri from runs where run_uuid=?", (run_id,)).fetchone()
        scenario = connection.execute(
            "select value from params where run_uuid=? and key='scenario'",
            (run_id,)).fetchone()
    except sqlite3.Error as exc:
        raise CoverageError(f"cannot read {database}: {exc}") from exc
    finally:
        connection.close()
    if run is None or scenario is None:
        raise CoverageError(f"run {run_id} or its scenario parameter is not in {database}")
    artifacts = Path(run[0].removeprefix("file://"))
    return window_from_export(artifacts / "profile_export_aiperf.json", scenario[0])


def _utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def table(report: dict) -> str:
    """Format a report for the terminal."""
    lines = [
        f"O2 coverage | {report['scenario']} | {report['window_start_utc']} to "
        f"{report['window_end_utc']}",
        f"pass rule: {report['pass_rule']}; block columns are information only",
        f"{'series':28} {'samples':>7} {'max gap s':>9} {'15 s blocks':>12} "
        f"{'block %':>8} {'unchanged s':>11}  result",
    ]
    for s in report["series"]:
        blocks = f"{s['intervals_covered']}/{s['intervals_total']}"
        lines.append(
            f"{s['name']:28} {s['samples']:>7} {s['max_gap_s']:>9.2f} {blocks:>12} "
            f"{s['coverage_pct']:>8.2f} {s['longest_unchanged_s']:>11.1f}  {s['result']}")
    lines.append(
        f"required series passing: {report['series_passing']}/{report['required_series']} "
        f"({report['overall_pct']:.2f} %), failing {report['series_failing']}")
    if not report["o2_window"]:
        lines.append("note: O2 is defined for the steady run; this window is information only")
    lines.append("note: OTel values can be re-exposed for up to 5 minutes (see #52)")
    return "\n".join(lines)


def log_to_mlflow(report: dict, tracker: Any, source_run_id: Optional[str] = None) -> None:
    """Write an O2 report to the active MLflow run.

    The caller chooses and opens the run. This function never starts, resumes or
    searches for one.

    Args:
        report: The result of check().
        tracker: The mlflow module, or any object with log_metrics, set_tags
            and log_dict.
        source_run_id: ID of the benchmark run the window came from, if known.
    """
    metrics = {
        "o2_all_required_pass": float(report["all_required_pass"]),
        "o2_required_series": float(report["required_series"]),
        "o2_series_passing": float(report["series_passing"]),
        "o2_overall_pct": float(report["overall_pct"]),
    }
    for series in report["series"]:
        # A colon is not accepted in MLflow keys on every platform.
        key = series["name"].replace(":", "_")
        metrics[f"o2_pass.{key}"] = float(series["result"] == "pass")
        metrics[f"o2_block_coverage_pct.{key}"] = float(series["coverage_pct"])
        metrics[f"o2_max_gap_s.{key}"] = float(series["max_gap_s"])
    tags = {
        "o2_result": "pass" if report["all_required_pass"] else "fail",
        "o2_pass_rule": report["pass_rule"],
        "o2_scenario": report["scenario"],
        # "false" marks a window O2 is not defined for (information only).
        "o2_applies": str(report["o2_window"]).lower(),
        "o2_window_start_utc": report["window_start_utc"],
        "o2_window_end_utc": report["window_end_utc"],
    }
    if source_run_id:
        tags["o2_source_run_id"] = source_run_id
    tracker.log_metrics(metrics)
    tracker.set_tags(tags)
    tracker.log_dict(report, "o2_coverage.json")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="O2 telemetry coverage for one run (#52).")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run-id", help="MLflow run ID (needs --mlflow-db)")
    source.add_argument("--export", type=Path, help="profile_export_aiperf.json (needs --scenario)")
    parser.add_argument("--mlflow-db", type=Path)
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--prometheus-url", default="http://localhost:9090")
    parser.add_argument("--json", type=Path, help="also write the report to this file")
    args = parser.parse_args(argv)
    if args.run_id and (args.mlflow_db is None or args.scenario):
        parser.error("--run-id needs --mlflow-db and takes the scenario from the run")
    if args.export and (args.scenario is None or args.mlflow_db):
        parser.error("--export needs --scenario and not --mlflow-db")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        window = (window_from_mlflow(args.mlflow_db, args.run_id) if args.run_id
                  else window_from_export(args.export, args.scenario))
        report = check(window, prometheus_fetch(args.prometheus_url))
        if args.json:
            args.json.write_text(json.dumps(report, indent=2) + "\n")
    except (CoverageError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(table(report))
    return 0 if report["all_required_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
