"""Tests for o1_delay.py. All timings are synthetic; none is a measurement."""
import http.server
import json
import threading

import pytest

import o1_delay as o1

T0 = 1_000_000.0
RATE = 1 / 60


def records(n=10, spacing=75.0):
    return [{"metadata": {"request_end_ns": int((T0 + spacing * k) * 1e9)}} for k in range(n)]


def page_events(n=10, spacing=75.0, delay=12.0, paint=0.2, skip=()):
    """The page's responses and repaints: request k shows ``delay`` s after it completed."""
    events = [{"kind": "alive", "at": T0 - 5 + t} for t in range(int(spacing * n) + 10)]
    for k in range(n):
        at = T0 + spacing * k
        value = 0.0 if k in skip else RATE
        events += [{"kind": "data", "at": at + delay, "interval_ms": 15000,
                    "points": [[at - 13, 0.0], [at + 2, value]]},
                   {"kind": "paint", "at": at + delay + paint, "hash": k}]
    return sorted(events, key=lambda e: e["at"])


def query_rows(n=10, spacing=75.0):
    rows = []
    for t in range(int(spacing * n)):
        at = T0 + t + 0.5
        k = int(t // spacing)
        since = at - (T0 + spacing * k)
        rows.append({"wall": at, "wall_done": at + 0.02,
                     "points": [[at, RATE if 1 <= since <= 60 else 0.0]]})
    return rows


def counter_rows(n=10, spacing=75.0):
    return [{"wall": T0 - 2, "wall_done": T0 - 1.9, "value": 1.0}] + [
        {"wall": T0 + t + 0.5, "wall_done": T0 + t + 0.52,
         "value": 1.0 + int((t - 1) // spacing) + 1 if t >= 1 else 1.0}
        for t in range(int(spacing * n))]


def run(recs=None, events=None, warmup=T0 - 75, spacing=75.0):
    return o1.analyse(recs if recs is not None else records(spacing=spacing), warmup,
                      events if events is not None else page_events(spacing=spacing),
                      query_rows(spacing=spacing), counter_rows(spacing=spacing))


def test_all_matched_within_target_is_met():
    report = run()
    assert report["result"] == "MET" and report["reasons"] == []
    assert report["measures"]["dashboard"] == {"matched": 10, "of": 10, "median_s": 12.2, "max_s": 12.2}
    assert report["measures"]["grafana"]["matched"] == 10
    assert report["measures"]["prometheus"] == {"matched": 10, "of": 10, "median_s": 1.52, "max_s": 1.52}
    assert report["panel"]["smallest_point_spacing_s"] == 15


def test_delay_over_target_is_not_met():
    assert run(events=page_events(delay=24.0))["result"] == "NOT_MET"


def test_unmatched_request_is_never_met():
    report = run(events=page_events(skip={3}))
    assert report["result"] == "NOT_EVALUABLE"
    assert report["requests"][3]["dashboard_delay_s"] is None
    assert report["measures"]["dashboard"]["matched"] == 9


def test_response_without_repaint_is_not_visible():
    events = [e for e in page_events() if e["kind"] != "paint"]
    report = run(events=events)
    assert report["measures"]["dashboard"]["matched"] == 0
    assert report["result"] == "NOT_EVALUABLE"


def test_repaint_before_the_response_does_not_count():
    done, limit = T0, T0 + 75
    events = [{"kind": "paint", "at": T0 + 1}, {"kind": "data", "at": T0 + 5, "points": [[T0 + 2, RATE]]},
              {"kind": "paint", "at": T0 + 5.3}]
    assert o1.match_dashboard(events, done, limit) == T0 + 5.3


def test_points_older_than_the_request_do_not_count():
    assert not o1.shows([[T0 - 1, RATE]], T0, T0 + 75)
    assert not o1.shows([[T0 + 1, RATE / 4]], T0, T0 + 75)


def test_30_s_spacing_is_refused_as_overlapping():
    report = run(events=page_events(spacing=30.0), spacing=30.0)
    assert report["result"] == "NOT_EVALUABLE"
    assert report["measures"]["dashboard"]["matched"] <= 1
    assert any("after the previous one" in r for r in report["reasons"])


def test_warmup_too_close_blocks_the_first_request():
    report = run(warmup=T0 - 20)
    assert report["requests"][0]["dashboard_delay_s"] is None
    assert report["result"] == "NOT_EVALUABLE"


def test_failed_request_and_wrong_count():
    recs = records()
    recs[4]["error"] = {"message": "x"}
    report = run(recs=recs)
    assert report["result"] == "NOT_EVALUABLE"
    assert any("9 completed of 10" in r for r in report["reasons"])
    assert run(recs=[])["result"] == "NOT_EVALUABLE"


def test_watcher_gap_blocks_met():
    events = [e for e in page_events() if not (e["kind"] == "alive" and T0 + 100 < e["at"] < T0 + 120)]
    assert run(events=events)["result"] == "NOT_EVALUABLE"


def test_frame_points():
    body = {"results": {"A": {"frames": [
        {"data": {"values": [[1000, 2000], [0.0, 0.5]]}}, {"data": {"values": [[2000], [0.2]]}},
        {"data": {"values": []}}]}}}
    assert o1.frame_points(body) == [[1.0, 0.0], [2.0, 0.5]]
    with pytest.raises(o1.O1Error):
        o1.frame_points({"results": {"A": {"error": "bad"}}})


def test_panel_expression_comes_from_the_dashboard():
    assert o1.panel_expr() == "rate(vllm:request_success_total[1m])"


def test_poll_logs_errors_without_their_text(tmp_path):
    stop = tmp_path / "STOP"

    def query(_wall):
        stop.touch()
        raise ValueError("password=secret")
    o1.poll(tmp_path / "out.jsonl", stop, query, period=0.0)
    text = (tmp_path / "out.jsonl").read_text()
    assert json.loads(text)["error"] == "ValueError" and "secret" not in text


def test_analyse_dir_writes_once(tmp_path):
    (tmp_path / "aiperf").mkdir()
    dump = lambda rows: "\n".join(json.dumps(r) for r in rows) + "\n"
    (tmp_path / "aiperf/profile_export.jsonl").write_text(dump(records()))
    (tmp_path / "warmup_end.txt").write_text(f"{T0 - 75}\n")
    (tmp_path / "dashboard.jsonl").write_text(dump(page_events(skip={2})))
    (tmp_path / "grafana.jsonl").write_text(dump(query_rows()))
    (tmp_path / "prometheus.jsonl").write_text(dump(counter_rows()))
    assert o1.main(["analyse", str(tmp_path)]) == 1
    assert "UNMATCHED" in (tmp_path / "o1_per_request.csv").read_text()
    assert o1.main(["analyse", str(tmp_path)]) == 2      # does not overwrite


PAGE = """<!doctype html><div data-testid="data-testid Panel header Successful Requests/s">
<canvas width=300 height=100></canvas></div><script>
const expr = "rate(vllm:request_success_total[1m])";
async function refresh() {
  const r = await fetch('QUERY_PATH?ds_type=prometheus', {method: 'POST',
    body: JSON.stringify({queries: [{expr, intervalMs: 15000}]})});
  const v = (await r.json()).results.A.frames[0].data.values[1][0];
  setTimeout(() => {
    const c = document.querySelector('canvas').getContext('2d');
    c.clearRect(0, 0, 300, 100); c.fillStyle = 'green'; c.fillRect(0, 0, 300, v > 0 ? 90 : 5);
  }, 200);
}
refresh(); setInterval(refresh, 1000);
</script>"""


@pytest.mark.parametrize("query_path", ["/api/ds/query", "api/ds/query"])
def test_watcher_in_a_real_browser(tmp_path, query_path):
    """A stand-in page, not Grafana: checks the fetch hook, canvas watch and log.

    Grafana 13.3.2 fetches the relative form, without a leading slash.
    """
    api = pytest.importorskip("playwright.sync_api")
    stop, calls = tmp_path / "STOP", []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, text, kind):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(text.encode())

        def do_GET(self):
            self._send(PAGE.replace("QUERY_PATH", query_path), "text/html")

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            calls.append(1)
            if len(calls) == 6:
                stop.touch()
            value = 0.0167 if len(calls) >= 3 else 0.0
            self._send(json.dumps({"results": {"A": {"frames": [
                {"data": {"values": [[1000 * len(calls)], [value]]}}]}}}), "application/json")

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with api.sync_playwright() as play:
            try:
                browser = play.chromium.launch()
            except api.Error:
                pytest.skip("no browser installed")
            page = browser.new_context().new_page()
            o1.watch(page, f"http://127.0.0.1:{server.server_port}/", o1.panel_expr(),
                     tmp_path / "out.jsonl", stop, tmp_path / "shots")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
    events = o1.read_jsonl(tmp_path / "out.jsonl")
    risen = next(e for e in events if e["kind"] == "data" and e["points"][0][1] > 0)
    paint = next(e for e in events if e["kind"] == "paint" and e["at"] >= risen["at"])
    assert risen["interval_ms"] == 15000
    assert 0.15 <= paint["at"] - risen["at"] < 0.9        # the page repaints 0.2 s after its data
    assert list((tmp_path / "shots").glob("panel_*.png"))
