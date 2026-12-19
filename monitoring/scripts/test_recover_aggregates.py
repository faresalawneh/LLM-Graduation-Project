"""Tests for recover_aggregates.py.

The reference run in testdata/ is a real AIPerf 0.11.0 steady run (72 records)
with AIPerf's own summary, taken unchanged from commit 197a689.
"""
import csv
import json
import shutil
from pathlib import Path

import pytest

import recover_aggregates as ra

REFERENCE = Path(__file__).resolve().parent / "testdata" / "steady_2026-07-18_2144"


@pytest.fixture
def paired(tmp_path):
    """A copy of the reference run with both records and the native summary."""
    run = tmp_path / "steady_run"
    shutil.copytree(REFERENCE, run)
    return run


@pytest.fixture
def records_only(paired):
    """The reference run as an engine kill would leave it: no native summary."""
    native = json.loads((paired / ra.NATIVE_JSON).read_text())
    (paired / ra.NATIVE_JSON).unlink()
    return paired, native


def test_every_recovered_statistic_matches_the_native_summary(paired):
    rows = ra.compare(paired)
    mismatches = [row for row in rows if not row[4]]
    assert not mismatches
    compared = {(key, stat) for key, stat, *_ in rows}
    for key in ("request_latency", "time_to_first_token", "inter_token_latency"):
        for stat in ("avg", "std", "p50", "p99", "count", "min", "max"):
            assert (key, stat) in compared


def test_values_that_did_not_reproduce_are_not_written(records_only):
    run, native = records_only
    provenance = ra.write(run)
    recovered = json.loads((run / ra.RECOVERED_JSON).read_text())
    for key in ra.NOT_REPRODUCED:
        assert key in native
        assert key not in recovered
        assert key in provenance["metrics_not_recovered"]
    assert recovered["request_latency"]["avg"] == pytest.approx(
        native["request_latency"]["avg"], rel=1e-9)


def test_recovery_records_its_provenance_and_is_never_called_validated(records_only):
    run, _ = records_only
    provenance = json.loads(json.dumps(ra.write(run)))
    assert provenance == json.loads((run / ra.PROVENANCE_FILE).read_text())
    assert provenance["validated"] is False
    assert provenance["records_parsed"] == 72
    assert provenance["records_with_request_latency"] == 72
    assert provenance["malformed_lines"] == 0
    assert provenance["records_sha256"] == ra.sha256_of(run / ra.RECORDS_FILE)
    assert provenance["std_definition"].startswith("population")


def test_the_csv_carries_the_same_values_under_record_keys(records_only):
    run, _ = records_only
    ra.write(run)
    recovered = json.loads((run / ra.RECOVERED_JSON).read_text())
    with (run / ra.RECOVERED_CSV).open(newline="") as handle:
        rows = {row["Metric"]: row for row in csv.DictReader(handle)}
    assert set(rows) == set(recovered) - {"recovered"}
    assert float(rows["request_latency"]["p99"]) == recovered["request_latency"]["p99"]


@pytest.mark.parametrize("native", [ra.NATIVE_JSON, ra.NATIVE_CSV])
def test_native_results_are_never_replaced(paired, native):
    if native == ra.NATIVE_CSV:
        (paired / ra.NATIVE_JSON).unlink()
        (paired / ra.NATIVE_CSV).write_text("Metric,avg\n")
    before = (paired / native).read_bytes()
    with pytest.raises(ra.RecoveryError, match="native results are kept"):
        ra.write(paired)
    assert (paired / native).read_bytes() == before
    assert not (paired / ra.RECOVERED_JSON).exists()


@pytest.mark.parametrize("existing", [ra.RECOVERED_JSON, ra.RECOVERED_CSV, ra.PROVENANCE_FILE])
def test_earlier_recovered_output_is_not_overwritten(records_only, existing):
    run, _ = records_only
    (run / existing).write_text("earlier")
    with pytest.raises(ra.RecoveryError, match="not overwriting"):
        ra.write(run)
    assert (run / existing).read_text() == "earlier"


def test_malformed_lines_are_counted_by_line_number(records_only):
    run, _ = records_only
    lines = (run / ra.RECORDS_FILE).read_text().splitlines()
    lines[3] = lines[3][: len(lines[3]) // 2]   # a record cut off mid-write
    lines.insert(10, "[1, 2]")                   # valid JSON, not a record
    lines.append("")
    (run / ra.RECORDS_FILE).write_text("\n".join(lines) + "\n")
    provenance = ra.write(run)
    assert provenance["malformed_line_numbers"] == [4, 11]
    assert provenance["blank_lines"] == 1
    assert provenance["records_parsed"] == 71


def test_records_without_latency_are_counted_not_summarised(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    good = {"metadata": {}, "metrics": {"request_latency": {"value": 10.0, "unit": "ms"}}}
    failed = {"metadata": {"was_cancelled": True}, "metrics": {}}
    (run / ra.RECORDS_FILE).write_text(
        "\n".join(json.dumps(r) for r in (good, failed, good)) + "\n")
    provenance = ra.write(run)
    assert provenance["records_parsed"] == 3
    assert provenance["records_with_request_latency"] == 2
    assert provenance["records_without_request_latency"] == 1
    assert provenance["records_marked_cancelled"] == 1
    summary = json.loads((run / ra.RECOVERED_JSON).read_text())
    assert summary["request_latency"]["count"] == 2
    assert summary["request_latency"]["std"] == 0.0


@pytest.mark.parametrize("content, message", [
    (None, "no profile_export.jsonl"),
    ("", "no parseable records"),
    ("not json\n", "no parseable records"),
    (json.dumps({"metrics": {"time_to_first_token": {"value": 1.0}}}) + "\n",
     "no request_latency values"),
])
def test_runs_that_cannot_be_recovered_raise(tmp_path, content, message):
    if content is not None:
        (tmp_path / ra.RECORDS_FILE).write_text(content)
    with pytest.raises(ra.RecoveryError, match=message):
        ra.write(tmp_path)
    assert not (tmp_path / ra.RECOVERED_JSON).exists()


def test_command_line_exit_codes(records_only, capsys):
    run, _ = records_only
    assert ra.main([str(run)]) == 0
    assert ra.main([str(run)]) == 1
    assert "not overwriting" in capsys.readouterr().err
    assert ra.main(["--compare", str(run)]) == 1   # no native summary left


def test_compare_reports_a_mismatch(paired):
    native = json.loads((paired / ra.NATIVE_JSON).read_text())
    native["request_latency"]["p99"] += 1.0
    (paired / ra.NATIVE_JSON).write_text(json.dumps(native))
    assert ra.main(["--compare", str(paired)]) == 1


def test_error_and_cancelled_record_values_do_not_enter_summary(tmp_path):
    records = [{"metrics": {"request_latency": {"value": 12}}},
               {"metadata": {"was_cancelled": True}, "metrics": {"request_latency": {"value": 99}}},
               {"error": {"message": "reset"}, "metrics": {"request_latency": {"value": 77}}}]
    (tmp_path / ra.RECORDS_FILE).write_text("\n".join(map(json.dumps, records)))
    summary, provenance = ra.recover(tmp_path)
    assert summary["request_latency"]["avg"] == 12
    assert provenance["records_excluded"] == 2


def test_compare_discloses_unrecovered_metrics(paired, capsys):
    assert ra.main(["--compare", str(paired)]) == 0
    output = capsys.readouterr().out
    assert "NOT COMPARED request_count" in output
    assert "NOT COMPARED request_throughput" in output
