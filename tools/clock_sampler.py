#!/usr/bin/env python3
"""Sample CLOCK_MONOTONIC against the Windows host timer during a run (local tool).

Same method as the clock_skew scripts: the host's performance counter, read through one
long-lived PowerShell process, keeping the tightest of 7 round trips per sample.
Usage: clock_sampler.py <out.jsonl> [interval_s=60]     Stop with SIGTERM.
Each line: the skew over the interval since the previous sample, and since the start.
Error per interval: each endpoint is off by at most half its round trip (about 1-2 ms),
so a 60 s interval is measured to within about 0.007 %.
"""
import json, signal, subprocess, sys, threading, time
from datetime import datetime, timezone

PS = ("while($true){$null=[Console]::In.ReadLine(); [Console]::Out.WriteLine(([Diagnostics.Stopwatch]::GetTimestamp()"
      "/[Diagnostics.Stopwatch]::Frequency).ToString('F4',[Globalization.CultureInfo]::InvariantCulture)); [Console]::Out.Flush()}")
stop = threading.Event()
for s in (signal.SIGTERM, signal.SIGINT):
    signal.signal(s, lambda *_: stop.set())


def main():
    out_path, interval = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 60.0
    # its own session: a signal to this tool's group must not kill the timer before the last sample
    ps = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PS], cwd="/mnt/c",
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1, start_new_session=True)

    def sample():
        best = None
        for _ in range(7):
            a = time.monotonic()
            ps.stdin.write("\n"); ps.stdin.flush()
            host = float(ps.stdout.readline())
            b = time.monotonic()
            clocks = (time.clock_gettime(time.CLOCK_REALTIME), time.monotonic(), time.clock_gettime(time.CLOCK_MONOTONIC_RAW))
            if best is None or b - a < best[0]:
                best = (b - a, host, clocks)
            time.sleep(0.05)
        return best

    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pct = lambda new, old, i: ((new[2][i] - old[2][i]) / (new[1] - old[1]) - 1) * 100
    first = prev = sample()
    with open(out_path, "x", buffering=1) as out:
        while True:
            stopping = stop.wait(interval)
            now = sample()
            if now[1] - prev[1] >= 10:  # a shorter final piece is too short to report
                out.write(json.dumps({
                    "from_utc": iso(prev[2][0]), "to_utc": iso(now[2][0]), "from_epoch": prev[2][0], "to_epoch": now[2][0],
                    "host_s": round(now[1] - prev[1], 3), "monotonic_skew_pct": round(pct(now, prev, 1), 3),
                    "monotonic_raw_skew_pct": round(pct(now, prev, 2), 3), "wall_skew_pct": round(pct(now, prev, 0), 3),
                    "monotonic_skew_since_start_pct": round(pct(now, first, 1), 3),
                    "round_trip_ms": [round(prev[0] * 1000, 1), round(now[0] * 1000, 1)]}) + "\n")
                prev = now
            if stopping:
                break
    ps.kill()


if __name__ == "__main__":
    main()
