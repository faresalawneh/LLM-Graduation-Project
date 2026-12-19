#!/usr/bin/env python3
"""Log a completed INFERSCOPE replay run to MLflow.

Reads artifacts written by aiperf_trace_replay.py and registers them as an
MLflow run. Runs strictly after the benchmark completes, so the measurement
path stays untouched. Safe to backfill on historical artifact directories.

With --o2, a steady run also gets its O2 telemetry coverage result (#52) in the
same MLflow run, read from Prometheus over the run's own benchmark window.
With --o4, a steady or burst run also gets its O4 result (#52): false alarms
for steady, lead time for burst (see o4_lead_time.py).
With --experiment-metadata, the run is a fail-closed experiment run (see
fail_closed_run.py): its protocol metadata is logged as fc_* params, a run
already logged for the same artifact directory is refused, and when AIPerf left
no summary the recovered one is logged under recovered.* keys.

Usage:
    python mlflow_log_run.py <artifact_dir> [--stack-state PATH] [--experiment NAME]
                             [--o2] [--o4] [--prometheus-url URL]
                             [--experiment-metadata FILE]
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import shutil
import subprocess  # nosec B404 - used only with list argv and no shell
from pathlib import Path
from typing import Any

try:
    import mlflow
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "mlflow is not installed. Run:\n"
        "    pip install -r requirements-experiments.txt"
    ) from exc

import clock_check
import o2_coverage
import o4_lead_time
from aiperf_patch_status import STATUS_NAME, read_patch_status

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("mlflow_log_run")

_UNSAFE = re.compile(r"[^0-9a-zA-Z_\-. :/]+")

# Every file in the run directory is logged, so each MLflow run is
# self-contained. mlruns/ is gitignored, so this never reaches the repo.
# Add filenames here to exclude them.
SKIP_ARTIFACTS: frozenset[str] = frozenset()

UNAVAILABLE = "unavailable"
# Written by run_local_replay.sh next to the LF copy of the trace it replays.
TRACE_PROVENANCE_FILE = "trace_provenance.json"
PROVENANCE_KEYS = (
    "max_concurrency", "git_dirty",
    "trace_original_path", "trace_original_sha256",
    "client_hf_hub_offline", "client_tokenizer_revision",
)
# Written by aiperf_trace_replay.py into the run directory.
GUARD_REPORT_FILE = "stall_guard.json"
# Written to stack_state.json by stack_up.sh about the vllm container it started.
VERSION_LOCK_KEYS = (
    "override_active", "override_sha256", "model_revision",
    "tokenizer_revision", "hf_hub_offline",
)

# Fail-closed experiment runs (--experiment-metadata). Written by fail_closed_run.py.
NATIVE_SUMMARY_CSV = "profile_export_aiperf.csv"
RECOVERED_SUMMARY_CSV = "profile_export_recovered.csv"
RECOVERY_PROVENANCE_FILE = "recovery_provenance.json"
FIELD_TELEMETRY_FILE = "gpu_telemetry_fields.jsonl"
RECOVERED_PREFIX = "recovered."
EXPERIMENT_METADATA_KEYS = (
    "cohort", "protocol_step", "step_label", "plan_sha256",
    "fault_planned", "fault_offset_s", "f2a_pause_s",
    "restart_policy_requested", "restart_policy_observed",
    "injection_attempted", "injection_attempt_epoch", "injection_status",
    "max_concurrency_requested", "run_experiment_exit_code",
    "harness_git_sha", "harness_git_dirty", "exporter_extra_fields",
    "cleanup_verified", "failures_before_logging",
)


def sanitize(name: str) -> str:
    """Convert an AIPerf metric label into an MLflow-safe key."""
    cleaned = _UNSAFE.sub("_", name).strip("_ ")
    return re.sub(r"[ _]+", "_", cleaned)


def read_json(path: Path) -> dict[str, Any]:
    """Load JSON, returning an empty dict if the file is absent or malformed."""
    try:
        with path.open() as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("could not read %s: %s", path.name, exc)
        return {}


def parse_aiperf_csv(path: Path) -> dict[str, float]:
    """Flatten the AIPerf summary CSV into {metric_stat: value}.

    Keeps avg/min/max/p50/p95/p99 per metric; drops the rest to limit cardinality.
    """
    keep = {"avg", "min", "max", "p50", "p95", "p99"}
    metrics: dict[str, float] = {}
    if not path.exists():
        log.warning("missing %s", path.name)
        return metrics
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            label = row.get("Metric")
            if not label:
                continue
            base = sanitize(label)
            for stat in keep:
                raw = row.get(stat)
                if raw in (None, "", "N/A"):
                    continue
                try:
                    metrics[f"{base}.{stat}"] = float(raw)
                except ValueError:
                    continue
    return metrics


def read_trace_provenance(manifest: dict[str, Any]) -> dict[str, Any]:
    """Load the run-time record that belongs to the manifest's trace.

    Returns an empty dict if there is none, or if the record names a different
    trace file from the one the run replayed.
    """
    trace = manifest.get("trace_file")
    if not trace:
        return {}
    path = Path(trace).parent / TRACE_PROVENANCE_FILE
    if not path.is_file():
        return {}
    record = read_json(path)
    if record.get("trace_used") != trace:
        log.warning("%s describes a different trace; ignoring it", path)
        return {}
    return record


def run_provenance(
    manifest: dict[str, Any], stack: dict[str, Any]
) -> dict[str, str]:
    """Collect reproducibility params, never filling a gap with a guess.

    Args:
        manifest: Contents of the run's run_manifest.json.
        stack: Contents of stack_state.json.

    Returns:
        Every param, with "unavailable" for any value that was not recorded.
    """
    record = read_trace_provenance(manifest)
    found = {key: stack.get(key) for key in VERSION_LOCK_KEYS}
    digest = stack.get("vllm_digest")
    # stack_up.sh writes "unknown" when docker cannot report a digest.
    found["vllm_image_digest"] = None if digest == "unknown" else digest
    found.update({key: record.get(key) for key in PROVENANCE_KEYS})
    # The record holds what the replay was given; the manifest holds what the
    # replay passed to AIPerf. Report a revision only if the two agree.
    given = found["client_tokenizer_revision"]
    if given not in (None, UNAVAILABLE) and manifest.get("tokenizer_revision") != given:
        log.warning("client tokenizer revision: record and run manifest differ")
        found["client_tokenizer_revision"] = None
    params: dict[str, str] = {}
    for key, value in found.items():
        if value in (None, "", UNAVAILABLE):
            log.warning("%s unavailable; logging it as such", key)
            value = UNAVAILABLE
        params[key] = str(value)
    return params


def client_provenance(run_dir: Path) -> dict[str, str]:
    """Params describing the AIPerf reader patch and the stall guard.

    Args:
        run_dir: The run's artifact directory.

    Returns:
        Every param, with "unavailable" for any value that was not recorded.
    """
    patch = read_patch_status(run_dir / STATUS_NAME)
    path = run_dir / GUARD_REPORT_FILE
    guard = read_json(path) if path.is_file() else {}
    fired = guard.get("guard_fired")
    found = {
        "aiperf_version": patch["aiperf_version"],
        "aiperf_patch_active": patch["active"],
        "aiperf_patch_sha256": patch["hook_sha256"],
        "stall_guard_seconds": guard.get("stall_guard_seconds"),
        "guard_fired": str(fired).lower() if isinstance(fired, bool) else None,
    }
    if patch["problem"]:
        log.warning("%s", patch["problem"])
    params: dict[str, str] = {}
    for key, value in found.items():
        if value is None:
            log.warning("%s unavailable; logging it as such", key)
            value = UNAVAILABLE
        params[key] = str(value)
    return params


def clock_record(run_dir: Path) -> tuple[dict[str, float], dict[str, str]]:
    """Metrics and tags for the clock samples taken during the run (#52).

    Args:
        run_dir: The run's artifact directory.

    Returns:
        clock_skew_max_pct if there are samples, and clock_result: "pass",
        "INVALID: over limit" or "not evaluable". A run without a summary is not
        evaluable.
    """
    path = run_dir / clock_check.SUMMARY_FILE
    summary = read_json(path) if path.is_file() else {}
    metrics: dict[str, float] = {}
    worst = summary.get("clock_skew_max_pct")
    if worst is not None:
        metrics["clock_skew_max_pct"] = float(worst)
        metrics["clock_samples"] = float(summary["samples"])
    result = str(summary.get("result", clock_check.NOT_EVALUABLE))
    if result == clock_check.OVER_LIMIT:
        log.warning("RUN INVALID: clock skew up to %s%% (limit %s%%)",
                    worst, summary.get("limit_pct"))
        result = f"INVALID: {result}"
    elif result != clock_check.PASS:
        log.warning("clock skew not evaluable: %s",
                    summary.get("problem", f"no {path.name}"))
    return metrics, {"clock_result": result}


_TOOL_PATHS: dict[str, str] = {}


def _require(tool: str) -> str:
    """Resolve a tool to its full path once, so no partial path is executed."""
    path = _TOOL_PATHS.get(tool)
    if path is None:
        path = shutil.which(tool)
        if path is None:
            raise RuntimeError(f"{tool} not found on PATH")
        _TOOL_PATHS[tool] = path
    return path


def git_sha(repo_root: Path) -> str:
    """Return the current commit SHA, or 'unknown' outside a git tree."""
    try:
        out = subprocess.run(
            [_require("git"), "-C", str(repo_root), "rev-parse", "--short", "HEAD"],  # nosec B603 - fixed argv, no shell, no user input
            capture_output=True, text=True, timeout=10, check=True,
        )
        return out.stdout.strip()
    except (subprocess.SubprocessError, OSError, RuntimeError):
        return "unknown"


def docker_state(container: str = "vllm") -> dict[str, Any]:
    """Return current restart count / exit code / OOM flag for the container."""
    fmt = "{{.RestartCount}}|{{.State.ExitCode}}|{{.State.OOMKilled}}|{{.State.Status}}"
    try:
        out = subprocess.run(
            [_require("docker"), "inspect", container, "--format", fmt],  # nosec B603 - fixed argv, no shell, no user input
            capture_output=True, text=True, timeout=15, check=True,
        )
        restarts, exit_code, oom, status = out.stdout.strip().split("|")
        return {
            "restart_count": int(restarts),
            "exit_code": int(exit_code),
            "oom_killed": oom.lower() == "true",
            "status": status,
        }
    except (subprocess.SubprocessError, OSError, ValueError, RuntimeError) as exc:
        log.warning("docker inspect unavailable: %s", exc)
        return {}


def count_jsonl(path: Path) -> int:
    """Count non-blank lines in a JSONL file; 0 if absent."""
    if not path.exists():
        return 0
    with path.open() as handle:
        return sum(1 for line in handle if line.strip())


def log_o2(run_dir: Path, scenario: str, prometheus_url: str) -> None:
    """Check O2 coverage for a steady run and log it to the active MLflow run.

    Other scenarios are skipped. A check that cannot run is tagged as
    unavailable and does not stop the rest of the logging. A series that fails
    is a result, not an error.

    Args:
        run_dir: The run's artifact directory.
        scenario: The scenario from the run manifest.
        prometheus_url: Base URL of the Prometheus that scraped the run.
    """
    if scenario != "steady":
        log.warning("O2 is defined for the steady run; not checked for %s", scenario)
        return
    try:
        window = o2_coverage.window_from_export(
            run_dir / "profile_export_aiperf.json", scenario)
        report = o2_coverage.check(
            window, o2_coverage.prometheus_fetch(prometheus_url))
    except o2_coverage.CoverageError as exc:
        log.warning("O2 check could not run: %s", exc)
        mlflow.set_tags({"o2_result": UNAVAILABLE})
        return
    o2_coverage.log_to_mlflow(report, mlflow)
    log.info("O2: %d/%d required series pass",
             report["series_passing"], report["required_series"])


def log_o4(run_dir: Path, scenario: str, prometheus_url: str) -> None:
    """Analyse O4 for a steady or burst run and log it to the active MLflow run.

    Other scenarios are skipped. An analysis that cannot run is tagged as
    unavailable and does not stop the rest of the logging.

    Args:
        run_dir: The run's artifact directory.
        scenario: The scenario from the run manifest.
        prometheus_url: Base URL of the Prometheus that evaluated the alert.
    """
    if scenario not in o4_lead_time.SCENARIOS:
        log.warning("O4 is defined for steady and burst runs; not checked for %s", scenario)
        return
    try:
        report = o4_lead_time.run(run_dir, prometheus_url)
    except o4_lead_time.LeadTimeError as exc:
        log.warning("O4 analysis could not run: %s", exc)
        mlflow.set_tags({"o4_alert_result": UNAVAILABLE})
        return
    o4_lead_time.log_to_mlflow(report, mlflow)
    log.info("O4: %s", o4_lead_time.table(report).replace("\n", " | "))


def experiment_params(metadata: dict[str, Any]) -> dict[str, str]:
    """fc_* params from a fail-closed run's metadata; a gap is logged as unavailable."""
    params: dict[str, str] = {}
    for key in EXPERIMENT_METADATA_KEYS:
        value = metadata.get(key)
        if value in (None, ""):
            log.warning("fc_%s unavailable; logging it as such", key)
            value = UNAVAILABLE
        elif isinstance(value, bool):
            value = str(value).lower()
        params[f"fc_{key}"] = str(value)
    return params


def experiment_aggregates(run_dir: Path) -> tuple[dict[str, float], dict[str, str]]:
    """Summary metrics of a fail-closed run, native or recovered, never both.

    Native AIPerf values keep their usual keys. Recovered values (only when AIPerf
    left no summary) go under recovered.* keys and are tagged as not validated.
    """
    native = run_dir / NATIVE_SUMMARY_CSV
    if native.exists():
        return parse_aiperf_csv(native), {"aggregates_source": "native"}
    recovered = run_dir / RECOVERED_SUMMARY_CSV
    if not recovered.exists():
        log.warning("no AIPerf summary and no recovered summary in %s", run_dir.name)
        return {}, {"aggregates_source": "none"}
    metrics = {RECOVERED_PREFIX + key: value
               for key, value in parse_aiperf_csv(recovered).items()}
    if not metrics:
        log.warning("%s has no values", recovered.name)
    provenance = read_json(run_dir / RECOVERY_PROVENANCE_FILE)
    for key in ("records_parsed", "records_with_request_latency", "malformed_lines"):
        if isinstance(provenance.get(key), int):
            metrics[f"recovery_{key}"] = float(provenance[key])
    tags = {"aggregates_source": "recovered",
            "aggregates_validated": str(provenance.get("validated", False)).lower()}
    return metrics, tags


def already_logged(experiment: str, run_dir: Path) -> bool:
    """True if the experiment already has a run for this artifact directory."""
    path = str(run_dir)
    if "'" in path:
        raise ValueError(f"cannot search MLflow for a path with a quote: {path}")
    runs = mlflow.search_runs(experiment_names=[experiment],
                              filter_string=f"params.artifact_dir = '{path}'",
                              output_format="list")
    return len(runs) > 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_dir", type=Path)
    parser.add_argument("--stack-state", type=Path, default=None)
    parser.add_argument(
        "--experiment",
        default=None,
        help="MLflow experiment. Default: 'inferscope-gp2-demo' when the "
             "stack state says stack_env=demo, else 'inferscope-gp2'.",
    )
    parser.add_argument(
        "--run-type",
        default=None,
        help="Tag the run (e.g. smoke, historical). Auto-set to 'smoke' "
             "when trace_row_count < 1000.",
    )
    parser.add_argument("--tracking-uri", default=None)
    parser.add_argument(
        "--o2",
        action="store_true",
        help="Also log the O2 coverage check to this run (steady runs only).",
    )
    parser.add_argument(
        "--o4",
        action="store_true",
        help="Also log the O4 lead time (burst) or false alarms (steady) to this run.",
    )
    parser.add_argument("--prometheus-url", default="http://localhost:9090")
    parser.add_argument(
        "--experiment-metadata",
        type=Path,
        default=None,
        help="Metadata of a fail-closed experiment run (written by fail_closed_run.py).",
    )
    args = parser.parse_args()

    run_dir: Path = args.artifact_dir.expanduser().resolve()
    if not run_dir.is_dir():
        log.error("not a directory: %s", run_dir)
        return 2

    repo_root = Path(__file__).resolve().parents[2]
    mlruns = repo_root / "mlruns"
    mlruns.mkdir(exist_ok=True)
    experiment_metadata = None
    if args.experiment_metadata is not None:
        try:
            experiment_metadata = json.loads(args.experiment_metadata.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            log.error("cannot read experiment metadata %s: %s", args.experiment_metadata, exc)
            return 2
        if not isinstance(experiment_metadata, dict):
            log.error("experiment metadata %s is not an object", args.experiment_metadata)
            return 2
    stack_path = args.stack_state or (repo_root / "monitoring/logs/stack_state.json")
    stack = read_json(stack_path)
    stack_env = stack.get("stack_env") or "unknown"
    # Demo (assessed) runs go to their own experiment so they never mix with
    # dev runs; dev and stacks without a recorded env keep the old default.
    experiment = args.experiment or (
        "inferscope-gp2-demo" if stack_env == "demo" else "inferscope-gp2")

    tracking = args.tracking_uri or f"sqlite:///{mlruns / 'mlflow.db'}"
    mlflow.set_tracking_uri(tracking)
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(
            experiment,
            artifact_location=f"file://{mlruns / 'artifacts'}",
        )
    mlflow.set_experiment(experiment)
    log.info("stack_env=%s -> experiment %s", stack_env, experiment)
    if experiment_metadata is not None and already_logged(experiment, run_dir):
        log.error("experiment %s already has a run for %s; not logging it twice",
                  experiment, run_dir)
        return 3

    manifest = read_json(run_dir / "run_manifest.json")
    state = docker_state()

    scenario = manifest.get("scenario", "unknown")
    with mlflow.start_run(run_name=f"{scenario}-{run_dir.name}"):
        params = {
            "scenario": scenario,
            "model": manifest.get("model"),
            "endpoint_type": manifest.get("endpoint_type"),
            "trace_file": manifest.get("trace_file"),
            "trace_row_count": manifest.get("trace_row_count"),
            "slice_duration": manifest.get("slice_duration"),
            "enable_gpu_scrape": manifest.get("enable_gpu_scrape"),
            "start_time": manifest.get("start_time"),
            "artifact_dir": str(run_dir),
            "vllm_image": stack.get("vllm_image"),
            "vllm_digest": stack.get("vllm_digest"),
            "git_sha": git_sha(repo_root),
            "stack_env": stack_env,
        }
        params.update(run_provenance(manifest, stack))
        params.update(client_provenance(run_dir))
        experiment_tags: dict[str, str] = {}
        if experiment_metadata is not None:
            params.update(experiment_params(experiment_metadata))
            experiment_tags["experiment_mode"] = "fail-closed"
        mlflow.log_params({k: v for k, v in params.items() if v is not None})

        if experiment_metadata is not None:
            metrics, aggregate_tags = experiment_aggregates(run_dir)
            experiment_tags.update(aggregate_tags)
            metrics["gpu_field_samples"] = float(
                count_jsonl(run_dir / FIELD_TELEMETRY_FILE))
        else:
            metrics = parse_aiperf_csv(run_dir / "profile_export_aiperf.csv")
        metrics["gpu_telemetry_samples"] = float(
            count_jsonl(run_dir / "gpu_telemetry_export.jsonl"))
        metrics["server_metric_scrapes"] = float(
            count_jsonl(run_dir / "server_metrics_export.jsonl"))

        baseline = stack.get("restart_count_at_start")
        if state:
            metrics["vllm_restart_count"] = float(state["restart_count"])
            metrics["vllm_oom_killed"] = float(state["oom_killed"])
            if baseline is not None:
                metrics["vllm_restarts_during_run"] = float(
                    state["restart_count"] - baseline)
        clock_metrics, clock_tags = clock_record(run_dir)
        metrics.update(clock_metrics)
        if metrics:
            mlflow.log_metrics(metrics)

        logged_bytes = 0
        for candidate in sorted(run_dir.iterdir()):
            if not candidate.is_file() or candidate.name in SKIP_ARTIFACTS:
                continue
            mlflow.log_artifact(str(candidate))
            logged_bytes += candidate.stat().st_size
        log.info("logged %d artifact file(s), %.1f MB",
                 sum(1 for f in run_dir.iterdir() if f.is_file()),
                 logged_bytes / 1e6)

        trace = str(manifest.get("trace_file") or "")
        run_type = args.run_type or ("smoke" if "smoke" in trace else "full")
        mlflow.set_tags({
            "run_type": run_type,
            "scenario": scenario,
            "source": "aiperf_trace_replay",
            "stack_env": stack_env,
            "host": "msi-rtx5060-wsl2",
            **clock_tags,
            **experiment_tags,
        })
        if args.o2:
            log_o2(run_dir, scenario, args.prometheus_url)
        if args.o4:
            log_o4(run_dir, scenario, args.prometheus_url)

        crashes = metrics.get("vllm_restarts_during_run")
        log.info("logged %d metrics from %s", len(metrics), run_dir.name)
        if crashes:
            log.warning("vLLM restarted %.0f time(s) during this run", crashes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
