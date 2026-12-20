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
fail_closed_run.py. Nothing here sets epsilon, the required fields or the
telemetry interval: the caller passes them, and ``tolerance`` only reports the
mismatches observed on clean runs.

Usage:
    o4_validity.py check BUNDLE.json --epsilon E --interval S --fields F [F ...]
        [--accept-suspect] [--out VERDICT.json]
    o4_validity.py bundle RUN_DIR --out BUNDLE.json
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
    """Invariant 4: each required field has a sample in every interval of the window."""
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
    buckets = math.ceil((end - start) / interval)
    covered: dict[str, set[int]] = {f: set() for f in fields}
    for sample in ev.telemetry:
        if not start <= sample["t"] <= end:
            continue
        index = min(int((sample["t"] - start) // interval), buckets - 1)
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
        completed, window = client_records(run_dir / "profile_export.jsonl")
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
        if args.command == "bundle":
            if args.out.exists():
                raise EvidenceError(f"{args.out} exists; not overwritten")
            args.out.write_text(json.dumps(bundle_from_attempt(args.run_dir), indent=2) + "\n")
            return 0
        print(json.dumps(tolerance([load_bundle(p) for p in args.bundles]), indent=2))
        return 0
    except (EvidenceError, ValueError) as exc:
        print(f"o4_validity: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
