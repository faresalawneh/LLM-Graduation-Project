"""Tests for start_run.py. No Docker, GPU or network: subprocess is mocked."""
import hashlib
import json
import logging
import subprocess

import pytest

import clock_check
import start_run

IMAGE = "vllm/vllm-openai:v0.9.2"
DIGEST = "vllm/vllm-openai@" + start_run.EXPECTED_VLLM_DIGEST
REV = start_run.EXPECTED_MODEL_REVISION
BASE_COMMAND = ["--model", "Qwen/Qwen2.5-1.5B-Instruct", "--dtype", "float16"]
LOCK_FLAGS = ["--revision", REV, "--tokenizer-revision", REV]
BASE_ENV = ["NVIDIA_VISIBLE_DEVICES=all", "VLLM_USE_V1=0"]
OVERRIDE_TEXT = b"services: {vllm: {}}\n"
HOST_TOKENIZER = {name: name.encode() for name in start_run.TOKENIZER_FILES}
OVERRIDE_SHA = hashlib.sha256(OVERRIDE_TEXT).hexdigest()
SHA = "b" * 40
SECRET = "s3cr3t-grafana-value"
DEV_LABELS = {start_run.COMPOSE_PROJECT_LABEL: start_run.DEV_PROJECT}


class FakeSystem:
    """Stands in for subprocess.run and records every command."""

    def __init__(self):
        self.calls = []
        self.dirty = False
        self.gpu = True
        self.pulled = True
        self.running = None
        # (name, state, compose project) of every container, for docker ps --all.
        self.containers = []
        self.volumes = [start_run.HF_VOLUME]
        self.digest = DIGEST
        self.base_command = list(BASE_COMMAND)
        self.merged_command = BASE_COMMAND + LOCK_FLAGS
        self.merged_env = BASE_ENV + ["HF_HUB_OFFLINE=1"]
        self.merged_extra = {}
        self.snapshot = True
        self.weights = start_run.EXPECTED_WEIGHTS_SHA256
        self.volume_files = dict(HOST_TOKENIZER)
        self.container_config = {
            "Cmd": BASE_COMMAND + LOCK_FLAGS,
            "Env": BASE_ENV + ["HF_HUB_OFFLINE=1"],
        }
        self.script_exit_codes = []
        self.hook_exit_code = 0
        # What clock_check.measure() returns, or raises.
        self.clock = clock_check.Skew(0.009, 0.004, 60.0)

    def measure_clock(self):
        if isinstance(self.clock, Exception):
            raise self.clock
        return self.clock

    def __call__(self, argv, **kwargs):
        tool = argv[0].rsplit("/", 1)[-1]
        args = argv[1:]
        self.calls.append((tool, args, kwargs))
        code, out, err = 0, "", ""
        if tool == "git":
            if "status" in args:
                out = " M file\n" if self.dirty else ""
            else:
                out = SHA + "\n"
        elif tool == "nvidia-smi":
            if self.gpu:
                out = "Test GPU\n"
            else:
                code, err = 9, "no devices"
        elif tool == "docker" and args[:2] == ["image", "inspect"]:
            if self.pulled:
                out = json.dumps([self.digest])
            else:
                code, err = 1, "Error: No such image: " + IMAGE
        elif tool == "docker" and args[:2] == ["ps", "--all"]:
            out = "".join("|".join(c) + "\n" for c in self.containers)
        elif tool == "docker" and args[0] == "ps":
            out = f"vllm|{self.running}\n" if self.running else ""
        elif tool == "docker" and args[:2] == ["volume", "ls"]:
            out = "\n".join(self.volumes)
        elif tool == "docker" and args[0] == "compose" and "config" in args:
            merged = any(a.endswith(start_run.OVERRIDE_NAME) for a in args)
            vllm = {
                "image": "${VLLM_IMAGE:-x}",
                "command": self.merged_command if merged else self.base_command,
                "environment": self.merged_env if merged else BASE_ENV,
            }
            if merged:
                vllm.update(self.merged_extra)
            out = json.dumps({"services": {"vllm": vllm, "grafana": {"image": "g"}}})
        elif tool == "docker" and args[0] == "inspect":
            # Compose labels every container; a test sets "Labels" to change it.
            out = json.dumps({"Labels": DEV_LABELS, **self.container_config})
        elif tool == "docker" and args[0] in ("run", "exec"):
            if "sha256sum" in args:
                name = args[-1].rsplit("/", 1)[-1]
                if name in start_run.TOKENIZER_FILES:
                    if name in self.volume_files:
                        digest = hashlib.sha256(self.volume_files[name]).hexdigest()
                        out = f"{digest}  {args[-1]}\n"
                    else:
                        code, err = 1, "No such file"
                else:
                    out = f"{self.weights}  {args[-1]}\n"
            elif not self.snapshot:
                code = 1
        elif tool == "python3" and args[:1] == ["-c"]:  # the reader patch probe
            code = self.hook_exit_code
            out = "" if code else "0.11.0 True\n"
        elif tool == "bash" and self.script_exit_codes:
            code = self.script_exit_codes.pop(0)
        elif tool == "pkill":
            code = 1
        return subprocess.CompletedProcess(argv, code, out, err)

    def started(self):
        """Commands that would start, stop or change something."""
        return [
            (tool, args) for tool, args, _ in self.calls
            if tool in ("bash", "pkill")
            or (tool == "docker" and args[0] in ("run", "exec", "pull"))
            or (tool == "docker" and args[0] == "compose" and "config" not in args)
        ]


@pytest.fixture
def system(monkeypatch):
    fake = FakeSystem()
    monkeypatch.setattr(start_run.subprocess, "run", fake)
    monkeypatch.setattr(start_run.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    monkeypatch.setattr(start_run.clock_check, "measure", fake.measure_clock)
    monkeypatch.setattr(start_run.StackInspector, "api_answering", lambda self: False)
    monkeypatch.setattr(start_run.StackInspector, "aiperf_python",
                        lambda self: "/venv/bin/python3")
    for name in ("VLLM_IMAGE", "STACK_ENV", "MAX_CONCURRENCY", "HF_HUB_OFFLINE",
                 "TOKENIZER_REVISION", *start_run.CLIENT_CONFLICT_VARS,
                 start_run.OVERRIDE_ENV_VAR):
        monkeypatch.delenv(name, raising=False)
    return fake


def host_snapshot(repo):
    return repo / "hostcache" / "snapshots" / REV


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(start_run, "HOST_MODEL_CACHE", tmp_path / "hostcache")
    host_snapshot(tmp_path).mkdir(parents=True)
    for name, content in HOST_TOKENIZER.items():
        (host_snapshot(tmp_path) / name).write_bytes(content)
    (tmp_path / "hostcache" / "refs").mkdir()
    (tmp_path / "hostcache" / "refs" / "main").write_text(REV)
    (tmp_path / "monitoring").mkdir()
    (tmp_path / "monitoring" / start_run.OVERRIDE_NAME).write_bytes(OVERRIDE_TEXT)
    hook = tmp_path / start_run.HOOK_RELATIVE
    hook.parent.mkdir(parents=True)
    hook.write_text("# stand-in for the reader patch\n")
    write_env(tmp_path, f"VLLM_IMAGE={IMAGE}\nGRAFANA_ADMIN_PASSWORD={SECRET}\n")
    return tmp_path


def write_env(repo, text):
    (repo / "monitoring" / ".env").write_text(text)


def remove_override(repo):
    (repo / "monitoring" / start_run.OVERRIDE_NAME).unlink()


def make_controller(repo, answer="yes"):
    shell = start_run.Shell()
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return answer

    controller = start_run.RunController(
        shell, start_run.StackInspector(shell, repo), ask=ask)
    return controller, prompts


# --- command line ------------------------------------------------------------

def test_no_action_is_rejected(capsys):
    with pytest.raises(SystemExit) as exc:
        start_run.parse_args([])
    assert exc.value.code == 2


@pytest.mark.parametrize("argv", [["--runs", "2"], ["--dry-run"], ["--no-mlflow"]])
def test_type_is_required_for_run_options(argv, capsys):
    with pytest.raises(SystemExit):
        start_run.parse_args(argv)
    with pytest.raises(SystemExit):
        start_run.parse_args(["--up", *argv])
    assert "require" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["--type", "load"], ["--type"], ["--type", "smoke", "--up"],
    ["--type", "smoke", "--runs", "0"], ["--type", "smoke", "--runs", "x"],
])
def test_invalid_arguments_are_rejected(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        start_run.parse_args(argv)
    assert exc.value.code == 2


def test_runs_defaults_to_one():
    assert start_run.parse_args(["--type", "steady"]).runs == 1


def test_non_dev_stack_env_is_refused(system, monkeypatch):
    monkeypatch.setenv("STACK_ENV", "demo")
    assert start_run.main(["--down"]) == 1
    assert system.calls == []


# --- gate --------------------------------------------------------------------

@pytest.mark.parametrize("answer", ["y", "YES ", "", "YES", "yes ", " yes"])
def test_gate_refuses_anything_but_yes(system, repo, answer):
    controller, prompts = make_controller(repo, answer)
    assert controller.run("steady", 1, True, False) == 1
    assert len(prompts) == 1
    assert not [c for c in system.calls if c[0] == "bash"]


def test_gate_refuses_closed_input(system, repo):
    controller, _ = make_controller(repo)

    def closed(prompt):
        raise EOFError

    controller.ask = closed
    assert controller.confirm() is False


def test_gate_accepts_yes_and_runs_each_time(system, repo):
    controller, _ = make_controller(repo)
    assert controller.run("steady", 3, True, False) == 0
    scripts = [args for tool, args, _ in system.calls if tool == "bash"]
    expected = [str(repo / "monitoring" / "run_experiment.sh"), "steady"]
    assert scripts == [expected] * 3


def test_no_mlflow_is_forwarded(system, repo):
    controller, _ = make_controller(repo)
    controller.run("smoke", 1, False, False)
    scripts = [args for tool, args, _ in system.calls if tool == "bash"]
    assert scripts[0][1:] == ["smoke", "--no-mlflow"]


def test_failed_run_stops_the_rest(system, repo):
    system.script_exit_codes = [0, 5]
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match="run 2 of 3 exited with code 5"):
        controller.run("steady", 3, True, False)
    assert len([c for c in system.calls if c[0] == "bash"]) == 2


UNLOCKED = {"Cmd": BASE_COMMAND, "Env": BASE_ENV}
BLOCKERS = {
    "git tree": ({"dirty": True}, None),
    "GPU": ({"gpu": False}, None),
    "vLLM variable": ({}, f"GRAFANA_ADMIN_PASSWORD={SECRET}\n"),
    "Grafana password": ({}, f"VLLM_IMAGE={IMAGE}\nGRAFANA_ADMIN_PASSWORD=\n"),
    "vLLM image": ({"pulled": False}, None),
    "vLLM digest": ({"digest": "vllm/vllm-openai@sha256:" + "0" * 64}, None),
    "version lock": ({"merged_command": BASE_COMMAND}, None),
    "compose drift": (
        {"base_command": BASE_COMMAND + ["--max-model-len", "2048"]}, None),
    "model snapshot": ({"snapshot": False}, None),
    "model weights": ({"weights": "0" * 64}, None),
    "client tokenizer": (
        {"volume_files": {**HOST_TOKENIZER, "vocab.json": b"other"}}, None),
    "AIPerf patch": ({"hook_exit_code": 78}, None),
    "running stack": ({"running": IMAGE, "container_config": UNLOCKED}, None),
    "old containers": (
        {"containers": [("prometheus", "exited", start_run.DEV_PROJECT)]}, None),
    "clock": ({"clock": clock_check.Skew(0.51, 0.004, 60.0)}, None),
}


@pytest.mark.parametrize("action", ["smoke", "steady", "burst", "up"])
@pytest.mark.parametrize("check", list(BLOCKERS))
def test_each_failed_check_blocks_before_the_gate(
        system, repo, check, action, caplog):
    changes, env = BLOCKERS[check]
    for key, value in changes.items():
        setattr(system, key, value)
    if env is not None:
        write_env(repo, env)
    controller, prompts = make_controller(repo, "yes")
    with pytest.raises(start_run.RunError, match="blocked by preflight.*" + check):
        controller.up() if action == "up" else controller.run(action, 1, True, False)
    assert prompts == []
    assert not [c for c in system.calls if c[0] == "bash"]
    assert SECRET not in caplog.text


def test_blockers_cover_every_preflight_check(system, repo):
    controller, _ = make_controller(repo)
    assert [r.name for r in controller.preflight_checks()] == list(BLOCKERS)


def test_preflight_is_repeated_before_each_later_run(system, repo):
    def ask(prompt):
        return "yes"

    controller, _ = make_controller(repo)
    controller.ask = ask
    real_stream = controller.shell.stream

    def stream_then_dirty(*args, **kwargs):
        code = real_stream(*args, **kwargs)
        system.dirty = True
        return code

    controller.shell.stream = stream_then_dirty
    with pytest.raises(start_run.RunError, match="blocked by preflight: git tree"):
        controller.run("steady", 3, True, False)
    assert len([c for c in system.calls if c[0] == "bash"]) == 1


def test_no_bypass_option_exists(capsys):
    for flag in ("--force", "--yes", "-y", "--skip-preflight", "--no-preflight"):
        with pytest.raises(SystemExit):
            start_run.parse_args(["--type", "smoke", flag])


def test_up_is_gated(system, repo):
    controller, prompts = make_controller(repo, "no")
    assert controller.up() == 1
    assert len(prompts) == 1
    assert not [c for c in system.calls if c[0] == "bash"]


def docker_calls(system, verb):
    return [a for t, a, _ in system.calls if t == "docker" and a[0] == verb]


@pytest.mark.parametrize("check", ["model_snapshot", "model_weights"])
def test_helper_containers_never_pull_and_mount_read_only(system, repo, check):
    controller, _ = make_controller(repo)
    getattr(controller.inspector, check)()
    (args,) = docker_calls(system, "run")
    assert args[args.index("--pull") + 1] == "never"
    assert args[args.index("--network") + 1] == "none"
    assert f"{start_run.HF_VOLUME}:/hf:ro" in args
    assert "--gpus" not in args
    assert start_run.EXPECTED_MODEL_REVISION in args[-1]


@pytest.mark.parametrize("check", ["model_snapshot", "model_weights"])
def test_helper_is_not_run_when_volume_is_missing(system, repo, check):
    system.volumes = []
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match="no volume"):
        getattr(controller.inspector, check)()
    assert system.started() == []


def test_running_container_is_read_with_exec(system, repo):
    system.running = IMAGE
    controller, _ = make_controller(repo)
    controller.inspector.model_weights()
    assert docker_calls(system, "run") == []
    (args,) = docker_calls(system, "exec")
    assert args[-1].startswith("/root/.cache/huggingface/hub/")


def test_weights_report_the_hash_time_and_use_a_long_timeout(system, repo):
    controller, _ = make_controller(repo)
    assert "hashed in " in controller.inspector.model_weights()
    kwargs = [k for t, a, k in system.calls if t == "docker" and a[0] == "run"][0]
    assert kwargs["timeout"] == start_run.HASH_TIMEOUT_S


# --- version lock, drift, running stack --------------------------------------

def test_missing_override_blocks_with_a_clear_message(system, repo, caplog):
    remove_override(repo)
    controller, prompts = make_controller(repo)
    with pytest.raises(start_run.RunError, match="version lock, compose drift"):
        controller.up()
    assert "override missing" in caplog.text
    assert prompts == []
    assert system.started() == [("docker", a) for a in docker_calls(system, "run")]


@pytest.mark.parametrize("change, message", [
    ({"merged_command": BASE_COMMAND + LOCK_FLAGS[2:]}, "must set --revision"),
    ({"merged_command": BASE_COMMAND + LOCK_FLAGS[:2]},
     "must set --tokenizer-revision"),
    ({"merged_command": BASE_COMMAND + ["--revision", "main"] + LOCK_FLAGS[2:]},
     "must set --revision"),
    ({"merged_command": BASE_COMMAND + LOCK_FLAGS + LOCK_FLAGS[:2]},
     "exactly once"),
    ({"merged_env": BASE_ENV}, "must set HF_HUB_OFFLINE=1"),
    ({"merged_env": BASE_ENV + ["HF_HUB_OFFLINE=0"]}, "must set HF_HUB_OFFLINE=1"),
])
def test_version_lock_failures(system, repo, change, message):
    for key, value in change.items():
        setattr(system, key, value)
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match=message):
        controller.inspector.version_lock()


def test_drift_after_a_compose_change_shows_the_diff(system, repo):
    # docker-compose.yml gains a flag that the copied command does not have.
    system.base_command = BASE_COMMAND + ["--enforce-eager"]
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError) as exc:
        controller.inspector.compose_drift()
    assert "differs from docker-compose.yml" in str(exc.value)
    assert "+++ docker-compose.local.yml" in str(exc.value)
    assert "\n---enforce-eager" in str(exc.value)


@pytest.mark.parametrize("change, message", [
    ({"base_command": BASE_COMMAND[:-1] + ["bfloat16"]}, "command differs"),
    ({"merged_command": BASE_COMMAND[:2] + LOCK_FLAGS}, "command differs"),
    ({"merged_env": BASE_ENV + ["HF_HUB_OFFLINE=1", "X=1"]}, "environment"),
    ({"merged_env": ["HF_HUB_OFFLINE=1"]}, "environment"),
    ({"merged_extra": {"image": "other:1"}}, "changes more than"),
])
def test_drift_failures(system, repo, change, message):
    for key, value in change.items():
        setattr(system, key, value)
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match=message):
        controller.inspector.compose_drift()


@pytest.mark.parametrize("merged_command", [
    # The pinned base command: an override that copies it, or one that only
    # adds HF_HUB_OFFLINE and leaves compose's command in place.
    BASE_COMMAND[:2] + LOCK_FLAGS + BASE_COMMAND[2:],
    # The flags in another position than in docker-compose.yml.
    BASE_COMMAND + LOCK_FLAGS,
])
def test_lock_and_drift_pass_when_compose_pins_the_revision(
        system, repo, merged_command):
    system.base_command = BASE_COMMAND[:2] + LOCK_FLAGS + BASE_COMMAND[2:]
    system.merged_command = merged_command
    controller, _ = make_controller(repo)
    controller.inspector.version_lock()
    controller.inspector.compose_drift()


def test_drift_still_catches_a_change_when_compose_pins_the_revision(system, repo):
    system.base_command = BASE_COMMAND[:2] + LOCK_FLAGS + BASE_COMMAND[2:]
    system.merged_command = BASE_COMMAND[:3] + ["bfloat16"] + LOCK_FLAGS
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match="command differs"):
        controller.inspector.compose_drift()


@pytest.mark.parametrize("command, expected", [
    (BASE_COMMAND + LOCK_FLAGS, BASE_COMMAND),
    (LOCK_FLAGS[:2] + BASE_COMMAND + LOCK_FLAGS[2:], BASE_COMMAND),
    (BASE_COMMAND + ["--revision"], BASE_COMMAND),
    (BASE_COMMAND, BASE_COMMAND),
])
def test_strip_revision_flags(command, expected):
    assert start_run.strip_revision_flags(command) == expected


def test_compose_is_only_read_without_interpolation(system, repo, caplog):
    controller, _ = make_controller(repo)
    controller.inspector.compose_drift()
    controller.inspector.version_lock()
    for args in docker_calls(system, "compose"):
        assert "config" in args and "--no-interpolate" in args


def locked_state(sha=OVERRIDE_SHA):
    return {"override_sha256": sha}


def test_locked_running_container_passes(system, repo, monkeypatch):
    system.running = IMAGE
    monkeypatch.setattr(start_run.StackInspector, "stack_state",
                        lambda self: locked_state())
    controller, _ = make_controller(repo)
    assert "locked with the current override" in controller.inspector.running_stack()


@pytest.mark.parametrize("labels, shown", [
    ({start_run.COMPOSE_PROJECT_LABEL: "inferscope-demo"}, "'inferscope-demo'"),
    ({}, "None"),
])
def test_running_container_from_another_project_is_blocked(
        system, repo, monkeypatch, labels, shown):
    # A demo stack is pinned to the same revision, so the project is what
    # tells it apart; the check comes before the lock checks.
    system.running = IMAGE
    system.container_config = {
        "Cmd": BASE_COMMAND + LOCK_FLAGS, "Env": ["HF_HUB_OFFLINE=1"],
        "Labels": labels}
    monkeypatch.setattr(
        start_run.StackInspector, "stack_state", lambda self: locked_state())
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError) as exc:
        controller.inspector.running_stack()
    assert f"belongs to compose project {shown}" in str(exc.value)
    assert f"not the dev project '{start_run.DEV_PROJECT}'" in str(exc.value)


@pytest.mark.parametrize("config, state, message", [
    ({"Cmd": BASE_COMMAND + LOCK_FLAGS[2:], "Env": ["HF_HUB_OFFLINE=1"]},
     locked_state(), "--revision is not"),
    ({"Cmd": BASE_COMMAND + LOCK_FLAGS[:2], "Env": ["HF_HUB_OFFLINE=1"]},
     locked_state(), "--tokenizer-revision is not"),
    ({"Cmd": BASE_COMMAND + LOCK_FLAGS, "Env": BASE_ENV},
     locked_state(), "HF_HUB_OFFLINE=1 is not set"),
    ({"Cmd": BASE_COMMAND + LOCK_FLAGS, "Env": ["HF_HUB_OFFLINE=1"]},
     locked_state("0" * 64), "override hash recorded at start differs"),
    ({"Cmd": BASE_COMMAND + LOCK_FLAGS, "Env": ["HF_HUB_OFFLINE=1"]},
     {}, "override hash recorded at start differs"),
])
def test_unlocked_running_container_is_blocked(
        system, repo, monkeypatch, config, state, message):
    system.running = IMAGE
    system.container_config = config
    monkeypatch.setattr(start_run.StackInspector, "stack_state", lambda self: state)
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match=message):
        controller.inspector.running_stack()


# --- client tokenizer --------------------------------------------------------

def test_client_tokenizer_match(system, repo):
    controller, _ = make_controller(repo)
    assert "4 tokenizer files match" in controller.inspector.client_tokenizer()
    hashed = [a[-1].rsplit("/", 1)[-1] for a in docker_calls(system, "run")]
    assert hashed == list(start_run.TOKENIZER_FILES)


@pytest.mark.parametrize("name", start_run.TOKENIZER_FILES)
def test_client_tokenizer_mismatch(system, repo, name):
    (host_snapshot(repo) / name).write_bytes(b"changed on the host")
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match=name + " differs"):
        controller.inspector.client_tokenizer()


def test_client_tokenizer_missing_refs_main(system, repo):
    (repo / "hostcache" / "refs" / "main").unlink()
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match="refs/main is missing"):
        controller.inspector.client_tokenizer()


def test_client_tokenizer_wrong_refs_main(system, repo):
    (repo / "hostcache" / "refs" / "main").write_text("c" * 40)
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match="refs/main is " + "c" * 40):
        controller.inspector.client_tokenizer()


@pytest.mark.parametrize("name", start_run.TOKENIZER_FILES)
def test_client_tokenizer_missing_file(system, repo, name):
    (host_snapshot(repo) / name).unlink()
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match="host file missing: " + name):
        controller.inspector.client_tokenizer()


def test_client_tokenizer_file_missing_in_volume(system, repo):
    del system.volume_files["merges.txt"]
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match="volume file unreadable: merges"):
        controller.inspector.client_tokenizer()


def test_client_tokenizer_reports_every_problem(system, repo):
    (repo / "hostcache" / "refs" / "main").unlink()
    (host_snapshot(repo) / "vocab.json").unlink()
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError) as exc:
        controller.inspector.client_tokenizer()
    assert "refs/main" in str(exc.value) and "vocab.json" in str(exc.value)


@pytest.mark.parametrize("name", start_run.CLIENT_CONFLICT_VARS)
def test_client_tokenizer_rejects_overriding_variables(
        system, repo, monkeypatch, name):
    monkeypatch.setenv(name, "/somewhere/else")
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match="unset " + name):
        controller.inspector.client_tokenizer()


@pytest.mark.parametrize("action", ["smoke", "steady", "burst"])
def test_every_run_forces_the_client_lock(system, repo, monkeypatch, action):
    # A shell that says otherwise is overruled.
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setenv("TOKENIZER_REVISION", "main")
    controller, _ = make_controller(repo)
    controller.run(action, 2, True, False)
    envs = [k["env"] for t, _, k in system.calls if t == "bash"]
    assert len(envs) == 2
    for env in envs:
        assert env["HF_HUB_OFFLINE"] == "1"
        assert env["TOKENIZER_REVISION"] == REV


@pytest.mark.parametrize("action", ["up", "steady"])
def test_starts_always_pass_the_override(system, repo, action):
    controller, _ = make_controller(repo)
    controller.up() if action == "up" else controller.run(action, 2, True, False)
    envs = [k["env"] for t, _, k in system.calls if t == "bash"]
    expected = str(repo / "monitoring" / start_run.OVERRIDE_NAME)
    assert envs and all(e[start_run.OVERRIDE_ENV_VAR] == expected for e in envs)


# --- dry run -----------------------------------------------------------------

@pytest.mark.parametrize("pulled", [True, False])
def test_dry_run_starts_nothing_and_asks_nothing(system, repo, pulled, caplog):
    caplog.set_level(logging.INFO)
    system.pulled = pulled
    controller, prompts = make_controller(repo)
    assert controller.run("steady", 3, True, True) == 0
    assert prompts == []
    assert system.started() == []
    assert "inferscope-gp2" in caplog.text
    assert REV in caplog.text and OVERRIDE_SHA in caplog.text
    assert "not verified: a dry run starts no container" in caplog.text
    assert "client tokenizer" in caplog.text
    assert "nothing started" in caplog.text


def test_dry_run_reports_a_missing_override(system, repo, caplog):
    caplog.set_level(logging.INFO)
    remove_override(repo)
    controller, _ = make_controller(repo)
    assert controller.run("smoke", 1, True, True) == 0
    assert "unavailable: override missing" in caplog.text


def test_dry_run_shows_mlflow_disabled(system, repo, caplog):
    caplog.set_level(logging.INFO)
    controller, _ = make_controller(repo)
    controller.run("burst", 1, False, True)
    assert "disabled" in caplog.text


@pytest.mark.parametrize("running, state, message", [
    ("other:1", {}, "running vllm container uses"),
    (None, {}, "no vllm container"),
    (IMAGE, {"stack_env": "demo", "vllm_image": IMAGE}, "only dev"),
    (IMAGE, {"stack_env": "dev", "vllm_image": "old:1"}, "different vLLM image"),
])
def test_unaccounted_stack_is_refused(
        system, repo, monkeypatch, running, state, message):
    monkeypatch.setattr(start_run.StackInspector, "api_answering", lambda self: True)
    monkeypatch.setattr(start_run.StackInspector, "stack_state", lambda self: state)
    system.running = running
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError, match=message):
        controller.experiment_name(IMAGE)


# --- preflight ---------------------------------------------------------------

def run_preflight(repo, caplog):
    caplog.set_level(logging.INFO)
    controller, prompts = make_controller(repo)
    code = controller.preflight()
    assert prompts == []
    assert SECRET not in caplog.text
    return code


def test_preflight_passes(system, repo, caplog):
    assert run_preflight(repo, caplog) == 0
    assert "preflight passed" in caplog.text


@pytest.mark.parametrize("change, message", [
    ({"dirty": True}, "working tree is dirty"),
    ({"gpu": False}, "no devices"),
    ({"volumes": []}, "model cache missing"),
    ({"snapshot": False}, "snapshot " + REV + " missing"),
    ({"weights": "c" * 64}, "!= expected"),
    ({"digest": "vllm/vllm-openai@sha256:" + "c" * 64}, "vLLM image digest"),
    ({"merged_env": BASE_ENV}, "must set HF_HUB_OFFLINE=1"),
    ({"pulled": False}, "vLLM image not pulled"),
])
def test_preflight_failure_messages(system, repo, caplog, change, message):
    for key, value in change.items():
        setattr(system, key, value)
    assert run_preflight(repo, caplog) == 1
    assert message in caplog.text


@pytest.mark.parametrize("env, message", [
    (f"GRAFANA_ADMIN_PASSWORD={SECRET}\n", "has no VLLM_IMAGE variable"),
    (f"VLLM_IMAGE={IMAGE}\n", "has no GRAFANA_ADMIN_PASSWORD variable"),
    (f"VLLM_IMAGE={IMAGE}\nGRAFANA_ADMIN_PASSWORD=\n", "is empty"),
    (f'VLLM_IMAGE={IMAGE}\nGRAFANA_ADMIN_PASSWORD=""\n', "is empty"),
    (f"VLLM_IMAGE={IMAGE}\nGRAFANA_ADMIN_PASSWORD={SECRET}\n"
     f"GRAFANA_ADMIN_PASSWORD={SECRET}\n", "more than once"),
    (f"VLLM_IMAGE=x:latest\nGRAFANA_ADMIN_PASSWORD={SECRET}\n", "not :latest"),
])
def test_preflight_env_messages(system, repo, caplog, env, message):
    write_env(repo, env)
    assert run_preflight(repo, caplog) == 1
    assert message in caplog.text


def test_preflight_without_env_file(system, repo, caplog):
    (repo / "monitoring" / ".env").unlink()
    assert run_preflight(repo, caplog) == 1
    assert "does not exist" in caplog.text


@pytest.mark.parametrize("exists, message", [
    (True, "already exists"), (False, "does not exist: the .env password"),
])
def test_preflight_reports_grafana_volume(system, repo, caplog, exists, message):
    if exists:
        system.volumes.append(start_run.GRAFANA_VOLUME)
    assert run_preflight(repo, caplog) == 0
    assert message in caplog.text
    changing = [a for t, a, _ in system.calls
                if t == "docker" and a[0] == "volume" and a[1] != "ls"]
    assert changing == []


# --- down --------------------------------------------------------------------

@pytest.mark.parametrize("env", [
    None, f"VLLM_IMAGE={IMAGE}\n", f"VLLM_IMAGE={IMAGE}\nGRAFANA_ADMIN_PASSWORD=\n",
])
def test_down_works_without_grafana_password(system, repo, monkeypatch, env):
    monkeypatch.delenv("GRAFANA_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("COMPOSE_FILE", str(repo / "monitoring/docker-compose.yml"))
    if env is None:
        (repo / "monitoring" / ".env").unlink()
    else:
        write_env(repo, env)
    controller, _ = make_controller(repo)
    assert controller.down() == 0
    tool, args, kwargs = [c for c in system.calls if c[0] == "docker"][0]
    assert args == ["compose", "-p", "monitoring", "down"]
    # Run away from the compose file, so it is never interpolated.
    assert not str(kwargs["cwd"]).startswith(str(repo))
    assert "COMPOSE_FILE" not in kwargs["env"]


def test_down_never_removes_volumes(system, repo):
    controller, _ = make_controller(repo)
    controller.down()
    for tool, args, _ in system.calls:
        if tool == "docker":
            assert not {"-v", "--volumes", "--rmi", "prune"} & set(args)


def test_down_failure_is_reported(system, repo, monkeypatch):
    controller, _ = make_controller(repo)
    monkeypatch.setattr(controller.shell, "stream", lambda *a, **k: 1)
    with pytest.raises(start_run.RunError, match="compose down exited with code 1"):
        controller.down()


@pytest.mark.parametrize("skew, code, text", [
    (0.5, 0, "PASS  clock            CLOCK_MONOTONIC +0.500% over 60 s"),
    (-0.5, 0, "PASS  clock            CLOCK_MONOTONIC -0.500% over 60 s"),
    (0.501, 1, "FAIL  clock            CLOCK_MONOTONIC runs +0.501% over 60 s"),
    (-6.46, 1, "FAIL  clock            CLOCK_MONOTONIC runs -6.460% over 60 s"),
])
def test_preflight_reports_the_clock_skew(system, repo, caplog, skew, code, text):
    system.clock = clock_check.Skew(skew, 0.004, 60.0)
    assert run_preflight(repo, caplog) == code
    assert text in caplog.text


def test_a_clock_that_cannot_be_evaluated_is_not_a_pass(system, repo, caplog):
    system.clock = clock_check.NotEvaluable("no Windows host reachable")
    assert run_preflight(repo, caplog) == 1
    assert "NOT EVALUABLE  clock            no Windows host reachable" in caplog.text
    assert "PASS  clock" not in caplog.text
    controller, prompts = make_controller(repo, "yes")
    with pytest.raises(start_run.RunError, match="blocked by preflight: clock"):
        controller.run("burst", 1, True, False)
    assert prompts == []


@pytest.mark.parametrize("value, shown", [(None, "256"), ("64", "64"), ("007", "7")])
def test_max_concurrency_comes_from_the_environment(
        system, repo, caplog, monkeypatch, value, shown):
    if value is not None:
        monkeypatch.setenv("MAX_CONCURRENCY", value)
    assert run_preflight(repo, caplog) == 0
    assert (f"max concurrency  burst {shown} (MAX_CONCURRENCY, default 256); "
            "steady and smoke always 20") in caplog.text
    controller, _ = make_controller(repo)
    plan = dict(controller.build_plan("burst", 1, True, True))
    assert plan["max concurrency"].split()[0] == shown
    source = ("fixed by calibration run 4ea961a4" if value is None
              else "from MAX_CONCURRENCY; the fixed value is 256")
    assert source in plan["max concurrency"]
    assert controller.locked_env("burst")["MAX_CONCURRENCY"] == shown


@pytest.mark.parametrize("value", [None, "64", "abc"])
@pytest.mark.parametrize("run_type", ["steady", "smoke"])
def test_only_the_burst_reads_max_concurrency(
        system, repo, monkeypatch, run_type, value):
    if value is not None:
        monkeypatch.setenv("MAX_CONCURRENCY", value)
    controller, _ = make_controller(repo)
    plan = dict(controller.build_plan(run_type, 1, True, True))
    assert plan["max concurrency"] == "20"
    assert controller.locked_env(run_type)["MAX_CONCURRENCY"] == "20"


@pytest.mark.parametrize("value", ["0", "-3", "abc", "2.5"])
def test_a_bad_max_concurrency_blocks_the_run_and_fails_preflight(
        system, repo, caplog, monkeypatch, value):
    monkeypatch.setenv("MAX_CONCURRENCY", value)
    assert run_preflight(repo, caplog) == 1
    assert "MAX_CONCURRENCY must be a whole number" in caplog.text
    controller, prompts = make_controller(repo, "yes")
    with pytest.raises(start_run.RunError, match="MAX_CONCURRENCY"):
        controller.run("burst", 1, True, False)
    assert prompts == []
    assert not [c for c in system.calls if c[0] == "bash"]


def test_the_replay_script_has_the_same_concurrency_values():
    script = (start_run.REPO_ROOT / "monitoring/scripts/run_local_replay.sh").read_text()
    assert f"\nDEFAULT_MAX_CONCURRENCY={start_run.DEFAULT_MAX_CONCURRENCY}\n" in script
    assert f"\nBURST_MAX_CONCURRENCY={start_run.BURST_MAX_CONCURRENCY}\n" in script


DOWN_HINT = "python3 monitoring/scripts/start_run.py --down"
DEMO_HINT = "docker compose -p inferscope-demo down"


@pytest.mark.parametrize("state", ["exited", "created", "dead"])
def test_a_stopped_dev_container_fails_preflight_with_the_down_hint(
        system, repo, caplog, state):
    system.containers = [("grafana", "running", "monitoring"),
                         ("prometheus", state, "monitoring")]
    assert run_preflight(repo, caplog) == 1
    assert (f"FAIL  old containers   stopped containers left in "
            f"monitoring: prometheus ({state})") in caplog.text
    assert DOWN_HINT in caplog.text
    assert DEMO_HINT not in caplog.text


def test_a_stopped_demo_container_gets_the_command_for_its_project(system, repo):
    system.containers = [("prometheus", "exited", "inferscope-demo")]
    controller, _ = make_controller(repo)
    with pytest.raises(start_run.RunError) as exc:
        controller.inspector.no_stopped_containers()
    assert DEMO_HINT in str(exc.value)
    assert DOWN_HINT not in str(exc.value)


@pytest.mark.parametrize("containers", [
    [],
    [("vllm", "running", "monitoring"), ("grafana", "running", "inferscope-demo")],
    [("llm-api-verify", "exited", ""), ("other", "exited", "monitoring-old")],
])
def test_no_stopped_project_container_passes(system, repo, caplog, containers):
    system.containers = containers
    assert run_preflight(repo, caplog) == 0
    assert "PASS  old containers   none in monitoring or inferscope-demo" in caplog.text


def test_preflight_never_removes_a_container(system, repo, caplog):
    system.containers = [("prometheus", "exited", "monitoring")]
    run_preflight(repo, caplog)
    verbs = [args[0] for tool, args, _ in system.calls if tool == "docker"]
    assert not {"rm", "stop", "start"} & set(verbs)
    assert not [a for a in docker_calls(system, "compose") if "down" in a]


def test_the_demo_project_name_matches_the_compose_file():
    text = (start_run.REPO_ROOT / "monitoring/docker-compose.demo.yml").read_text()
    assert f"\nname: {start_run.DEMO_PROJECT}\n" in text
