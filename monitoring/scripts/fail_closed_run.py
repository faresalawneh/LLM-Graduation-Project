#!/usr/bin/env python3
"""Run one step of the fail-closed experiment protocol (FLLM 2026). Opt-in.

Nothing else in the repository calls this. It wraps the normal burst run
with an explicit field-collection flag, and around it:

1. refuses unless the dev stack is up, version-locked and in its normal state;
2. injects the step's planned fault at its offset after the run's artifact
   directory appears (as run_protocol.sh on waqfi_experiments did);
3. restores the exporter and vllm's restart policy, also after an error or ^C;
4. captures docker events, vllm's container log and GPU snapshots;
5. decides from that evidence whether the fault happened (never from the plan);
6. recovers AIPerf's summary from per-request records if AIPerf left none;
7. logs the run to MLflow once, with the protocol metadata.

Every attempt, refused or failed included, is kept under
artifacts/fail_closed/<cohort>/ with its exit codes, and summarised in
attempts.jsonl there.

Usage (from the repository root, with the AIPerf venv's python, which has mlflow):
  python3 monitoring/scripts/fail_closed_run.py plan
  python3 monitoring/scripts/fail_closed_run.py run STEP --cohort NAME
      --max-concurrency N --run-timeout SECONDS (--mlflow-experiment NAME | --no-mlflow) [--f2a-offset S]
  python3 monitoring/scripts/fail_closed_run.py restore

Exit codes: 0 step completed; 86 the run finished but is invalid (as
run_experiment.sh); 1 step failed; 2 refused before anything ran.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import signal
import subprocess  # nosec B404 - list argv only, no shell
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import fail_closed_faults as fc
import recover_aggregates as ra

SCRIPTS = Path(__file__).resolve().parent
MON_DIR = SCRIPTS.parent
REPO_ROOT = MON_DIR.parent
PLAN_FILE = SCRIPTS / "fail_closed_plan.json"

INVALID_RUN_EXIT = 86            # aiperf_trace_replay.py / run_experiment.sh
EXIT_FAILED = 1
EXIT_REFUSED = 2
# run_experiment.sh's check flags for a burst run (CHECK_ARGS).
MLFLOW_CHECK_ARGS = {"burst": [], "steady": ["--o2"]}
VLLM_URL = "http://localhost:8000/v1/models"
# stack_up.sh: VLLM_WAIT default 420 s, polled every 5 s.
VLLM_WAIT_S = 420
VLLM_POLL_S = 5
# run_protocol.sh polled for the new artifact directory every 1 s.
RUN_DIR_POLL_S = 1.0
GPU_QUERY = "temperature.gpu,memory.used,clocks.sm,power.draw"
SENTINEL_NAME = "fail_closed_restart_pending.json"
METADATA_NAME = "fail_closed_metadata.json"
RUNNER_LOG = "fail_closed_runner.log"
EVENTS_NAME = "docker_events.jsonl"
EVENTS_REPLAYED_NAME = "docker_events_replayed.jsonl"
VLLM_LOG_NAME = "vllm_container.log"


class PlanError(Exception):
    """The plan or the command line does not define the step fully."""


class Terminated(Exception):
    """SIGTERM or SIGHUP arrived; raised so that cleanup runs."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"signal {signum}")
        self.signum = signum


@contextlib.contextmanager
def cleanup_on_signals():
    """Turn the first SIGTERM/SIGHUP into Terminated; ignore repeats until done.

    Python's default handling of these signals ends the process without running
    finally blocks, which would leave the exporter paused or the restart policy
    changed.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    fired: list[int] = []

    def handler(signum, frame):
        if fired:
            return
        fired.append(signum)
        raise Terminated(signum)

    previous = {}
    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None:
            previous[number] = signal.signal(number, handler)
    try:
        yield
    finally:
        for number, old in previous.items():
            signal.signal(number, old)


# ── Plan ──────────────────────────────────────────────────────────────────────

def load_plan(path: Path = PLAN_FILE) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    plan = json.loads(raw)
    for step in plan["steps"]:
        if step["fault"] not in fc.FAULTS:
            raise PlanError(f"step {step['id']}: unknown fault {step['fault']!r}")
        if step["restart_policy"] not in (fc.SUPERVISED_POLICY, fc.DISABLED_POLICY):
            raise PlanError(f"step {step['id']}: unknown restart policy "
                            f"{step['restart_policy']!r}")
    return plan, hashlib.sha256(raw).hexdigest()


def resolve_step(plan: dict[str, Any], step_id: str,
                 f2a_offset: Optional[float]) -> dict[str, Any]:
    """The fully defined step, or PlanError naming what is missing."""
    matches = [s for s in plan["steps"] if s["id"] == step_id]
    if not matches:
        raise PlanError(f"no step {step_id!r} in the plan")
    step = dict(matches[0])
    offset = step.get("offset_s")
    if step["fault"] == "f2a":
        if offset is None:
            if f2a_offset is None:
                raise PlanError(f"step {step_id}: the F2a offset is a team decision "
                                f"({step.get('offset_candidates')}); pass --f2a-offset")
            step["offset_s"] = f2a_offset
            step["offset_source"] = "--f2a-offset"
        elif f2a_offset is not None and f2a_offset != offset:
            raise PlanError(f"step {step_id}: the plan fixes the offset at {offset} s")
        step["pause_s"] = plan["f2a_pause_s"]["value"]
    elif f2a_offset is not None:
        raise PlanError(f"step {step_id} is not an F2a step; --f2a-offset does not apply")
    if step["fault"] != "none" and step.get("offset_s") is None:
        raise PlanError(f"step {step_id}: no offset for fault {step['fault']}")
    step.setdefault("offset_source", "plan")
    step.setdefault("pause_s", None)
    step["scenario"] = plan["scenario"]["value"]
    return step


def step_label(step: dict[str, Any]) -> str:
    if step["fault"] == "none":
        return "clean"
    label = f"{step['fault']}@{step['offset_s']:g}s"
    if step["restart_policy"] == fc.DISABLED_POLICY:
        label += "-restart-disabled"
    return label


# ── Host access (replaced in tests) ───────────────────────────────────────────

def _command(argv: list[str], timeout: float = fc.DOCKER_TIMEOUT_S) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True,  # nosec B603 - list argv
                          timeout=timeout, check=False)


def _vllm_ready() -> bool:
    try:
        with urllib.request.urlopen(VLLM_URL, timeout=5) as response:  # nosec B310 - fixed local URL
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _run_experiment(argv: list[str], env: dict[str, str], log_path: Path) -> int:
    """Bound the whole replay, including a hang before AIPerf announces completion."""
    timeout = float(env["EXPERIMENT_RUN_TIMEOUT_S"])
    with log_path.open("x") as log:
        process = subprocess.Popen(  # nosec B603 - list argv
            [*argv, "--experiment-fields"], cwd=MON_DIR, env=env, stdout=log,
            stderr=subprocess.STDOUT, start_new_session=os.name == "posix")
        try:
            return process.wait(timeout=timeout)
        except BaseException:
            # The replay shell can leave AIPerf and sampler children behind.
            if os.name == "posix":
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            process.wait(timeout=fc.DOCKER_TIMEOUT_S)
            raise


def _log_mlflow(argv: list[str]) -> int:
    return subprocess.run(argv, cwd=REPO_ROOT, check=False).returncode  # nosec B603


@dataclass
class Host:
    """Everything the step touches outside this process."""

    docker: fc.Docker = field(default_factory=fc.Docker)
    command: Callable[..., subprocess.CompletedProcess] = _command
    vllm_ready: Callable[[], bool] = _vllm_ready
    run_experiment: Callable[[list[str], dict[str, str], Path], int] = _run_experiment
    log_mlflow: Callable[[list[str]], int] = _log_mlflow
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    repo_root: Path = REPO_ROOT
    python: str = sys.executable

    @property
    def artifact_root(self) -> Path:
        return self.repo_root / "artifacts"       # run_experiment.sh, non-smoke

    @property
    def stack_state(self) -> Path:
        return self.repo_root / "monitoring/logs/stack_state.json"

    @property
    def sentinel(self) -> Path:
        return self.repo_root / "monitoring/logs" / SENTINEL_NAME


# ── Observations ──────────────────────────────────────────────────────────────

def gpu_snapshot(host: Host) -> dict[str, Any]:
    """nvidia-smi's view of the GPU, or why it is unavailable."""
    try:
        done = host.command(["nvidia-smi", f"--query-gpu={GPU_QUERY}",
                             "--format=csv,noheader,nounits"])
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
    if done.returncode != 0:
        return {"status": "unavailable",
                "reason": f"nvidia-smi exit {done.returncode}: {done.stderr.strip()}"}
    lines = done.stdout.strip().splitlines()
    names = GPU_QUERY.split(",")
    values = [v.strip() for v in lines[0].split(",")] if lines else []
    if len(values) != len(names):
        return {"status": "unavailable", "reason": f"unexpected output {done.stdout!r}"}
    return {"status": "ok", "epoch": host.clock(), **dict(zip(names, values))}


def git_revision(host: Host) -> dict[str, Any]:
    try:
        sha = host.command(["git", "-C", str(host.repo_root), "rev-parse", "HEAD"])
        status = host.command(["git", "-C", str(host.repo_root), "status", "--porcelain"])
    except (OSError, subprocess.SubprocessError):
        return {"sha": None, "dirty": None}
    if sha.returncode != 0 or status.returncode != 0:
        return {"sha": None, "dirty": None}
    return {"sha": sha.stdout.strip(), "dirty": bool(status.stdout.strip())}


def read_state(host: Host, container: str) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    try:
        return host.docker.state(container), None
    except fc.DockerError as exc:
        return None, str(exc)


def public(state: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """A container state without its environment, which can hold secrets."""
    return None if state is None else {k: v for k, v in state.items() if k != "env"}


def env_value(state: Optional[dict[str, Any]], name: str) -> Optional[str]:
    if state is None:
        return None
    for entry in state["env"]:
        key, _, value = entry.partition("=")
        if key == name:
            return value
    return None


def run_dirs(host: Host, scenario: str) -> set[Path]:
    return set(host.artifact_root.glob(f"{scenario}_*/"))


# ── Preflight ─────────────────────────────────────────────────────────────────

def preflight(host: Host) -> tuple[list[str], dict[str, Any]]:
    """Reasons to refuse the step (empty: go), and what was observed."""
    refusals: list[str] = []
    seen: dict[str, Any] = {}
    stack_env = os.environ.get("STACK_ENV", "dev")
    if stack_env != "dev":
        refusals.append(f"STACK_ENV={stack_env}: experiments run on the dev stack only")
    try:
        stack = json.loads(host.stack_state.read_text())
    except (OSError, ValueError) as exc:
        stack = {}
        refusals.append(f"cannot read {host.stack_state}: {exc}")
    seen["stack_state"] = stack
    if not isinstance(stack, dict) or not stack:
        refusals.append("missing or invalid dev stack state")
        stack = {}
    if stack and stack.get("stack_env") != "dev":
        refusals.append(f"stack_state records stack_env={stack.get('stack_env')!r}, not dev")
    if stack and stack.get("override_active") != "true":
        refusals.append("the version lock is not active (override_active != true); "
                        "start the stack with stack_up.sh")
    if host.sentinel.exists():
        refusals.append(f"{host.sentinel.name} exists: an earlier step did not restore "
                        "vllm's restart policy; run `fail_closed_run.py restore`")
    if not host.vllm_ready():
        refusals.append(f"{VLLM_URL} does not answer; start the stack first "
                        "(this wrapper never starts it)")
    vllm, error = read_state(host, fc.VLLM)
    seen["vllm"] = vllm
    if vllm is None:
        refusals.append(error or "vllm state unavailable")
    else:
        if vllm["restart_policy"] != fc.SUPERVISED_POLICY:
            refusals.append(f"vllm restart policy is {vllm['restart_policy']!r}, "
                            f"expected {fc.SUPERVISED_POLICY!r}")
        if vllm["status"] != "running":
            refusals.append(f"vllm is {vllm['status']}")
    exporter, error = read_state(host, fc.EXPORTER)
    seen["exporter"] = exporter
    for name, state in ((fc.VLLM, vllm), (fc.EXPORTER, exporter)):
        if state and (state["project"] != "monitoring" or not state["id"]):
            refusals.append(f"{name}: cannot verify dev Compose project")
    if exporter is None:
        refusals.append(error or "exporter state unavailable")
    elif exporter["paused"]:
        refusals.append("nvml-exporter is paused; run `fail_closed_run.py restore`")
    try:
        pgrep = host.command(["pgrep", "-f", "aiperf "])
        if pgrep.returncode == 0:
            refusals.append("aiperf processes are running: "
                            + " ".join(pgrep.stdout.split()))
        elif pgrep.returncode != 1:
            refusals.append(f"cannot check for aiperf processes (pgrep exit {pgrep.returncode})")
    except (OSError, subprocess.SubprocessError) as exc:
        refusals.append(f"cannot check for aiperf processes: {exc}")
    return refusals, seen


# ── Injection ─────────────────────────────────────────────────────────────────

def injector(step: dict[str, Any], host: Host, before: set[Path],
             stop: threading.Event, out: dict[str, Any]) -> None:
    """Wait for the run's artifact directory, then the offset, then inject."""
    try:
        while True:
            new = run_dirs(host, step["scenario"]) - before
            if new:
                break
            if stop.wait(RUN_DIR_POLL_S):
                out.update(attempted=False,
                           reason="the run ended before its artifact directory appeared")
                return
        out["anchor_epoch"] = host.clock()
        out["anchor_dir"] = str(sorted(new)[0])
        if stop.wait(step["offset_s"]):
            out.update(attempted=False,
                       reason=f"the run ended before the {step['offset_s']} s offset")
            return
        if step["fault"] == "f1":
            out.update(fc.inject_f1(host.docker))
        else:
            out.update(fc.inject_f2a(host.docker, step["pause_s"], stop))
    except Exception as exc:  # recorded; the step then fails as not confirmed
        out["error"] = f"{type(exc).__name__}: {exc}"


def confirmation(step: dict[str, Any], injection: Optional[dict[str, Any]],
                 events: Optional[list[dict[str, Any]]],
                 vllm_before: Optional[dict[str, Any]],
                 vllm_after: Optional[dict[str, Any]],
                 policy_observed: Optional[str]) -> dict[str, Any]:
    if injection and "error" in injection:
        return {"status": fc.NOT_CONFIRMED, "checks": {},
                "reasons": [f"injection raised {injection['error']}"]}
    return fc.confirm(step["fault"], policy_observed or "unknown",
                      injection if step["fault"] != "none" else None,
                      events, vllm_before, vllm_after)


# ── Cleanup ───────────────────────────────────────────────────────────────────

def wait_ready(host: Host) -> bool:
    waited = 0
    while not host.vllm_ready():
        if waited >= VLLM_WAIT_S:
            return False
        host.sleep(VLLM_POLL_S)
        waited += VLLM_POLL_S
    return True


def restore(host: Host) -> dict[str, Any]:
    """Unpause the exporter; put back vllm's restart policy and start it if needed.

    The restart policy is restored only when the sentinel says this tool changed
    it. The sentinel is removed only once the policy is read back as restored.
    """
    for name in (fc.VLLM, fc.EXPORTER):
        state, error = read_state(host, name)
        if not state or state["project"] != "monitoring" or not state["id"]:
            return {"verified": False, "error": error or f"{name}: unverified dev project"}
    record: dict[str, Any] = {"exporter": fc.ensure_exporter_running(host.docker)}
    verified = record["exporter"]["paused_after"] is False
    if host.sentinel.exists():
        try:
            original = json.loads(host.sentinel.read_text())["original_policy"]
            record["restart_policy"] = fc.set_restart_policy(host.docker, original)
            host.sentinel.unlink()
        except (OSError, ValueError, KeyError, fc.DockerError) as exc:
            record["restart_policy_error"] = f"{type(exc).__name__}: {exc}"
            verified = False
        vllm, error = read_state(host, fc.VLLM)
        if vllm is None:
            record["vllm_state_error"] = error
            verified = False
        elif vllm["status"] != "running":
            record["start"] = host.docker.run("start", fc.VLLM).record()
            record["vllm_ready"] = wait_ready(host)
            verified = verified and record["vllm_ready"]
    record["verified"] = verified
    return record


# ── Step ──────────────────────────────────────────────────────────────────────

def recover(run_dir: Path) -> dict[str, Any]:
    if (run_dir / ra.NATIVE_JSON).exists() or (run_dir / ra.NATIVE_CSV).exists():
        return {"status": "not_needed", "reason": "AIPerf's own summary exists"}
    try:
        provenance = ra.write(run_dir)
    except ra.RecoveryError as exc:
        return {"status": "failed", "reason": str(exc)}
    return {"status": "recovered", "records_parsed": provenance["records_parsed"],
            "malformed_lines": provenance["malformed_lines"]}


def write_json(path: Path, data: Any) -> None:
    with path.open("x") as handle:
        json.dump(data, handle, indent=2, default=str)
        handle.write("\n")


def run_step(step: dict[str, Any], args: argparse.Namespace, plan_sha: str,
             host: Host) -> int:
    started = host.clock()
    stamp = dt.datetime.fromtimestamp(started, dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = host.artifact_root / "fail_closed" / args.cohort / f"step{step['id']}_{stamp}"
    base.parent.mkdir(parents=True, exist_ok=True)
    attempt_dir, n = base, 1
    while True:                      # two attempts in one second keep both records
        try:
            attempt_dir.mkdir()
            break
        except FileExistsError:
            n += 1
            attempt_dir = base.with_name(f"{base.name}_{n}")
    record: dict[str, Any] = {
        "cohort": args.cohort, "protocol_step": step["id"], "step_label": step_label(step),
        "plan_sha256": plan_sha, "plan_step": step, "started_epoch": started,
        "fault_planned": step["fault"], "fault_offset_s": step["offset_s"],
        "f2a_pause_s": step["pause_s"],
        "restart_policy_requested": step["restart_policy"],
        "max_concurrency_requested": args.max_concurrency,
        "mlflow_experiment": args.mlflow_experiment,
        "run_timeout_s": args.run_timeout,
        "attempt_dir": str(attempt_dir),
    }
    revision = git_revision(host)
    record["harness_git_sha"], record["harness_git_dirty"] = revision["sha"], revision["dirty"]

    refusals, seen = preflight(host)
    if args.mlflow_experiment is not None and args.mlflow_experiment.strip() in ("", "inferscope-gp2-demo"):
        refusals.append("a non-demo MLflow experiment is required")
    if args.mlflow_experiment and os.environ.get("MLFLOW_RUN_ID"):
        refusals.append("refusing inherited MLFLOW_RUN_ID")
    record["preflight"] = {"refusals": refusals, "stack_state": seen["stack_state"],
                           "vllm": public(seen["vllm"]), "exporter": public(seen["exporter"])}
    if refusals:
        return finish(record, attempt_dir, host, "refused", refusals, EXIT_REFUSED)

    vllm_before, exporter_before = seen["vllm"], seen["exporter"]
    record["preflight_vllm_state"] = vllm_before
    record["exporter_extra_fields"] = env_value(exporter_before, "NVML_EXPORTER_EXTRA_FIELDS")
    record["gpu_before"] = gpu_snapshot(host)
    before = run_dirs(host, step["scenario"])
    injection: dict[str, Any] = {}
    record["restart_policy_observed"] = vllm_before["restart_policy"]
    interrupted: Optional[BaseException] = None
    stream: Optional[fc.EventStream] = None
    daemon_start = host.docker.daemon_epoch()
    record["evidence"] = {"daemon_start": daemon_start}
    if daemon_start is None:
        return finish(record, attempt_dir, host, "refused", ["Docker clock unavailable"], EXIT_REFUSED)
    with cleanup_on_signals():
        try:
            stream = host.docker.follow_events(daemon_start, attempt_dir / EVENTS_NAME)
        except (fc.DockerError, OSError) as exc:
            record["evidence"]["events_stream_error"] = str(exc)
        vllm_after, interrupted = execute(step, args, host, record, attempt_dir, before,
                                          injection, stream)
    record["run_experiment_exit_code"] = record.pop("_rc")
    rc = record["run_experiment_exit_code"]
    record["injection"] = injection or None
    record["injection_attempted"] = bool(injection.get("attempted")) if injection else False
    record["injection_attempt_epoch"] = injection.get("attempt_epoch")
    record["gpu_after"] = gpu_snapshot(host)

    until = host.docker.daemon_epoch()
    record["evidence"]["daemon_end"] = until
    if until is None or until < daemon_start:
        events = None
        record["evidence"]["events_source"] = "unavailable"
        record["evidence"]["logs"] = {"error": "invalid Docker clock window"}
    else:
        events = events_evidence(host, record, attempt_dir, daemon_start, until)
        logs_cmd = fc.capture_logs(host.docker, daemon_start, until)
        record["evidence"]["logs"] = {k: v for k, v in logs_cmd.record().items() if k != "stdout"}
        if logs_cmd.ok:
            (attempt_dir / VLLM_LOG_NAME).write_text(logs_cmd.stdout + logs_cmd.stderr)
    record["confirmation"] = confirmation(step, injection, events, vllm_before,
                                          vllm_after, record["restart_policy_observed"])
    record["injection_status"] = record["confirmation"]["status"]
    return after_run(step, args, host, record, attempt_dir, before, rc, interrupted)


def execute(step, args, host, record, attempt_dir, before, injection, stream):
    """Set up, run and clean up. Returns vllm's state after the run and any exception."""
    stop = threading.Event()
    thread = None
    record["_rc"] = None
    interrupted: Optional[BaseException] = None
    vllm_before = record["preflight_vllm_state"]
    try:
        if step["restart_policy"] != vllm_before["restart_policy"]:
            write_json(host.sentinel, {"original_policy": vllm_before["restart_policy"],
                                       "attempt_dir": str(attempt_dir)})
            policy = fc.set_restart_policy(host.docker, step["restart_policy"])
            record["restart_policy_set"] = policy
            record["restart_policy_observed"] = policy["observed"]
        if step["fault"] != "none":
            thread = threading.Thread(target=injector,
                                      args=(step, host, before, stop, injection), daemon=True)
            thread.start()
        env = dict(os.environ, STACK_ENV="dev", GPU_SCRAPE_PROFILE="fail-closed",
                   EXPERIMENT_RUN_TIMEOUT_S=str(args.run_timeout),
                   MAX_CONCURRENCY=str(args.max_concurrency))
        argv = ["bash", str(MON_DIR / "run_experiment.sh"), step["scenario"], "--no-mlflow"]
        record["run_experiment_argv"] = [*argv, "--experiment-fields"]
        record["_rc"] = host.run_experiment(argv, env, attempt_dir / RUNNER_LOG)
    except BaseException as exc:  # ^C, a signal or an error: still clean up, keep the record
        interrupted = exc
        record["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        stop.set()
        if thread is not None:
            thread.join()
        record["ended_epoch"] = host.clock()
        vllm_after, _ = read_state(host, fc.VLLM)
        record["vllm_after_run"] = public(vllm_after)
        try:
            record["cleanup"] = restore(host)
        except fc.DockerError as exc:
            record["cleanup"] = {"verified": False, "error": str(exc)}
        if stream is not None:
            record["evidence"]["events_stream"] = stream.stop()
    return vllm_after, interrupted


def events_evidence(host: Host, record: dict[str, Any], attempt_dir: Path,
                    started: float, until: float) -> Optional[list[dict[str, Any]]]:
    """The run's container events: followed live, else replayed (marked as such)."""
    evidence = record["evidence"]
    stream = evidence.get("events_stream")
    if stream and stream["complete"]:
        evidence["events_source"] = "followed"
        text = (attempt_dir / EVENTS_NAME).read_text()
    else:
        replay = fc.capture_events(host.docker, started, until)
        evidence["events_replay"] = {k: v for k, v in replay.record().items()
                                     if k != "stdout"}
        if not replay.ok:
            evidence["events_source"] = "unavailable"
            return None
        evidence["events_source"] = "post_run_replay (may miss early events)"
        (attempt_dir / EVENTS_REPLAYED_NAME).write_text(replay.stdout)
        text = replay.stdout
    try:
        return fc.parse_events(text)
    except ValueError as exc:
        evidence["events_parse_error"] = str(exc)
        evidence["events_source"] = "unparseable"
        return None


def observed_run_config(run_dir: Path) -> dict[str, Any]:
    """What the run actually used, as the replay recorded it."""
    try:
        manifest = json.loads((run_dir / "run_manifest.json").read_text())
    except (OSError, ValueError) as exc:
        return {"error": f"run_manifest.json: {exc}"}
    observed: dict[str, Any] = {"gpu_scrape_profile": manifest.get("gpu_scrape_profile")}
    trace = manifest.get("trace_file")
    try:
        provenance = json.loads((Path(trace).parent / "trace_provenance.json").read_text())
    except (OSError, ValueError, TypeError) as exc:
        observed["error"] = f"trace_provenance.json: {exc}"
        return observed
    if provenance.get("trace_used") != trace:
        observed["error"] = "trace_provenance.json describes a different trace"
        return observed
    observed["max_concurrency"] = provenance.get("max_concurrency")
    return observed


def after_run(step, args, host, record, attempt_dir, before, rc, interrupted) -> int:
    new = sorted(run_dirs(host, step["scenario"]) - before)
    record["run_dir"] = str(new[0]) if len(new) == 1 else None
    if len(new) > 1:
        record["run_dir_candidates"] = [str(p) for p in new]
    run_dir = new[0] if len(new) == 1 else None
    record["aggregates_recovery"] = recover(run_dir) if run_dir else None
    record["run_config_observed"] = observed_run_config(run_dir) if run_dir else None
    vllm_before = record.pop("preflight_vllm_state")

    reasons = step_failures(step, record, run_dir, rc, len(new), vllm_before,
                            args.max_concurrency)
    if interrupted is not None:
        code = (128 + interrupted.signum if isinstance(interrupted, Terminated)
                else EXIT_FAILED)
        finish(record, attempt_dir, host, "interrupted", [record["error"], *reasons], code)
        if not isinstance(interrupted, Exception):
            raise interrupted       # ^C and exits keep their meaning
        return code
    record["cleanup_verified"] = record["cleanup"]["verified"]
    record["failures_before_logging"] = len(reasons)
    write_json(attempt_dir / METADATA_NAME, record)

    if run_dir is not None:
        for item in sorted(attempt_dir.iterdir()):
            target = run_dir / item.name
            if target.exists():
                reasons.append(f"{target} exists; evidence not copied")
                continue
            shutil.copy2(item, target)
        if args.mlflow_experiment:
            argv = [host.python, str(SCRIPTS / "mlflow_log_run.py"), str(run_dir),
                    *MLFLOW_CHECK_ARGS[step["scenario"]],
                    "--experiment", args.mlflow_experiment,
                    "--experiment-metadata", str(run_dir / METADATA_NAME)]
            record["mlflow_argv"] = argv
            record["mlflow_exit_code"] = host.log_mlflow(argv)
            if record["mlflow_exit_code"] != 0:
                reasons.append(f"MLflow logging exited {record['mlflow_exit_code']}")
    if reasons:
        return finish(record, attempt_dir, host, "failed", reasons, EXIT_FAILED)
    if rc == INVALID_RUN_EXIT:
        return finish(record, attempt_dir, host, "invalid_run",
                      [f"run_experiment.sh exited {rc}"], INVALID_RUN_EXIT)
    return finish(record, attempt_dir, host, "completed", [], 0)


def step_failures(step: dict[str, Any], record: dict[str, Any], run_dir: Optional[Path],
                  rc: Optional[int], new_dirs: int,
                  vllm_before: Optional[dict[str, Any]] = None,
                  max_concurrency: Optional[int] = None) -> list[str]:
    reasons = []
    config = record.get("run_config_observed")
    if config is not None:
        if config.get("error"):
            reasons.append(f"run configuration not verifiable: {config['error']}")
        if config.get("gpu_scrape_profile") != "fail-closed":
            reasons.append("the replay did not record gpu_scrape_profile=fail-closed "
                           f"(got {config.get('gpu_scrape_profile')!r})")
        if "max_concurrency" in config and config["max_concurrency"] != str(max_concurrency):
            reasons.append(f"the replay used max_concurrency={config['max_concurrency']!r}, "
                           f"requested {max_concurrency}")
    if step["fault"] in ("none", "f2a") and vllm_before is not None:
        after = record.get("vllm_after_run")
        if after is None:
            reasons.append("vllm state after the run unavailable: a restart cannot be ruled out")
        elif after["restart_count"] > vllm_before["restart_count"]:
            reasons.append(f"vllm restarted during a {step['fault']} run "
                           f"({vllm_before['restart_count']} -> {after['restart_count']})")
    if rc is None:
        reasons.append("run_experiment.sh did not return")
    elif rc not in (0, INVALID_RUN_EXIT):
        reasons.append(f"run_experiment.sh exited {rc}")
    if run_dir is None:
        reasons.append(f"{new_dirs} new {step['scenario']}_* artifact directories, expected 1")
    status = record["injection_status"]
    if step["fault"] == "none":
        observed = record["confirmation"].get("observed") or {}
        if not observed:
            reasons.append("docker events unavailable: an unplanned crash or pause "
                           "cannot be ruled out")
        elif observed.get("vllm_die_events") or observed.get("exporter_pause_events"):
            reasons.append(f"unplanned container events in a clean run: {observed}")
    elif status != fc.CONFIRMED:
        reasons.append(f"fault {step['fault']} {status}: "
                       + "; ".join(record["confirmation"].get("reasons", [])))
    if not record["cleanup"]["verified"]:
        reasons.append("cleanup not verified: " + json.dumps(record["cleanup"], default=str))
    recovery = record.get("aggregates_recovery") or {}
    if recovery.get("status") == "failed":
        reasons.append(f"aggregate recovery failed: {recovery['reason']}")
    return reasons


def finish(record: dict[str, Any], attempt_dir: Path, host: Host, status: str,
           reasons: list[str], code: int) -> int:
    record.update(step_status=status, step_reasons=reasons, exit_code=code)
    write_json(attempt_dir / "outcome.json", record)
    summary = {k: record.get(k) for k in (
        "cohort", "protocol_step", "step_label", "step_status", "exit_code",
        "run_experiment_exit_code", "injection_status", "run_dir", "attempt_dir",
        "mlflow_exit_code", "started_epoch")}
    with (attempt_dir.parent / "attempts.jsonl").open("a") as handle:
        handle.write(json.dumps(summary, default=str) + "\n")
    print(f"[fail-closed] step {record['protocol_step']} {status} (exit {code})"
          + "".join(f"\n  - {r}" for r in reasons), file=sys.stderr)
    return code


# ── CLI ───────────────────────────────────────────────────────────────────────

def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="print the plan and exit")
    sub.add_parser("restore", help="unpause the exporter and restore vllm's restart policy")
    run = sub.add_parser("run", help="run one step")
    run.add_argument("step")
    run.add_argument("--cohort", required=True)
    run.add_argument("--run-timeout", type=float, help="required replay wall-time limit in seconds")
    run.add_argument("--max-concurrency", type=int, required=True,
                     help="no default: the paper used 20, main's burst default is 256")
    run.add_argument("--f2a-offset", type=float, default=None,
                     help="seconds; required for F2a steps whose plan offset is null")
    target = run.add_mutually_exclusive_group(required=True)
    target.add_argument("--mlflow-experiment", default=None)
    target.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "run":
        if args.mlflow_experiment is not None and args.mlflow_experiment.strip() in ("", "inferscope-gp2-demo"):
            parser.error("--mlflow-experiment must name a non-demo experiment")
        if args.max_concurrency < 1:
            parser.error("--max-concurrency must be at least 1")
        if not args.cohort.replace("-", "").replace("_", "").isalnum():
            parser.error("--cohort: letters, digits, - and _ only")
    return args


def main(argv: Optional[list[str]] = None, host: Optional[Host] = None) -> int:
    args = parse_args(argv)
    host = host or Host()
    if args.command == "restore":
        record = restore(host)
        print(json.dumps(record, indent=2, default=str))
        return 0 if record["verified"] else EXIT_FAILED
    try:
        plan, plan_sha = load_plan()
        if args.command == "plan":
            print(json.dumps(plan, indent=2))
            return 0
        step = resolve_step(plan, args.step, args.f2a_offset)
    except PlanError as exc:
        print(f"[fail-closed] {exc}", file=sys.stderr)
        return EXIT_REFUSED
    if args.run_timeout is None or not math.isfinite(args.run_timeout) or args.run_timeout <= 0:
        print("[fail-closed] supply a positive finite --run-timeout in seconds", file=sys.stderr)
        return EXIT_REFUSED
    return run_step(step, args, plan_sha, host)


if __name__ == "__main__":
    sys.exit(main())
