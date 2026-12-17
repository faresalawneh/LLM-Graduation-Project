#!/usr/bin/env python3
"""Screenshot the Grafana dashboards and the MLflow page for one run (local tool).

Usage: capture_run.py <mlflow_run_id> <out_dir> [--mlflow-only]

Time range: the AIPerf benchmark start_time/end_time stored in the run's MLflow
artifact profile_export_aiperf.json. The MLflow run's own start/end only cover
the logging step, so they cannot be used. AIPerf writes host local time.

The Grafana password is read from monitoring/.env and sent in a request body
only. It is never printed or passed on a command line.
"""
import contextlib
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = Path.home() / "LLM-Graduation-Project"
LIBS = TOOLS / "libs/usr/lib/x86_64-linux-gnu"
MLFLOW_PORT = 5001
DASHBOARDS = (("vllm-serving", "vllm_dashboard.json"), ("gpu-dcgm", "gpu_dashboard.json"))


def reexec_with_local_libs():
    """The browser needs the locally unpacked libraries."""
    if str(LIBS) not in os.environ.get("LD_LIBRARY_PATH", ""):
        env = dict(os.environ)
        env["LD_LIBRARY_PATH"] = f"{LIBS}:{env.get('LD_LIBRARY_PATH', '')}"
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(TOOLS / "ms-playwright")
        os.execve(sys.executable, [sys.executable, *sys.argv], env)


def run_info(run_id):
    db = sqlite3.connect(f"file:{REPO}/mlruns/mlflow.db?mode=ro", uri=True)
    row = db.execute(
        "select experiment_id, artifact_uri, status from runs where run_uuid=?",
        (run_id,)).fetchone()
    if row is None:
        sys.exit(f"no MLflow run {run_id}")
    experiment_id, uri, status = row
    export = Path(uri.replace("file://", "")) / "profile_export_aiperf.json"
    data = json.loads(export.read_text())
    to_ms = lambda text: int(datetime.fromisoformat(text).timestamp() * 1000)
    return experiment_id, status, to_ms(data["start_time"]), to_ms(data["end_time"])


def host_port(service_port):
    """Host port that compose publishes for a container port."""
    compose = (REPO / "monitoring/docker-compose.yml").read_text()
    match = re.search(rf'"(\d+):{service_port}"', compose)
    if not match:
        sys.exit(f"compose publishes no port for {service_port}")
    return int(match.group(1))


def grafana_password():
    for line in (REPO / "monitoring/.env").read_text().splitlines():
        if line.startswith("GRAFANA_ADMIN_PASSWORD="):
            return line.split("=", 1)[1].strip().strip("\"'")
    sys.exit("GRAFANA_ADMIN_PASSWORD not found in monitoring/.env")


def listening(port):
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) == 0


def panel_titles(filename):
    data = json.loads(
        (REPO / "monitoring/grafana/provisioning/dashboards" / filename).read_text())

    def walk(panels):
        for panel in panels:
            yield panel
            yield from walk(panel.get("panels", []))

    return [p["title"] for p in walk(data["panels"]) if p["type"] not in ("row", "text")]


def panel_state(page, title):
    panel = page.locator(f'[data-testid="data-testid Panel header {title}"]')
    if panel.count() != 1:
        return f"NOT FOUND ({panel.count()} matches)"
    panel.scroll_into_view_if_needed()
    text = panel.inner_text()
    if "No data" in text:
        return "No data"
    if panel.locator('[data-testid="data-testid Panel status error"]').count():
        return "ERROR"
    body = text.replace(title, "", 1).strip()
    if panel.locator("canvas").count() or re.search(r"\d", body):
        return "data"
    return "UNKNOWN (no chart, no number)"


def capture_grafana(browser, out_dir, start_ms, end_ms):
    base = f"http://localhost:{host_port(3000)}"
    context = browser.new_context(viewport={"width": 1600, "height": 1000})
    try:
        response = context.request.post(
            f"{base}/login", data={"user": "admin", "password": grafana_password()})
        status = response.status
    except Exception as exc:  # never echo the request, it holds the password
        sys.exit(f"Grafana login request failed: {type(exc).__name__}")
    if status != 200:
        sys.exit(f"Grafana login failed with HTTP {status}")
    results = {}
    page = context.new_page()
    for uid, filename in DASHBOARDS:
        url = f"{base}/d/{uid}?orgId=1&from={start_ms}&to={end_ms}&kiosk"
        page.set_viewport_size({"width": 1600, "height": 1000})
        page.goto(url, wait_until="networkidle", timeout=60000)
        # Panels render only when visible, so make the window tall enough.
        height = page.evaluate(
            """() => Math.max(...[...document.querySelectorAll(
                 '[data-testid^="data-testid Panel header"], .react-grid-layout')]
                 .map(e => e.getBoundingClientRect().bottom + window.scrollY), 1000)""")
        page.set_viewport_size({"width": 1600, "height": int(min(height + 120, 6000))})
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_timeout(6000)
        results[uid] = {t: panel_state(page, t) for t in panel_titles(filename)}
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_timeout(1000)
        page.screenshot(path=str(out_dir / f"grafana_{uid}.png"), full_page=True)
    context.close()
    return results


LOCK_KEYS = ("override_active", "override_sha256", "model_revision", "tokenizer_revision",
             "hf_hub_offline", "vllm_image_digest", "client_hf_hub_offline",
             "client_tokenizer_revision")
# Logged only by runs made with the AIPerf reader patch.
PATCH_KEYS = ("aiperf_version", "aiperf_patch_active", "aiperf_patch_sha256",
              "stall_guard_seconds", "guard_fired")
# True only if the row holding this parameter name is really on screen (not merely
# in the page: inner scroll areas can hide it). Returns the row's visible text.
ROW_JS = """(key) => {
  const cell = [...document.querySelectorAll('body *')].find(
    e => e.children.length === 0 && e.textContent.trim() === key);
  if (!cell) return null;
  let row = cell;
  while (row.parentElement && row.parentElement.innerText.trim().split(/\\n|\\t/).filter(Boolean).length <= 2) row = row.parentElement;
  const onScreen = el => { const r = el.getBoundingClientRect();
    const x = r.left + Math.min(r.width / 2, 20), top = r.top + 2, bottom = r.bottom - 2;
    return r.width > 0 && [top, bottom].every(y => y >= 0 && y < innerHeight &&
      (hit => hit && (el.contains(hit) || hit.contains(el)))(document.elementFromPoint(x, y))); };
  return {visible: onScreen(cell) && onScreen(row), text: row.innerText};
}"""


def run_params(run_id):
    db = sqlite3.connect(f"file:{REPO}/mlruns/mlflow.db?mode=ro", uri=True)
    return dict(db.execute("select key,value from params where run_uuid=?", (run_id,)))


@contextlib.contextmanager
def mlflow_server(out_dir):
    """The repo's MLflow UI on MLFLOW_PORT, stopped again if started here."""
    if listening(MLFLOW_PORT):
        yield
        return
    env = {**os.environ, "MLFLOW_DISABLE_TELEMETRY": "true", "DO_NOT_TRACK": "true"}
    env.pop("LD_LIBRARY_PATH", None)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    with open(out_dir / f"mlflow_ui_server_{stamp}.log", "x") as log:
        server = subprocess.Popen(
            ["bash", str(REPO / "monitoring/mlflow_ui.sh"), str(MLFLOW_PORT)],
            stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    try:
        for _ in range(90):
            if listening(MLFLOW_PORT):
                break
            time.sleep(1)
        else:
            sys.exit("MLflow UI did not start")
        yield
    finally:
        os.killpg(server.pid, signal.SIGTERM)
        server.wait(timeout=30)


def capture_mlflow(browser, out_dir, experiment_id, run_id):
    """Screenshot the run page until every lock parameter has been seen on screen.

    Waits for page content, not for a quiet network: MLflow 3.14 leaves a
    telemetry worker request open, so the network never goes idle.
    """
    params = run_params(run_id)
    absent = [k for k in LOCK_KEYS if k not in params]
    if absent:
        sys.exit(f"run {run_id[:8]} has no lock parameter(s): {absent}")
    wanted = [*LOCK_KEYS, *(k for k in PATCH_KEYS if k in params)]
    if list(out_dir.glob("mlflow_run_p*.png")):
        sys.exit(f"{out_dir} already holds MLflow shots; nothing is overwritten")
    with mlflow_server(out_dir):
        page = browser.new_page(viewport={"width": 1600, "height": 2000})
        page.goto(
            f"http://localhost:{MLFLOW_PORT}/#/experiments/{experiment_id}/runs/{run_id}",
            wait_until="domcontentloaded", timeout=90000)
        page.wait_for_function(
            "(need) => need.every(t => document.body.innerText.includes(t))",
            arg=[run_id, "Parameters (", *wanted], timeout=90000)
        page.wait_for_timeout(3000)
        shown, shots, pending = {}, [], list(wanted)

        def shoot():
            seen_now = {}
            for key in pending:
                row = page.evaluate(ROW_JS, key)
                if row and row["visible"]:
                    seen_now[key] = row["text"]
            if not seen_now and shots:
                return
            name = f"mlflow_run_p{len(shots) + 1}.png"
            page.screenshot(path=str(out_dir / name))
            shots.append(name)
            for key, text in seen_now.items():
                value = re.sub(r"\s+", "", params[key])
                shown[key] = {"shot": name, "value": params[key],
                              "value_in_row": value in re.sub(r"\s+", "", text)}
                pending.remove(key)

        shoot()  # the top of the page: run name, ID, status and tags
        while pending:
            before = len(pending)
            page.get_by_text(pending[0], exact=True).first.evaluate(
                "e => e.scrollIntoView({block: 'center'})")  # 'start' hid rows under the sticky header
            page.wait_for_timeout(1000)
            shoot()
            if len(pending) == before:
                break
        page.close()
    return {"run_id": run_id, "shots": shots, "params_on_screen": shown,
            "params_not_on_screen": pending}


def main():
    mlflow_only = sys.argv[3:] == ["--mlflow-only"]
    if len(sys.argv) != 3 and not mlflow_only:
        sys.exit(__doc__)
    reexec_with_local_libs()
    run_id, out_dir = sys.argv[1], Path(sys.argv[2]).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    experiment_id, status, start_ms, end_ms = run_info(run_id)
    from playwright.sync_api import sync_playwright

    with sync_playwright() as play:
        browser = play.chromium.launch()
        panels = None if mlflow_only else capture_grafana(browser, out_dir, start_ms, end_ms)
        mlflow_page = capture_mlflow(browser, out_dir, experiment_id, run_id)
        browser.close()
    summary = {"run_id": run_id, "mlflow_status": status, "from_ms": start_ms,
               "to_ms": end_ms, "panels": panels, "mlflow_page": mlflow_page}
    name = "mlflow_capture.json" if mlflow_only else "panels.json"
    with open(out_dir / name, "x") as handle:
        json.dump(summary, handle, indent=2)
    print(json.dumps(summary, indent=2))
    bad = mlflow_page["params_not_on_screen"] + [
        k for k, v in mlflow_page["params_on_screen"].items() if not v["value_in_row"]]
    if bad:
        sys.exit(f"MLflow page check failed for: {bad}")


if __name__ == "__main__":
    main()
