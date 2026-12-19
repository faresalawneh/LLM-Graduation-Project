"""Tests for the opt-in fail-closed fields of nvml_exporter (NVML_EXPORTER_EXTRA_FIELDS).

pynvml is mocked; the default field set is covered by test_nvml_exporter.py.
"""
import sys
import types
from unittest import mock

import pytest

from test_nvml_exporter import EXPECTED_METRICS, NVMLError_NotSupported, _make_fake_pynvml

EXTRA_METRICS = [
    "NVML_DEV_PROC_COUNT",
    "NVML_DEV_PROC_FB_USED",
    "NVML_DEV_CLOCK_THROTTLE_REASONS",
]


def _proc(used):
    return types.SimpleNamespace(pid=1, usedGpuMemory=used)


def _load(monkeypatch, setting):
    fake = _make_fake_pynvml()
    fake.nvmlDeviceGetComputeRunningProcesses = mock.Mock(
        return_value=[_proc(3 * 1024**3), _proc(512 * 1024**2)])
    fake.nvmlDeviceGetCurrentClocksThrottleReasons = mock.Mock(return_value=4)
    if setting is None:
        monkeypatch.delenv("NVML_EXPORTER_EXTRA_FIELDS", raising=False)
    else:
        monkeypatch.setenv("NVML_EXPORTER_EXTRA_FIELDS", setting)
    monkeypatch.setitem(sys.modules, "pynvml", fake)
    monkeypatch.delitem(sys.modules, "nvml_exporter", raising=False)
    import nvml_exporter
    return nvml_exporter, fake


@pytest.fixture(autouse=True)
def _forget_module():
    yield
    sys.modules.pop("nvml_exporter", None)


def _by_name(module):
    return {f.name: f for f in module.NVMLCollector().collect()}


@pytest.mark.parametrize("setting", [None, "0"])
def test_the_default_output_is_unchanged(monkeypatch, setting):
    module, fake = _load(monkeypatch, setting)
    assert sorted(_by_name(module)) == sorted(EXPECTED_METRICS)
    fake.nvmlDeviceGetComputeRunningProcesses.assert_not_called()
    fake.nvmlDeviceGetCurrentClocksThrottleReasons.assert_not_called()


def test_the_extra_fields_are_added_when_enabled(monkeypatch):
    module, _ = _load(monkeypatch, "1")
    families = _by_name(module)
    assert sorted(families) == sorted(EXPECTED_METRICS + EXTRA_METRICS)
    value = {name: families[name].samples[0].value for name in EXTRA_METRICS}
    assert value == {
        "NVML_DEV_PROC_COUNT": 2.0,
        "NVML_DEV_PROC_FB_USED": 3584.0,
        "NVML_DEV_CLOCK_THROTTLE_REASONS": 4.0,
    }
    for name in EXTRA_METRICS:
        assert set(families[name].samples[0].labels) == {
            "gpu", "UUID", "modelName", "source", "Hostname"}


def test_unreported_process_memory_is_missing_not_zero(monkeypatch):
    module, fake = _load(monkeypatch, "1")
    fake.nvmlDeviceGetComputeRunningProcesses.return_value = [_proc(None), _proc(1024**2)]
    families = _by_name(module)
    assert families["NVML_DEV_PROC_FB_USED"].samples == []
    assert families["NVML_DEV_PROC_COUNT"].samples[0].value == 2.0


def test_no_compute_process_is_a_real_zero(monkeypatch):
    module, fake = _load(monkeypatch, "1")
    fake.nvmlDeviceGetComputeRunningProcesses.return_value = []
    families = _by_name(module)
    assert families["NVML_DEV_PROC_FB_USED"].samples[0].value == 0.0
    assert families["NVML_DEV_PROC_COUNT"].samples[0].value == 0.0


def test_an_unsupported_extra_field_is_skipped(monkeypatch):
    module, fake = _load(monkeypatch, "1")
    fake.nvmlDeviceGetCurrentClocksThrottleReasons.side_effect = (
        NVMLError_NotSupported("not supported"))
    families = _by_name(module)
    assert families["NVML_DEV_CLOCK_THROTTLE_REASONS"].samples == []
    assert families["DCGM_FI_DEV_GPU_TEMP"].samples


@pytest.mark.parametrize("setting", ["yes", "true", "2", ""])
def test_any_other_setting_stops_the_exporter(monkeypatch, setting):
    with pytest.raises(SystemExit, match="must be 0 or 1"):
        _load(monkeypatch, setting)
