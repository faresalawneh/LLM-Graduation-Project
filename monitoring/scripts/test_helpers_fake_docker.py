"""A stand-in for the docker CLI, for the fail-closed tests (no tests here). Starts nothing.

FakeDocker keeps the state of the vllm and nvml-exporter containers and answers
the commands fail_closed_faults.py issues. Its __call__ has subprocess.run's
signature, so it is passed to fail_closed_faults.Docker as the runner.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
from typing import Any, Optional


class FakeDocker:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now
        self.calls: list[list[str]] = []
        self.events: list[dict[str, Any]] = []
        self.containers = {
            "vllm": {"Status": "running", "Paused": False, "RestartCount": 3,
                     "Policy": "unless-stopped", "StartedAt": "2026-12-19T10:00:00Z",
                     "Env": ["VLLM_USE_V1=0"]},
            "nvml-exporter": {"Status": "running", "Paused": False, "RestartCount": 0,
                              "Policy": "unless-stopped", "StartedAt": "2026-12-19T09:00:00Z",
                              "Env": ["NVML_EXPORTER_EXTRA_FIELDS=1"]},
        }
        for name, container in self.containers.items():
            container.update(Project="monitoring", Id=name)
        # Behaviour switches for failure cases.
        self.pkill_matches = True       # pkill finds the worker
        self.worker_dies = True         # killing the worker takes the container down
        self.pause_works = True
        self.unpause_works = True
        self.update_works = True
        self.inspect_fails: set[str] = set()
        self.events_fail = False
        self.logs_fail = False
        self.stream_fails = False       # docker events cannot be started
        self.stream_dies = False        # the follower exits on its own
        self.streams: list["FakeStream"] = []

    def popen(self, argv, stdout, stderr, text=True):
        """Stand-in for subprocess.Popen of `docker events` (follow mode)."""
        if self.stream_fails:
            raise FileNotFoundError("docker")
        stream = FakeStream(self, list(argv[1:]), stdout)
        self.streams.append(stream)
        return stream

    def clock(self) -> float:
        self.now += 0.25
        return self.now

    def _event(self, container: str, action: str) -> None:
        self.events.append({"Action": action, "Actor": {"Attributes": {"name": container}},
                            "time": int(self.now), "timeNano": int(self.now * 1e9)})

    def _done(self, argv, code=0, out="", err=""):
        return subprocess.CompletedProcess(argv, code, out, err)

    def __call__(self, argv, capture_output=True, text=True, timeout=None, check=False):
        args = list(argv[1:])
        self.calls.append(args)
        command = args[0]
        if command == "info":
            return self._done(argv, out=dt.datetime.fromtimestamp(self.now, dt.timezone.utc).isoformat())
        if command == "inspect":
            name = args[1]
            if name in self.inspect_fails or name not in self.containers:
                return self._done(argv, 1, err=f"Error: No such object: {name}")
            c = self.containers[name]
            info = [{"State": {"Status": c["Status"], "Paused": c["Paused"],
                               "Running": c["Status"] == "running", "ExitCode": 0,
                               "OOMKilled": False, "StartedAt": c["StartedAt"]},
                     "RestartCount": c["RestartCount"],
                     "HostConfig": {"RestartPolicy": {"Name": c["Policy"]}},
                     "Id": c["Id"], "Config": {"Env": c["Env"],
                     "Labels": {"com.docker.compose.project": c["Project"]}}, "Image": "sha256:img"}]
            return self._done(argv, 0, json.dumps(info))
        if command == "exec":
            if not self.pkill_matches:
                return self._done(argv, 1)
            if self.worker_dies:
                self._kill_vllm()
            return self._done(argv, 0)
        if command == "pause":
            if not self.pause_works:
                return self._done(argv, 1, err="cannot pause")
            self.containers[args[1]]["Paused"] = True
            self.containers[args[1]]["Status"] = "paused"
            self._event(args[1], "pause")
            return self._done(argv)
        if command == "unpause":
            c = self.containers[args[1]]
            if not self.unpause_works or not c["Paused"]:
                return self._done(argv, 1, err="not paused" if not c["Paused"] else "fail")
            c["Paused"] = False
            c["Status"] = "running"
            self._event(args[1], "unpause")
            return self._done(argv)
        if command == "update":
            policy = args[1].split("=", 1)[1]
            if self.update_works:
                self.containers[args[2]]["Policy"] = policy
                return self._done(argv, 0, args[2] + "\n")
            return self._done(argv, 1, err="update failed")
        if command == "start":
            c = self.containers[args[1]]
            c["Status"] = "running"
            self._event(args[1], "start")
            return self._done(argv, 0, args[1] + "\n")
        if command == "events":
            if self.events_fail:
                return self._done(argv, 1, err="events failed")
            since = float(args[args.index("--since") + 1])
            until = float(args[args.index("--until") + 1])
            lines = [json.dumps(e) for e in self.events if since <= e["time"] <= until]
            return self._done(argv, 0, "".join(line + "\n" for line in lines))
        if command == "logs":
            if self.logs_fail:
                return self._done(argv, 1, err="logs failed")
            return self._done(argv, 0, "2026-12-19T10:00:00Z INFO serving\n")
        raise AssertionError(f"unexpected docker command: {args}")

    def _kill_vllm(self) -> None:
        c = self.containers["vllm"]
        self._event("vllm", "die")
        if c["Policy"] == "no":
            c["Status"] = "exited"
        else:
            c["RestartCount"] += 1
            self._event("vllm", "start")


class FakeStream:
    """A followed `docker events`: on terminate it writes what was emitted since."""

    def __init__(self, fake: FakeDocker, args: list[str], out) -> None:
        self.fake, self.args, self.out = fake, args, out
        self.since = float(args[args.index("--since") + 1])
        self.returncode = None
        if fake.stream_dies:
            self.returncode = 1

    def poll(self):
        return self.returncode

    def terminate(self):
        for event in self.fake.events:
            if event["time"] >= self.since:
                self.out.write(json.dumps(event) + "\n")
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9
