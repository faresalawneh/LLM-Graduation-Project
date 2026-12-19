#!/usr/bin/env python3
"""Recompute AIPerf summary statistics from its per-request records.

For the fail-closed experiments only. A run whose vLLM engine is killed mid-replay
can end with AIPerf's per-request file (profile_export.jsonl) on disk but without
AIPerf's own summary (profile_export_aiperf.json/.csv). This tool recomputes the
summary from the per-request values AIPerf already wrote. It measures nothing
itself.

Adapted from the waqfi_experiments branch (ef8e1e7, 7f54ec6). Changes from that
version, each from a comparison with AIPerf 0.11.0's native output on one real run
(testdata/steady_2026-07-18_2144, 72 records, from commit 197a689):

- std is the population standard deviation (divide by n). The branch used n - 1,
  which did not match AIPerf on any of the 26 metrics with a std.
- Only per-request scalar metrics are summarised. Per-chunk list metrics
  (inter_chunk_latency) did not reproduce AIPerf's percentiles, and
  benchmark_duration and request_throughput did not reproduce AIPerf's values, so
  none of them is written. They are listed in the provenance instead.
- The output never claims more than that one comparison: "validated" is always
  false in the provenance, and MLflow logs the values under their own keys.

Native results are never touched: the tool refuses to run when AIPerf's summary
exists, and refuses to overwrite earlier recovered output.

Usage:
    recover_aggregates.py <run_dir>             write the recovered summary
    recover_aggregates.py --compare <run_dir>   compare with native (writes nothing)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RECORDS_FILE = "profile_export.jsonl"
NATIVE_JSON = "profile_export_aiperf.json"
NATIVE_CSV = "profile_export_aiperf.csv"
RECOVERED_JSON = "profile_export_recovered.json"
RECOVERED_CSV = "profile_export_recovered.csv"
PROVENANCE_FILE = "recovery_provenance.json"

# AIPerf's percentile set, as in its native summary.
PERCENTILES = (1, 5, 10, 25, 50, 75, 90, 95, 99)
STATS = ("avg", "min", "max", "sum", "count", "std") + tuple(f"p{p}" for p in PERCENTILES)
# Present in AIPerf's native summary but not reproduced from the records (see the
# module docstring). Recorded in the provenance, never written as values.
NOT_REPRODUCED = ("inter_chunk_latency", "benchmark_duration", "request_throughput")
# Native run-level metrics with no verified per-request reduction in the
# paired reference fixture. Never substitute record counts for completions.
NATIVE_ONLY = ("request_count", "output_token_throughput", "total_output_tokens",
               "total_isl", "total_osl", "osl_mismatch_count", "total_token_throughput",
               "total_gpu_power")
# The comparison these rules come from.
COMPARED_AGAINST = (
    "AIPerf 0.11.0 native summary of one steady run, 72 records "
    "(monitoring/scripts/testdata/steady_2026-07-18_2144, from commit 197a689)")


class RecoveryError(Exception):
    """Recovery cannot run, or would overwrite evidence."""


@dataclass
class Records:
    """What was read from profile_export.jsonl."""

    records: list[dict[str, Any]]
    lines_total: int
    blank_lines: int
    malformed_lines: list[int] = field(default_factory=list)


def sha256_of(path: Path) -> str:
    """Hex SHA-256 of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_records(path: Path) -> Records:
    """Read a JSONL record file. Unparseable lines are counted by line number."""
    records: list[dict[str, Any]] = []
    malformed: list[int] = []
    blank = 0
    total = 0
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            total = number
            text = line.strip()
            if not text:
                blank += 1
                continue
            try:
                record = json.loads(text)
            except json.JSONDecodeError:
                malformed.append(number)
                continue
            if not isinstance(record, dict):
                malformed.append(number)
                continue
            records.append(record)
    return Records(records, total, blank, malformed)


def percentile(ordered: list[float], p: float) -> float:
    """Linear-interpolation percentile of sorted values (AIPerf's convention)."""
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * p / 100.0
    lower = int(rank)
    if lower + 1 >= len(ordered):
        return ordered[lower]
    return ordered[lower] + (rank - lower) * (ordered[lower + 1] - ordered[lower])


def summarize(values: list[float], unit: str) -> dict[str, Any]:
    """AIPerf-shaped statistics for one metric; std is the population std."""
    if not values:
        raise RecoveryError("no values to summarise")
    ordered = sorted(values)
    total = math.fsum(values)
    mean = total / len(values)
    block: dict[str, Any] = {
        "unit": unit,
        "avg": mean,
        "min": ordered[0],
        "max": ordered[-1],
        "sum": total,
        "count": len(values),
        "std": math.sqrt(math.fsum((v - mean) ** 2 for v in values) / len(values)),
    }
    for p in PERCENTILES:
        block[f"p{p}"] = percentile(ordered, p)
    return block


def collect(records: list[dict[str, Any]]) -> tuple[dict, dict, dict]:
    """Split record metrics into scalar values, units and skipped metrics."""
    values: dict[str, list[float]] = {}
    units: dict[str, str] = {}
    skipped: dict[str, str] = {}
    for record in records:
        metrics = record.get("metrics")
        if not isinstance(metrics, dict):
            continue
        for key, payload in metrics.items():
            if not isinstance(payload, dict):
                skipped.setdefault(key, "payload is not an object")
                continue
            value = payload.get("value")
            if isinstance(value, bool) or value is None:
                continue
            if isinstance(value, list):
                skipped.setdefault(key, "per-chunk list metric, not reproduced")
                continue
            if not isinstance(value, (int, float)):
                skipped.setdefault(key, f"non-numeric value ({type(value).__name__})")
                continue
            values.setdefault(key, []).append(float(value))
            units.setdefault(key, str(payload.get("unit", "")))
    for key in NOT_REPRODUCED:
        values.pop(key, None)
        skipped.setdefault(key, "did not reproduce AIPerf's native value")
    return values, units, skipped


def check_inputs(run_dir: Path) -> Path:
    """Return the records path, or raise if recovery must not run here."""
    source = run_dir / RECORDS_FILE
    if not source.is_file():
        raise RecoveryError(f"no {RECORDS_FILE} in {run_dir}")
    for native in (NATIVE_JSON, NATIVE_CSV):
        if (run_dir / native).exists():
            raise RecoveryError(
                f"{native} exists in {run_dir}: native results are kept, not recovered")
    for output in (RECOVERED_JSON, RECOVERED_CSV, PROVENANCE_FILE):
        if (run_dir / output).exists():
            raise RecoveryError(f"{output} already exists in {run_dir}; not overwriting")
    return source


def recover(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compute the recovered summary and its provenance (writes nothing)."""
    source = run_dir / RECORDS_FILE
    loaded = load_records(source)
    if not loaded.records:
        raise RecoveryError(f"no parseable records in {source}")
    eligible = []
    errors = 0
    for record in loaded.records:
        meta = record.get("metadata")
        meta = meta if isinstance(meta, dict) else {}
        errored = any(source.get("error") is not None for source in (record, meta))
        errors += int(errored)
        if not errored and meta.get("was_cancelled") is not True:
            eligible.append(record)
    values, units, skipped = collect(eligible)
    for key in NATIVE_ONLY:
        values.pop(key, None)
        skipped[key] = "no verified reduction from per-request records"
    if "request_latency" not in values:
        raise RecoveryError(f"no request_latency values in {source}")
    summary = {key: summarize(vals, units[key]) for key, vals in sorted(values.items())}
    cancelled = sum(1 for r in loaded.records
                    if isinstance(r.get("metadata"), dict)
                    and r["metadata"].get("was_cancelled") is True)
    provenance = {
        "recovered_from": str(source),
        "records_sha256": sha256_of(source),
        "recovered_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "lines_total": loaded.lines_total,
        "blank_lines": loaded.blank_lines,
        "malformed_lines": len(loaded.malformed_lines),
        "malformed_line_numbers": loaded.malformed_lines,
        "records_parsed": len(loaded.records),
        "records_with_request_latency": len(values["request_latency"]),
        "records_without_request_latency":
            len(loaded.records) - len(values["request_latency"]),
        "records_marked_cancelled": cancelled,
        "records_marked_error": errors,
        "records_excluded": len(loaded.records) - len(eligible),
        "metrics_recovered": sorted(summary),
        "metrics_not_recovered": skipped,
        "std_definition": "population (divide by n)",
        "percentile_definition": "linear interpolation between closest ranks",
        "compared_against": COMPARED_AGAINST,
        "validated": False,
        "native_summary_present": False,
    }
    return summary, provenance


def write_csv(summary: dict[str, Any], destination: Path) -> None:
    """One row per metric, labelled with the record's own metric key."""
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(("Metric", "unit") + STATS)
        for key, block in summary.items():
            writer.writerow([key, block["unit"]] + [repr(block[s]) for s in STATS])


def write(run_dir: Path) -> dict[str, Any]:
    """Recover a run directory's summary and write the three output files."""
    check_inputs(run_dir)
    summary, provenance = recover(run_dir)
    # Exclusive creation: a file that appeared meanwhile is never overwritten.
    with (run_dir / RECOVERED_JSON).open("x", encoding="utf-8") as handle:
        json.dump({"recovered": True, **summary}, handle, indent=1)
    write_csv(summary, run_dir / RECOVERED_CSV)
    with (run_dir / PROVENANCE_FILE).open("x", encoding="utf-8") as handle:
        json.dump(provenance, handle, indent=2)
    return provenance


def compare(run_dir: Path) -> list[tuple[str, str, float, float, bool]]:
    """Compare recovered statistics with AIPerf's native summary of the same run.

    Returns:
        (metric, stat, recovered, native, match) for every statistic both have.
    """
    native_path = run_dir / NATIVE_JSON
    if not native_path.is_file():
        raise RecoveryError(f"no {NATIVE_JSON} in {run_dir}: nothing to compare")
    native = json.loads(native_path.read_text(encoding="utf-8"))
    summary, _ = recover(run_dir)
    rows = []
    for key, block in summary.items():
        theirs = native.get(key)
        if not isinstance(theirs, dict):
            continue
        for stat in STATS:
            if stat not in theirs or not isinstance(theirs[stat], (int, float)):
                continue
            mine = float(block[stat])
            other = float(theirs[stat])
            rows.append((key, stat, mine, other,
                         math.isclose(mine, other, rel_tol=1e-9, abs_tol=1e-6)))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--compare", action="store_true",
                        help="compare with the native summary; write nothing")
    args = parser.parse_args(argv)
    try:
        if args.compare:
            rows = compare(args.run_dir)
            native = json.loads((args.run_dir / NATIVE_JSON).read_text(encoding="utf-8"))
            compared = {(key, stat) for key, stat, *_ in rows}
            for key, block in native.items():
                if isinstance(block, dict) and any(s in block for s in STATS):
                    missing = [s for s in STATS if s in block and (key, s) not in compared]
                    if missing:
                        print(f"NOT COMPARED {key}: {', '.join(missing)}")
            for key, stat, mine, other, match in rows:
                print(f"{'ok ' if match else 'MISMATCH'} {key}.{stat}: "
                      f"recovered={mine!r} native={other!r}")
            mismatches = sum(1 for row in rows if not row[4])
            print(f"{len(rows) - mismatches}/{len(rows)} statistics match (compared subset only)")
            return 1 if mismatches or not rows else 0
        provenance = write(args.run_dir)
    except (RecoveryError, OSError, ValueError) as exc:
        print(f"recovery failed: {exc}", file=sys.stderr)
        return 1
    print(f"recovered {provenance['records_with_request_latency']} request(s) from "
          f"{provenance['records_parsed']} record(s); "
          f"{provenance['malformed_lines']} malformed line(s) -> {RECOVERED_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
