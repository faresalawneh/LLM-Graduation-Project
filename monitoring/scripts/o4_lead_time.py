#!/usr/bin/env python3
"""O4 early-warning lead time and false alarms for one run (#52).

Definitions decided on #52
(https://github.com/faresalawneh/LLM-Graduation-Project/issues/52#issuecomment-7386519212):

- Alert: the Prometheus rule VllmRequestsWaiting in
  monitoring/prometheus/rules/o4_alerts.yml (vllm:num_requests_waiting >= 1
  for 3 s, evaluated every 1 s, vLLM scraped every 1 s). Pre-registered: the
  rule is read from that file and reported, never tuned here.
- Breach: a request whose TTFT is over 1,000 ms (the O3 limit, kept for O4).
  The first breach is the breaching request that arrived first. Arrival is the
  request's request_start_ns in AIPerf's profile_export.jsonl (epoch ns).
- Burst run: lead time = first breach (arrival) minus first firing of the
  alert, in seconds. A positive value means the alert fired first.
- Steady run: false alarms = the number of firings of the alert.

"no breach" and "no alert" are results in their own right; they are never
reported as a lead time of 0.

A firing is read from Prometheus's ALERTS series (alertstate="firing") inside
the run window. Its samples come once per rule evaluation (1 s); a gap of more
than FIRING_GAP_SECONDS between samples starts a new firing.

The run window and the requests come from the run's artifact folder. AIPerf
0.11 writes the window as local time without an offset; the offset is taken
from run_manifest.json (see o2_coverage.window_from_export).

The command does not write to MLflow. run_experiment.sh passes --o4 to
mlflow_log_run.py for steady and burst runs, which calls log_to_mlflow() inside
the run it has just opened. Phase 1 runs are not written.

Exit code: 0 the analysis ran (whatever the result), 2 it could not run.

Usage:
    python o4_lead_time.py --run-id ID --mlflow-db mlruns/mlflow.db
    python o4_lead_time.py --artifacts DIR [--prometheus-url URL]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import requests
import yaml

import o2_coverage

TTFT_LIMIT_MS = 1000.0
ALERT_NAME = "VllmRequestsWaiting"
FIRING_QUERY = f'ALERTS{{alertname="{ALERT_NAME}",alertstate="firing"}}'
FIRING_GAP_SECONDS = 2.0
SCENARIOS = ("steady", "burst")
NO_BREACH = "no breach"
NO_ALERT = "no alert"
RULE_FILE = Path(__file__).resolve().parents[1] / "prometheus" / "rules" / "o4_alerts.yml"
Fetch = Callable[[str, float, float], list]


class LeadTimeError(RuntimeError):
    """The analysis cannot be run as defined."""


@dataclass(frozen=True)
class Request:
    """One completed request: arrival (epoch s) and TTFT (ms)."""

    arrival: float
    ttft_ms: float


def read_rule(path: Path = RULE_FILE) -> dict[str, str]:
    """Return the alert's expr and for: duration as written in the rule file.

    Raises:
        LeadTimeError: If the file or the alert cannot be read.
    """
    try:
        groups = yaml.safe_load(path.read_text())["groups"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise LeadTimeError(f"cannot read the alert rule from {path}: {exc!r}") from exc
    for group in groups:
        for rule in group.get("rules", []):
            if rule.get("alert") == ALERT_NAME:
                return {"expr": str(rule["expr"]), "for": str(rule.get("for", "0s")),
                        "interval": str(group.get("interval", "global"))}
    raise LeadTimeError(f"alert {ALERT_NAME} is not in {path}")


def read_requests(export_path: Path) -> tuple[list[Request], int]:
    """Read arrival and TTFT of every profiling request.

    Returns:
        The requests that have a TTFT, and the count of those without one
        (errors or cancelled requests), which are left out.

    Raises:
        LeadTimeError: If the file cannot be read.
    """
    found, skipped = [], 0
    try:
        with export_path.open() as handle:
            for line in handle:
                if not line.strip():
                    continue
                record = json.loads(line)
                meta = record.get("metadata", {})
                if meta.get("benchmark_phase", "profiling") != "profiling":
                    continue
                ttft = record.get("metrics", {}).get("time_to_first_token", {}).get("value")
                start = meta.get("request_start_ns")
                if ttft is None or start is None or meta.get("was_cancelled"):
                    skipped += 1
                    continue
                found.append(Request(start / 1e9, float(ttft)))
    except (OSError, ValueError, AttributeError) as exc:
        raise LeadTimeError(f"cannot read requests from {export_path}: {exc!r}") from exc
    return found, skipped


def first_breach(requests_: Sequence[Request]) -> Optional[Request]:
    """The earliest-arriving request with TTFT over the limit, or None."""
    over = [r for r in requests_ if r.ttft_ms > TTFT_LIMIT_MS]
    return min(over, key=lambda r: r.arrival) if over else None


def firings(samples: Sequence[tuple[float, str]], window: o2_coverage.Window) -> list[float]:
    """Start times of the alert's firings inside the window."""
    times = sorted(t for t, _ in samples if window.start <= t <= window.end)
    starts = []
    for index, t in enumerate(times):
        if index == 0 or t - times[index - 1] > FIRING_GAP_SECONDS:
            starts.append(t)
    return starts


def analyse(
    window: o2_coverage.Window, requests_: Sequence[Request], skipped: int, fetch: Fetch,
    rule: dict[str, str],
) -> dict:
    """Compute the O4 result for one run window."""
    fired = firings(fetch(FIRING_QUERY, window.start, window.end), window)
    # Every request in the export belongs to the run; the window bounds only
    # the alert query.
    in_window = list(requests_)
    report: dict[str, Any] = {
        "objective": "O4",
        "scenario": window.scenario,
        "window_start_utc": _utc(window.start),
        "window_end_utc": _utc(window.end),
        "alert": ALERT_NAME,
        "alert_expr": rule["expr"],
        "alert_for": rule["for"],
        "alert_eval_interval": rule["interval"],
        "ttft_limit_ms": TTFT_LIMIT_MS,
        "requests_with_ttft": len(in_window),
        "requests_without_ttft": skipped,
        "firings": len(fired),
        "first_firing_utc": _utc(fired[0]) if fired else None,
        "alert_result": "fired" if fired else NO_ALERT,
    }
    if window.scenario == "steady":
        report["false_alarms"] = len(fired)
        return report
    breach = first_breach(in_window)
    report.update({
        "breach_result": "breach" if breach else NO_BREACH,
        "first_breach_arrival_utc": _utc(breach.arrival) if breach else None,
        "first_breach_ttft_ms": breach.ttft_ms if breach else None,
        "lead_time_s": None,
    })
    if breach and fired:
        report["lead_time_s"] = round(breach.arrival - fired[0], 3)
        report["lead_time_result"] = "measured"
    else:
        report["lead_time_result"] = ", ".join(
            part for part, missing in ((NO_BREACH, not breach), (NO_ALERT, not fired))
            if missing)
    return report


def prometheus_fetch(base_url: str, session: Optional[requests.Session] = None) -> Fetch:
    """Return a function that reads the raw ALERTS samples from Prometheus."""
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
                raise LeadTimeError(f"unexpected Prometheus reply for {query}")
            return [(float(t), v) for series in body["data"]["result"]
                    for t, v in series["values"]]
        except (requests.RequestException, ValueError, KeyError) as exc:
            raise LeadTimeError(f"Prometheus query failed for {query}: {exc}") from exc

    return fetch


def load_run(artifacts: Path) -> tuple[o2_coverage.Window, list[Request], int]:
    """Read the window and the requests from a run's artifact folder.

    Raises:
        LeadTimeError: If a file is missing or the scenario is not steady or burst.
    """
    try:
        scenario = json.loads((artifacts / "run_manifest.json").read_text())["scenario"]
        window = o2_coverage.window_from_export(
            artifacts / "profile_export_aiperf.json", scenario)
    except (OSError, ValueError, KeyError, TypeError, o2_coverage.CoverageError) as exc:
        raise LeadTimeError(f"cannot read the run window from {artifacts}: {exc}") from exc
    found, skipped = read_requests(artifacts / "profile_export.jsonl")
    return window, found, skipped


def artifacts_from_mlflow(database: Path, run_id: str) -> Path:
    """Find a run's artifact folder through the MLflow SQLite store (read-only).

    Raises:
        LeadTimeError: If the store or run cannot be read.
    """
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise LeadTimeError("--run-id must be a full 32-character MLflow run ID")
    if not database.is_file():
        raise LeadTimeError(f"no MLflow database at {database}")
    connection = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)
    try:
        row = connection.execute(
            "select artifact_uri from runs where run_uuid=?", (run_id,)).fetchone()
    except sqlite3.Error as exc:
        raise LeadTimeError(f"cannot read {database}: {exc}") from exc
    finally:
        connection.close()
    if row is None:
        raise LeadTimeError(f"run {run_id} is not in {database}")
    return Path(row[0].removeprefix("file://"))


def run(artifacts: Path, prometheus_url: str) -> dict:
    """Load a run and analyse it against a Prometheus server."""
    window, found, skipped = load_run(artifacts)
    return analyse(window, found, skipped, prometheus_fetch(prometheus_url), read_rule())


def _utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def table(report: dict) -> str:
    """Format a report for the terminal."""
    lines = [
        f"O4 | {report['scenario']} | {report['window_start_utc']} to {report['window_end_utc']}",
        f"alert {report['alert']}: {report['alert_expr']} for {report['alert_for']} "
        f"(evaluated every {report['alert_eval_interval']})",
        f"requests with TTFT: {report['requests_with_ttft']} "
        f"(left out without TTFT: {report['requests_without_ttft']})",
        f"alert: {report['alert_result']}; firings: {report['firings']}; "
        f"first firing: {report['first_firing_utc'] or '-'}",
    ]
    if report["scenario"] == "steady":
        lines.append(f"false alarms (firings on a steady run): {report['false_alarms']}")
    else:
        lines.append(
            f"breach (TTFT > {report['ttft_limit_ms']:.0f} ms): {report['breach_result']}; "
            f"first breach arrival: {report['first_breach_arrival_utc'] or '-'}")
        lead = report["lead_time_s"]
        lines.append("lead time: " + (f"{lead:.3f} s" if lead is not None
                                       else report["lead_time_result"]))
    return "\n".join(lines)


def log_to_mlflow(report: dict, tracker: Any) -> None:
    """Write an O4 report to the active MLflow run.

    The caller chooses and opens the run. "no breach" and "no alert" are tags;
    no metric stands in for them.
    """
    metrics = {"o4_firings": float(report["firings"])}
    tags = {
        "o4_scenario": report["scenario"],
        "o4_alert": report["alert"],
        "o4_alert_expr": report["alert_expr"],
        "o4_alert_for": report["alert_for"],
        "o4_alert_result": report["alert_result"],
        "o4_window_start_utc": report["window_start_utc"],
        "o4_window_end_utc": report["window_end_utc"],
    }
    if report["first_firing_utc"]:
        tags["o4_first_firing_utc"] = report["first_firing_utc"]
    if report["scenario"] == "steady":
        metrics["o4_false_alarms"] = float(report["false_alarms"])
    else:
        tags["o4_breach_result"] = report["breach_result"]
        tags["o4_lead_time_result"] = report["lead_time_result"]
        if report["first_breach_arrival_utc"]:
            tags["o4_first_breach_arrival_utc"] = report["first_breach_arrival_utc"]
        if report["lead_time_s"] is not None:
            metrics["o4_lead_time_s"] = float(report["lead_time_s"])
    tracker.log_metrics(metrics)
    tracker.set_tags(tags)
    tracker.log_dict(report, "o4_lead_time.json")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="O4 lead time and false alarms (#52).")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run-id", help="MLflow run ID (needs --mlflow-db)")
    source.add_argument("--artifacts", type=Path,
                        help="run folder with profile_export.jsonl, "
                             "profile_export_aiperf.json and run_manifest.json")
    parser.add_argument("--mlflow-db", type=Path)
    parser.add_argument("--prometheus-url", default="http://localhost:9090")
    parser.add_argument("--json", type=Path, help="also write the report to this file")
    args = parser.parse_args(argv)
    if args.run_id and args.mlflow_db is None:
        parser.error("--run-id needs --mlflow-db")
    if args.artifacts and args.mlflow_db:
        parser.error("--artifacts does not take --mlflow-db")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        artifacts = (artifacts_from_mlflow(args.mlflow_db, args.run_id) if args.run_id
                     else args.artifacts)
        report = run(artifacts, args.prometheus_url)
        if args.json:
            args.json.write_text(json.dumps(report, indent=2) + "\n")
    except (LeadTimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(table(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
