"""Tests for o4_validity.py.

Synthetic runs follow the four conditions of the paper's Table IV (clean, F1
supervised, F2a, F1 restart-disabled). Their counts echo the paper's Table III
shape; they are test inputs, not results.
"""
import json
import shutil
from pathlib import Path

import pytest

import o4_validity as o4

REFERENCE = Path(__file__).resolve().parent / "testdata" / "steady_2026-07-18_2144"
FIELDS = ["gpu_a", "gpu_b"]
EPS = 0.001
STEP = 5.0
WINDOW = (1000.0, 1100.0)


def telemetry(drop=None):
    """One sample per 5 s for both fields; drop={field: [bucket indexes]} removes some."""
    drop = drop or {}
    samples = []
    for i in range(20):
        present = [f for f in FIELDS if i not in drop.get(f, [])]
        samples.append({"t": WINDOW[0] + STEP * i + 1, "present": present})
    return samples


def scrapes(values, starts):
    return [{"t": WINDOW[0] + STEP * i, "success": v, "process_start": s}
            for i, (v, s) in enumerate(zip(values, starts))]


def clean(**over):
    data = dict(run_id="clean", restart_before=0, restart_after=0, container_events=[],
                scrapes=scrapes([100, 5000, 9583], [1, 1, 1]), client_completed=9483,
                window=WINDOW, telemetry=telemetry(), summary={"ttft_p99_ms": 123.0})
    data.update(over)
    return o4.Evidence(**data)


def run(ev, accept=False):
    return o4.evaluate(ev, EPS, FIELDS, STEP, accept)


def status(report, name):
    return next(c["status"] for c in report["checks"] if c["name"] == name)


def test_clean_run_is_valid_and_shows_summary():
    report = run(clean())
    assert report["verdict"] == o4.VALID
    assert report["summary_withheld"] is False
    assert report["summary"] == {"ttft_p99_ms": 123.0}
    conservation = report["checks"][2]["detail"]
    assert conservation["server_completed"] == 9483 and conservation["mismatch"] == 0


def test_supervised_engine_kill_is_invalid_and_withheld():
    # Generation 1 serves 4,671 from its baseline, generation 2 restarts at 0.
    ev = clean(run_id="f1", restart_after=1,
               container_events=[{"container": "vllm", "action": "die", "epoch": 1040}],
               scrapes=scrapes([100, 4771, 10, 4018], [1, 1, 2, 2]), client_completed=8664)
    report = run(ev)
    assert report["verdict"] == o4.INVALID
    assert status(report, "process_continuity") == o4.CHECK_FAIL
    assert status(report, "counter_monotonicity") == o4.CHECK_FAIL
    assert status(report, "request_conservation") == o4.CHECK_FAIL
    assert report["checks"][2]["detail"]["server_completed"] == 8689
    assert report["checks"][0]["detail"]["events"] == "consistent"
    assert report["summary"] is None and report["summary_withheld"] is True


def test_generation_aware_count_differs_from_clamped_delta():
    ev = clean(scrapes=scrapes([100, 4771, 10, 4018], [1, 1, 2, 2]))
    gens, _ = o4.generations(ev)
    assert o4.server_completed(gens) == 4671 + 4018
    assert max(4018 - 100, 0) != o4.server_completed(gens)   # conventional delta


def test_exporter_stall_is_suspect_and_withheld_unless_accepted():
    ev = clean(run_id="f2a", telemetry=telemetry({"gpu_a": [8, 9, 10]}))
    report = run(ev)
    assert report["verdict"] == o4.SUSPECT
    assert report["checks"][3]["detail"]["intervals_missing_by_field"] == {"gpu_a": 3}
    assert report["summary"] is None and report["suspect_accepted"] is False
    accepted = run(ev, accept=True)
    assert accepted["summary"] == {"ttft_p99_ms": 123.0}
    assert accepted["suspect_accepted"] is True


def test_restart_disabled_crash_caught_by_conservation_only():
    ev = clean(run_id="f1-off",
               container_events=[{"container": "vllm", "action": "die", "epoch": 1040}],
               scrapes=scrapes([100, 3000, 3700], [1, 1, 1]), client_completed=5040)
    report = run(ev)
    assert status(report, "process_continuity") == o4.CHECK_PASS
    assert report["checks"][0]["detail"]["events"] == "contradicts R"
    assert status(report, "counter_monotonicity") == o4.CHECK_PASS
    assert status(report, "request_conservation") == o4.CHECK_FAIL
    assert report["verdict"] == o4.INVALID


def test_missing_restart_counts_never_pass():
    report = run(clean(restart_before=None))
    assert status(report, "process_continuity") == o4.NOT_EVALUABLE
    assert report["verdict"] == o4.NOT_EVALUABLE
    assert report["summary_withheld"] is True


@pytest.mark.parametrize("over", [dict(telemetry=None), dict(window=None),
                                  dict(client_completed=None), dict(scrapes=None)])
def test_any_missing_evidence_blocks_valid(over):
    report = run(clean(**over))
    assert report["verdict"] == o4.NOT_EVALUABLE
    assert report["summary"] is None


def test_missing_evidence_does_not_hide_a_failure():
    report = run(clean(restart_after=1, telemetry=None))
    assert report["verdict"] == o4.INVALID


def test_no_process_start_needs_explicit_decrease_mode():
    values = [100, 4771, 10, 4018]
    ev = clean(scrapes=scrapes(values, [None] * 4), client_completed=8664)
    assert status(run(ev), "counter_monotonicity") == o4.NOT_EVALUABLE
    ev.boundary = o4.BOUNDARY_DECREASE
    report = run(ev)
    counter = report["checks"][1]
    assert counter["status"] == o4.CHECK_FAIL and counter["detail"]["generations"] == 2
    assert any("inferred from counter decreases" in r for r in counter["reasons"])


def test_decrease_within_one_generation_fails():
    report = run(clean(scrapes=scrapes([100, 5000, 4000, 9583], [1, 1, 1, 1])))
    counter = report["checks"][1]
    assert counter["status"] == o4.CHECK_FAIL
    assert counter["detail"]["within_generation_decreases"] == 1


def test_mismatch_within_epsilon_passes():
    report = run(clean(client_completed=9480))      # 3 / 9480 = 0.03 %
    assert status(report, "request_conservation") == o4.CHECK_PASS


@pytest.mark.parametrize("eps,interval", [(-0.1, 5), (float("nan"), 5), (0.001, 0)])
def test_bad_parameters_are_refused(eps, interval):
    with pytest.raises(ValueError):
        o4.evaluate(clean(), eps, FIELDS, interval)


def test_bundle_validation():
    with pytest.raises(o4.EvidenceError):
        o4.Evidence.from_dict({"restart_before": 0})
    with pytest.raises(o4.EvidenceError):
        o4.Evidence.from_dict({"run_id": "x", "surprise": 1})
    with pytest.raises(o4.EvidenceError):
        o4.Evidence.from_dict({"run_id": "x", "window": [5, 1]})
    with pytest.raises(o4.EvidenceError):
        o4.Evidence.from_dict({"run_id": "x", "boundary": "guess"})


def test_tolerance_reports_without_choosing():
    exact = clean(run_id="a")
    off = clean(run_id="b", client_completed=9480)
    blind = clean(run_id="c", scrapes=None)
    result = o4.tolerance([exact, off, blind])
    assert result["evaluable"] == 2
    assert result["max_abs_mismatch"] == pytest.approx(3 / 9480)
    assert result["runs"][2]["mismatch"] is None
    assert "epsilon" not in result


def test_parse_prom_lines_sums_label_sets():
    lines = ['# HELP vllm:request_success_total x',
             'vllm:request_success_total{finished_reason="stop",model_name="Qwen x"} 90.0',
             'vllm:request_success_total{finished_reason="length",model_name="Qwen x"} 10.0',
             'vllm:request_success_created{finished_reason="stop"} 1.7e9']
    assert o4.parse_prom_lines(lines, o4.SUCCESS_NAMES) == 100.0
    assert o4.parse_prom_lines(["process_start_time_seconds 1.75e9 1700000000000"],
                               (o4.START_NAME,)) == 1.75e9
    assert o4.parse_prom_lines([], o4.SUCCESS_NAMES) is None


def test_client_records_on_real_aiperf_run():
    completed, window = o4.client_records(REFERENCE / "profile_export.jsonl")
    assert completed == 72
    assert window[0] < window[1]


def write_attempt(tmp_path, restart_after=0, server=True):
    run_dir = tmp_path / "burst_x"
    run_dir.mkdir()
    shutil.copy(REFERENCE / "profile_export.jsonl", run_dir)
    (run_dir / "fail_closed_metadata.json").write_text(json.dumps(
        {"preflight_vllm_state": {"restart_count": 0},
         "vllm_after_run": {"restart_count": restart_after}}))
    (run_dir / "docker_events.jsonl").write_text(json.dumps(
        {"Action": "die", "timeNano": 1_000_000_000_000,
         "Actor": {"Attributes": {"name": "vllm"}}}) + "\n")
    lines = []
    for i, value in enumerate((10, 50, 82)):
        sample = {"timestamp": 1000 + 5 * i, "values": {"gpu_a": 1.0}, "missing": {}}
        if server:
            sample["server"] = {"started_at": 1000 + 5 * i,
                                "success": [f'vllm:request_success_total{{r="stop"}} {value}'],
                                "start": ["process_start_time_seconds 1.5e9"]}
        lines.append(json.dumps(sample))
    (run_dir / "gpu_telemetry_fields.jsonl").write_text("\n".join(lines) + "\n")
    return run_dir


def test_bundle_from_attempt(tmp_path):
    bundle = o4.bundle_from_attempt(write_attempt(tmp_path, restart_after=1))
    assert (bundle["restart_before"], bundle["restart_after"]) == (0, 1)
    assert bundle["client_completed"] == 72
    assert bundle["container_events"][0]["action"] == "die"
    assert [s["success"] for s in bundle["scrapes"]] == [10, 50, 82]
    assert bundle["scrapes"][0]["process_start"] == 1.5e9
    assert bundle["telemetry"][0]["present"] == ["gpu_a"]
    ev = o4.Evidence.from_dict(bundle)
    assert o4.server_completed(o4.generations(ev)[0]) == 72


def test_bundle_without_server_evidence_leaves_scrapes_empty(tmp_path):
    bundle = o4.bundle_from_attempt(write_attempt(tmp_path, server=False))
    assert all(s["success"] is None for s in bundle["scrapes"])
    report = run(o4.Evidence.from_dict(bundle))
    assert status(report, "counter_monotonicity") == o4.NOT_EVALUABLE


def test_bundle_refuses_non_fail_closed_dir(tmp_path):
    with pytest.raises(o4.EvidenceError):
        o4.bundle_from_attempt(tmp_path)


def test_cli_check_writes_once_and_exit_codes(tmp_path, capsys):
    bundle = tmp_path / "b.json"
    data = {k: v for k, v in clean().__dict__.items()}
    data["window"] = list(WINDOW)
    bundle.write_text(json.dumps(data))
    out = tmp_path / "verdict.json"
    args = ["check", str(bundle), "--epsilon", "0.001", "--interval", "5",
            "--fields", *FIELDS, "--out", str(out)]
    assert o4.main(args) == 0
    assert json.loads(out.read_text())["verdict"] == o4.VALID
    assert o4.main(args) == 2                       # refuses to overwrite
    data["restart_after"] = 1
    bundle.write_text(json.dumps(data))
    assert o4.main(args[:-2]) == 1                  # INVALID
    capsys.readouterr()


# ── AIPerf 0.11.0 files (paper archive adapter) ──────────────────────────────

def server_line(t, success, family="vllm:request_success", start=None):
    metrics = {family: [{"labels": {"finished_reason": "stop"}, "value": success * 0.9},
                        {"labels": {"finished_reason": "length"}, "value": success * 0.1}],
               "vllm:num_requests_running": [{"value": 3.0}]}
    if start is not None:
        metrics["process_start_time_seconds"] = [{"value": start}]
    return json.dumps({"endpoint_url": "http://vllm:8000/metrics", "timestamp_ns": int(t * 1e9),
                       "endpoint_latency_ns": 1000, "metrics": metrics})


def write_aiperf(tmp_path, values, starts=None, family="vllm:request_success", gpu=True):
    run_dir = tmp_path / "C-1"
    run_dir.mkdir()
    shutil.copy(REFERENCE / "profile_export.jsonl", run_dir)
    shutil.copy(REFERENCE / "profile_export_aiperf.json", run_dir)
    starts = starts or [None] * len(values)
    (run_dir / o4.AIPERF_SERVER_FILE).write_text("\n".join(
        server_line(1000 + 5 * i, v, family, s) for i, (v, s) in enumerate(zip(values, starts))) + "\n")
    if gpu:
        (run_dir / o4.AIPERF_GPU_FILE).write_text("\n".join(json.dumps(
            {"timestamp_ns": int((1000 + i) * 1e9), "dcgm_url": "http://x:9400/metrics",
             "telemetry_data": {"gpu_power_usage": 10.0, "gpu_temperature": 50.0}})
            for i in range(3)) + "\n")
    return run_dir


def test_aiperf_bundle_without_start_time_uses_decreases(tmp_path):
    bundle = o4.bundle_from_aiperf(write_aiperf(tmp_path, [10, 50, 0, 40]))
    assert bundle["boundary"] == o4.BOUNDARY_DECREASE
    assert "0 of 4 scrapes" in bundle["sources"]["server"]["boundary_reason"]
    assert [s["success"] for s in bundle["scrapes"]] == [10, 50, 0, 40]
    assert bundle["telemetry"][0]["present"] == ["gpu_power_usage", "gpu_temperature"]
    assert bundle["summary"] is not None and bundle["sources"]["summary"] == "profile_export_aiperf.json"
    assert bundle["restart_before"] is None and bundle["sources"]["restart_count"] == "not given"
    ev = o4.Evidence.from_dict(bundle)
    gens, _ = o4.generations(ev)
    assert len(gens) == 2 and o4.server_completed(gens) == 40 + 40
    report = run(ev)
    assert report["verdict"] == o4.INVALID         # two generations
    assert report["summary"] is None


# Three consecutive lines (50-52) of the archived paper run burst_2026-08-13_0042,
# trimmed to the success counter: line 51's timestamp is 1.85 s earlier than line 50's
# while its count is higher.
REAL_OUT_OF_ORDER = [
    {"endpoint_url": "http://localhost:8000/metrics", "timestamp_ns": 1786570967635974388,
     "metrics": {"vllm:request_success": [
         {"labels": {"finished_reason": "length"}, "value": 4908.0},
         {"labels": {"finished_reason": "stop"}, "value": 1.0}]}},
    {"endpoint_url": "http://localhost:8000/metrics", "timestamp_ns": 1786570965788393719,
     "metrics": {"vllm:request_success": [
         {"labels": {"finished_reason": "length"}, "value": 4925.0},
         {"labels": {"finished_reason": "stop"}, "value": 1.0}]}},
    {"endpoint_url": "http://localhost:8000/metrics", "timestamp_ns": 1786570966122218419,
     "metrics": {"vllm:request_success": [
         {"labels": {"finished_reason": "length"}, "value": 4925.0},
         {"labels": {"finished_reason": "stop"}, "value": 1.0}]}},
]


def test_aiperf_scrapes_keep_file_order_when_timestamps_go_back(tmp_path):
    path = tmp_path / o4.AIPERF_SERVER_FILE
    path.write_text("\n".join(json.dumps(r) for r in REAL_OUT_OF_ORDER) + "\n")
    scrapes, provenance = o4.aiperf_scrapes(path)
    assert [s["success"] for s in scrapes] == [4909, 4926, 4926]
    assert [s["t"] for s in scrapes] == [1786570967.635974388] * 3
    assert provenance["lines_behind_running_max"] == 2
    assert provenance["max_behind_s"] == 1.848
    ev = o4.Evidence.from_dict({"run_id": "x", "scrapes": scrapes, "boundary": o4.BOUNDARY_DECREASE})
    gens, _ = o4.generations(ev)
    assert len(gens) == 1                          # no false decrease


# First two lines of the archived paper run burst_2026-08-13_1540's gpu_telemetry.jsonl, trimmed to
# three of their nine fields (that run's collector omitted DCGM_FI_DEV_POWER_USAGE and the NVML queries).
REAL_HARNESS_TELEMETRY = [
    {"timestamp": 1786624802, "DCGM_FI_DEV_FB_USED{gpu=\"0\"}": 6115.0,
     "DCGM_FI_DEV_GPU_TEMP{gpu=\"0\"}": 42.0, "vllm:num_requests_running": 0.0},
    {"timestamp": 1786624807, "DCGM_FI_DEV_FB_USED{gpu=\"0\"}": 6115.0,
     "DCGM_FI_DEV_GPU_TEMP{gpu=\"0\"}": 42.0, "vllm:num_requests_running": 0.0},
]


def test_aiperf_bundle_reads_harness_collector(tmp_path):
    run_dir = write_aiperf(tmp_path, [10, 50, 82])
    (run_dir / o4.HARNESS_GPU_FILE).write_text(
        "\n".join(json.dumps(r) for r in REAL_HARNESS_TELEMETRY) + "\n")
    bundle = o4.bundle_from_aiperf(run_dir, telemetry_file=o4.HARNESS_GPU_FILE)
    assert bundle["sources"]["telemetry"] == o4.HARNESS_GPU_FILE
    fields = ['DCGM_FI_DEV_FB_USED{gpu="0"}', 'DCGM_FI_DEV_GPU_TEMP{gpu="0"}', "vllm:num_requests_running"]
    assert bundle["telemetry"] == [{"t": 1786624802.0, "present": fields},
                                   {"t": 1786624807.0, "present": fields}]
    # synthetic: a null value counts as absent
    nulled = dict(REAL_HARNESS_TELEMETRY[1], **{'DCGM_FI_DEV_GPU_TEMP{gpu="0"}': None})
    (run_dir / o4.HARNESS_GPU_FILE).write_text(json.dumps(nulled) + "\n")
    assert 'DCGM_FI_DEV_GPU_TEMP{gpu="0"}' not in o4.bundle_from_aiperf(
        run_dir, telemetry_file=o4.HARNESS_GPU_FILE)["telemetry"][0]["present"]
    assert o4.bundle_from_aiperf(run_dir)["sources"]["telemetry"] == o4.AIPERF_GPU_FILE  # default kept
    with pytest.raises(o4.EvidenceError):
        o4.bundle_from_aiperf(run_dir, telemetry_file="other.jsonl")
    (run_dir / o4.HARNESS_GPU_FILE).unlink()
    missing = o4.bundle_from_aiperf(run_dir, telemetry_file=o4.HARNESS_GPU_FILE)
    assert missing["sources"]["telemetry"] == "missing: gpu_telemetry.jsonl" and "telemetry" not in missing


def test_aiperf_bundle_with_start_time_and_total_spelling(tmp_path):
    run_dir = write_aiperf(tmp_path, [10, 50, 82], starts=[7.0] * 3,
                           family="vllm:request_success_total")
    bundle = o4.bundle_from_aiperf(run_dir, 0, 0, "docker inspect log line 12")
    assert bundle["boundary"] == o4.BOUNDARY_PROCESS_START
    assert bundle["sources"]["restart_count"] == "docker inspect log line 12"
    gens, _ = o4.generations(o4.Evidence.from_dict(bundle))
    assert o4.server_completed(gens) == 72          # matches the 72 client records


def test_aiperf_bundle_refuses_ambiguous_or_unsourced(tmp_path):
    run_dir = write_aiperf(tmp_path, [10])
    with pytest.raises(o4.EvidenceError):
        o4.bundle_from_aiperf(run_dir, 0, 0)            # no source
    with pytest.raises(o4.EvidenceError):
        o4.bundle_from_aiperf(run_dir, 0, None, "x")    # half given
    line = json.loads(server_line(1000, 5))
    line["metrics"]["vllm:request_success_total"] = [{"value": 5.0}]
    (run_dir / o4.AIPERF_SERVER_FILE).write_text(json.dumps(line) + "\n")
    with pytest.raises(o4.EvidenceError, match="ambiguous"):
        o4.bundle_from_aiperf(run_dir)


def test_aiperf_bundle_records_missing_files(tmp_path):
    run_dir = tmp_path / "empty"
    run_dir.mkdir()
    bundle = o4.bundle_from_aiperf(run_dir)
    assert bundle["sources"]["server"].startswith("missing")
    assert bundle["sources"]["telemetry"].startswith("missing")
    assert bundle["sources"]["client"].startswith("missing")
    assert run(o4.Evidence.from_dict(bundle))["verdict"] == o4.NOT_EVALUABLE


def test_cli_bundle_aiperf(tmp_path):
    run_dir = write_aiperf(tmp_path, [10, 50, 82], gpu=False)
    out = tmp_path / "bundle.json"
    assert o4.main(["bundle-aiperf", str(run_dir), "--out", str(out),
                    "--restart-before", "0", "--restart-after", "0",
                    "--restart-source", "test"]) == 0
    assert json.loads(out.read_text())["restart_after"] == 0
    assert o4.main(["bundle-aiperf", str(run_dir), "--out", str(out)]) == 2


# ── Partial last interval (post-hoc fix, see docs/O4_VALIDITY.md) ────────────

def test_partial_tail_without_sample_is_not_required():
    # 102.5 s window: 20 full 5 s intervals plus a 2.5 s tail with no sample.
    ev = clean(window=(WINDOW[0], WINDOW[1] + 2.5))
    report = run(ev)
    telem = report["checks"][3]
    assert telem["status"] == o4.CHECK_PASS
    assert telem["detail"]["intervals"] == 20
    assert telem["detail"]["partial_tail_s"] == 2.5
    assert report["verdict"] == o4.VALID


def test_partial_tail_does_not_hide_a_missing_full_interval():
    ev = clean(window=(WINDOW[0], WINDOW[1] + 2.5), telemetry=telemetry({"gpu_b": [19]}))
    telem = run(ev)["checks"][3]
    assert telem["status"] == o4.CHECK_FAIL
    assert telem["detail"]["intervals_missing_by_field"] == {"gpu_b": 1}


def test_exact_multiple_keeps_its_last_interval():
    ev = clean(telemetry=telemetry({"gpu_a": [19]}))      # 100 s / 5 s = 20 intervals
    telem = run(ev)["checks"][3]
    assert telem["detail"]["intervals"] == 20 and telem["detail"]["partial_tail_s"] == 0.0
    assert telem["status"] == o4.CHECK_FAIL


def test_window_shorter_than_interval_is_not_evaluable():
    report = o4.evaluate(clean(window=(1000.0, 1003.0)), EPS, FIELDS, STEP)
    assert report["checks"][3]["status"] == o4.NOT_EVALUABLE
    assert report["verdict"] == o4.NOT_EVALUABLE
