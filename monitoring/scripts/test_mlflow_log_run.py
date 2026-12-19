"""Tests for the provenance params and the O2 and O4 steps of mlflow_log_run.py.

mlflow is not installed in CI, so a stand-in module is used.
"""
import importlib
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

LOCK_STATE = {
    "override_active": "true",
    "override_sha256": "e" * 64,
    "model_revision": "a" * 40,
    "tokenizer_revision": "b" * 40,
    "hf_hub_offline": "1",
}
RUN_KEYS = ("max_concurrency", "git_dirty",
            "trace_original_path", "trace_original_sha256",
            "client_hf_hub_offline", "client_tokenizer_revision")
CLIENT_REV = "9" * 40
DIGEST = "vllm/vllm-openai@sha256:" + "f" * 64
STATE = {**LOCK_STATE, "vllm_digest": DIGEST}
NEW_PARAMS = (*LOCK_STATE, "vllm_image_digest", *RUN_KEYS)


@pytest.fixture
def logger_module(monkeypatch):
    fake = mock.MagicMock()
    monkeypatch.setitem(sys.modules, "mlflow", fake)
    monkeypatch.delitem(sys.modules, "mlflow_log_run", raising=False)
    module = importlib.import_module("mlflow_log_run")
    yield module, fake
    sys.modules.pop("mlflow_log_run", None)


def write_record(directory, trace_used=None, **changes):
    trace = directory / "burst_window.csv"
    record = {
        "trace_used": str(trace_used or trace),
        "trace_original_path": "/repo/monitoring/scripts/burst_window.csv",
        "trace_original_sha256": "d" * 64,
        "max_concurrency": "7",
        "git_dirty": "false",
        "client_hf_hub_offline": "1",
        "client_tokenizer_revision": CLIENT_REV,
    }
    record.update(changes)
    (directory / "trace_provenance.json").write_text(json.dumps(record))
    return {"trace_file": str(trace), "tokenizer_revision": CLIENT_REV}, record


def test_all_values_are_reported(logger_module, tmp_path):
    module, _ = logger_module
    manifest, record = write_record(tmp_path)
    params = module.run_provenance(manifest, STATE)
    assert params == {
        **LOCK_STATE,
        "vllm_image_digest": DIGEST,
        **{k: record[k] for k in RUN_KEYS},
    }


def test_an_unlocked_stack_is_reported_as_such(logger_module):
    module, _ = logger_module
    params = module.run_provenance({}, {
        "override_active": "false", "model_revision": "unavailable",
        "vllm_digest": "unknown",
    })
    assert params["override_active"] == "false"
    assert params["model_revision"] == "unavailable"
    assert params["vllm_image_digest"] == "unavailable"
    assert "qwen_revision" not in params


@pytest.mark.parametrize("manifest", [{}, {"trace_file": "/nowhere/x.csv"}])
def test_missing_values_are_unavailable_with_a_warning(
        logger_module, manifest, caplog):
    module, _ = logger_module
    params = module.run_provenance(manifest, {})
    assert params == {key: "unavailable" for key in NEW_PARAMS}
    for key in NEW_PARAMS:
        assert f"{key} unavailable" in caplog.text
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("passed", ["", "main", None])
def test_client_revision_needs_the_manifest_to_agree(
        logger_module, tmp_path, passed, caplog):
    module, _ = logger_module
    manifest, _ = write_record(tmp_path)
    if passed is None:
        del manifest["tokenizer_revision"]
    else:
        manifest["tokenizer_revision"] = passed
    params = module.run_provenance(manifest, STATE)
    assert params["client_tokenizer_revision"] == "unavailable"
    assert params["client_hf_hub_offline"] == "1"
    assert "record and run manifest differ" in caplog.text


def test_a_record_for_another_trace_is_ignored(logger_module, tmp_path, caplog):
    module, _ = logger_module
    manifest, _ = write_record(tmp_path, trace_used="/other/trace.csv")
    params = module.run_provenance(manifest, {})
    assert params["trace_original_sha256"] == "unavailable"
    assert params["max_concurrency"] == "unavailable"
    assert "different trace" in caplog.text


def test_broken_record_and_unavailable_markers(logger_module, tmp_path):
    module, _ = logger_module
    manifest, _ = write_record(tmp_path, git_dirty="unavailable", max_concurrency="")
    params = module.run_provenance(manifest, {"model_revision": "unavailable"})
    assert params["model_revision"] == "unavailable"
    assert params["git_dirty"] == "unavailable"
    assert params["max_concurrency"] == "unavailable"
    (tmp_path / "trace_provenance.json").write_text("{broken")
    assert module.run_provenance(manifest, {})["git_dirty"] == "unavailable"


def test_main_logs_the_new_params(logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    run_dir = tmp_path / "burst_run"
    run_dir.mkdir()
    manifest, _ = write_record(tmp_path)
    (run_dir / "run_manifest.json").write_text(json.dumps(manifest))
    state = tmp_path / "stack_state.json"
    state.write_text(json.dumps({**STATE, "stack_env": "dev"}))
    # Keep the logger's mlruns/ inside the temp directory and away from Docker.
    monkeypatch.setattr(module, "__file__", str(tmp_path / "m" / "s" / "x.py"))
    monkeypatch.setattr(module, "docker_state", lambda: {})
    monkeypatch.setattr(module, "git_sha", lambda root: "abc1234")
    monkeypatch.setattr(
        sys, "argv", ["x", str(run_dir), "--stack-state", str(state)])
    assert module.main() == 0
    logged = fake.log_params.call_args.args[0]
    for key, value in LOCK_STATE.items():
        assert logged[key] == value
    assert logged["vllm_image_digest"] == DIGEST
    assert logged["max_concurrency"] == "7"
    assert logged["client_hf_hub_offline"] == "1"
    assert logged["client_tokenizer_revision"] == CLIENT_REV
    assert logged["git_dirty"] == "false"
    assert logged["trace_original_sha256"] == "d" * 64
    assert logged["trace_original_path"].endswith("burst_window.csv")


def steady_run(module, tmp_path, monkeypatch, scenario, *extra, fetch=None):
    """Run main() on a 15-minute run folder, with Prometheus stood in for."""
    run_dir = tmp_path / f"{scenario}_run"
    run_dir.mkdir()
    (run_dir / "run_manifest.json").write_text(json.dumps({"scenario": scenario}))
    (run_dir / "profile_export_aiperf.json").write_text(json.dumps({
        "start_time": "2026-11-27T21:00:00+00:00",
        "end_time": "2026-11-27T21:15:00+00:00",
    }))
    state = tmp_path / "stack_state.json"
    state.write_text(json.dumps({"stack_env": "dev"}))
    urls = []

    def every_5_s(query, start, end):
        return [(start + step, "1") for step in range(0, int(end - start) + 1, 5)]

    def fake_prometheus(url):
        urls.append(url)
        return fetch or every_5_s

    monkeypatch.setattr(module.o2_coverage, "prometheus_fetch", fake_prometheus)
    monkeypatch.setattr(module, "__file__", str(tmp_path / "m" / "s" / "x.py"))
    monkeypatch.setattr(module, "docker_state", lambda: {})
    monkeypatch.setattr(module, "git_sha", lambda root: "abc1234")
    monkeypatch.setattr(
        sys, "argv", ["x", str(run_dir), "--stack-state", str(state), *extra])
    assert module.main() == 0
    return urls


def o2_calls(fake):
    """Everything about O2 that reached the stand-in mlflow."""
    metrics = [k for c in fake.log_metrics.call_args_list for k in c.args[0]
               if k.startswith("o2_")]
    tags = {k: v for c in fake.set_tags.call_args_list
            for k, v in c.args[0].items() if k.startswith("o2_")}
    files = [c.args[1] for c in fake.log_dict.call_args_list]
    return metrics, tags, files


def test_a_steady_run_logs_o2_into_its_own_run(logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    urls = steady_run(module, tmp_path, monkeypatch, "steady", "--o2")
    metrics, tags, files = o2_calls(fake)
    assert urls == ["http://localhost:9090"]
    assert "o2_all_required_pass" in metrics
    assert tags["o2_result"] == "pass"
    assert tags["o2_scenario"] == "steady"
    assert files == ["o2_coverage.json"]
    # One run is opened, the benchmark's own; none is resumed or searched for.
    assert fake.start_run.call_count == 1
    assert "run_id" not in fake.start_run.call_args.kwargs
    names = [c[0] for c in fake.mock_calls]
    opened = names.index("start_run().__enter__")
    closed = names.index("start_run().__exit__")
    assert opened < names.index("log_dict") < closed


def test_a_failing_series_is_logged_and_does_not_fail_the_logging(
        logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    steady_run(module, tmp_path, monkeypatch, "steady", "--o2",
               fetch=lambda query, start, end: [])
    _, tags, _ = o2_calls(fake)
    assert tags["o2_result"] == "fail"


@pytest.mark.parametrize("scenario, extra", [
    ("steady", ()), ("burst", ("--o2",)), ("burst", ()), ("unknown", ("--o2",)),
])
def test_no_o2_without_the_flag_or_for_other_scenarios(
        logger_module, tmp_path, monkeypatch, scenario, extra):
    module, fake = logger_module
    assert steady_run(module, tmp_path, monkeypatch, scenario, *extra) == []
    assert o2_calls(fake) == ([], {}, [])


def test_an_o2_check_that_cannot_run_is_tagged_unavailable(
        logger_module, tmp_path, monkeypatch, caplog):
    module, fake = logger_module

    def unreachable(query, start, end):
        raise module.o2_coverage.CoverageError("Prometheus query failed")

    steady_run(module, tmp_path, monkeypatch, "steady", "--o2", fetch=unreachable)
    assert o2_calls(fake) == ([], {"o2_result": "unavailable"}, [])
    assert "O2 check could not run" in caplog.text


@pytest.mark.parametrize("scenario, flagged, o4", [
    ("steady", True, True), ("burst", False, True), ("smoke", False, False),
])
def test_run_experiment_asks_for_o2_on_steady_and_o4_on_steady_and_burst(
        tmp_path, scenario, flagged, o4):
    monitoring = tmp_path / "repo" / "monitoring"
    scripts = monitoring / "scripts"
    scripts.mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "run_experiment.sh"
    shutil.copyfile(source, monitoring / "run_experiment.sh")
    (scripts / "burst_window.csv").write_text("header\n")
    (monitoring / "logs").mkdir()
    (monitoring / "logs" / "stack_state.json").write_text('{"stack_env": "dev"}')
    stubs = tmp_path / "stubs"
    stubs.mkdir()

    def stub(directory, name, body):
        (directory / name).write_text("#!/bin/sh\n" + body)
        (directory / name).chmod(0o755)

    for name in ("aiperf", "curl", "nvidia-smi"):
        stub(stubs, name, "exit 0\n")
    # run_experiment.sh checks that a running stack is the dev project (#33).
    stub(stubs, "docker",
         'case "$*" in\n'
         '  *com.docker.compose.project*) echo monitoring ;;\n'
         '  *config*) echo "name: monitoring" ;;\n'
         '  *) echo 0 ;;\n'
         'esac\n')
    stub(stubs, "python", 'printf "%s\\n" "$@" > "$CAPTURE"\n')
    # Stands in for the replay. The smoke run writes under /tmp by design, so
    # the artifact folder is redirected into the sandbox for every scenario.
    stub(scripts, "run_local_replay.sh",
         'mkdir -p "$ARTIFACT_ROOT/$1_2026-11-29_0000"\n')
    script = (monitoring / "run_experiment.sh").read_text()
    script = script.replace("/tmp/", f"{tmp_path}/")
    (monitoring / "run_experiment.sh").write_text(script)
    capture = tmp_path / "logger_args"
    subprocess.run(
        ["bash", str(monitoring / "run_experiment.sh"), scenario],
        env={"PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
             "CAPTURE": str(capture), "HOME": str(tmp_path)},
        check=True, capture_output=True, timeout=60)
    args = capture.read_text().splitlines()
    assert args[0].endswith("mlflow_log_run.py")
    assert ("--o2" in args) is flagged
    assert ("--o4" in args) is o4


def o4_calls(fake):
    """Everything about O4 that reached the stand-in mlflow."""
    metrics = [k for c in fake.log_metrics.call_args_list for k in c.args[0]
               if k.startswith("o4_")]
    tags = {k: v for c in fake.set_tags.call_args_list
            for k, v in c.args[0].items() if k.startswith("o4_")}
    files = [c.args[1] for c in fake.log_dict.call_args_list]
    return metrics, tags, files


@pytest.mark.parametrize("scenario", ["steady", "burst"])
def test_o4_is_logged_into_the_runs_own_run(logger_module, tmp_path, monkeypatch, scenario):
    module, fake = logger_module
    seen = []

    def fake_o4(run_dir, url):
        seen.append((run_dir.name, url))
        report = {"scenario": scenario, "firings": 0, "alert": "VllmRequestsWaiting",
                  "alert_expr": "e", "alert_for": "3s", "alert_result": "no alert",
                  "window_start_utc": "a", "window_end_utc": "b", "first_firing_utc": None,
                  "false_alarms": 0, "breach_result": "no breach",
                  "lead_time_result": "no breach, no alert",
                  "first_breach_arrival_utc": None, "lead_time_s": None,
                  "alert_eval_interval": "1s", "requests_with_ttft": 0,
                  "requests_without_ttft": 0, "ttft_limit_ms": 1000.0}
        return report

    monkeypatch.setattr(module.o4_lead_time, "run", fake_o4)
    steady_run(module, tmp_path, monkeypatch, scenario, "--o4")
    metrics, tags, files = o4_calls(fake)
    assert seen == [(f"{scenario}_run", "http://localhost:9090")]
    assert tags["o4_alert_result"] == "no alert"
    assert files == ["o4_lead_time.json"]
    assert fake.start_run.call_count == 1


@pytest.mark.parametrize("scenario, extra", [
    ("steady", ()), ("burst", ()), ("unknown", ("--o4",)),
])
def test_no_o4_without_the_flag_or_for_other_scenarios(
        logger_module, tmp_path, monkeypatch, scenario, extra):
    module, fake = logger_module
    monkeypatch.setattr(module.o4_lead_time, "run",
                        mock.Mock(side_effect=AssertionError("must not run")))
    steady_run(module, tmp_path, monkeypatch, scenario, *extra)
    assert o4_calls(fake) == ([], {}, [])


def test_an_o4_analysis_that_cannot_run_is_tagged_unavailable(
        logger_module, tmp_path, monkeypatch, caplog):
    module, fake = logger_module

    def unreachable(run_dir, url):
        raise module.o4_lead_time.LeadTimeError("Prometheus query failed")

    monkeypatch.setattr(module.o4_lead_time, "run", unreachable)
    steady_run(module, tmp_path, monkeypatch, "burst", "--o4")
    assert o4_calls(fake) == ([], {"o4_alert_result": "unavailable"}, [])
    assert "O4 analysis could not run" in caplog.text


@pytest.mark.parametrize("summary, metrics, result", [
    ({"result": "pass", "clock_skew_max_pct": 0.044, "samples": 16},
     {"clock_skew_max_pct": 0.044, "clock_samples": 16.0}, "pass"),
    ({"result": "over limit", "clock_skew_max_pct": 2.7, "samples": 3, "limit_pct": 0.5},
     {"clock_skew_max_pct": 2.7, "clock_samples": 3.0}, "INVALID: over limit"),
    ({"result": "not evaluable", "clock_skew_max_pct": None, "samples": 0,
      "problem": "no samples"}, {}, "not evaluable"),
    (None, {}, "not evaluable"),
])
def test_the_clock_verdict_is_logged(logger_module, tmp_path, summary, metrics, result):
    module, _ = logger_module
    if summary is not None:
        (tmp_path / "clock_summary.json").write_text(json.dumps(summary))
    assert module.clock_record(tmp_path) == (metrics, {"clock_result": result})


def test_main_logs_the_clock_skew(logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    (tmp_path / "burst_run").mkdir()
    run_dir = tmp_path / "burst_run"
    (run_dir / "run_manifest.json").write_text(json.dumps({"scenario": "burst"}))
    (run_dir / "clock_summary.json").write_text(json.dumps(
        {"result": "over limit", "clock_skew_max_pct": 0.6, "samples": 2}))
    monkeypatch.setattr(module, "__file__", str(tmp_path / "m" / "s" / "x.py"))
    monkeypatch.setattr(module, "docker_state", lambda: {})
    monkeypatch.setattr(module, "git_sha", lambda root: "abc1234")
    monkeypatch.setattr(
        sys, "argv", ["x", str(run_dir), "--stack-state", str(tmp_path / "none")])
    assert module.main() == 0
    assert fake.log_metrics.call_args.args[0]["clock_skew_max_pct"] == 0.6
    assert fake.set_tags.call_args.args[0]["clock_result"] == "INVALID: over limit"


# ── Fail-closed experiment runs (--experiment-metadata) ───────────────────────

METADATA = {
    "cohort": "fllm26-c1", "protocol_step": 3, "step_label": "kill200",
    "plan_sha256": "c" * 64, "fault_planned": "f1", "fault_offset_s": 200,
    "f2a_pause_s": None, "restart_policy_requested": "unless-stopped",
    "restart_policy_observed": "unless-stopped", "injection_attempted": True,
    "injection_attempt_epoch": 1.5, "injection_status": "not_confirmed",
    "max_concurrency_requested": 20, "run_experiment_exit_code": 0,
    "harness_git_sha": "abc1234", "harness_git_dirty": False,
    "exporter_extra_fields": "1",
}


def experiment_run(module, fake, tmp_path, monkeypatch, *extra, metadata=METADATA,
                   existing_runs=()):
    """Run main() on a burst run folder in experiment mode."""
    run_dir = tmp_path / "burst_run"
    run_dir.mkdir(exist_ok=True)
    (run_dir / "run_manifest.json").write_text(json.dumps({"scenario": "burst"}))
    state = tmp_path / "stack_state.json"
    state.write_text(json.dumps({"stack_env": "dev"}))
    meta = tmp_path / "fail_closed_metadata.json"
    meta.write_text(json.dumps(metadata))
    fake.search_runs.return_value = list(existing_runs)
    monkeypatch.setattr(module, "__file__", str(tmp_path / "m" / "s" / "x.py"))
    monkeypatch.setattr(module, "docker_state", lambda: {})
    monkeypatch.setattr(module, "git_sha", lambda root: "abc1234")
    monkeypatch.setattr(sys, "argv", [
        "x", str(run_dir), "--stack-state", str(state),
        "--experiment-metadata", str(meta), "--experiment", "fc-exp", *extra])
    return run_dir, module.main()


def logged(fake):
    params = {k: v for c in fake.log_params.call_args_list for k, v in c.args[0].items()}
    metrics = {k: v for c in fake.log_metrics.call_args_list for k, v in c.args[0].items()}
    tags = {k: v for c in fake.set_tags.call_args_list for k, v in c.args[0].items()}
    return params, metrics, tags


NATIVE_CSV = "Metric,avg,p99\nRequest Latency (ms),10.0,20.0\n"
RECOVERED_CSV = "Metric,unit,avg,p99\nrequest_latency,ms,11.0,21.0\n"


def test_the_protocol_metadata_is_logged_as_given(logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    run_dir, code = experiment_run(module, fake, tmp_path, monkeypatch)
    assert code == 0
    params, _, tags = logged(fake)
    assert params["fc_injection_status"] == "not_confirmed"
    assert params["fc_injection_attempted"] == "true"
    assert params["fc_harness_git_dirty"] == "false"
    assert params["fc_protocol_step"] == "3"
    assert params["fc_f2a_pause_s"] == "unavailable"
    assert params["artifact_dir"] == str(run_dir.resolve())
    assert tags["experiment_mode"] == "fail-closed"
    fake.set_experiment.assert_called_once_with("fc-exp")


def test_native_aggregates_keep_their_usual_keys(logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    run_dir = tmp_path / "burst_run"
    run_dir.mkdir()
    (run_dir / "profile_export_aiperf.csv").write_text(NATIVE_CSV)
    (run_dir / "profile_export_recovered.csv").write_text(RECOVERED_CSV)
    experiment_run(module, fake, tmp_path, monkeypatch)
    _, metrics, tags = logged(fake)
    assert metrics["Request_Latency_ms.avg"] == 10.0
    assert not any(k.startswith("recovered.") for k in metrics)
    assert tags["aggregates_source"] == "native"


def test_recovered_aggregates_are_logged_apart_and_unvalidated(
        logger_module, tmp_path, monkeypatch):
    # The failure case: recovered results silently left out of MLflow.
    module, fake = logger_module
    run_dir = tmp_path / "burst_run"
    run_dir.mkdir()
    (run_dir / "profile_export_recovered.csv").write_text(RECOVERED_CSV)
    (run_dir / "recovery_provenance.json").write_text(json.dumps({
        "validated": False, "records_parsed": 5, "records_with_request_latency": 4,
        "malformed_lines": 1}))
    experiment_run(module, fake, tmp_path, monkeypatch)
    _, metrics, tags = logged(fake)
    assert metrics["recovered.request_latency.avg"] == 11.0
    assert metrics["recovered.request_latency.p99"] == 21.0
    assert metrics["recovery_malformed_lines"] == 1.0
    assert "request_latency.avg" not in metrics
    assert tags["aggregates_source"] == "recovered"
    assert tags["aggregates_validated"] == "false"
    names = [Path(c.args[0]).name for c in fake.log_artifact.call_args_list]
    assert "profile_export_recovered.csv" in names
    assert "recovery_provenance.json" in names


def test_a_run_without_any_aggregates_says_so(logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    _, code = experiment_run(module, fake, tmp_path, monkeypatch)
    _, metrics, tags = logged(fake)
    assert code == 0
    assert tags["aggregates_source"] == "none"
    assert metrics["gpu_field_samples"] == 0.0


def test_an_artifact_dir_is_never_logged_twice(logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    _, code = experiment_run(module, fake, tmp_path, monkeypatch,
                             existing_runs=[object()])
    assert code == 3
    fake.start_run.assert_not_called()
    query = fake.search_runs.call_args.kwargs
    assert query["experiment_names"] == ["fc-exp"]
    assert "params.artifact_dir" in query["filter_string"]


@pytest.mark.parametrize("content", ["not json", "[1, 2]"])
def test_unreadable_metadata_stops_before_logging(logger_module, tmp_path, monkeypatch,
                                                  content):
    module, fake = logger_module
    run_dir = tmp_path / "burst_run"
    run_dir.mkdir()
    meta = tmp_path / "meta.json"
    meta.write_text(content)
    monkeypatch.setattr(module, "__file__", str(tmp_path / "m" / "s" / "x.py"))
    monkeypatch.setattr(sys, "argv", ["x", str(run_dir), "--experiment-metadata", str(meta)])
    assert module.main() == 2
    fake.start_run.assert_not_called()


def test_a_normal_run_has_no_experiment_keys(logger_module, tmp_path, monkeypatch):
    module, fake = logger_module
    steady_run(module, tmp_path, monkeypatch, "steady")
    params, metrics, tags = logged(fake)
    assert not any(k.startswith("fc_") for k in params)
    assert "experiment_mode" not in tags and "aggregates_source" not in tags
    assert "gpu_field_samples" not in metrics
    fake.search_runs.assert_not_called()
