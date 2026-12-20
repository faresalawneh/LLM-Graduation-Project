#!/usr/bin/env python3
"""O4 fail-closed benchmark validity checker.

Implements the cross-layer checker of the project paper (literature review,
reference 14, Sec. IV). A run is Valid only if four invariants hold over the
measurement interval:

1. Process continuity: the vllm RestartCount increase R over the run is 0.
2. Counter monotonicity: within one process generation the cumulative success
   counter never decreases, and only one generation is present.
3. Request conservation: |Nc - Ns| / Nc <= epsilon, where Nc is the client's
   completed-request count and Ns the generation-aware server count.
4. Telemetry completeness: every required field has a sample in every interval
   of the measurement window.

Verdicts: INVALID if check 1, 2 or 3 fails; SUSPECT if only check 4 fails;
NOT_EVALUABLE if no check fails but at least one lacks its evidence; VALID if
all four pass. Missing evidence never becomes a pass. Every verdict except VALID
withholds the performance summary; a SUSPECT summary is shown only when the
caller accepts it explicitly, and the acceptance is recorded.

The checker reads a normalised evidence bundle (see ``Evidence``). Adapters turn
recorded runs into bundles: ``bundle_from_attempt`` reads a run made with
fail_closed_run.py; ``bundle_from_aiperf`` reads the files AIPerf 0.11.0 itself
writes (the paper's archived runs), with restart evidence passed in explicitly. Nothing here sets epsilon, the required fields or the
telemetry interval: the caller passes them, and ``tolerance`` only reports the
mismatches observed on clean runs.

Usage:
    o4_validity.py check BUNDLE.json --epsilon E --interval S --fields F [F ...]
        [--accept-suspect] [--out VERDICT.json]
    o4_validity.py bundle RUN_DIR --out BUNDLE.json
    o4_validity.py bundle-aiperf RUN_DIR --out BUNDLE.json
        [--restart-before N --restart-after N --restart-source TEXT] [--events FILE]
        [--telemetry-file gpu_telemetry_export.jsonl|gpu_telemetry.jsonl]
    o4_validity.py tolerance BUNDLE.json [BUNDLE.json ...]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Sequence

CHECK_PASS = "PASS"  # nosec B105 - a check status, not a password
CHECK_FAIL = "FAIL"
NOT_EVALUABLE = "NOT_EVALUABLE"

VALID = "VALID"
INVALID = "INVALID"
SUSPECT = "SUSPECT"

BOUNDARY_PROCESS_START = "process_start"
BOUNDARY_DECREASE = "decrease"
BOUNDARY_MODES = (BOUNDARY_PROCESS_START, BOUNDARY_DECREASE)

SUCCESS_NAMES = ("vllm:request_success_total", "vllm:request_success")
START_NAME = "process_start_time_seconds"
VLLM = "vllm"
RESTART_ACTIONS = ("die", "restart", "kill", "oom")
RECORDS_FILE = "profile_export.jsonl"


class EvidenceError(Exception):
    """The evidence bundle or a run directory cannot be read."""


@dataclass
class Evidence:
    """One run's evidence, normalised. ``None`` means not recorded.

    Attributes:
        run_id: Identifier of the run (folder name or MLflow ID).
        restart_before: vllm RestartCount before the run.
        restart_after: vllm RestartCount after the run.
        container_events: vllm container events in the run, or None if not captured.
        scrapes: Server scrapes: ``{"t", "process_start", "success"}``; success is
            the summed cumulative success counter, process_start may be None.
        client_completed: Completed requests recorded by the client.
        window: Measurement interval [start, end] in epoch seconds.
        telemetry: Samples ``{"t", "present": [field, ...]}``.
        summary: The run's performance summary, shown only on VALID.
        boundary: How generations are delimited: by process start time, or, only
            when the caller says so, by an observed counter decrease.
        sources: Where each part of the bundle came from (files, flags, reasons).
    """

    run_id: str
    restart_before: Optional[int] = None
    restart_after: Optional[int] = None
    container_events: Optional[list[dict[str, Any]]] = None
    scrapes: Optional[list[dict[str, Any]]] = None
    client_completed: Optional[int] = None
    window: Optional[tuple[float, float]] = None
    telemetry: Optional[list[dict[str, Any]]] = None
    summary: Optional[dict[str, Any]] = None
    boundary: str = BOUNDARY_PROCESS_START
    sources: Optional[dict[str, Any]] = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Evidence":
        """Build from a bundle dictionary.

        Raises:
            EvidenceError: if a required key is missing or a value has the wrong type.
        """
        if "run_id" not in data:
            raise EvidenceError("bundle has no run_id")
        known = {f for f in cls.__dataclass_fields__}
        unknown = set(data) - known
        if unknown:
            raise EvidenceError(f"unknown bundle keys: {sorted(unknown)}")
        window = data.get("window")
        if window is not None:
            if len(window) != 2 or not window[0] < window[1]:
                raise EvidenceError(f"window must be [start, end] with start < end: {window}")
            data = {**data, "window": (float(window[0]), float(window[1]))}
        boundary = data.get("boundary", BOUNDARY_PROCESS_START)
        if boundary not in BOUNDARY_MODES:
            raise EvidenceError(f"boundary must be one of {BOUNDARY_MODES}: {boundary!r}")
        return cls(**data)


@dataclass
class CheckResult:
    """One invariant's outcome and the evidence it rests on."""

    name: str
    status: str
    detail: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)


# ── Invariants ────────────────────────────────────────────────────────────────

def check_process(ev: Evidence) -> CheckResult:
    """Invariant 1: R = RestartCount after - before must be 0.

    Container events corroborate R; a contradiction is recorded, not resolved,
    because the paper defines the invariant on R alone (a restart-disabled
    crash leaves R = 0 and is caught by request conservation instead).
    """
    result = CheckResult("process_continuity", NOT_EVALUABLE)
    if ev.restart_before is None or ev.restart_after is None:
        result.reasons.append("RestartCount before or after the run not recorded")
        return result
    r = ev.restart_after - ev.restart_before
    result.detail["restart_count"] = [ev.restart_before, ev.restart_after]
    result.detail["R"] = r
    if r < 0:
        result.reasons.append(f"RestartCount decreased ({r}): the container was replaced")
        return result
    if ev.container_events is None:
        result.detail["events"] = "not captured"
    else:
        died = [e for e in ev.container_events
                if e.get("container") == VLLM and e.get("action") in RESTART_ACTIONS]
        result.detail["vllm_stop_events"] = len(died)
        consistent = (r == 0) == (len(died) == 0)
        result.detail["events"] = "consistent" if consistent else "contradicts R"
    result.status = CHECK_PASS if r == 0 else CHECK_FAIL
    if r:
        result.reasons.append(f"vllm restarted {r} time(s) during the run")
    return result


def generations(ev: Evidence) -> tuple[Optional[list[list[dict[str, Any]]]], list[str]]:
    """Split scrapes into process generations.

    Returns:
        The generations, each a list of scrapes with a success value, or None
        with the reasons when they cannot be delimited from the evidence.
    """
    reasons: list[str] = []
    if not ev.scrapes:
        return None, ["no server scrapes recorded"]
    usable = sorted((s for s in ev.scrapes if s.get("success") is not None),
                    key=lambda s: s["t"])
    if not usable:
        return None, ["no scrape has a success counter value"]
    gens: list[list[dict[str, Any]]] = [[usable[0]]]
    if ev.boundary == BOUNDARY_PROCESS_START:
        if any(s.get("process_start") is None for s in usable):
            return None, ["a scrape has no process start time: generations cannot be "
                          "delimited (pass boundary=decrease only if that is the intent)"]
        for prev, cur in zip(usable, usable[1:]):
            if cur["process_start"] != prev["process_start"]:
                gens.append([cur])
            else:
                gens[-1].append(cur)
    else:
        for prev, cur in zip(usable, usable[1:]):
            if cur["success"] < prev["success"]:
                gens.append([cur])
            else:
                gens[-1].append(cur)
    return gens, reasons


def check_counter(ev: Evidence) -> tuple[CheckResult, Optional[list[list[dict[str, Any]]]]]:
    """Invariant 2: no decrease within a generation, and one generation only."""
    result = CheckResult("counter_monotonicity", NOT_EVALUABLE)
    gens, reasons = generations(ev)
    result.detail["boundary"] = ev.boundary
    if gens is None:
        result.reasons.extend(reasons)
        return result, None
    decreases = sum(1 for g in gens for a, b in zip(g, g[1:]) if b["success"] < a["success"])
    times = sorted(s["t"] for s in ev.scrapes or [])
    gaps = [b - a for a, b in zip(times, times[1:])]
    result.detail.update(generations=len(gens), within_generation_decreases=decreases,
                         max_scrape_gap_s=round(max(gaps), 3) if gaps else None)
    if ev.boundary == BOUNDARY_DECREASE:
        result.reasons.append("generations inferred from counter decreases, not from "
                              "process start times")
    if decreases:
        result.reasons.append(f"{decreases} decrease(s) within a generation")
    if len(gens) > 1:
        result.reasons.append(f"{len(gens)} process generations in the run")
    result.status = CHECK_FAIL if decreases or len(gens) > 1 else CHECK_PASS
    return result, gens


def server_completed(gens: list[list[dict[str, Any]]]) -> float:
    """Generation-aware server count Ns.

    The first generation counts from its first scrape in the window (it may
    hold requests from before the run); every later generation started from
    zero, so its last observed value is used. A lower bound: work after a
    generation's last scrape is not seen.
    """
    first = gens[0][-1]["success"] - gens[0][0]["success"]
    return first + sum(g[-1]["success"] for g in gens[1:])


def check_request(ev: Evidence, gens: Optional[list[list[dict[str, Any]]]],
                  epsilon: float) -> CheckResult:
    """Invariant 3: |Nc - Ns| / Nc <= epsilon."""
    result = CheckResult("request_conservation", NOT_EVALUABLE, {"epsilon": epsilon})
    if ev.client_completed is None:
        result.reasons.append("client completed-request count not recorded")
    elif ev.client_completed <= 0:
        result.reasons.append(f"client completed {ev.client_completed} requests")
    if gens is None:
        result.reasons.append("server count not computable: generations unknown")
    if result.reasons:
        return result
    nc = ev.client_completed
    ns = server_completed(gens)
    mismatch = (ns - nc) / nc
    result.detail.update(client_completed=nc, server_completed=ns,
                         mismatch=mismatch, mismatch_pct=round(100 * mismatch, 3))
    result.status = CHECK_PASS if abs(mismatch) <= epsilon else CHECK_FAIL
    if result.status == CHECK_FAIL:
        result.reasons.append(f"mismatch {100 * mismatch:+.3f}% exceeds epsilon "
                              f"{100 * epsilon:.3f}%")
    return result


def check_telemetry(ev: Evidence, fields: Sequence[str], interval: float) -> CheckResult:
    """Invariant 4: each required field has a sample in every full interval of the window.

    The window is cut into whole intervals from its start. A trailing part shorter
    than one interval is not required to hold a sample: a collector sampling once per
    interval cannot be expected to land one there (paper: "a sample in every scrape
    interval"). Its length is reported. A window shorter than one interval has no
    full interval, so the check is NOT_EVALUABLE.
    """
    result = CheckResult("telemetry_completeness", NOT_EVALUABLE,
                         {"interval_s": interval, "required_fields": list(fields)})
    if not fields:
        result.reasons.append("no required fields given")
    if ev.window is None:
        result.reasons.append("measurement window not recorded")
    if ev.telemetry is None:
        result.reasons.append("telemetry samples not recorded")
    if result.reasons:
        return result
    start, end = ev.window
    # The small tolerance keeps an exact multiple (e.g. 100 s / 5 s) from losing
    # its last interval to floating-point error.
    buckets = math.floor((end - start) / interval + 1e-9)
    tail = (end - start) - buckets * interval
    result.detail["partial_tail_s"] = round(max(tail, 0.0), 3)
    if buckets == 0:
        result.reasons.append(f"window ({end - start:.3f} s) is shorter than one interval")
        return result
    covered: dict[str, set[int]] = {f: set() for f in fields}
    for sample in ev.telemetry:
        if not start <= sample["t"] <= end:
            continue
        index = int((sample["t"] - start) // interval)
        if index >= buckets:
            continue            # in the partial tail, which is not required
        for name in sample.get("present", []):
            if name in covered:
                covered[name].add(index)
    missing = {f: buckets - len(b) for f, b in covered.items() if len(b) < buckets}
    result.detail.update(intervals=buckets, intervals_missing_by_field=missing,
                         complete_fields=f"{len(fields) - len(missing)} of {len(fields)}")
    result.status = CHECK_FAIL if missing else CHECK_PASS
    if missing:
        result.reasons.append(f"{len(missing)} field(s) missing in some intervals")
    return result


# ── Verdict and fail-closed report ───────────────────────────────────────────

def verdict(checks: Sequence[CheckResult]) -> str:
    """Combine the four results; missing evidence never yields VALID."""
    by_name = {c.name: c.status for c in checks}
    if CHECK_FAIL in (by_name["process_continuity"], by_name["counter_monotonicity"],
                by_name["request_conservation"]):
        return INVALID
    if by_name["telemetry_completeness"] == CHECK_FAIL:
        return SUSPECT
    if NOT_EVALUABLE in by_name.values():
        return NOT_EVALUABLE
    return VALID


def evaluate(ev: Evidence, epsilon: float, fields: Sequence[str], interval: float,
             accept_suspect: bool = False) -> dict[str, Any]:
    """Run the four checks and build the report, withholding the summary unless VALID.

    Raises:
        ValueError: if epsilon or interval is not a finite non-negative/positive number.
    """
    if not (math.isfinite(epsilon) and epsilon >= 0):
        raise ValueError(f"epsilon must be finite and >= 0: {epsilon}")
    if not (math.isfinite(interval) and interval > 0):
        raise ValueError(f"interval must be finite and > 0: {interval}")
    counter, gens = check_counter(ev)
    checks = [check_process(ev), counter, check_request(ev, gens, epsilon),
              check_telemetry(ev, fields, interval)]
    result = verdict(checks)
    shown = result == VALID or (result == SUSPECT and accept_suspect)
    report: dict[str, Any] = {
        "run_id": ev.run_id,
        "verdict": result,
        "checks": [c.__dict__ for c in checks],
        "summary_withheld": not shown,
        "summary": ev.summary if shown else None,
    }
    if result == SUSPECT:
        report["suspect_accepted"] = accept_suspect
    if not shown:
        report["withheld_reason"] = (
            f"verdict {result}: this run does not summarise one continuous, fully "
            "observed execution" if result != SUSPECT else
            "verdict SUSPECT and not explicitly accepted")
    return report


def tolerance(bundles: Sequence[Evidence]) -> dict[str, Any]:
    """Report client/server mismatches of runs, to derive epsilon from clean controls.

    It reports; it does not choose epsilon.
    """
    rows = []
    for ev in bundles:
        counter, gens = check_counter(ev)
        row: dict[str, Any] = {"run_id": ev.run_id, "generations": counter.detail.get("generations")}
        if gens is None or not ev.client_completed:
            row["mismatch"] = None
            row["reason"] = "; ".join(counter.reasons) or "client count missing"
        else:
            ns = server_completed(gens)
            row.update(client_completed=ev.client_completed, server_completed=ns,
                       mismatch=(ns - ev.client_completed) / ev.client_completed)
        rows.append(row)
    values = [abs(r["mismatch"]) for r in rows if r["mismatch"] is not None]
    return {"runs": rows, "evaluable": len(values),
            "max_abs_mismatch": max(values) if values else None}


# ── Adapter: a run made with fail_closed_run.py ──────────────────────────────

def parse_prom_lines(lines: Sequence[str], names: Sequence[str]) -> Optional[float]:
    """Sum the values of the named series over all label sets, or None if absent."""
    total, seen = 0.0, False
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Exposition format: name[{labels}] value [timestamp]; labels may hold spaces.
        if "{" in line:
            name, rest = line.split("{", 1)[0], line.rsplit("}", 1)[1]
        else:
            name, _, rest = line.partition(" ")
        if name.strip() not in names:
            continue
        total += float(rest.split()[0])
        seen = True
    return total if seen else None


def client_records(path: Path) -> tuple[int, tuple[float, float]]:
    """Completed requests and the request window from AIPerf's profile_export.jsonl.

    Completed = profiling-phase records with no error that were not cancelled,
    as in recover_aggregates.py.

    Raises:
        EvidenceError: if the file is missing, malformed or has no completed request.
    """
    if not path.is_file():
        raise EvidenceError(f"{path} not found")
    completed, starts, ends = 0, [], []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError as exc:
            raise EvidenceError(f"{path}:{number} is not JSON") from exc
        meta = record.get("metadata") or {}
        if meta.get("benchmark_phase", "profiling") != "profiling":
            continue
        if any(src.get("error") is not None for src in (record, meta)):
            continue
        if meta.get("was_cancelled") is True:
            continue
        completed += 1
        if "request_start_ns" in meta and "request_end_ns" in meta:
            starts.append(meta["request_start_ns"] / 1e9)
            ends.append(meta["request_end_ns"] / 1e9)
    if not completed or not starts:
        raise EvidenceError(f"{path}: no completed request with timestamps")
    return completed, (min(starts), max(ends))


def bundle_from_attempt(run_dir: Path) -> dict[str, Any]:
    """Build an evidence bundle from a fail_closed_run.py run directory.

    Reads fail_closed_metadata.json, docker_events.jsonl,
    gpu_telemetry_fields.jsonl and profile_export.jsonl. A missing source
    leaves its bundle key None; it is never filled with a default.

    Raises:
        EvidenceError: if the metadata file is missing or unreadable.
    """
    meta_path = run_dir / "fail_closed_metadata.json"
    if not meta_path.is_file():
        raise EvidenceError(f"{meta_path} not found: not a fail_closed_run.py run")
    meta = json.loads(meta_path.read_text())
    before = (meta.get("preflight_vllm_state") or {}).get("restart_count")
    after = (meta.get("vllm_after_run") or {}).get("restart_count")
    bundle: dict[str, Any] = {"run_id": run_dir.name, "restart_before": before,
                              "restart_after": after}

    events_path = run_dir / "docker_events.jsonl"
    if events_path.is_file():
        import fail_closed_faults as fc  # local: keep the checker importable alone
        bundle["container_events"] = fc.parse_events(events_path.read_text())

    try:
        completed, window = client_records(run_dir / RECORDS_FILE)
        bundle["client_completed"], bundle["window"] = completed, list(window)
    except EvidenceError:
        pass

    fields_path = run_dir / "gpu_telemetry_fields.jsonl"
    if fields_path.is_file():
        scrapes, samples = [], []
        for line in fields_path.read_text().splitlines():
            if not line.strip():
                continue
            sample = json.loads(line)
            samples.append({"t": sample["timestamp"],
                            "present": sorted((sample.get("values") or {}).keys())})
            server = sample.get("server") or {}
            if "error" in server:
                continue
            scrapes.append({
                "t": server.get("started_at", sample["timestamp"]),
                "success": parse_prom_lines(server.get("success", []), SUCCESS_NAMES),
                "process_start": parse_prom_lines(server.get("start", []), (START_NAME,)),
            })
        bundle["telemetry"] = samples
        bundle["scrapes"] = scrapes
    return bundle


# ── Adapter: files AIPerf 0.11.0 writes (the paper's archived runs) ────────────
# Formats read from the aiperf 0.11.0 wheel:
# - server_metrics_export.jsonl: one line per non-duplicate scrape,
#   {"endpoint_url", "timestamp_ns", "metrics": {family: [{"labels", "value"}]}}
#   (server_metrics/jsonl_writer.py, SlimRecord). Scrapes identical to the previous
#   one are not written, so a time gap between lines is not by itself a lost scrape.
# - gpu_telemetry_export.jsonl: one line per sample, {"timestamp_ns", "telemetry_data":
#   {field: value}}, with missing fields omitted (exclude_none=True).
# The success counter's family name depends on the prometheus_client parser and the
# exporter's TYPE line, so both spellings are accepted, never both at once.

AIPERF_SERVER_FILE = "server_metrics_export.jsonl"
AIPERF_GPU_FILE = "gpu_telemetry_export.jsonl"
# The harness's own collector (gpu_scrape_thread in aiperf_trace_replay.py): one JSON object per
# sample, {"timestamp": <epoch s>, "<query>": <value>, ...}; a query with no value is omitted.
HARNESS_GPU_FILE = "gpu_telemetry.jsonl"
TELEMETRY_FILES = (AIPERF_GPU_FILE, HARNESS_GPU_FILE)
SUCCESS_FAMILIES = ("vllm:request_success", "vllm:request_success_total")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """All JSON lines of a file.

    Raises:
        EvidenceError: if a line is not JSON.
    """
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError as exc:
                raise EvidenceError(f"{path}:{number} is not JSON") from exc
    return rows


def family_total(metrics: dict[str, Any], names: Sequence[str]) -> Optional[float]:
    """Sum of a family's sample values over its label sets; None if absent.

    Raises:
        EvidenceError: if more than one of the names is present (ambiguous).
    """
    found = [n for n in names if n in metrics]
    if len(found) > 1:
        raise EvidenceError(f"ambiguous counter: both {found} present")
    if not found:
        return None
    values = [s.get("value") for s in metrics[found[0]]]
    if not values or any(v is None for v in values):
        return None
    return float(sum(values))


def aiperf_scrapes(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Server scrapes from AIPerf's server_metrics_export.jsonl, and their provenance.

    The scrapes keep the file's line order. AIPerf 0.11.0 writes overlapping scrapes, and
    a line's ``timestamp_ns`` (its first-byte time) can be earlier than the previous
    line's: in the paper archive up to 2.08 s, with the success counter still rising in
    file order (in timestamp order the clean runs show 110-122 false decreases). Each
    scrape's time is therefore the running maximum of ``timestamp_ns`` in file order,
    and the provenance records how many lines that moved and by how much.
    """
    rows = read_jsonl(path)
    scrapes = []
    endpoints = set()
    latest = None
    behind, max_behind_ns = 0, 0
    for row in rows:
        stamp = row["timestamp_ns"]
        if latest is not None and stamp < latest:
            behind += 1
            max_behind_ns = max(max_behind_ns, latest - stamp)
        latest = stamp if latest is None else max(latest, stamp)
        metrics = row.get("metrics") or {}
        success = family_total(metrics, SUCCESS_FAMILIES)
        if success is None:
            continue
        endpoints.add(row.get("endpoint_url"))
        scrapes.append({"t": latest / 1e9, "success": success,
                        "process_start": family_total(metrics, (START_NAME,))})
    with_start = sum(1 for s in scrapes if s["process_start"] is not None)
    return scrapes, {"file": path.name, "lines": len(rows), "scrapes_with_success": len(scrapes),
                     "scrapes_with_process_start": with_start,
                     "endpoints": sorted(e for e in endpoints if e),
                     "time_basis": "running maximum of timestamp_ns in file order",
                     "lines_behind_running_max": behind,
                     "max_behind_s": round(max_behind_ns / 1e9, 3)}


def bundle_from_aiperf(run_dir: Path, restart_before: Optional[int] = None,
                       restart_after: Optional[int] = None,
                       restart_source: Optional[str] = None,
                       events_path: Optional[Path] = None,
                       telemetry_file: str = AIPERF_GPU_FILE) -> dict[str, Any]:
    """Build an evidence bundle from the files AIPerf 0.11.0 wrote for one run.

    ``telemetry_file`` selects the telemetry source: AIPerf's GPU export (default) or
    the harness collector's ``gpu_telemetry.jsonl``, where a field is present in a
    sample when it has a non-null value.

    AIPerf records no restart evidence, so RestartCount values and container events
    are passed in by the caller, with where they were read from. Without them the
    process check is NOT_EVALUABLE. Generations are split on
    process_start_time_seconds when every scrape has it, otherwise on counter
    decreases, and the bundle records which and why.

    Raises:
        EvidenceError: if a value is given without its source, or a file is malformed.
    """
    if (restart_before is None) != (restart_after is None):
        raise EvidenceError("give both --restart-before and --restart-after, or neither")
    if restart_before is not None and not restart_source:
        raise EvidenceError("RestartCount values need --restart-source (where they were read)")
    sources: dict[str, Any] = {"adapter": "aiperf-0.11.0"}
    bundle: dict[str, Any] = {"run_id": run_dir.name, "restart_before": restart_before,
                              "restart_after": restart_after, "sources": sources}
    sources["restart_count"] = restart_source or "not given"

    if events_path is not None:
        import fail_closed_faults as fc  # local: keep the checker importable alone
        bundle["container_events"] = fc.parse_events(events_path.read_text())
        sources["container_events"] = str(events_path)
    else:
        sources["container_events"] = "not given"

    try:
        completed, window = client_records(run_dir / RECORDS_FILE)
        bundle["client_completed"], bundle["window"] = completed, list(window)
        sources["client"] = RECORDS_FILE
    except EvidenceError as exc:
        sources["client"] = f"missing: {exc}"

    server_path = run_dir / AIPERF_SERVER_FILE
    if server_path.is_file():
        scrapes, provenance = aiperf_scrapes(server_path)
        bundle["scrapes"] = scrapes
        if scrapes and provenance["scrapes_with_process_start"] == len(scrapes):
            bundle["boundary"] = BOUNDARY_PROCESS_START
        else:
            bundle["boundary"] = BOUNDARY_DECREASE
            provenance["boundary_reason"] = (
                f"{AIPERF_SERVER_FILE}: process_start_time_seconds in "
                f"{provenance['scrapes_with_process_start']} of {len(scrapes)} scrapes")
        sources["server"] = provenance
    else:
        sources["server"] = f"missing: {AIPERF_SERVER_FILE}"

    for name in ("profile_export_aiperf.json", "profile_export_recovered.json"):
        if (run_dir / name).is_file():
            bundle["summary"] = json.loads((run_dir / name).read_text())
            sources["summary"] = name
            break
    else:
        sources["summary"] = "missing"

    if telemetry_file not in TELEMETRY_FILES:
        raise EvidenceError(f"unknown telemetry file {telemetry_file!r}; one of {TELEMETRY_FILES}")
    gpu_path = run_dir / telemetry_file
    if not gpu_path.is_file():
        sources["telemetry"] = f"missing: {telemetry_file}"
    elif telemetry_file == AIPERF_GPU_FILE:
        bundle["telemetry"] = [{"t": r["timestamp_ns"] / 1e9,
                                "present": sorted((r.get("telemetry_data") or {}).keys())}
                               for r in read_jsonl(gpu_path)]
        sources["telemetry"] = AIPERF_GPU_FILE
    else:
        samples = []
        for number, row in enumerate(read_jsonl(gpu_path), 1):
            if not isinstance(row.get("timestamp"), (int, float)):
                raise EvidenceError(f"{gpu_path.name}:{number} has no numeric timestamp")
            samples.append({"t": float(row["timestamp"]),
                            "present": sorted(k for k, v in row.items()
                                              if k != "timestamp" and v is not None)})
        bundle["telemetry"] = samples
        sources["telemetry"] = HARNESS_GPU_FILE
    return bundle


# ── CLI ───────────────────────────────────────────────────────────────────────

def load_bundle(path: Path) -> Evidence:
    """Read an evidence bundle file.

    Raises:
        EvidenceError: if it cannot be read or is not a valid bundle.
    """
    try:
        return Evidence.from_dict(json.loads(path.read_text()))
    except (OSError, ValueError) as exc:
        raise EvidenceError(f"{path}: {exc}") from exc


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="verdict for one evidence bundle")
    check.add_argument("bundle", type=Path)
    check.add_argument("--epsilon", type=float, required=True,
                       help="allowed |Nc - Ns| / Nc, as a fraction (0.001 = 0.1%%)")
    check.add_argument("--interval", type=float, required=True,
                       help="telemetry completeness interval in seconds")
    check.add_argument("--fields", nargs="+", required=True, help="required telemetry fields")
    check.add_argument("--accept-suspect", action="store_true")
    check.add_argument("--out", type=Path)
    build = sub.add_parser("bundle", help="evidence bundle from a fail_closed_run.py run")
    build.add_argument("run_dir", type=Path)
    build.add_argument("--out", type=Path, required=True)
    aip = sub.add_parser("bundle-aiperf", help="evidence bundle from AIPerf 0.11.0 run files")
    aip.add_argument("run_dir", type=Path)
    aip.add_argument("--out", type=Path, required=True)
    aip.add_argument("--restart-before", type=int)
    aip.add_argument("--restart-after", type=int)
    aip.add_argument("--restart-source", help="where the RestartCount values were read")
    aip.add_argument("--events", type=Path, help="docker events JSON lines for the run")
    aip.add_argument("--telemetry-file", choices=TELEMETRY_FILES, default=AIPERF_GPU_FILE,
                     help="telemetry source: AIPerf's GPU export or the harness collector")
    tol = sub.add_parser("tolerance", help="client/server mismatches of runs")
    tol.add_argument("bundles", type=Path, nargs="+")
    args = parser.parse_args(argv)

    try:
        if args.command == "check":
            report = evaluate(load_bundle(args.bundle), args.epsilon, args.fields,
                              args.interval, args.accept_suspect)
            text = json.dumps(report, indent=2, default=str)
            if args.out:
                if args.out.exists():
                    raise EvidenceError(f"{args.out} exists; not overwritten")
                args.out.write_text(text + "\n")
            print(text)
            return 0 if report["verdict"] == VALID else 1
        if args.command in ("bundle", "bundle-aiperf"):
            if args.out.exists():
                raise EvidenceError(f"{args.out} exists; not overwritten")
            bundle = (bundle_from_attempt(args.run_dir) if args.command == "bundle" else
                      bundle_from_aiperf(args.run_dir, args.restart_before, args.restart_after,
                                         args.restart_source, args.events,
                                         getattr(args, "telemetry_file", AIPERF_GPU_FILE)))
            args.out.write_text(json.dumps(bundle, indent=2) + "\n")
            return 0
        print(json.dumps(tolerance([load_bundle(p) for p in args.bundles]), indent=2))
        return 0
    except (EvidenceError, ValueError) as exc:
        print(f"o4_validity: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
