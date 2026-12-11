"""Tests for the running-stack guard and STACK_ENV handling in run_experiment.sh.

The script runs for real in a throwaway directory. docker, curl, aiperf,
nvidia-smi and the replay are stubbed, so nothing is started or measured.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent / "run_experiment.sh"

# Answers like docker would for one running vllm container owned by $OWNER.
DOCKER_STUB = r'''#!/bin/sh
echo "docker $*" >> "$CALLS"
case "$*" in
  *com.docker.compose.project*) [ -n "$OWNER" ] || exit 1; echo "$OWNER" ;;
  *docker-compose.demo.yml*config*) echo "name: inferscope-demo" ;;
  *config*) echo "name: monitoring" ;;
  *) echo 0 ;;
esac
'''
# curl answers only if a stack is "up".
CURL_STUB = '#!/bin/sh\n[ "$STACK_IS_UP" = 1 ]\n'
REPLAY_STUB = ('#!/bin/sh\necho replay >> "$CALLS"\n'
               'echo "concurrency ${MAX_CONCURRENCY-default}" >> "$CALLS"\n'
               'mkdir -p "$ARTIFACT_ROOT/$1_run"\nsleep "${REPLAY_SECONDS:-0}"\n')
# Stands in for the sampler: writes $CLOCK_LINES, then waits to be stopped. The
# verdict comes from the real clock_check.py.
CLOCK_STUB = f"""import os, signal, sys
if sys.argv[1] == "--sample":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    open(sys.argv[2], "w").write(os.environ["CLOCK_LINES"])
    signal.pause()
sys.path.insert(0, {str(SCRIPT.parent / "scripts")!r})
import clock_check
sys.exit(clock_check.main())
"""
STACK_UP_STUB = '#!/bin/sh\necho "stack_up STACK_ENV=$STACK_ENV" >> "$CALLS"\n'


def run(tmp_path, owner="monitoring", recorded="dev", stack_env=None,
        up=True, extra=(), scenario="steady", **environ):
    monitoring = tmp_path / "repo" / "monitoring"
    scripts = monitoring / "scripts"
    scripts.mkdir(parents=True)
    # A smoke run writes under /tmp; keep it inside the sandbox.
    (monitoring / "run_experiment.sh").write_text(
        SCRIPT.read_text().replace('"/tmp/', f'"{tmp_path}/'))
    (scripts / "burst_window.csv").write_text("timestamp\n0\n")
    for path, body in ((scripts / "run_local_replay.sh", REPLAY_STUB),
                       (monitoring / "stack_up.sh", STACK_UP_STUB)):
        path.write_text(body)
        path.chmod(0o755)
    if "CLOCK_LINES" in environ:
        (scripts / "clock_check.py").write_text(CLOCK_STUB)
    if recorded is not None:
        (monitoring / "logs").mkdir()
        (monitoring / "logs" / "stack_state.json").write_text(
            json.dumps({"stack_env": recorded}))
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in (("docker", DOCKER_STUB), ("curl", CURL_STUB),
                       ("aiperf", "#!/bin/sh\nexit 0\n"),
                       ("nvidia-smi", "#!/bin/sh\nexit 0\n"),
                       ("pkill", "#!/bin/sh\nexit 0\n")):
        (stubs / name).write_text(body)
        (stubs / name).chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    env = {
        "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
        "CALLS": str(calls),
        "OWNER": owner,
        "STACK_IS_UP": "1" if up else "0",
        "HOME": str(tmp_path),
        **environ,
    }
    if stack_env is not None:
        env["STACK_ENV"] = stack_env
    result = subprocess.run(
        ["bash", str(monitoring / "run_experiment.sh"), scenario, "--no-mlflow",
         *extra],
        env=env, capture_output=True, text=True, timeout=60, check=False)
    return result, calls.read_text().splitlines()


@pytest.mark.parametrize("stack_env, owner", [
    (None, "monitoring"), ("dev", "monitoring"), ("demo", "inferscope-demo")])
def test_the_matching_stack_is_reused(tmp_path, stack_env, owner):
    env = stack_env or "dev"
    result, calls = run(tmp_path, owner=owner, recorded=env, stack_env=stack_env)
    assert result.returncode == 0, result.stderr
    assert (f"stack already up (env: {env}, project: {owner})"
            in result.stdout)
    assert "replay" in calls
    assert not any(c.startswith("stack_up") for c in calls)


@pytest.mark.parametrize("stack_env, owner, expected", [
    ("demo", "monitoring", "inferscope-demo"),
    ("dev", "inferscope-demo", "monitoring"),
])
def test_the_other_environments_stack_is_refused(
        tmp_path, stack_env, owner, expected):
    result, calls = run(tmp_path, owner=owner, recorded=stack_env,
                        stack_env=stack_env)
    assert result.returncode == 1
    assert (f"the running stack is compose project '{owner}', but "
            f"STACK_ENV={stack_env} expects '{expected}'") in result.stderr
    assert f"docker compose -p {owner} down" in result.stderr
    assert "replay" not in calls


def test_a_port_without_a_compose_vllm_container_is_refused(tmp_path):
    result, calls = run(tmp_path, owner="")
    assert result.returncode == 1
    assert "no vllm container from a compose project" in result.stderr
    assert "replay" not in calls


@pytest.mark.parametrize("recorded, shown", [("demo", "demo"), (None, "missing")])
def test_a_state_file_for_another_environment_is_refused(tmp_path, recorded, shown):
    # The right project is up, but MLflow would read stack_env from this file.
    result, calls = run(tmp_path, recorded=recorded)
    assert result.returncode == 1
    assert f"records stack_env='{shown}', but STACK_ENV=dev" in result.stderr
    assert "replay" not in calls


def test_an_unknown_stack_env_stops_before_anything_runs(tmp_path):
    result, calls = run(tmp_path, stack_env="prod")
    assert result.returncode == 1
    assert "STACK_ENV must be dev or demo (got: prod)" in result.stderr
    assert calls == []


@pytest.mark.parametrize("stack_env", ["dev", "demo"])
def test_a_stopped_stack_is_started_for_the_same_environment(tmp_path, stack_env):
    result, calls = run(tmp_path, stack_env=stack_env, up=False)
    assert result.returncode == 0, result.stderr
    assert f"stack_up STACK_ENV={stack_env}" in calls
    assert "replay" in calls


@pytest.mark.parametrize("stack_env, compose", [
    ("dev", "docker compose --profile local down"),
    ("demo", "docker compose -f docker-compose.yml -f docker-compose.demo.yml "
             "--profile local down"),
])
def test_teardown_stops_the_environment_that_ran(tmp_path, stack_env, compose):
    owner = "inferscope-demo" if stack_env == "demo" else "monitoring"
    result, calls = run(tmp_path, owner=owner, recorded=stack_env,
                        stack_env=stack_env, extra=("--teardown",))
    assert result.returncode == 0, result.stderr
    assert compose in calls


@pytest.mark.parametrize("scenario, expected", [("smoke", "20"), ("burst", "64")])
def test_smoke_does_not_pass_max_concurrency_on(tmp_path, scenario, expected):
    result, calls = run(tmp_path, scenario=scenario, MAX_CONCURRENCY="64")
    assert result.returncode == 0, result.stderr
    assert f"concurrency {expected}" in calls


@pytest.mark.parametrize("scenario, expected", [("smoke", "20"), ("burst", "default")])
def test_smoke_does_not_get_the_burst_default(tmp_path, scenario, expected):
    result, calls = run(tmp_path, scenario=scenario)
    assert result.returncode == 0, result.stderr
    assert f"concurrency {expected}" in calls


def clock_lines(*skews):
    return "".join(json.dumps({"monotonic_skew_pct": s, "host_s": 60.0}) + "\n"
                   for s in skews)


@pytest.mark.parametrize("lines, code, result", [
    (clock_lines(0.01, -0.044), 0, "pass"),
    (clock_lines(0.01, 0.6, 0.02), 86, "over limit"),
    ("", 0, "not evaluable"),
    ('{"error": "no Windows host reachable"}\n', 0, "not evaluable"),
])
def test_the_clock_verdict_is_kept_with_the_run(tmp_path, lines, code, result):
    # A replay long enough for the sampler stand-in to have started.
    done, calls = run(tmp_path, CLOCK_LINES=lines, REPLAY_SECONDS="1")
    assert done.returncode == code, done.stderr
    assert "replay" in calls
    run_dir = tmp_path / "repo" / "artifacts" / "steady_run"
    assert (run_dir / "clock_samples.jsonl").read_text() == lines
    assert json.loads((run_dir / "clock_summary.json").read_text())["result"] == result
    assert ("RUN INVALID (exit 86): clock skew" in done.stderr) == (code == 86)
    assert "view results" in done.stdout
    assert not list(run_dir.parent.glob(".clock.*"))


def test_a_run_without_a_sampler_still_finishes(tmp_path):
    done, calls = run(tmp_path)
    assert done.returncode == 0, done.stderr
    assert "replay" in calls
    assert not list((tmp_path / "repo" / "artifacts").glob(".clock.*"))
