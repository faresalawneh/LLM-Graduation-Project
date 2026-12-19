"""Tests for fail_closed_run.py. docker, AIPerf, MLflow and the GPU are stand-ins."""
import json
import shutil
import signal
import subprocess
import time
from pathlib import Path
from unittest import mock

import pytest

import fail_closed_faults as fc
import fail_closed_run as fcr
from test_helpers_fake_docker import FakeDocker

SCRIPTS = Path(__file__).resolve().parent
REFERENCE = SCRIPTS / "testdata" / "steady_2026-07-18_2144"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(fcr, "RUN_DIR_POLL_S", 0.01)
    monkeypatch.delenv("STACK_ENV", raising=False)


class Rig:
    """A host where every outside call is a stand-in."""

    def __init__(self, root: Path):
        self.root = root
        self.fake = FakeDocker()
        self.fake.containers["vllm"]["Env"].append("HF_TOKEN=do-not-record-me")
        self.ready = True
        self.pgrep_rc = 1
        self.smi_rc = 0
        self.rc = 0
        self.outputs = "native"         # native | records | none
        self.make_dir = True
        self.wait_for = None            # docker command to wait for before "finishing"
        self.raise_in_run = None
        self.recorded_env = True        # the replay records what it was given
        self.during_run = None
        self.runs = []
        self.mlflow = mock.Mock(return_value=0)
        logs = root / "monitoring" / "logs"
        logs.mkdir(parents=True)
        (logs / "stack_state.json").write_text(json.dumps(
            {"stack_env": "dev", "override_active": "true"}))
        self.host = fcr.Host(
            docker=fc.Docker(runner=self.fake, clock=self.fake.clock, executable="docker",
                             spawner=self.fake.popen),
            command=self.command, vllm_ready=lambda: self.ready,
            run_experiment=self.run_experiment, log_mlflow=self.mlflow,
            clock=self.fake.clock, sleep=lambda s: None, repo_root=root, python="python3")

    def command(self, argv, timeout=None):
        if argv[0] == "pgrep":
            return subprocess.CompletedProcess(argv, self.pgrep_rc, "", "")
        if argv[0] == "nvidia-smi":
            out = "61, 7012, 2820, 95.5\n" if self.smi_rc == 0 else ""
            return subprocess.CompletedProcess(argv, self.smi_rc, out, "no GPU")
        if argv[0] == "git":
            out = "abc1234\n" if "rev-parse" in argv else ""
            return subprocess.CompletedProcess(argv, 0, out, "")
        raise AssertionError(argv)

    def run_experiment(self, argv, env, log_path):
        self.runs.append((argv, env))
        log_path.write_text("runner output\n")
        if self.make_dir:
            run_dir = self.root / "artifacts" / "burst_2026-12-19_1000"
            run_dir.mkdir(parents=True)
            trace_dir = self.root / "artifacts" / ".trace.x"
            trace_dir.mkdir()
            trace = trace_dir / "burst_window.csv"
            manifest = {"scenario": "burst", "trace_file": str(trace)}
            if self.recorded_env and "GPU_SCRAPE_PROFILE" in env:
                manifest["gpu_scrape_profile"] = env["GPU_SCRAPE_PROFILE"]
            (run_dir / "run_manifest.json").write_text(json.dumps(manifest))
            (trace_dir / "trace_provenance.json").write_text(json.dumps({
                "trace_used": str(trace),
                "max_concurrency": env["MAX_CONCURRENCY"] if self.recorded_env else "256"}))
            if self.outputs in ("native", "records"):
                shutil.copy(REFERENCE / "profile_export.jsonl", run_dir)
            if self.outputs == "native":
                shutil.copy(REFERENCE / "profile_export_aiperf.json", run_dir)
                (run_dir / "profile_export_aiperf.csv").write_text("Metric,avg\n")
        deadline = time.monotonic() + 5
        while self.wait_for and time.monotonic() < deadline:
            if any(call[0] == self.wait_for for call in self.fake.calls):
                break
            time.sleep(0.01)
        if self.during_run:
            self.during_run()
        if self.raise_in_run:
            raise self.raise_in_run
        return self.rc

    @property
    def run_dir(self):
        return self.root / "artifacts" / "burst_2026-12-19_1000"

    def outcome(self):
        [attempt] = (self.root / "artifacts" / "fail_closed" / "C").glob("step*")
        return json.loads((attempt / "outcome.json").read_text())


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def args(**changes):
    values = {"run_timeout": 60, "cohort": "C", "max_concurrency": 20, "mlflow_experiment": "fc-exp",
              "no_mlflow": False}
    values.update(changes)
    return mock.Mock(**values)


def step(fault="none", offset=None, policy="unless-stopped", pause=None, sid="2"):
    return {"id": sid, "fault": fault, "offset_s": offset, "restart_policy": policy,
            "pause_s": pause, "scenario": "burst", "offset_source": "test"}


def run(rig, the_step, **arg_changes):
    return fcr.run_step(the_step, args(**arg_changes), "f" * 64, rig.host)


# ── Normal path ───────────────────────────────────────────────────────────────

def test_a_clean_step_runs_the_normal_burst_and_logs_once(rig):
    assert run(rig, step()) == 0
    [(argv, env)] = rig.runs
    assert argv[-2:] == ["burst", "--no-mlflow"]
    assert argv[1].endswith("run_experiment.sh")
    assert env["MAX_CONCURRENCY"] == "20"
    assert env["GPU_SCRAPE_PROFILE"] == "fail-closed"
    assert env["STACK_ENV"] == "dev"
    rig.mlflow.assert_called_once()
    mlflow_argv = rig.mlflow.call_args.args[0]
    assert mlflow_argv[1].endswith("mlflow_log_run.py")
    assert mlflow_argv[2] == str(rig.run_dir)
    assert "--o4" not in mlflow_argv and "--o2" not in mlflow_argv
    assert mlflow_argv[mlflow_argv.index("--experiment") + 1] == "fc-exp"
    metadata = json.loads((rig.run_dir / "fail_closed_metadata.json").read_text())
    assert metadata["injection_status"] == fc.NOT_APPLICABLE
    assert metadata["aggregates_recovery"]["status"] == "not_needed"
    assert metadata["cleanup_verified"] is True
    assert metadata["gpu_before"]["temperature.gpu"] == "61"
    for name in ("docker_events.jsonl", "vllm_container.log", "fail_closed_runner.log"):
        assert (rig.run_dir / name).exists()
    outcome = rig.outcome()
    assert outcome["step_status"] == "completed"
    assert outcome["mlflow_exit_code"] == 0
    line = (rig.root / "artifacts/fail_closed/C/attempts.jsonl").read_text()
    assert json.loads(line)["step_status"] == "completed"


def test_container_environments_are_not_recorded(rig):
    run(rig, step())
    for path in (rig.root / "artifacts").rglob("*.json"):
        assert "do-not-record-me" not in path.read_text()


def test_no_mlflow_skips_logging(rig):
    assert run(rig, step(), mlflow_experiment=None, no_mlflow=True) == 0
    rig.mlflow.assert_not_called()


def test_gpu_snapshots_record_unavailability(rig):
    rig.smi_rc = 9
    run(rig, step())
    snapshot = rig.outcome()["gpu_before"]
    assert snapshot["status"] == "unavailable"
    assert "temperature.gpu" not in snapshot


# ── F1 ────────────────────────────────────────────────────────────────────────

def test_a_supervised_kill_is_confirmed(rig):
    rig.wait_for = "exec"
    assert run(rig, step("f1", 0.05, sid="1")) == 0
    outcome = rig.outcome()
    assert outcome["injection_status"] == fc.CONFIRMED
    assert outcome["injection"]["kill"]["returncode"] == 0
    assert outcome["injection"]["anchor_dir"] == str(rig.run_dir)


def test_a_failed_kill_is_not_reported_as_a_fault(rig):
    rig.wait_for = "exec"
    rig.fake.pkill_matches = False
    rig.fake.worker_dies = False
    assert run(rig, step("f1", 0.05, sid="1")) == fcr.EXIT_FAILED
    outcome = rig.outcome()
    assert outcome["injection_attempted"] is True
    assert outcome["injection_status"] == fc.NOT_CONFIRMED
    assert outcome["injection"]["kill"]["returncode"] == 1
    assert outcome["step_status"] == "failed"
    metadata = json.loads((rig.run_dir / "fail_closed_metadata.json").read_text())
    assert metadata["injection_status"] == fc.NOT_CONFIRMED
    rig.mlflow.assert_called_once()     # the evidence is still logged, as not confirmed


def test_a_run_that_ends_before_the_offset_is_not_attempted(rig):
    assert run(rig, step("f1", 30, sid="1")) == fcr.EXIT_FAILED
    outcome = rig.outcome()
    assert outcome["injection_attempted"] is False
    assert outcome["injection_status"] == fc.NOT_ATTEMPTED
    assert not any(call[0] == "exec" for call in rig.fake.calls)


def test_restart_disabled_sets_and_restores_the_policy(rig):
    rig.wait_for = "exec"
    assert run(rig, step("f1", 0.05, policy="no", sid="f1-restart-disabled")) == 0
    outcome = rig.outcome()
    assert outcome["restart_policy_observed"] == "no"
    assert outcome["injection_status"] == fc.CONFIRMED
    assert outcome["vllm_after_run"]["status"] == "exited"
    assert outcome["cleanup"]["restart_policy"]["observed"] == "unless-stopped"
    assert outcome["cleanup"]["vllm_ready"] is True
    assert rig.fake.containers["vllm"]["Policy"] == "unless-stopped"
    assert rig.fake.containers["vllm"]["Status"] == "running"
    assert not rig.host.sentinel.exists()


def test_an_unrestored_policy_fails_and_blocks_the_next_step(rig):
    rig.wait_for = "exec"
    original = rig.fake.__call__

    def refuse_restore(argv, **kwargs):
        if argv[1:3] == ["update", "--restart=unless-stopped"]:
            return subprocess.CompletedProcess(argv, 1, "", "denied")
        return original(argv, **kwargs)

    rig.host.docker = fc.Docker(runner=refuse_restore, clock=rig.fake.clock,
                                executable="docker", spawner=rig.fake.popen)
    assert run(rig, step("f1", 0.05, policy="no", sid="f1-restart-disabled")) == 1
    assert rig.outcome()["cleanup"]["verified"] is False
    assert rig.host.sentinel.exists()
    refusals, _ = fcr.preflight(rig.host)
    assert any("restart_pending" in r for r in refusals)


# ── F2a ───────────────────────────────────────────────────────────────────────

def test_an_exporter_pause_is_confirmed_and_undone(rig):
    rig.wait_for = "unpause"
    assert run(rig, step("f2a", 0.05, pause=0.05, sid="6")) == 0
    outcome = rig.outcome()
    assert outcome["injection_status"] == fc.CONFIRMED
    assert rig.fake.containers["nvml-exporter"]["Paused"] is False


def test_a_run_that_ends_during_the_pause_unpauses(rig):
    rig.wait_for = "pause"
    assert run(rig, step("f2a", 0.0, pause=30, sid="6")) == fcr.EXIT_FAILED
    outcome = rig.outcome()
    assert outcome["injection"]["interrupted"] is True
    assert outcome["injection_status"] == fc.NOT_CONFIRMED
    assert rig.fake.containers["nvml-exporter"]["Paused"] is False


def test_an_interrupted_step_unpauses_and_keeps_its_record(rig):
    rig.wait_for = "pause"
    rig.raise_in_run = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(rig, step("f2a", 0.0, pause=30, sid="6"))
    assert rig.fake.containers["nvml-exporter"]["Paused"] is False
    outcome = rig.outcome()
    assert outcome["step_status"] == "interrupted"
    assert outcome["cleanup"]["verified"] is True
    rig.mlflow.assert_not_called()


def test_an_error_during_the_run_is_a_failed_step(rig):
    rig.raise_in_run = OSError("bash not found")
    assert run(rig, step()) == fcr.EXIT_FAILED
    assert "OSError: bash not found" in rig.outcome()["step_reasons"][0]


# ── Outcomes ──────────────────────────────────────────────────────────────────

def test_aiperf_without_a_summary_is_recovered_and_still_a_failure(rig):
    rig.rc = 1
    rig.outputs = "records"
    assert run(rig, step()) == fcr.EXIT_FAILED
    outcome = rig.outcome()
    assert outcome["run_experiment_exit_code"] == 1
    assert outcome["aggregates_recovery"]["status"] == "recovered"
    assert (rig.run_dir / "profile_export_recovered.csv").exists()
    assert not (rig.run_dir / "profile_export_aiperf.json").exists()
    assert "run_experiment.sh exited 1" in outcome["step_reasons"]
    rig.mlflow.assert_called_once()


def test_a_run_without_any_records_fails(rig):
    rig.outputs = "none"
    assert run(rig, step()) == fcr.EXIT_FAILED
    assert rig.outcome()["aggregates_recovery"]["status"] == "failed"


def test_an_invalid_run_keeps_exit_86(rig):
    rig.rc = fcr.INVALID_RUN_EXIT
    assert run(rig, step()) == fcr.INVALID_RUN_EXIT
    assert rig.outcome()["step_status"] == "invalid_run"


def test_no_artifact_directory_is_kept_as_a_failed_attempt(rig):
    rig.make_dir = False
    rig.rc = 2
    assert run(rig, step()) == fcr.EXIT_FAILED
    outcome = rig.outcome()
    assert outcome["run_dir"] is None
    assert outcome["run_experiment_exit_code"] == 2
    rig.mlflow.assert_not_called()


def test_a_failed_mlflow_log_fails_the_step(rig):
    rig.mlflow.return_value = 3
    assert run(rig, step()) == fcr.EXIT_FAILED
    assert "MLflow logging exited 3" in rig.outcome()["step_reasons"]


def test_an_unplanned_crash_in_a_clean_run_fails_it(rig):
    rig.wait_for = "never"
    original = rig.run_experiment

    def crash(argv, env, log_path):
        rig.fake._kill_vllm()
        rig.wait_for = None
        return original(argv, env, log_path)

    rig.host.run_experiment = crash
    assert run(rig, step()) == fcr.EXIT_FAILED
    assert any("unplanned" in r for r in rig.outcome()["step_reasons"])


def test_a_clean_run_without_events_is_not_a_pass(rig):
    rig.fake.stream_fails = True
    rig.fake.events_fail = True
    assert run(rig, step()) == fcr.EXIT_FAILED
    outcome = rig.outcome()
    assert outcome["evidence"]["events_source"] == "unavailable"
    assert any("cannot be ruled out" in r for r in outcome["step_reasons"])


def test_events_are_followed_live(rig):
    rig.wait_for = "exec"
    assert run(rig, step("f1", 0.05, sid="1")) == 0
    outcome = rig.outcome()
    assert outcome["evidence"]["events_source"] == "followed"
    assert outcome["evidence"]["events_stream"]["complete"] is True
    [stream] = rig.fake.streams
    assert "--until" not in stream.args
    assert "event=die" in stream.args and "event=exec_start" not in stream.args
    assert not any(call[0] == "events" for call in rig.fake.calls)


def test_a_follower_that_died_falls_back_to_a_marked_replay(rig):
    rig.fake.stream_dies = True
    assert run(rig, step()) == 0
    evidence = rig.outcome()["evidence"]
    assert evidence["events_stream"]["complete"] is False
    assert evidence["events_source"].startswith("post_run_replay")
    assert (rig.run_dir / "docker_events_replayed.jsonl").exists()


def test_a_restart_missing_from_events_still_fails_a_clean_run(rig):
    # The event buffer can drop a die event; RestartCount does not depend on it.
    def silent_restart():
        rig.fake.containers["vllm"]["RestartCount"] += 1

    rig.during_run = silent_restart
    assert run(rig, step()) == fcr.EXIT_FAILED
    assert any("vllm restarted during a none run" in r
               for r in rig.outcome()["step_reasons"])


def test_a_run_that_ignored_the_settings_fails(rig):
    # The failure case: a run that did not get the experiment's settings.
    rig.recorded_env = False
    assert run(rig, step()) == fcr.EXIT_FAILED
    reasons = rig.outcome()["step_reasons"]
    assert any("gpu_scrape_profile" in r for r in reasons)
    assert any("max_concurrency='256', requested 20" in r for r in reasons)


def test_sigterm_still_cleans_up(rig):
    import signal
    rig.wait_for = "pause"
    rig.during_run = lambda: signal.raise_signal(signal.SIGTERM)
    code = run(rig, step("f2a", 0.0, pause=30, sid="6"))
    assert code == 128 + signal.SIGTERM
    assert rig.fake.containers["nvml-exporter"]["Paused"] is False
    outcome = rig.outcome()
    assert outcome["step_status"] == "interrupted"
    assert outcome["cleanup"]["verified"] is True
    assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL


# ── Preflight ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("setup, reason", [
    (lambda r, mp: mp.setenv("STACK_ENV", "demo"), "dev stack only"),
    (lambda r, mp: r.host.stack_state.write_text(json.dumps(
        {"stack_env": "dev", "override_active": "false"})), "version lock"),
    (lambda r, mp: r.host.stack_state.write_text(json.dumps(
        {"stack_env": "demo", "override_active": "true"})), "not dev"),
    (lambda r, mp: setattr(r, "ready", False), "does not answer"),
    (lambda r, mp: r.fake.containers["nvml-exporter"].update(Paused=True), "paused"),
    (lambda r, mp: r.fake.containers["vllm"].update(Policy="always"), "restart policy"),
    (lambda r, mp: setattr(r, "pgrep_rc", 0), "aiperf processes are running"),
    (lambda r, mp: setattr(r, "pgrep_rc", 2), "cannot check"),
    (lambda r, mp: r.host.sentinel.write_text("{}"), "restore"),
    (lambda r, mp: r.fake.inspect_fails.add("vllm"), "docker inspect vllm"),
])
def test_preflight_refuses(rig, monkeypatch, setup, reason):
    setup(rig, monkeypatch)
    assert run(rig, step("f1", 0.05, sid="1")) == fcr.EXIT_REFUSED
    assert rig.runs == []
    assert not any(call[0] in ("exec", "update", "pause") for call in rig.fake.calls)
    outcome = rig.outcome()
    assert outcome["step_status"] == "refused"
    assert any(reason in r for r in outcome["step_reasons"])


def test_restore_unpauses_a_left_over_pause(rig):
    rig.fake.containers["nvml-exporter"].update(Paused=True)
    assert fcr.main(["restore"], host=rig.host) == 0
    assert rig.fake.containers["nvml-exporter"]["Paused"] is False


# ── Plan and command line ─────────────────────────────────────────────────────

def test_every_plan_step_names_its_source():
    plan, sha = fcr.load_plan()
    assert len(sha) == 64
    assert plan["max_concurrency"]["value"] is None
    assert plan["f2a_pause_s"]["value"] == 60
    ids = [s["id"] for s in plan["steps"]]
    assert ids == ["1", "2", "3", "4", "5", "6", "7", "8", "9", "f1-restart-disabled"]
    for s in plan["steps"]:
        assert s["source"]
    disabled = fcr.resolve_step(plan, "f1-restart-disabled", None)
    assert (disabled["fault"], disabled["offset_s"], disabled["restart_policy"]) == \
        ("f1", 400, "no")


def test_the_f2a_offset_is_never_defaulted():
    plan, _ = fcr.load_plan()
    with pytest.raises(fcr.PlanError, match="team decision"):
        fcr.resolve_step(plan, "6", None)
    chosen = fcr.resolve_step(plan, "6", 400)
    assert chosen["offset_s"] == 400 and chosen["offset_source"] == "--f2a-offset"
    assert chosen["pause_s"] == 60
    with pytest.raises(fcr.PlanError, match="not an F2a step"):
        fcr.resolve_step(plan, "1", 400)
    with pytest.raises(fcr.PlanError, match="no step"):
        fcr.resolve_step(plan, "10", None)


@pytest.mark.parametrize("argv", [
    ["run", "1", "--cohort", "C", "--mlflow-experiment", "x"],
    ["run", "1", "--cohort", "C", "--max-concurrency", "20"],
    ["run", "1", "--max-concurrency", "20", "--no-mlflow"],
    ["run", "1", "--cohort", "C", "--max-concurrency", "0", "--no-mlflow"],
    ["run", "1", "--cohort", "a/b", "--max-concurrency", "20", "--no-mlflow"],
])
def test_required_choices_are_never_defaulted(argv):
    with pytest.raises(SystemExit) as exc:
        fcr.parse_args(argv)
    assert exc.value.code == 2


def test_a_plan_error_refuses_before_touching_anything(rig):
    code = fcr.main(["run", "6", "--cohort", "C", "--max-concurrency", "20",
                     "--no-mlflow"], host=rig.host)
    assert code == fcr.EXIT_REFUSED
    assert rig.runs == [] and rig.fake.calls == []


# ── Default workflows stay as they were ───────────────────────────────────────

@pytest.mark.parametrize("path", [
    "run_experiment.sh", "stack_up.sh", "scripts/run_local_replay.sh",
    "docker-compose.yml", "docker-compose.demo.yml",
])
def test_no_default_workflow_enables_the_experiment(path):
    text = (SCRIPTS.parent / path).read_text()
    assert "GPU_SCRAPE_PROFILE" not in text
    assert "fail_closed" not in text
    assert "NVML_EXPORTER_EXTRA_FIELDS=1" not in text
    assert "pkill -9 -f multiprocessing-fork" not in text


def test_attempts_in_the_same_second_keep_separate_records(rig):
    rig.ready = False
    clock = mock.Mock(return_value=1_800_000_000.0)
    rig.host.clock = clock
    assert run(rig, step()) == fcr.EXIT_REFUSED
    assert run(rig, step()) == fcr.EXIT_REFUSED
    attempts = sorted(p.name for p in (rig.root / "artifacts/fail_closed/C").glob("step*"))
    assert len(attempts) == 2 and attempts[1].endswith("_2")
    lines = (rig.root / "artifacts/fail_closed/C/attempts.jsonl").read_text().splitlines()
    assert len(lines) == 2


@pytest.mark.parametrize("name", ["vllm", "nvml-exporter"])
@pytest.mark.parametrize("project", ["inferscope-demo", None])
def test_stale_dev_state_cannot_authorize_faults_or_restore(rig, name, project):
    rig.fake.containers[name]["Project"] = project
    assert run(rig, step("f1", 0, policy="no")) == fcr.EXIT_REFUSED
    rig.fake.containers["nvml-exporter"]["Paused"] = True
    assert not fcr.restore(rig.host)["verified"]
    assert not rig.runs
    assert not any(c[0] in {"exec", "pause", "update", "start", "unpause"}
                   for c in rig.fake.calls)


def test_demo_experiment_refused_before_any_run(rig):
    assert run(rig, step(), mlflow_experiment="inferscope-gp2-demo") == fcr.EXIT_REFUSED
    assert not rig.runs
    rig.mlflow.assert_not_called()


def test_missing_daemon_time_refuses_before_replay(rig, monkeypatch):
    monkeypatch.setattr(rig.host.docker, "daemon_epoch", lambda: None)
    assert run(rig, step()) == fcr.EXIT_REFUSED
    assert not rig.runs


def test_timeout_stops_replay_before_propagating(tmp_path, monkeypatch):
    child = mock.Mock()
    child.wait.side_effect = [subprocess.TimeoutExpired("bash", 12), -9]
    child.pid = 42
    kill_group = mock.Mock()
    monkeypatch.setattr(fcr.os, "killpg", kill_group, raising=False)
    monkeypatch.setattr(subprocess, "Popen", mock.Mock(return_value=child))
    with pytest.raises(subprocess.TimeoutExpired):
        fcr._run_experiment(["bash"], {"EXPERIMENT_RUN_TIMEOUT_S": "12"}, tmp_path / "run.log")
    assert child.wait.call_args_list[0] == mock.call(timeout=12)
    assert child.wait.call_count == 2
    if fcr.os.name == "posix":
        kill_group.assert_called_once_with(42, signal.SIGKILL)
    else:
        child.kill.assert_called_once()
