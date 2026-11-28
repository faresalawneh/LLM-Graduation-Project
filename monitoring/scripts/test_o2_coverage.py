"""Tests for o2_coverage.py. No Prometheus, MLflow or network: fixtures stand in."""
import json
import sqlite3
from datetime import datetime, timezone

import pytest
import requests

import o2_coverage as o2

START = 1_000_000.0
RUN_ID = "a" * 32


def window(seconds=900.0, scenario="steady"):
    return o2.Window(START, START + seconds, scenario)


def every(step, until, first=1.0, value="1"):
    """Samples every step seconds from START + first."""
    out, t = [], first
    while t <= until:
        out.append((START + t, value))
        t += step
    return out


def judge(samples, seconds=900.0):
    return o2.evaluate("x", "x", samples, window(seconds))


def test_the_required_series_are_those_in_issue_52():
    assert o2.REQUIRED_SERIES == (
        "ttft_ms", "request_latency_ms", "throughput_tokens_per_sec",
        "vllm:num_requests_waiting", "vllm:num_requests_running",
        "vllm:gpu_cache_usage_perc", "DCGM_FI_DEV_SM_CLOCK", "DCGM_FI_DEV_FB_USED")
    assert o2.INTERVAL_SECONDS == 15


def test_only_otel_series_are_filtered_by_scenario():
    assert o2.selector("ttft_ms", "steady") == 'ttft_ms{scenario="steady"}'
    assert o2.selector("DCGM_FI_DEV_FB_USED", "steady") == "DCGM_FI_DEV_FB_USED"


def test_a_5_second_scrape_passes():
    result = judge(every(5, 900))
    assert (result.intervals_covered, result.intervals_total) == (60, 60)
    assert (result.coverage_pct, result.result) == (100.0, "pass")
    assert result.max_gap_s == 5


def test_a_long_hole_fails_and_leaves_blocks_empty():
    samples = [s for s in every(5, 900) if not START + 300 < s[0] < START + 360]
    result = judge(samples)
    assert result.result == "fail"
    # Samples stop at 296 s and resume at 361 s: blocks 300-360 s are empty.
    assert result.intervals_covered == 56
    assert result.coverage_pct == 93.33


def test_a_gap_over_15_s_fails_even_with_every_block_covered():
    # One sample in every block, but one gap of 28 s across a block edge.
    times = [1, 16, 44] + list(range(46, 900, 5))
    result = judge([(START + t, "1") for t in times])
    assert result.intervals_covered == result.intervals_total
    assert result.max_gap_s == 28
    assert result.result == "fail"


def test_an_empty_block_does_not_fail_a_series_without_a_long_gap():
    # Samples exactly 15 s apart from 15 s on: the first block holds none.
    result = judge(every(15, 900, first=15.0))
    assert (result.intervals_covered, result.intervals_total) == (59, 60)
    assert result.max_gap_s == 15
    assert result.result == "pass"


@pytest.mark.parametrize("gap, expected", [(15.0, "pass"), (15.001, "fail")])
def test_the_limit_is_exactly_15_s(gap, expected):
    result = judge([(START + 10, "1"), (START + 10 + gap, "1")], seconds=10 + gap + 10)
    assert result.result == expected


def test_no_samples_is_a_fail_with_zero_coverage():
    result = judge([])
    assert (result.samples, result.coverage_pct, result.result) == (0, 0.0, "fail")
    assert result.max_gap_s == 900


@pytest.mark.parametrize("missing_from", [0, 885])
def test_the_window_edges_count(missing_from):
    samples = [s for s in every(5, 900)
               if not START + missing_from - 1 < s[0] < START + missing_from + 21]
    assert judge(samples).result != "pass"


def test_samples_outside_the_window_are_ignored():
    assert judge([(START - 5, "1"), (START + 905, "1")]).samples == 0


def test_a_partial_last_block_is_not_required_but_the_gap_still_counts():
    result = judge(every(5, 90), seconds=100)
    assert result.intervals_total == 6
    # The last sample is at 86 s, so the stretch to the window end is 14 s.
    assert result.max_gap_s == 14


def test_a_window_shorter_than_one_interval_is_refused():
    with pytest.raises(o2.CoverageError, match="shorter"):
        o2.check(window(10), lambda *a: [])


def test_repeated_values_are_reported_but_still_count_as_samples():
    samples = every(5, 900, value="7")
    result = judge(samples)
    assert result.result == "pass"
    assert result.longest_unchanged_s == pytest.approx(samples[-1][0] - samples[0][0])


def test_overall_is_the_share_of_required_series_that_pass():
    def fetch(query, start, end):
        return [] if query.startswith("ttft_ms") else every(5, 900)

    report = o2.check(window(), fetch)
    assert (report["series_passing"], report["series_failing"]) == (7, 1)
    assert report["overall_pct"] == 87.5
    assert report["pass_rule"] == "no gap over 15 s without a sample"
    assert "undetermined" not in o2.table(report)
    assert report["all_required_pass"] is False
    assert "7/8" in o2.table(report)


def test_a_burst_window_is_marked_as_information_only():
    report = o2.check(window(scenario="burst"), lambda *a: every(5, 900))
    assert report["o2_window"] is False
    assert "information only" in o2.table(report)


class FakeSession:
    def __init__(self, body=None, error=None):
        self.body, self.error, self.calls = body, error, []

    def get(self, url, params, timeout):
        self.calls.append((url, params))
        if self.error:
            raise self.error
        reply = type("Reply", (), {})()
        reply.raise_for_status = lambda: None
        reply.json = lambda: self.body
        return reply


def test_raw_samples_are_read_with_a_range_selector():
    session = FakeSession({"status": "success", "data": {"resultType": "matrix", "result": [
        {"values": [[1.5, "2"]]}, {"values": [[3.0, "4"]]}]}})
    samples = o2.prometheus_fetch("http://p:9090/", session)("m", 0.0, 900.2)
    assert samples == [(1.5, "2"), (3.0, "4")]
    assert session.calls == [("http://p:9090/api/v1/query",
                              {"query": "m[902s]", "time": 900.2})]


@pytest.mark.parametrize("session", [
    FakeSession(error=requests.ConnectionError("down")),
    FakeSession({"status": "error"}),
    FakeSession({"status": "success", "data": {"resultType": "vector", "result": []}}),
])
def test_prometheus_problems_are_errors_not_empty_results(session):
    with pytest.raises(o2.CoverageError):
        o2.prometheus_fetch("http://p", session)("m", 0.0, 60.0)


def write_run(directory, start="2026-01-02T10:00:00.5", end="2026-01-02T10:15:00",
              manifest="2026-01-02T09:59:50+0300"):
    (directory / "profile_export_aiperf.json").write_text(
        json.dumps({"start_time": start, "end_time": end}))
    if manifest:
        (directory / "run_manifest.json").write_text(json.dumps({"start_time": manifest}))
    return directory / "profile_export_aiperf.json"


def test_the_offset_comes_from_the_run_manifest(tmp_path):
    found = o2.window_from_export(write_run(tmp_path), "steady")
    expected = datetime(2026, 1, 2, 7, 0, 0, 500000, tzinfo=timezone.utc).timestamp()
    assert found.start == expected
    assert found.end - found.start == pytest.approx(899.5)


@pytest.mark.parametrize("changes, message", [
    ({"manifest": None}, "no UTC offset"),
    ({"manifest": "2026-01-02T09:59:50"}, "no UTC offset"),
    ({"end": "2026-01-02T09:00:00"}, "not after"),
    ({"start": "soon"}, "cannot read"),
])
def test_an_unusable_export_is_refused(tmp_path, changes, message):
    with pytest.raises(o2.CoverageError, match=message):
        o2.window_from_export(write_run(tmp_path, **changes), "steady")


def test_an_unknown_scenario_is_refused(tmp_path):
    with pytest.raises(o2.CoverageError, match="scenario"):
        o2.window_from_export(write_run(tmp_path), "smoke")


def make_db(tmp_path, scenario="burst"):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    write_run(artifacts)
    path = tmp_path / "mlflow.db"
    db = sqlite3.connect(path)
    db.execute("create table runs(run_uuid text, artifact_uri text)")
    db.execute("create table params(run_uuid text, key text, value text)")
    db.execute("insert into runs values (?, ?)", (RUN_ID, f"file://{artifacts}"))
    if scenario:
        db.execute("insert into params values (?, 'scenario', ?)", (RUN_ID, scenario))
    db.commit()
    db.close()
    return path


def test_the_window_and_scenario_come_from_the_mlflow_run(tmp_path):
    found = o2.window_from_mlflow(make_db(tmp_path), RUN_ID)
    assert found.scenario == "burst"


@pytest.mark.parametrize("run_id, scenario", [("b" * 32, "burst"), (RUN_ID, None), ("abc", "burst")])
def test_a_run_that_cannot_be_resolved_is_refused(tmp_path, run_id, scenario):
    with pytest.raises(o2.CoverageError):
        o2.window_from_mlflow(make_db(tmp_path, scenario), run_id)


@pytest.mark.parametrize("argv", [
    [], ["--run-id", RUN_ID], ["--export", "x"],
    ["--run-id", RUN_ID, "--mlflow-db", "d", "--scenario", "steady"],
])
def test_incomplete_arguments_are_rejected(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        o2.parse_args(argv)
    assert exc.value.code == 2


@pytest.mark.parametrize("sample_step, expected", [(5, 0), (40, 1)])
def test_exit_code_and_json(monkeypatch, tmp_path, capsys, sample_step, expected):
    export = write_run(tmp_path)
    start = o2.window_from_export(export, "steady").start
    monkeypatch.setattr(o2, "prometheus_fetch", lambda url: (
        lambda q, a, b: [(start + t, "1") for t in range(0, 900, sample_step)]))
    out = tmp_path / "report.json"
    assert o2.main(["--export", str(export), "--scenario", "steady", "--json", str(out)]) == expected
    assert json.loads(out.read_text())["required_series"] == 8


class FakeTracker:
    """Stands in for the mlflow module and records what it is given."""

    def __init__(self):
        self.metrics, self.tags, self.files = {}, {}, {}

    def log_metrics(self, metrics):
        self.metrics.update(metrics)

    def set_tags(self, tags):
        self.tags.update(tags)

    def log_dict(self, data, name):
        self.files[name] = data


def one_failing_report(scenario="steady"):
    def fetch(query, start, end):
        return [] if query.startswith("vllm:num_requests_waiting") else every(5, 900)

    return o2.check(window(scenario=scenario), fetch)


def test_mlflow_gets_pass_fail_and_per_series_coverage():
    tracker, report = FakeTracker(), one_failing_report()
    o2.log_to_mlflow(report, tracker, source_run_id=RUN_ID)
    assert tracker.metrics["o2_all_required_pass"] == 0.0
    assert tracker.metrics["o2_series_passing"] == 7.0
    assert tracker.metrics["o2_overall_pct"] == 87.5
    assert tracker.metrics["o2_pass.vllm_num_requests_waiting"] == 0.0
    assert tracker.metrics["o2_block_coverage_pct.vllm_num_requests_waiting"] == 0.0
    assert tracker.metrics["o2_max_gap_s.vllm_num_requests_waiting"] == 900.0
    assert tracker.metrics["o2_pass.ttft_ms"] == 1.0
    assert tracker.metrics["o2_block_coverage_pct.ttft_ms"] == 100.0
    assert len(tracker.metrics) == 4 + 3 * len(o2.REQUIRED_SERIES)
    assert not any(":" in key for key in tracker.metrics)
    assert tracker.tags["o2_result"] == "fail"
    assert tracker.tags["o2_applies"] == "true"
    assert tracker.tags["o2_source_run_id"] == RUN_ID
    assert tracker.files == {"o2_coverage.json": report}


def test_mlflow_marks_a_burst_window_and_omits_an_unknown_source_run():
    tracker = FakeTracker()
    o2.log_to_mlflow(one_failing_report("burst"), tracker)
    assert tracker.tags["o2_applies"] == "false"
    assert "o2_source_run_id" not in tracker.tags


def test_a_check_that_cannot_run_exits_2(tmp_path, capsys):
    assert o2.main(["--export", str(tmp_path / "none.json"), "--scenario", "steady"]) == 2
    assert "error:" in capsys.readouterr().err
