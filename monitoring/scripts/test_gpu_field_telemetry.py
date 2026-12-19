"""Tests for the opt-in fail-closed field collector in aiperf_trace_replay.py.

No Prometheus, AIPerf or GPU: requests and the AIPerf process are stubbed.
"""
import importlib
import json
import threading
from unittest import mock

import pytest
import requests


@pytest.fixture
def load_replay(monkeypatch):
    """Import the replay module with the given environment."""
    def load(**env):
        for name in ("GPU_SCRAPE_PROFILE", "ENABLE_GPU_SCRAPE"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        import aiperf_trace_replay
        return importlib.reload(aiperf_trace_replay)
    yield load
    monkeypatch.delenv("GPU_SCRAPE_PROFILE", raising=False)
    import aiperf_trace_replay
    importlib.reload(aiperf_trace_replay)


def answer(result):
    response = mock.Mock()
    response.text = ""
    response.raise_for_status = mock.Mock()
    response.json = mock.Mock(return_value={"data": {"result": result}})
    return response


def series(value):
    return {"metric": {}, "value": [0, str(value)]}


def test_values_absent_series_and_failures_are_kept_apart(load_replay, monkeypatch):
    replay = load_replay(GPU_SCRAPE_PROFILE="fail-closed")
    answers = {
        "a": answer([series(1500)]),
        "zero": answer([series(0)]),
        "absent": answer([]),
        "two": answer([series(1), series(2)]),
        "bad": answer([{"value": [0, "not a number"]}]),
    }

    def fake_get(url, params, timeout):
        if params["query"] == "down":
            raise requests.ConnectionError("refused")
        return answers[params["query"]]

    monkeypatch.setattr(replay.requests, "get", fake_get)
    sample = replay.field_sample(["a", "zero", "absent", "two", "bad", "down"],
                                 clock=lambda: 12.5)
    assert sample["timestamp"] == 12.5
    assert sample["values"] == {"a": 1500.0, "zero": 0.0}
    assert sample["missing"]["absent"] == replay.NO_SERIES
    assert sample["missing"]["two"] == "multiple_series: 2"
    assert sample["missing"]["bad"].startswith("query_failed: unparseable value")
    assert sample["missing"]["down"].startswith("query_failed: refused")


def test_a_missing_field_is_never_written_as_zero(load_replay, monkeypatch):
    replay = load_replay(GPU_SCRAPE_PROFILE="fail-closed")
    monkeypatch.setattr(replay.requests, "get", lambda *a, **k: answer([]))
    sample = replay.field_sample()
    assert sample["values"] == {}
    assert set(sample["missing"]) == set(replay.FIELD_QUERIES)


def test_server_capture_keeps_labels_and_does_not_invent_start(load_replay, monkeypatch):
    replay = load_replay()
    response = answer([])
    response.text = 'vllm:request_success_total{reason="stop"} 12\nvllm:request_success_created 42'
    monkeypatch.setattr(replay.requests, "get", lambda *a, **k: response)
    sample = replay.server_evidence()
    assert sample["success"] == ['vllm:request_success_total{reason="stop"} 12']
    assert sample["start_missing"] == replay.NO_SERIES


def test_the_query_list_includes_exporter_health(load_replay):
    replay = load_replay(GPU_SCRAPE_PROFILE="fail-closed")
    assert len(replay.FIELD_QUERIES) == 14
    assert 'up{job="dcgm_exporter"}' in replay.FIELD_QUERIES
    assert set(replay.GPU_QUERIES) <= set(replay.FIELD_QUERIES)


def run_scenario(replay, tmp_path, monkeypatch):
    """Run run_scenario with AIPerf stubbed out; the field sampler stubbed too."""
    trace = tmp_path / "trace.csv"
    trace.write_text("Timestamp\n0\n")
    replay.TRACE_FILE = trace
    sampled = threading.Event()

    def fake_sample(*args, **kwargs):
        sampled.set()
        return {"timestamp": 1.0, "values": {}, "missing": {"x": "no_series"}}

    def fake_wait(process, guard, poll_seconds=1.0):
        sampled.wait(timeout=5 if replay.GPU_SCRAPE_PROFILE else 0)
        return 0

    monkeypatch.setattr(replay, "field_sample", fake_sample)
    monkeypatch.setattr(replay.subprocess, "Popen", mock.Mock())
    monkeypatch.setattr(replay, "wait_with_guard", fake_wait)
    monkeypatch.setattr(replay, "read_patch_status", lambda path: {
        "active": "true", "problem": "", "aiperf_version": "0.11.0",
        "hook_sha256": "x"})
    run_dir = tmp_path / "burst_run"
    replay.run_scenario("burst", run_dir)
    return run_dir, sampled


def test_the_default_run_writes_no_field_telemetry(load_replay, tmp_path, monkeypatch):
    replay = load_replay()
    run_dir, sampled = run_scenario(replay, tmp_path, monkeypatch)
    assert not sampled.is_set()
    assert not (run_dir / replay.FIELD_TELEMETRY_NAME).exists()
    manifest = json.loads((run_dir / "run_manifest.json").read_text())
    assert "gpu_scrape_profile" not in manifest
    assert "gpu_field_queries" not in manifest


def test_the_profile_writes_field_samples_and_records_itself(
        load_replay, tmp_path, monkeypatch):
    replay = load_replay(GPU_SCRAPE_PROFILE="fail-closed")
    run_dir, sampled = run_scenario(replay, tmp_path, monkeypatch)
    assert sampled.is_set()
    lines = (run_dir / replay.FIELD_TELEMETRY_NAME).read_text().splitlines()
    assert json.loads(lines[0])["missing"] == {"x": "no_series"}
    manifest = json.loads((run_dir / "run_manifest.json").read_text())
    assert manifest["gpu_scrape_profile"] == "fail-closed"
    assert manifest["gpu_field_queries"] == replay.FIELD_QUERIES
    assert manifest["gpu_field_interval_s"] == 5


@pytest.mark.parametrize("profile", ["paper", "FAIL-CLOSED", "1"])
def test_an_unknown_profile_stops_before_aiperf(load_replay, tmp_path, monkeypatch, profile):
    replay = load_replay(GPU_SCRAPE_PROFILE=profile)
    trace = tmp_path / "trace.csv"
    trace.write_text("Timestamp\n0\n")
    replay.TRACE_FILE = trace
    replay.SCENARIO = "burst"
    popen = mock.Mock()
    monkeypatch.setattr(replay.subprocess, "Popen", popen)
    assert replay.main() == 2
    popen.assert_not_called()
