#!/usr/bin/env python3
"""O1 request-to-dashboard delay: observers and analysis (#115).

Three measures per completed request, all against its AIPerf completion time:

* dashboard (acceptance measure): a headless browser keeps the unchanged vLLM
  dashboard open. The page's own refreshes fetch the panel's data; the delay ends
  at the first repaint of the panel's canvas after a response that holds the request.
* grafana: the panel's query sent through Grafana's API once a second, 1 s step.
* prometheus (reference): the success counter polled once a second.

Usage:
    o1_delay.py poll-prometheus OUT.jsonl STOPFILE
    o1_delay.py poll-grafana OUT.jsonl STOPFILE
    o1_delay.py watch-dashboard OUT.jsonl STOPFILE --shots DIR
    o1_delay.py analyse RUN_DIR

Rules are in monitoring/O1_DELAY.md. Nothing is defaulted: a request that cannot be
matched is reported as unmatched, and an incomplete run is never reported as met.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import statistics
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

MONITORING = Path(__file__).resolve().parents[1]
DASHBOARD = MONITORING / "grafana/provisioning/dashboards/vllm_dashboard.json"
PANEL = "Successful Requests/s"
GRAFANA = "http://localhost:3000"
PROMETHEUS = "http://localhost:9090"
COUNTER = "sum(vllm:request_success_total)"

EXPECTED = 10
TARGET_S = 20.0
WINDOW_S = 60.0              # the panel's rate(...[1m]) window
RISE = 0.5 / WINDOW_S        # half of one completion's contribution to that rate
GUARD_S = 5.0                # the previous request must have left the window


class O1Error(Exception):
    """An input is missing or unusable."""


def panel_expr(path: Path = DASHBOARD) -> str:
    """The panel's PromQL, read from the provisioned dashboard."""
    found = [p for p in json.loads(path.read_text())["panels"] if p.get("title") == PANEL]
    if len(found) != 1 or len(found[0].get("targets", [])) != 1:
        raise O1Error(f"{path.name}: expected one {PANEL!r} panel with one query")
    return found[0]["targets"][0]["expr"]


def password() -> str:
    """Grafana admin password from monitoring/.env; never printed."""
    for line in (MONITORING / ".env").read_text().splitlines():
        if line.startswith("GRAFANA_ADMIN_PASSWORD="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise O1Error("GRAFANA_ADMIN_PASSWORD not found in monitoring/.env")


def frame_points(body: dict[str, Any]) -> list[list[float]]:
    """[[time_s, value], ...] from a Grafana query response; the largest series wins."""
    points: dict[float, float] = {}
    for result in body.get("results", {}).values():
        if result.get("error"):
            raise O1Error("Grafana query returned an error")
        for frame in result.get("frames", []):
            values = frame["data"]["values"]
            for ts, value in zip(*(values if len(values) == 2 else ([], []))):
                if value is not None:
                    points[ts / 1000] = max(value, points.get(ts / 1000, value))
    return [[t, points[t]] for t in sorted(points)]


# ── Observers ────────────────────────────────────────────────────────────────

def poll(out: Path, stop: Path, query: Callable[[float], dict[str, Any]],
         period: float = 1.0) -> None:
    """Call ``query`` once per period until the stop file exists; log every outcome."""
    with out.open("x") as handle:
        while not stop.exists():
            begun, wall = time.monotonic(), time.time()
            record: dict[str, Any] = {"wall": wall}
            try:
                record.update(query(wall))
            except Exception as exc:  # only the type: a request can hold the password
                record["error"] = type(exc).__name__
            record["wall_done"] = time.time()
            handle.write(json.dumps(record) + "\n")
            handle.flush()
            time.sleep(max(0.0, period - (time.monotonic() - begun)))


def _get(url: str, data: Optional[bytes] = None, auth: Optional[str] = None) -> Any:
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = auth
    request = urllib.request.Request(url, data, headers)
    with urllib.request.urlopen(request, timeout=5) as reply:  # nosec B310 - localhost constants
        return json.load(reply)


def prometheus_query(_wall: float) -> dict[str, Any]:
    url = f"{PROMETHEUS}/api/v1/query?{urllib.parse.urlencode({'query': COUNTER})}"
    result = _get(url)["data"]["result"]
    return {"value": float(result[0]["value"][1]) if result else None}


def grafana_query() -> Callable[[float], dict[str, Any]]:
    """Query function for the panel's expression through Grafana, 1 s step."""
    auth = "Basic " + base64.b64encode(f"admin:{password()}".encode()).decode()
    sources = [s for s in _get(f"{GRAFANA}/api/datasources", auth=auth) if s.get("isDefault")]
    if len(sources) != 1:
        raise O1Error("expected one default datasource")
    source = {"type": sources[0]["type"], "uid": sources[0]["uid"]}
    expr = panel_expr()

    def query(wall: float) -> dict[str, Any]:
        now = int(wall * 1000)
        body = {"from": str(now - 60000), "to": str(now), "queries": [
            {"refId": "A", "datasource": source, "expr": expr, "range": True,
             "instant": False, "intervalMs": 1000, "maxDataPoints": 61}]}
        reply = _get(f"{GRAFANA}/api/ds/query", json.dumps(body).encode(), auth)
        return {"points": frame_points(reply)[-15:]}
    return query


# Runs in the page. Wraps fetch to log the panel's own data responses, and checks the
# panel's canvas on every animation frame to log when its picture changes.
WATCH_JS = """
([expr, title]) => {
  window.__o1 = [];
  const log = (e) => window.__o1.push(e);
  const real = window.fetch;
  window.fetch = async (...args) => {
    const url = String(args[0] && args[0].url || args[0]);
    let sent = args[1] && args[1].body;
    const reply = await real.apply(window, args);
    if (url.includes('/api/ds/query') && typeof sent === 'string') {
      let match = false;
      try { match = JSON.parse(sent).queries.some(q => q.expr === expr); } catch (e) {}
      if (match) {
        const at = Date.now() / 1000;
        let interval = null;
        try { interval = JSON.parse(sent).queries[0].intervalMs; } catch (e) {}
        reply.clone().json().then(
          body => log({kind: 'data', at, status: reply.status, interval_ms: interval, body}),
          () => log({kind: 'data', at, status: reply.status, error: 'not JSON'}));
      }
    }
    return reply;
  };
  let last = null;
  const look = () => {
    const panel = [...document.querySelectorAll('[data-testid]')].find(
      e => e.dataset.testid === 'data-testid Panel header ' + title);
    const canvas = panel && panel.querySelector('canvas');
    if (canvas && canvas.width && canvas.height) {
      const px = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
      let h = 0;
      for (let i = 0; i < px.length; i += 4)
        h = (Math.imul(h, 31) + (px[i] << 16 ^ px[i + 1] << 8 ^ px[i + 2] ^ px[i + 3] << 24)) | 0;
      if (h !== last) { last = h; log({kind: 'paint', at: Date.now() / 1000, hash: h}); }
    }
    requestAnimationFrame(look);
  };
  requestAnimationFrame(look);
}
"""


def watch(page: Any, url: str, expr: str, out: Path, stop: Path, shots: Path) -> None:
    """Keep ``url`` open in ``page`` and log its data responses and repaints."""
    page.add_init_script(f"({WATCH_JS})({json.dumps([expr, PANEL])})")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    shots.mkdir(parents=True, exist_ok=False)
    panel = page.locator(f'[data-testid="data-testid Panel header {PANEL}"]')
    with out.open("x") as handle:
        while not stop.exists():
            events = page.evaluate("() => window.__o1.splice(0)")
            for event in events:
                if event["kind"] == "data" and "body" in event:
                    try:
                        event["points"] = frame_points(event.pop("body"))
                    except (O1Error, KeyError, TypeError) as exc:
                        event.pop("body", None)
                        event["error"] = type(exc).__name__
                handle.write(json.dumps(event) + "\n")
            painted = [e for e in events if e["kind"] == "paint"]
            if painted:
                panel.screenshot(path=str(shots / f"panel_{painted[-1]['at']:.3f}.png"))
            handle.write(json.dumps({"kind": "alive", "at": time.time()}) + "\n")
            handle.flush()
            page.wait_for_timeout(250)


def watch_dashboard(out: Path, stop: Path, shots: Path) -> None:
    """Log in, open the provisioned dashboard as it is, and watch the panel."""
    from playwright.sync_api import sync_playwright  # only this command needs a browser

    uid = json.loads(DASHBOARD.read_text())["uid"]
    with sync_playwright() as play:
        browser = play.chromium.launch()
        # Tall enough for every panel: Grafana draws a panel only when it is on screen.
        context = browser.new_context(viewport={"width": 1600, "height": 2000})
        try:
            status = context.request.post(
                f"{GRAFANA}/login", data={"user": "admin", "password": password()}).status
        except Exception as exc:  # never echo the request, it holds the password
            raise O1Error(f"Grafana login failed: {type(exc).__name__}") from None
        if status != 200:
            raise O1Error(f"Grafana login failed with HTTP {status}")
        # No from/to/refresh in the URL: the dashboard's own 1 h range and 10 s refresh apply.
        watch(context.new_page(), f"{GRAFANA}/d/{uid}?orgId=1&kiosk", panel_expr(), out, stop, shots)
        browser.close()


# ── Analysis ─────────────────────────────────────────────────────────────────

def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise O1Error(f"{path.name} not found")
    try:
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    except ValueError as exc:
        raise O1Error(f"{path.name}: not JSON lines") from exc


def completions(records: Sequence[dict[str, Any]]) -> list[float]:
    """Completion times in seconds of the requests that finished without error."""
    times = []
    for record in records:
        meta = record.get("metadata") or {}
        if record.get("error") or meta.get("error") or meta.get("was_cancelled"):
            continue
        times.append(meta["request_end_ns"] / 1e9)
    return sorted(times)


def shows(points: Sequence[Sequence[float]], done: float, limit: float) -> bool:
    """True if a point from the request's own interval holds its rate."""
    return any(done <= t < limit and value >= RISE for t, value in points)


def match_query(rows: Sequence[dict[str, Any]], done: float, limit: float) -> Optional[float]:
    for row in rows:
        if row["wall"] >= done and row["wall_done"] < limit and shows(row.get("points", []), done, limit):
            return row["wall_done"]
    return None


def match_dashboard(events: Sequence[dict[str, Any]], done: float, limit: float) -> Optional[float]:
    """First repaint at or after the first page response that shows the request."""
    arrived = next((e["at"] for e in events if e["kind"] == "data" and done <= e["at"] < limit
                    and shows(e.get("points", []), done, limit)), None)
    if arrived is None:
        return None
    return next((e["at"] for e in events if e["kind"] == "paint" and arrived <= e["at"] < limit), None)


def match_counter(rows: Sequence[dict[str, Any]], done: float, limit: float) -> Optional[float]:
    before = [r for r in rows if r["wall_done"] < done and "error" not in r]
    if not before:
        return None
    base = before[-1].get("value") or 0.0
    for row in rows:
        if row["wall"] >= done and row["wall_done"] < limit and (row.get("value") or 0.0) > base:
            return row["wall_done"]
    return None


def summarise(delays: Sequence[Optional[float]]) -> dict[str, Any]:
    seen = [d for d in delays if d is not None]
    return {"matched": len(seen), "of": len(delays),
            "median_s": round(statistics.median(seen), 3) if seen else None,
            "max_s": round(max(seen), 3) if seen else None}


def analyse(records: Sequence[dict[str, Any]], warmup_end: float, dashboard: Sequence[dict[str, Any]],
            grafana: Sequence[dict[str, Any]], prometheus: Sequence[dict[str, Any]],
            tail: float = 75.0) -> dict[str, Any]:
    """Per-request delays, summaries and the O1 result.

    MET needs exactly the expected requests, all matched on the rendered dashboard, and a
    maximum within the target. A matched delay over the target is NOT_MET. Anything
    else is NOT_EVALUABLE.
    """
    done = completions(records)
    rows, reasons = [], []
    for k, at in enumerate(done):
        limit = done[k + 1] if k + 1 < len(done) else at + tail
        previous = done[k - 1] if k else warmup_end
        clear = at - previous >= WINDOW_S + GUARD_S
        if not clear:
            reasons.append(f"request {k + 1}: only {at - previous:.1f} s after the previous one")
        seen = {"dashboard": match_dashboard(dashboard, at, limit) if clear else None,
                "grafana": match_query(grafana, at, limit) if clear else None,
                "prometheus": match_counter(prometheus, at, limit)}
        rows.append({"request": k + 1, "completed_at": round(at, 3),
                     **{f"{name}_delay_s": None if t is None else round(t - at, 3)
                        for name, t in seen.items()}})
    measures = {name: summarise([r[f"{name}_delay_s"] for r in rows])
                for name in ("dashboard", "grafana", "prometheus")}
    main = measures["dashboard"]
    if len(records) != EXPECTED or len(done) != EXPECTED:
        reasons.append(f"{len(done)} completed of {len(records)} records, expected {EXPECTED}")
    if main["matched"] != len(done):
        reasons.append(f"{len(done) - main['matched']} request(s) not matched on the dashboard")
    alive = [e["at"] for e in dashboard if e["kind"] == "alive"]
    gap = max((b - a for a, b in zip(alive, alive[1:])), default=None)
    if gap is None or gap > 5:
        reasons.append(f"dashboard watcher gap {gap} s")
    if main["max_s"] is not None and main["max_s"] > TARGET_S:
        result = "NOT_MET"
    else:
        result = "NOT_EVALUABLE" if reasons else "MET"
    data = [e for e in dashboard if e["kind"] == "data"]
    steps = sorted({round(b[0] - a[0], 3) for e in data
                    for a, b in zip(e.get("points", []), e.get("points", [])[1:])})
    return {"result": result, "reasons": reasons, "target_s": TARGET_S, "measures": measures,
            "requests": rows,
            "panel": {"responses": len(data), "errors": sum("error" in e for e in data),
                      "requested_interval_ms": sorted({e["interval_ms"] for e in data if e.get("interval_ms")}),
                      "smallest_point_spacing_s": steps[0] if steps else None},
            "poll_errors": {"grafana": sum("error" in r for r in grafana),
                            "prometheus": sum("error" in r for r in prometheus)}}


def analyse_dir(run: Path) -> dict[str, Any]:
    """Analyse a run directory written by run_o1_delay.sh; writes two files once."""
    report = analyse(read_jsonl(run / "aiperf/profile_export.jsonl"),
                     float((run / "warmup_end.txt").read_text()),
                     read_jsonl(run / "dashboard.jsonl"), read_jsonl(run / "grafana.jsonl"),
                     read_jsonl(run / "prometheus.jsonl"))
    with (run / "o1_summary.json").open("x") as handle:
        handle.write(json.dumps(report, indent=2) + "\n")
    if report["requests"]:
        with (run / "o1_per_request.csv").open("x", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(report["requests"][0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({k: "UNMATCHED" if v is None else v for k, v in row.items()}
                             for row in report["requests"])
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("poll-prometheus", "poll-grafana", "watch-dashboard"):
        cmd = sub.add_parser(name)
        cmd.add_argument("out", type=Path)
        cmd.add_argument("stop", type=Path)
        if name == "watch-dashboard":
            cmd.add_argument("--shots", type=Path, required=True)
    sub.add_parser("analyse").add_argument("run", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "poll-prometheus":
            poll(args.out, args.stop, prometheus_query)
        elif args.command == "poll-grafana":
            poll(args.out, args.stop, grafana_query())
        elif args.command == "watch-dashboard":
            watch_dashboard(args.out, args.stop, args.shots)
        else:
            report = analyse_dir(args.run)
            print(json.dumps(report, indent=2))
            return 0 if report["result"] == "MET" else 1
    except (O1Error, OSError, ValueError) as exc:
        print(f"o1_delay: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
