"""Tests for fail_closed_faults.py. docker is a stand-in; nothing is started."""
import threading

import pytest

import fail_closed_faults as fc
from test_helpers_fake_docker import FakeDocker


@pytest.fixture
def fake():
    return FakeDocker()


@pytest.fixture
def docker(fake):
    return fc.Docker(runner=fake, clock=fake.clock, executable="docker")


def events(fake, docker, since):
    return fc.parse_events(fc.capture_events(docker, since, fake.now).stdout)


def test_state_reads_the_facts_the_protocol_needs(docker):
    state = docker.state("vllm")
    assert state["restart_policy"] == "unless-stopped"
    assert state["restart_count"] == 3
    assert state["paused"] is False and state["status"] == "running"


def test_a_failed_inspect_raises(fake, docker):
    fake.inspect_fails.add("vllm")
    with pytest.raises(fc.DockerError, match="docker inspect vllm failed"):
        docker.state("vllm")


# ── F1 ────────────────────────────────────────────────────────────────────────

def run_f1(fake, docker, policy="unless-stopped"):
    before = docker.state("vllm")
    start = fake.now
    injection = fc.inject_f1(docker)
    after = docker.state("vllm")
    return fc.confirm("f1", policy, injection, events(fake, docker, start), before, after)


def test_a_supervised_kill_is_confirmed_by_die_event_and_restart(fake, docker):
    result = run_f1(fake, docker)
    assert result["status"] == fc.CONFIRMED
    assert result["checks"] == {"die_event_after_attempt": True,
                                "restart_count_increased": True}


def test_host_clock_ahead_of_docker_does_not_hide_a_restart(fake):
    docker = fc.Docker(runner=fake, clock=lambda: fake.clock() + 1.5, executable="docker")
    assert run_f1(fake, docker)["status"] == fc.CONFIRMED


def test_missing_daemon_clock_cannot_confirm_a_kill(fake, docker, monkeypatch):
    monkeypatch.setattr(docker, "daemon_epoch", lambda: None)
    assert run_f1(fake, docker)["status"] == fc.NOT_EVALUABLE


def test_a_kill_that_matches_no_process_is_not_confirmed(fake, docker):
    # The failure case: injection fails, but the metadata must not claim success.
    fake.pkill_matches = False
    fake.worker_dies = False
    result = run_f1(fake, docker)
    assert result["status"] == fc.NOT_CONFIRMED
    assert "die_event_after_attempt failed" in result["reasons"]


def test_a_zero_exit_without_a_restart_is_not_confirmed(fake, docker):
    # pkill reports success, but nothing died: the exit code is not evidence.
    fake.worker_dies = False
    result = run_f1(fake, docker)
    assert result["status"] == fc.NOT_CONFIRMED
    assert result["checks"]["restart_count_increased"] is False


def test_without_events_the_kill_is_not_evaluable(fake, docker):
    before = docker.state("vllm")
    injection = fc.inject_f1(docker)
    result = fc.confirm("f1", "unless-stopped", injection, None, before,
                        docker.state("vllm"))
    assert result["status"] == fc.NOT_EVALUABLE
    assert "die_event_after_attempt unknown" in result["reasons"]


def test_the_restart_disabled_kill_needs_an_exit_and_no_restart(fake, docker):
    fc.set_restart_policy(docker, fc.DISABLED_POLICY)
    result = run_f1(fake, docker, policy=fc.DISABLED_POLICY)
    assert result["status"] == fc.CONFIRMED
    assert result["checks"] == {"die_event_after_attempt": True,
                                "restart_count_unchanged": True,
                                "exited_after_run": True}


def test_a_restart_under_the_disabled_policy_is_not_confirmed(fake, docker):
    # The policy was never actually changed, so the container came back.
    result = run_f1(fake, docker, policy=fc.DISABLED_POLICY)
    assert result["status"] == fc.NOT_CONFIRMED
    assert result["checks"]["restart_count_unchanged"] is False


def test_nothing_attempted_is_reported_as_such(docker):
    result = fc.confirm("f1", "unless-stopped",
                        {"attempted": False, "reason": "run ended before 400 s"},
                        [], docker.state("vllm"), docker.state("vllm"))
    assert result["status"] == fc.NOT_ATTEMPTED
    assert result["reasons"] == ["run ended before 400 s"]


def test_a_clean_run_reports_unplanned_events(fake, docker):
    start = fake.now
    fake._kill_vllm()
    result = fc.confirm("none", "unless-stopped", None, events(fake, docker, start),
                        None, None)
    assert result["status"] == fc.NOT_APPLICABLE
    assert result["observed"]["vllm_die_events"] == 1


def test_an_unknown_fault_raises(docker):
    with pytest.raises(ValueError, match="unknown fault"):
        fc.confirm("f3", "unless-stopped", None, [], None, None)


# ── F2a ───────────────────────────────────────────────────────────────────────

def run_f2a(fake, docker, stop=None):
    start = fake.now
    injection = fc.inject_f2a(docker, 0.01, stop or threading.Event())
    return injection, fc.confirm("f2a", "unless-stopped", injection,
                                 events(fake, docker, start), None, None)


def test_a_pause_and_unpause_is_confirmed(fake, docker):
    injection, result = run_f2a(fake, docker)
    assert result["status"] == fc.CONFIRMED
    assert injection["paused_observed"] is True
    assert injection["unpaused_observed"] is True
    assert fake.containers["nvml-exporter"]["Paused"] is False


def test_a_failed_pause_is_not_confirmed(fake, docker):
    fake.pause_works = False
    injection, result = run_f2a(fake, docker)
    assert result["status"] == fc.NOT_CONFIRMED
    assert result["checks"]["pause_command_ok"] is False
    assert injection["unpause"] is None


def test_an_interrupted_pause_is_unpaused_and_not_confirmed(fake, docker):
    stop = threading.Event()
    stop.set()                      # the run ended while the exporter was paused
    injection, result = run_f2a(fake, docker, stop)
    assert injection["interrupted"] is True
    assert fake.containers["nvml-exporter"]["Paused"] is False
    assert result["status"] == fc.NOT_CONFIRMED
    assert result["checks"]["held_for_planned_time"] is False


def test_the_exporter_is_unpaused_even_if_the_hold_raises(fake, docker):
    class Exploding(threading.Event):
        def wait(self, timeout=None):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        fc.inject_f2a(docker, 60, Exploding())
    assert fake.containers["nvml-exporter"]["Paused"] is False
    assert ["unpause", "nvml-exporter"] in fake.calls


def test_an_exporter_that_stays_paused_is_reported(fake, docker):
    fake.unpause_works = False
    injection, result = run_f2a(fake, docker)
    assert injection["unpaused_observed"] is False
    assert result["status"] == fc.NOT_CONFIRMED
    assert fc.ensure_exporter_running(docker)["paused_after"] is True


def test_ensure_running_leaves_a_running_exporter_alone(fake, docker):
    record = fc.ensure_exporter_running(docker)
    assert record == {"paused_before": False, "unpause": None, "paused_after": False}
    assert not any(call[0] == "unpause" for call in fake.calls)


# ── Restart policy and evidence ───────────────────────────────────────────────

def test_the_restart_policy_is_read_back(fake, docker):
    record = fc.set_restart_policy(docker, "no")
    assert record["observed"] == "no"
    assert ["update", "--restart=no", "vllm"] in fake.calls


def test_a_policy_that_did_not_change_raises(fake, docker):
    fake.update_works = False
    with pytest.raises(fc.DockerError, match="'unless-stopped' after setting 'no'"):
        fc.set_restart_policy(docker, "no")


def test_the_events_command_does_not_match_the_stack_watcher_pattern(docker):
    argv = " ".join(fc.capture_events(docker, 1.0, 2.0).argv)
    assert "docker events --filter container=vllm" not in argv


def test_failed_evidence_commands_are_recorded_not_raised(fake, docker):
    fake.events_fail = True
    fake.logs_fail = True
    assert fc.capture_events(docker, 1.0, 2.0).returncode == 1
    assert not fc.capture_logs(docker, 1.0, 2.0).ok


def test_a_missing_docker_binary_is_recorded(fake):
    def missing(*args, **kwargs):
        raise FileNotFoundError("docker")

    result = fc.Docker(runner=missing, executable="docker").run("ps")
    assert result.returncode is None
    assert result.error.startswith("FileNotFoundError")


def test_a_bad_event_line_raises(docker):
    with pytest.raises(ValueError):
        fc.parse_events("not json\n")
