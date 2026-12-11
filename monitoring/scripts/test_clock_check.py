"""Tests for clock_check.py. The Windows host timer is stood in for."""
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import clock_check
from clock_check import Reading

SCRIPT = Path(clock_check.__file__)


class FakeTimer:
    """Gives out prepared readings, or raises a prepared error."""

    def __init__(self, *readings):
        self.readings = list(readings)
        self.closed = False

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def read(self):
        item = self.readings.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeStop:
    """Stops at the n-th wait."""

    def __init__(self, waits):
        self.left = waits

    def wait(self, timeout):
        self.left -= 1
        return self.left <= 0


def reading(host, gain_pct=0.0, round_trip=0.002):
    return Reading(host, host * (1 + gain_pct / 100), round_trip, 1_790_000_000 + host)


def stub_powershell(directory, rate):
    """A powershell.exe whose performance counter runs at rate x monotonic."""
    path = directory / "powershell.exe"
    path.write_text(
        f"#!{sys.executable}\nimport sys, time\n"
        "for _ in sys.stdin:\n"
        f"    print(f'{{time.monotonic() * {rate}:.6f}}', flush=True)\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def no_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(clock_check.shutil, "which", lambda _: None)
    monkeypatch.setattr(clock_check, "POWERSHELL_PATH", tmp_path / "missing.exe")


def test_skew_and_its_error_bound():
    result = clock_check.skew(reading(0), reading(60, gain_pct=0.6, round_trip=0.004))
    assert result.skew_pct == pytest.approx(0.6)
    # Half of both round trips over the window: 3 ms / 60 s.
    assert result.error_pct == pytest.approx(0.005)
    assert result.over_limit


@pytest.mark.parametrize("gain, over", [
    (0.49, False), (-0.49, False), (0.51, True), (-0.51, True)])
def test_the_limit_applies_in_both_directions(gain, over):
    assert clock_check.skew(reading(0), reading(60, gain)).over_limit is over


def test_the_window_keeps_the_error_far_below_the_limit():
    # Both readings with a 10 ms round trip, more than measured on the laptop.
    result = clock_check.skew(
        reading(0, round_trip=0.010), reading(clock_check.WINDOW_S, round_trip=0.010))
    assert result.error_pct < clock_check.MAX_ERROR_PCT < clock_check.LIMIT_PCT


def test_measure_waits_the_window_and_closes_the_timer():
    slept = []
    timer = FakeTimer(reading(0), reading(60, 0.02))
    result = clock_check.measure(timer_factory=timer, sleep=slept.append)
    assert slept == [clock_check.WINDOW_S]
    assert result.skew_pct == pytest.approx(0.02)
    assert timer.closed


def test_a_coarse_measurement_is_not_evaluable():
    timer = FakeTimer(reading(0), reading(60, round_trip=0.2))
    with pytest.raises(clock_check.NotEvaluable, match="measurement error"):
        clock_check.measure(timer_factory=timer, sleep=lambda _: None)


def test_a_host_timer_that_stands_still_is_not_evaluable():
    with pytest.raises(clock_check.NotEvaluable, match="did not advance"):
        clock_check.skew(reading(5), reading(5))


def test_no_windows_host_is_not_evaluable(monkeypatch, tmp_path, capsys):
    no_windows(monkeypatch, tmp_path)
    with pytest.raises(clock_check.NotEvaluable, match="no Windows host"):
        clock_check.measure()
    assert clock_check.main([]) == 2
    assert "not evaluable" in capsys.readouterr().err


@pytest.mark.parametrize("rate, over", [(1.0, False), (0.9, True)])
def test_the_host_timer_protocol(monkeypatch, tmp_path, rate, over):
    stub = stub_powershell(tmp_path, rate)
    monkeypatch.setattr(clock_check.shutil, "which", lambda _: str(stub))
    with clock_check.HostTimer() as timer:
        first = timer.read()
        time.sleep(0.5)
        result = clock_check.skew(first, timer.read())
    assert result.over_limit is over


def test_a_host_timer_that_dies_is_not_evaluable(monkeypatch, tmp_path):
    stub = tmp_path / "powershell.exe"
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)
    monkeypatch.setattr(clock_check.shutil, "which", lambda _: str(stub))
    with clock_check.HostTimer() as timer:
        with pytest.raises(clock_check.NotEvaluable):
            timer.read()


def test_sampling_writes_one_line_per_interval_and_a_last_one(tmp_path):
    out = tmp_path / "s.jsonl"
    timer = FakeTimer(reading(0), reading(60), reading(120), reading(150))
    clock_check.sample(out, FakeStop(3), timer_factory=timer)
    assert [json.loads(line)["host_s"] for line in out.read_text().splitlines()] == [
        60.0, 60.0, 30.0]


def test_a_last_piece_that_is_too_short_is_left_out(tmp_path):
    out = tmp_path / "s.jsonl"
    timer = FakeTimer(reading(0), reading(60), reading(65))
    clock_check.sample(out, FakeStop(2), timer_factory=timer)
    assert len(out.read_text().splitlines()) == 1


def test_a_failure_while_sampling_is_recorded(tmp_path):
    out = tmp_path / "s.jsonl"
    timer = FakeTimer(reading(0), reading(60), clock_check.NotEvaluable("gone"))
    with pytest.raises(clock_check.NotEvaluable):
        clock_check.sample(out, FakeStop(9), timer_factory=timer)
    report = clock_check.summarise(out)
    assert report["result"] == clock_check.NOT_EVALUABLE
    assert report["problem"] == "gone"
    assert report["samples"] == 1


def write(path, skews, error=None):
    lines = [{"monotonic_skew_pct": s, "host_s": 60.0} for s in skews]
    if error:
        lines.append({"error": error})
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return path


@pytest.mark.parametrize("skews, error, result, worst, code", [
    ([0.01, -0.044], None, "pass", 0.044, 0),
    ([0.01, 0.6, 0.0], None, "over limit", 0.6, 3),
    ([-0.6], None, "over limit", 0.6, 3),
    ([0.6], "gone", "over limit", 0.6, 3),
    ([0.01], "gone", "not evaluable", 0.01, 2),
    ([], None, "not evaluable", None, 2),
])
def test_the_summary_verdict(tmp_path, skews, error, result, worst, code):
    path = write(tmp_path / "s.jsonl", skews, error)
    assert clock_check.main(["--summary", str(path)]) == code
    report = json.loads((tmp_path / clock_check.SUMMARY_FILE).read_text())
    assert report["result"] == result
    assert report["clock_skew_max_pct"] == worst


def test_a_missing_samples_file_is_not_evaluable(tmp_path):
    assert clock_check.main(["--summary", str(tmp_path / "none.jsonl")]) == 2


def test_the_sampler_stops_on_sigterm(tmp_path):
    stub_powershell(tmp_path, 1.0)
    out = tmp_path / "s.jsonl"
    process = subprocess.Popen(
        [sys.executable, str(SCRIPT), "--sample", str(out)],
        env={"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"})
    killer = threading.Timer(3, process.terminate)
    killer.start()
    assert process.wait(timeout=30) == 0
    # Shorter than MIN_PIECE_S: nothing to report, and no error either.
    assert out.read_text() == ""
