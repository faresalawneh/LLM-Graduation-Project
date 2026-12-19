"""Docker-side fault injection and evidence for the fail-closed experiments.

Opt-in tooling for the FLLM 2026 fail-closed benchmarking protocol, adapted from
run_protocol.sh on the waqfi_experiments branch. Nothing here runs unless
fail_closed_run.py calls it.

Faults (paper Sec. III-B and V):
  F1   serving plane: `docker exec vllm pkill -9 -f multiprocessing-fork`.
  F2a  measurement plane: `docker pause nvml-exporter`, hold, `docker unpause`.
The restart-disabled control sets vllm's restart policy to "no" for one run.

An injection is recorded in two parts: what was attempted (the command, its exit
code and output, the time), and whether the fault was confirmed afterwards from
independent evidence (container events and state). A planned fault label is never
taken as evidence that the fault happened.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import shutil
import subprocess  # nosec B404 - used only with list argv and no shell
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional, Sequence

VLLM = "vllm"
EXPORTER = "nvml-exporter"
# Paper Sec. V. The API server sees its worker die and exits abnormally, so the
# restart policy fires. `docker kill`/`docker stop` would be recorded as user
# stops and the policy would ignore them.
F1_ARGS = ("exec", VLLM, "pkill", "-9", "-f", "multiprocessing-fork")
# vllm's restart policy in monitoring/docker-compose.yml.
SUPERVISED_POLICY = "unless-stopped"
# The restart-disabled control (paper Table I, "restart policy off").
DISABLED_POLICY = "no"
# Same bound as mlflow_log_run.docker_state() uses for `docker inspect`.
DOCKER_TIMEOUT_S = 15
# Container lifecycle events that bear on the faults. vllm's compose healthcheck
# adds exec events every 15 s; they are left out.
EVENT_TYPES = ("die", "kill", "oom", "restart", "start", "stop",
               "pause", "unpause", "update")

FAULTS = ("none", "f1", "f2a")
CONFIRMED = "confirmed"
NOT_CONFIRMED = "not_confirmed"
NOT_ATTEMPTED = "not_attempted"
NOT_EVALUABLE = "not_evaluable"
NOT_APPLICABLE = "not_applicable"


class DockerError(Exception):
    """A docker command needed for a decision failed."""


@dataclass
class CommandResult:
    """One docker command and what came back."""

    argv: list[str]
    started_epoch: float
    ended_epoch: float
    returncode: Optional[int]
    stdout: str
    stderr: str
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.returncode == 0

    def record(self) -> dict[str, Any]:
        return asdict(self)


Runner = Callable[..., subprocess.CompletedProcess]
Spawner = Callable[..., Any]


def events_args(since: float, until: Optional[float] = None) -> list[str]:
    """`docker events` arguments for the two containers and EVENT_TYPES.

    nvml-exporter is the first filter so the command never matches the pattern
    stack_up.sh and run_experiment.sh use to stop their own watcher.
    """
    args = ["events", "--since", str(math.floor(since))]
    if until is not None:
        args += ["--until", str(math.ceil(until) + 1)]
    args += ["--filter", f"container={EXPORTER}", "--filter", f"container={VLLM}"]
    for event in EVENT_TYPES:
        args += ["--filter", f"event={event}"]
    return args + ["--format", "{{json .}}"]


class EventStream:
    """`docker events` followed into a file for the length of a run.

    The daemon replays past events from a bounded buffer, so a capture made only
    after a long run can miss early events. Following them live does not.
    """

    def __init__(self, process: Any, out: Any, err: Any, argv: list[str],
                 started_epoch: float, clock: Callable[[], float]) -> None:
        self._process, self._out, self._err = process, out, err
        self._clock = clock
        self.record: dict[str, Any] = {"argv": argv, "started_epoch": started_epoch}

    def stop(self) -> dict[str, Any]:
        """Stop following. complete is False if the stream ended on its own."""
        ended_early = self._process.poll() is not None
        if not ended_early:
            self._process.terminate()
            try:
                self._process.wait(timeout=DOCKER_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=DOCKER_TIMEOUT_S)
        self._out.close()
        self._err.close()
        self.record.update(ended_epoch=self._clock(), returncode=self._process.returncode,
                           complete=not ended_early)
        return self.record


class Docker:
    """Runs docker commands. Never raises for a failed command; it records it."""

    def __init__(self, runner: Runner = subprocess.run,
                 clock: Callable[[], float] = time.time,
                 executable: Optional[str] = None,
                 spawner: Spawner = subprocess.Popen) -> None:
        self._runner = runner
        self._clock = clock
        self._executable = executable
        self._spawner = spawner

    def follow_events(self, since: float, path: Any) -> EventStream:
        """Start following events into path; its stderr goes to path + .stderr.

        Raises:
            DockerError: if the follower cannot be started.
        """
        argv = [self._docker(), *events_args(since)]
        out = open(path, "x")
        err = open(f"{path}.stderr", "x")
        try:
            process = self._spawner(argv, stdout=out, stderr=err, text=True)  # nosec B603
        except OSError as exc:
            out.close()
            err.close()
            raise DockerError(f"cannot follow docker events: {exc}") from exc
        return EventStream(process, out, err, argv, self._clock(), self._clock)

    def _docker(self) -> str:
        if self._executable is None:
            found = shutil.which("docker")
            if found is None:
                raise DockerError("docker not found on PATH")
            self._executable = found
        return self._executable

    def run(self, *args: str, timeout: float = DOCKER_TIMEOUT_S) -> CommandResult:
        if args[0] in {"update", "start", "exec", "pause", "unpause"}:
            # Pin the operation to the inspected ID, even if Compose replaces
            # a named container between inspection and the Docker command.
            index = 2 if args[0] == "update" else 1
            target = args[index]
            state = self.state(target)
            if state["project"] != "monitoring" or not state["id"]:
                raise DockerError(f"refusing to modify {target}: unverified dev container")
            args = (*args[:index], state["id"], *args[index + 1:])
        argv = [self._docker(), *args]
        started = self._clock()
        try:
            done = self._runner(argv, capture_output=True, text=True,  # nosec B603 - list argv, no shell
                                timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return CommandResult(argv, started, self._clock(), None, "", "",
                                 f"{type(exc).__name__}: {exc}")
        return CommandResult(argv, started, self._clock(), done.returncode,
                             done.stdout or "", done.stderr or "")

    def daemon_epoch(self) -> Optional[float]:
        """Use the daemon's own time to order evidence from Docker events."""
        result = self.run("info", "--format", "{{.SystemTime}}")
        if not result.ok:
            return None
        try:
            stamp = dt.datetime.fromisoformat(result.stdout.strip().replace("Z", "+00:00"))
            return stamp.timestamp() if stamp.tzinfo is not None else None
        except (ValueError, OverflowError, OSError):
            return None

    def state(self, container: str) -> dict[str, Any]:
        """The facts of one container that the protocol decides on.

        Raises:
            DockerError: if docker cannot report them.
        """
        result = self.run("inspect", container)
        if not result.ok:
            raise DockerError(f"docker inspect {container} failed: "
                              f"{result.error or result.stderr.strip() or result.returncode}")
        try:
            info = json.loads(result.stdout)[0]
            state = info["State"]
            return {
                "id": info.get("Id"),
                "project": (info["Config"].get("Labels") or {}).get("com.docker.compose.project"),
                "status": state["Status"],
                "paused": bool(state["Paused"]),
                "running": bool(state["Running"]),
                "exit_code": state.get("ExitCode"),
                "oom_killed": state.get("OOMKilled"),
                "started_at": state.get("StartedAt"),
                "restart_count": int(info["RestartCount"]),
                "restart_policy": info["HostConfig"]["RestartPolicy"]["Name"],
                "env": list(info.get("Config", {}).get("Env") or []),
                "image": info.get("Image"),
            }
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise DockerError(f"docker inspect {container}: unexpected output ({exc})") from exc


# ── Injection ─────────────────────────────────────────────────────────────────

def inject_f1(docker: Docker) -> dict[str, Any]:
    """Kill vLLM's engine worker once. Records the attempt only."""
    boundary = docker.daemon_epoch()
    result = docker.run(*F1_ARGS)
    return {"fault": "f1", "attempted": True, "attempt_epoch": result.started_epoch,
            "daemon_before_attempt": boundary, "kill": result.record()}


def inject_f2a(docker: Docker, pause_s: float, stop: threading.Event) -> dict[str, Any]:
    """Pause the exporter, hold for pause_s, unpause. The unpause always runs.

    The hold ends early if stop is set (the run ended first); that is recorded as
    an interruption, with the pause actually held.
    """
    record: dict[str, Any] = {"fault": "f2a", "attempted": True, "pause_s_planned": pause_s}
    record["daemon_before_attempt"] = docker.daemon_epoch()
    pause = docker.run("pause", EXPORTER)
    record["attempt_epoch"] = pause.started_epoch
    record["pause"] = pause.record()
    try:
        record["paused_observed"] = _observe(docker, EXPORTER, "paused")
        if pause.ok:
            interrupted = stop.wait(pause_s)
            record["interrupted"] = interrupted
    finally:
        restore = ensure_exporter_running(docker)
        record["unpause"] = restore["unpause"]
        record["unpaused_observed"] = restore["paused_after"] is False
        record["pause_held_s"] = (
            restore["unpause"]["started_epoch"] - pause.ended_epoch
            if restore["unpause"] is not None and pause.ok else None)
    return record


def _observe(docker: Docker, container: str, key: str) -> Optional[bool]:
    """A state flag, or None when docker cannot report it."""
    try:
        return docker.state(container)[key]
    except DockerError:
        return None


def ensure_exporter_running(docker: Docker) -> dict[str, Any]:
    """Unpause the exporter if it is paused, and report what was observed.

    Returns:
        paused_before, the unpause command (None if not needed), paused_after.
        paused_* is None when docker could not report it.
    """
    before = _observe(docker, EXPORTER, "paused")
    unpause = None
    if before is not False:
        unpause = docker.run("unpause", EXPORTER).record()
    return {"paused_before": before, "unpause": unpause,
            "paused_after": _observe(docker, EXPORTER, "paused")}


def set_restart_policy(docker: Docker, policy: str) -> dict[str, Any]:
    """Set vllm's restart policy and read it back.

    Raises:
        DockerError: if the policy read back is not the one set.
    """
    update = docker.run("update", f"--restart={policy}", VLLM)
    observed = docker.state(VLLM)["restart_policy"]
    record = {"requested": policy, "update": update.record(), "observed": observed}
    if observed != policy:
        raise DockerError(f"vllm restart policy is {observed!r} after setting {policy!r}")
    return record


# ── Evidence ──────────────────────────────────────────────────────────────────

def capture_events(docker: Docker, since: float, until: float) -> CommandResult:
    """vllm and exporter events between two epochs, replayed after the fact.

    Only a fallback for a failed EventStream: the daemon's replay buffer is
    bounded, so early events of a long run can be missing.
    """
    return docker.run(*events_args(since, until))


def capture_logs(docker: Docker, since: float, until: float) -> CommandResult:
    """vllm's container log between two epochs (no following)."""
    return docker.run("logs", "--timestamps", "--since", str(math.floor(since)),
                      "--until", str(math.ceil(until) + 1), VLLM)


def parse_events(text: str) -> list[dict[str, Any]]:
    """Events as {container, action, epoch}; lines that are not events are dropped.

    Raises:
        ValueError: if a line is not JSON.
    """
    events = []
    for line in text.splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        attributes = (raw.get("Actor") or {}).get("Attributes") or {}
        action = raw.get("Action") or raw.get("status")
        if "timeNano" in raw:
            epoch = raw["timeNano"] / 1e9
        elif "time" in raw:
            epoch = float(raw["time"])
        else:
            continue
        events.append({"container": attributes.get("name"), "action": action, "epoch": epoch})
    return events


def _after(events: Sequence[dict[str, Any]], container: str, action: str,
           epoch: float) -> list[dict[str, Any]]:
    # Docker reports event times to the nanosecond, the attempt to the
    # microsecond: compare at whole seconds so an event in the attempt's own
    # second counts.
    return [e for e in events if e["container"] == container and e["action"] == action
            and e["epoch"] >= math.floor(epoch)]


def confirm(fault: str, restart_policy: str, injection: Optional[dict[str, Any]],
            events: Optional[Sequence[dict[str, Any]]],
            vllm_before: Optional[dict[str, Any]],
            vllm_after: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Decide from evidence whether a planned fault happened.

    Args:
        fault: The planned fault: none, f1 or f2a.
        restart_policy: The restart policy observed on vllm for the run.
        injection: The injection record, or None if nothing was attempted.
        events: Parsed container events for the run, or None if not captured.
        vllm_before: vllm's state before the run.
        vllm_after: vllm's state after the run, before any cleanup.

    Returns:
        status (confirmed, not_confirmed, not_attempted, not_evaluable or
        not_applicable), the individual checks, and the reasons for the status.
    """
    if fault not in FAULTS:
        raise ValueError(f"unknown fault {fault!r}")
    observed: dict[str, Any] = {}
    if events is not None:
        observed = {
            "vllm_die_events": len([e for e in events
                                    if e["container"] == VLLM and e["action"] == "die"]),
            "exporter_pause_events": len([e for e in events
                                          if e["container"] == EXPORTER
                                          and e["action"] == "pause"]),
        }
    if fault == "none":
        return {"status": NOT_APPLICABLE, "checks": {}, "observed": observed, "reasons": []}
    if not injection or not injection.get("attempted"):
        reason = (injection or {}).get("reason", "no injection was attempted")
        return {"status": NOT_ATTEMPTED, "checks": {}, "observed": observed,
                "reasons": [reason]}

    epoch = injection.get("daemon_before_attempt")
    if epoch is None:
        events = None
    checks: dict[str, Optional[bool]] = {}
    if fault == "f1":
        checks["die_event_after_attempt"] = (
            None if events is None else bool(_after(events, VLLM, "die", epoch)))
        before = vllm_before["restart_count"] if vllm_before else None
        after = vllm_after["restart_count"] if vllm_after else None
        if restart_policy == DISABLED_POLICY:
            checks["restart_count_unchanged"] = (
                None if before is None or after is None else after == before)
            checks["exited_after_run"] = (
                None if vllm_after is None else vllm_after["status"] == "exited")
        else:
            checks["restart_count_increased"] = (
                None if before is None or after is None else after > before)
    else:
        checks["pause_command_ok"] = injection["pause"]["error"] is None and \
            injection["pause"]["returncode"] == 0
        checks["paused_observed"] = injection.get("paused_observed")
        checks["held_for_planned_time"] = not injection.get("interrupted", True)
        checks["unpause_observed"] = injection.get("unpaused_observed")
        checks["pause_event_after_attempt"] = (
            None if events is None else bool(_after(events, EXPORTER, "pause", epoch)))
        checks["unpause_event_after_attempt"] = (
            None if events is None else bool(_after(events, EXPORTER, "unpause", epoch)))

    if fault == "f1" and injection["kill"]["returncode"] != 0:
        checks["kill_command_ok"] = False
    failed = [name for name, value in checks.items() if value is False]
    unknown = [name for name, value in checks.items() if value is None]
    if failed:
        status = NOT_CONFIRMED
    elif unknown:
        status = NOT_EVALUABLE
    else:
        status = CONFIRMED
    reasons = [f"{name} failed" for name in failed] + [f"{name} unknown" for name in unknown]
    return {"status": status, "checks": checks, "observed": observed, "reasons": reasons}
