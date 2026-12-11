#!/usr/bin/env python3
"""Compare CLOCK_MONOTONIC with the Windows host timer (#52).

AIPerf paces and times requests with CLOCK_MONOTONIC. On the WSL laptop that
clock ran up to 6.46 % fast in some tests (docs/load_test_results.md, Clock
procedure), which changes both the load and the latencies of a run.

The reference is the Windows performance counter, read through one long-lived
PowerShell process. Each reading keeps the fastest of ROUND_TRIPS round trips and
takes the middle of it as the moment the host was read, so a reading is off by at
most half its round trip. The error of a skew is therefore at most
(half of both round trips) / window. With round trips of a few milliseconds, a
60 s window gives about 0.01 %, far below the 0.5 % limit. 60 s is also the
sampling interval during a run. A measurement whose error is over MAX_ERROR_PCT (a
tenth of the limit) is not accepted as a preflight result.

Without a Windows host (native Linux, CI) the skew cannot be evaluated. That is
reported as "not evaluable", never as a pass.

Usage:
    python clock_check.py                     measure once over 60 s
    python clock_check.py --sample OUT.jsonl  sample every 60 s until SIGTERM
    python clock_check.py --summary OUT.jsonl print the verdict, write
                                              clock_summary.json next to it

Exit code: 0 pass, 3 over the limit, 2 not evaluable. --sample exits 0 unless it
could not sample (2).
"""
from __future__ import annotations

import argparse
import json
import os
import select
import shutil
import signal
import subprocess  # nosec B404 - used only with list argv and no shell
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

LIMIT_PCT = 0.5
MAX_ERROR_PCT = LIMIT_PCT / 10
WINDOW_S = 60.0
INTERVAL_S = 60.0
# A shorter last piece of a run is not reported: its error would be larger.
MIN_PIECE_S = 10.0
ROUND_TRIPS = 7
REPLY_TIMEOUT_S = 15.0

SAMPLES_FILE = "clock_samples.jsonl"
SUMMARY_FILE = "clock_summary.json"
PASS, OVER_LIMIT, NOT_EVALUABLE = "pass", "over limit", "not evaluable"
# 1 is left out: Python exits with it on an unexpected error.
EXIT_CODES = {PASS: 0, OVER_LIMIT: 3, NOT_EVALUABLE: 2}

WINDOWS_DIR = Path("/mnt/c")
# Used when the Windows PATH is not appended to the Linux one.
POWERSHELL_PATH = WINDOWS_DIR / "Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
# Answers every line on stdin with the performance counter in seconds.
HOST_LOOP = (
    "while($null -ne [Console]::In.ReadLine()){[Console]::Out.WriteLine("
    "([Diagnostics.Stopwatch]::GetTimestamp()/[Diagnostics.Stopwatch]::Frequency)"
    ".ToString('F6',[Globalization.CultureInfo]::InvariantCulture));"
    "[Console]::Out.Flush()}")


class NotEvaluable(RuntimeError):
    """The skew cannot be measured here, with the reason."""


@dataclass(frozen=True)
class Reading:
    """One comparison point: both clocks at (nearly) the same moment."""

    host_s: float
    monotonic_s: float
    round_trip_s: float
    wall: float


@dataclass(frozen=True)
class Skew:
    """How much CLOCK_MONOTONIC gained on the host between two readings."""

    skew_pct: float
    error_pct: float
    host_s: float

    @property
    def over_limit(self) -> bool:
        return abs(self.skew_pct) > LIMIT_PCT

    def __str__(self) -> str:
        return (f"{self.skew_pct:+.3f}% over {self.host_s:.0f} s "
                f"(error at most {self.error_pct:.3f}%, limit {LIMIT_PCT}%)")


def find_powershell() -> str:
    """Return the path of the Windows PowerShell, or raise NotEvaluable."""
    found = shutil.which("powershell.exe")
    if found:
        return found
    if POWERSHELL_PATH.is_file():
        return str(POWERSHELL_PATH)
    raise NotEvaluable("no Windows host reachable (powershell.exe not found)")


class HostTimer:
    """Reads the Windows performance counter through one PowerShell process."""

    def __init__(self) -> None:
        argv = [find_powershell(), "-NoProfile", "-NonInteractive", "-Command", HOST_LOOP]
        try:
            # Its own session: Ctrl-C must not end it before the last sample.
            self._process = subprocess.Popen(  # nosec B603 - fixed argv, no shell, no user input
                argv, cwd=WINDOWS_DIR if WINDOWS_DIR.is_dir() else None,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, bufsize=0, start_new_session=True)
        except OSError as exc:
            raise NotEvaluable(f"PowerShell did not start: {exc}") from exc
        self._buffer = b""

    def __enter__(self) -> "HostTimer":
        return self

    def __exit__(self, *_: object) -> None:
        self._process.kill()
        self._process.wait()
        for pipe in (self._process.stdin, self._process.stdout):
            if pipe:
                pipe.close()

    def _host_seconds(self) -> float:
        stdin, stdout = self._process.stdin, self._process.stdout
        assert stdin and stdout  # nosec B101 - both are pipes, see __init__
        try:
            stdin.write(b"\n")
            while b"\n" not in self._buffer:
                if not select.select([stdout], [], [], REPLY_TIMEOUT_S)[0]:
                    raise NotEvaluable("the Windows host timer did not answer")
                chunk = os.read(stdout.fileno(), 4096)
                if not chunk:
                    raise NotEvaluable("the Windows host timer stopped")
                self._buffer += chunk
            line, self._buffer = self._buffer.split(b"\n", 1)
            return float(line)
        except (OSError, ValueError) as exc:
            raise NotEvaluable(f"the Windows host timer failed: {exc}") from exc

    def read(self) -> Reading:
        """Return the reading with the fastest round trip."""
        best: Optional[Reading] = None
        for _ in range(ROUND_TRIPS):
            before = time.monotonic()
            host = self._host_seconds()
            after = time.monotonic()
            if best is None or after - before < best.round_trip_s:
                best = Reading(host, (before + after) / 2, after - before, time.time())
            time.sleep(0.05)
        assert best is not None  # nosec B101 - ROUND_TRIPS is at least 1
        return best


def skew(old: Reading, new: Reading) -> Skew:
    """Skew of CLOCK_MONOTONIC against the host between two readings."""
    host = new.host_s - old.host_s
    if host <= 0:
        raise NotEvaluable("the Windows host timer did not advance")
    gained = (new.monotonic_s - old.monotonic_s) / host - 1
    error = (old.round_trip_s + new.round_trip_s) / 2 / host
    return Skew(gained * 100, error * 100, host)


def measure(
    window_s: float = WINDOW_S,
    timer_factory: Callable[[], Any] = HostTimer,
    sleep: Callable[[float], None] = time.sleep,
) -> Skew:
    """Measure the skew once.

    Raises:
        NotEvaluable: If there is no Windows host, or the error is over
            MAX_ERROR_PCT.
    """
    with timer_factory() as timer:
        first = timer.read()
        sleep(window_s)
        result = skew(first, timer.read())
    if result.error_pct > MAX_ERROR_PCT:
        raise NotEvaluable(
            f"measurement error {result.error_pct:.3f}% is over {MAX_ERROR_PCT}%")
    return result


def _utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sample(
    out_path: Path,
    stop: Any,
    interval_s: float = INTERVAL_S,
    timer_factory: Callable[[], Any] = HostTimer,
) -> None:
    """Write one line per interval until stop is set, then a last one.

    If the host timer fails, a line with "error" says so and sampling ends.

    Args:
        out_path: JSONL file to write.
        stop: Event with wait(timeout) -> bool, True once sampling must end.
        interval_s: Seconds between samples.
        timer_factory: Opens the host timer.

    Raises:
        NotEvaluable: After the error line has been written.
    """
    with out_path.open("w", buffering=1) as out:
        try:
            with timer_factory() as timer:
                previous = timer.read()
                stopping = False
                while not stopping:
                    stopping = stop.wait(interval_s)
                    now = timer.read()
                    if now.host_s - previous.host_s < min(MIN_PIECE_S, interval_s):
                        continue
                    piece = skew(previous, now)
                    out.write(json.dumps({
                        "from_utc": _utc(previous.wall), "to_utc": _utc(now.wall),
                        "host_s": round(piece.host_s, 3),
                        "monotonic_skew_pct": round(piece.skew_pct, 4),
                        "error_pct": round(piece.error_pct, 4)}) + "\n")
                    previous = now
        except NotEvaluable as exc:
            out.write(json.dumps({"error": str(exc)}) + "\n")
            raise


def summarise(samples_path: Path) -> dict[str, Any]:
    """Verdict over a run's samples.

    Any sample over the limit decides the run. Otherwise a run without samples, or
    whose sampling broke off, is not evaluable.
    """
    samples: list[dict[str, Any]] = []
    problem: Optional[str] = None
    try:
        for line in samples_path.read_text().splitlines():
            record = json.loads(line)
            if "error" in record:
                problem = str(record["error"])
            else:
                samples.append(record)
    except (OSError, ValueError) as exc:
        problem = f"cannot read {samples_path.name}: {exc}"
    skews = [abs(float(s["monotonic_skew_pct"])) for s in samples]
    worst = max(skews) if skews else None
    over = sum(value > LIMIT_PCT for value in skews)
    if over:
        result = OVER_LIMIT
    elif problem or not samples:
        result = NOT_EVALUABLE
        problem = problem or "no samples"
    else:
        result = PASS
    return {
        "result": result,
        "clock_skew_max_pct": worst,
        "limit_pct": LIMIT_PCT,
        "samples": len(samples),
        "samples_over_limit": over,
        "sampled_s": round(sum(float(s["host_s"]) for s in samples), 1),
        "problem": problem,
    }


class _Stop:
    """Set by SIGTERM; also ends when the process that started us is gone."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._parent = os.getppid()
        signal.signal(signal.SIGTERM, lambda *_: self._event.set())

    def wait(self, timeout: float) -> bool:
        return self._event.wait(timeout) or os.getppid() != self._parent


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="CLOCK_MONOTONIC against the Windows host timer (#52).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sample", type=Path, metavar="OUT")
    mode.add_argument("--summary", type=Path, metavar="SAMPLES")
    args = parser.parse_args(argv)
    try:
        if args.sample:
            sample(args.sample, _Stop())
            return 0
        if args.summary:
            report = summarise(args.summary)
            (args.summary.parent / SUMMARY_FILE).write_text(
                json.dumps(report, indent=2) + "\n")
            worst = report["clock_skew_max_pct"]
            print(f"clock: {report['result']}, max skew "
                  f"{'unavailable' if worst is None else f'{worst:.3f}%'} in "
                  f"{report['samples']} sample(s), limit {LIMIT_PCT}%"
                  + (f" ({report['problem']})" if report["problem"] else ""))
            return EXIT_CODES[report["result"]]
        result = measure()
    except NotEvaluable as exc:
        print(f"clock: {NOT_EVALUABLE}: {exc}", file=sys.stderr)
        return EXIT_CODES[NOT_EVALUABLE]
    print(f"clock: {OVER_LIMIT if result.over_limit else PASS}: {result}")
    return EXIT_CODES[OVER_LIMIT if result.over_limit else PASS]


if __name__ == "__main__":
    raise SystemExit(main())
