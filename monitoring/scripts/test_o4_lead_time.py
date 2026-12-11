"""Tests for o4_lead_time.py. No Prometheus, MLflow or network: fixtures stand in."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest
import yaml

import o2_coverage
import o4_lead_time as o4

START = 1_800_000_000.0  # epoch s; the window starts here
RULE = {"expr": "vllm:num_requests_waiting >= 1", "for": "3s", "interval": "1s"}
RUN_ID = "b" * 32
MONITORING = Path(o4.__file__).resolve().parents[1]


def window(scenario="burst", seconds=900.0):
    return o2_coverage.Window(START, START + seconds, scenario)


def requests_at(*pairs):
    """(seconds after START, TTFT ms) pairs."""
    return [o4.Request(START + t, ttft) for t, ttft in pairs]


def firing(*spans):
    """ALERTS samples, one per second, for each (from, to) span after START."""
    out = []
    for begin, end in spans:
        out += [(START + t, "1") for t in range(begin, end + 1)]
    return lambda query, start, end: out


NO_FIRING = firing()


def analyse(scenario, reqs, fetch, skipped=0):
    return o4.analyse(window(scenario), reqs, skipped, fetch, RULE)


# --- burst runs ---------------------------------------------------------------

def test_breach_and_alert_give_a_lead_time():
    reqs = requests_at((10, 400), (130, 1200), (125, 990), (140, 1500))
    report = analyse("burst", reqs, firing((100, 160)))
    assert report["lead_time_result"] == "measured"
    assert report["lead_time_s"] == 30.0  # breach arrival 130 s, first firing 100 s
    assert report["first_breach_ttft_ms"] == 1200
    assert report["breach_result"] == "breach"
    assert report["alert_result"] == "fired"


def test_first_breach_is_by_arrival_not_by_completion():
    # The request arriving at 50 s finishes later than the one at 60 s, but
    # it arrived first, so it is the first breach.
    reqs = requests_at((60, 1001), (50, 9000))
    report = analyse("burst", reqs, firing((20, 30)))
    assert report["lead_time_s"] == 30.0


def test_an_alert_after_the_breach_gives_a_negative_lead_time():
    report = analyse("burst", requests_at((100, 1500)), firing((104, 110)))
    assert report["lead_time_s"] == -4.0


def test_breach_without_alert_is_no_alert_not_zero():
    report = analyse("burst", requests_at((100, 1500)), NO_FIRING)
    assert report["lead_time_s"] is None
    assert report["lead_time_result"] == "no alert"
    assert report["alert_result"] == "no alert"
    assert report["firings"] == 0


def test_alert_without_breach_is_no_breach_not_zero():
    report = analyse("burst", requests_at((100, 999.9), (200, 1000.0)), firing((50, 60)))
    assert report["lead_time_s"] is None
    assert report["lead_time_result"] == "no breach"
    assert report["breach_result"] == "no breach"
    assert report["first_breach_arrival_utc"] is None


def test_neither_breach_nor_alert():
    report = analyse("burst", requests_at((100, 300)), NO_FIRING)
    assert report["lead_time_s"] is None
    assert report["lead_time_result"] == "no breach, no alert"


def test_a_ttft_of_exactly_the_limit_is_not_a_breach():
    assert o4.first_breach(requests_at((1, 1000.0))) is None
    assert o4.first_breach(requests_at((1, 1000.001))) is not None


# --- steady runs --------------------------------------------------------------

def test_steady_counts_firings_as_false_alarms():
    report = analyse("steady", requests_at((5, 1500)), firing((10, 14), (40, 45), (300, 300)))
    assert report["false_alarms"] == 3
    assert report["firings"] == 3
    assert "lead_time_s" not in report  # no lead time on a steady run


def test_steady_without_firing_has_zero_false_alarms_and_no_alert():
    report = analyse("steady", requests_at((5, 300)), NO_FIRING)
    assert report["false_alarms"] == 0
    assert report["alert_result"] == "no alert"


def test_samples_one_evaluation_apart_are_one_firing():
    samples = [(START + 10 + i * 1.0, "1") for i in range(10)]
    samples += [(START + 19 + 1.9, "1")]  # under the 2 s gap: same firing
    samples += [(START + 30, "1")]        # over it: a new firing
    assert len(o4.firings(samples, window())) == 2


def test_firings_outside_the_window_are_ignored():
    samples = [(START - 5, "1"), (START + 1000, "1")]
    assert o4.firings(samples, window()) == []


# --- reading a run ------------------------------------------------------------

def write_run(directory, scenario, records, export_times=None, manifest_start=None):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "run_manifest.json").write_text(json.dumps({
        "scenario": scenario, "start_time": manifest_start or "2027-01-15T10:00:00+0300"}))
    start, end = export_times or ("2027-01-15T10:00:00", "2027-01-15T10:15:00")
    (directory / "profile_export_aiperf.json").write_text(
        json.dumps({"start_time": start, "end_time": end}))
    lines = []
    for start_ns, ttft, extra in records:
        meta = {"request_start_ns": start_ns, "benchmark_phase": "profiling", **extra}
        metrics = {} if ttft is None else {"time_to_first_token": {"value": ttft, "unit": "ms"}}
        lines.append(json.dumps({"metadata": meta, "metrics": metrics}))
    (directory / "profile_export.jsonl").write_text("\n".join(lines) + "\n")
    return directory


def test_clock_offset_comes_from_the_manifest(tmp_path):
    # Export times are local (+03:00) without an offset, as AIPerf 0.11 writes
    # them; request times are epoch ns. Only the manifest gives the offset.
    utc_start = 1_800_000_000
    local = timezone(timedelta(hours=3))
    start = datetime.fromtimestamp(utc_start, local)
    stamps = (start.replace(tzinfo=None).isoformat(),
              (start + timedelta(minutes=15)).replace(tzinfo=None).isoformat())
    run = write_run(tmp_path / "run", "burst",
                    [((utc_start + 120) * 10**9, 1500.0, {})],
                    export_times=stamps,
                    manifest_start=start.strftime("%Y-%m-%dT%H:%M:%S%z"))
    win, reqs, skipped = o4.load_run(run)
    assert win.start == utc_start
    assert win.end == utc_start + 900
    report = o4.analyse(win, reqs, skipped,
                        lambda q, s, e: [(utc_start + 100.0 + i, "1") for i in range(5)], RULE)
    assert report["lead_time_s"] == 20.0
    assert report["window_start_utc"] == o4._utc(utc_start)


def test_without_an_offset_in_export_or_manifest_it_refuses(tmp_path):
    run = write_run(tmp_path / "run", "burst", [], manifest_start="2027-01-15T10:00:00")
    with pytest.raises(o4.LeadTimeError, match="cannot read the run window"):
        o4.load_run(run)


def test_requests_without_ttft_or_outside_profiling_are_left_out(tmp_path):
    run = write_run(tmp_path / "run", "burst", [
        (1 * 10**9, 500.0, {}),
        (2 * 10**9, None, {}),                               # error: no TTFT
        (3 * 10**9, 2000.0, {"was_cancelled": True}),
        (4 * 10**9, 3000.0, {"benchmark_phase": "warmup"}),
    ], export_times=("2027-01-15T10:00:00+00:00", "2027-01-15T10:15:00+00:00"))
    _, reqs, skipped = o4.load_run(run)
    assert reqs == [o4.Request(1.0, 500.0)]
    assert skipped == 2


def test_smoke_or_unknown_scenarios_are_refused(tmp_path):
    run = write_run(tmp_path / "run", "smoke", [])
    with pytest.raises(o4.LeadTimeError):
        o4.load_run(run)


def test_run_id_resolves_the_artifact_folder(tmp_path):
    db = tmp_path / "mlflow.db"
    with sqlite3.connect(db) as connection:
        connection.execute("create table runs (run_uuid text, artifact_uri text)")
        connection.execute("insert into runs values (?, ?)", (RUN_ID, f"file://{tmp_path}/art"))
    assert o4.artifacts_from_mlflow(db, RUN_ID) == tmp_path / "art"
    with pytest.raises(o4.LeadTimeError, match="32-character"):
        o4.artifacts_from_mlflow(db, "abc")
    with pytest.raises(o4.LeadTimeError, match="not in"):
        o4.artifacts_from_mlflow(db, "c" * 32)


# --- the pre-registered rule and the stack wiring -----------------------------

def test_rule_file_holds_exactly_the_pre_registered_alert():
    assert o4.read_rule() == RULE
    groups = yaml.safe_load(o4.RULE_FILE.read_text())["groups"]
    assert [r["alert"] for g in groups for r in g["rules"]] == ["VllmRequestsWaiting"]


def test_prometheus_scrapes_vllm_every_second_and_loads_the_rules():
    config = yaml.safe_load((MONITORING / "prometheus" / "prometheus.yml").read_text())
    vllm = next(job for job in config["scrape_configs"] if job["job_name"] == "vllm")
    assert vllm["scrape_interval"] == "1s"
    assert config["rule_files"] == ["rules/*.yml"]
    compose = yaml.safe_load((MONITORING / "docker-compose.yml").read_text())
    assert "./prometheus/rules:/etc/prometheus/rules:ro" in compose["services"]["prometheus"]["volumes"]


def test_a_missing_rule_is_an_error(tmp_path):
    path = tmp_path / "rules.yml"
    path.write_text("groups: [{name: x, rules: []}]\n")
    with pytest.raises(o4.LeadTimeError, match="not in"):
        o4.read_rule(path)


# --- output -------------------------------------------------------------------

def test_mlflow_gets_tags_for_no_breach_and_no_alert_and_no_lead_time_metric():
    report = analyse("burst", requests_at((100, 300)), NO_FIRING)
    tracker = mock.MagicMock()
    o4.log_to_mlflow(report, tracker)
    metrics = tracker.log_metrics.call_args.args[0]
    tags = tracker.set_tags.call_args.args[0]
    assert "o4_lead_time_s" not in metrics
    assert tags["o4_lead_time_result"] == "no breach, no alert"
    assert tags["o4_alert_expr"] == RULE["expr"]
    assert tags["o4_alert_for"] == "3s"
    assert tracker.log_dict.call_args.args[1] == "o4_lead_time.json"


def test_mlflow_gets_the_lead_time_and_steady_false_alarms():
    tracker = mock.MagicMock()
    o4.log_to_mlflow(analyse("burst", requests_at((130, 1200)), firing((100, 110))), tracker)
    assert tracker.log_metrics.call_args.args[0]["o4_lead_time_s"] == 30.0
    tracker = mock.MagicMock()
    o4.log_to_mlflow(analyse("steady", [], firing((1, 5))), tracker)
    assert tracker.log_metrics.call_args.args[0]["o4_false_alarms"] == 1.0


def test_table_states_no_alert_in_words():
    text = o4.table(analyse("burst", requests_at((100, 1500)), NO_FIRING))
    assert "lead time: no alert" in text


def test_cli_exit_codes(tmp_path, monkeypatch, capsys):
    run = write_run(tmp_path / "run", "burst", [(int(START + 50) * 10**9, 1500.0, {})],
                    export_times=("2027-01-15T10:00:00+00:00", "2027-01-15T10:15:00+00:00"))
    monkeypatch.setattr(o4, "prometheus_fetch", lambda url: NO_FIRING)
    out = tmp_path / "report.json"
    assert o4.main(["--artifacts", str(run), "--json", str(out)]) == 0
    assert json.loads(out.read_text())["lead_time_result"] == "no alert"
    assert o4.main(["--artifacts", str(tmp_path / "missing")]) == 2
    assert "error:" in capsys.readouterr().err


def test_prometheus_errors_are_lead_time_errors():
    session = mock.MagicMock()
    session.get.return_value.json.return_value = {"status": "error"}
    fetch = o4.prometheus_fetch("http://prom:9090", session)
    with pytest.raises(o4.LeadTimeError, match="unexpected"):
        fetch(o4.FIRING_QUERY, START, START + 10)
    url = session.get.call_args.args[0]
    assert url == "http://prom:9090/api/v1/query"
    assert session.get.call_args.kwargs["params"]["query"].startswith(o4.FIRING_QUERY + "[")
