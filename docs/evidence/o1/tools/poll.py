"""O1 pollers (1 s). Usage: poll.py grafana|prometheus OUT.jsonl STOPFILE
Grafana: POST /api/ds/query with the panel's PromQL through the Prometheus datasource (basic auth admin, password read
from monitoring/.env, never printed). Prometheus: GET /api/v1/query sum(vllm:request_success_total)."""
import base64, json, sys, time, urllib.request, urllib.parse
from pathlib import Path
kind, out, stop = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
EXPR = "rate(vllm:request_success_total[1m])"
def pw():
    for l in (Path.home()/"LLM-Graduation-Project/monitoring/.env").read_text().splitlines():
        if l.startswith("GRAFANA_ADMIN_PASSWORD="): return l.split("=",1)[1].strip().strip("\"'")
    sys.exit("GRAFANA_ADMIN_PASSWORD missing")
AUTH = "Basic " + base64.b64encode(f"admin:{pw()}".encode()).decode() if kind == "grafana" else None
def grafana(now_ms):
    body = {"queries": [{"refId": "A", "datasource": {"type": "prometheus", "uid": "PBFA97CFB590B2093"}, "expr": EXPR,
                         "range": True, "instant": False, "intervalMs": 1000, "maxDataPoints": 61}],
            "from": str(now_ms - 60000), "to": str(now_ms)}
    req = urllib.request.Request("http://localhost:3000/api/ds/query", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": AUTH})
    d = json.load(urllib.request.urlopen(req, timeout=5))
    frames = d["results"]["A"].get("frames", [])
    if not frames or not frames[0]["data"]["values"] or not frames[0]["data"]["values"][0]:
        return {"points": 0}
    ts, vals = frames[0]["data"]["values"][0], frames[0]["data"]["values"][1]
    return {"points": len(ts), "last_ts_ms": ts[-1], "last_value": vals[-1]}
def prometheus():
    q = urllib.parse.urlencode({"query": "sum(vllm:request_success_total)"})
    d = json.load(urllib.request.urlopen(f"http://localhost:9090/api/v1/query?{q}", timeout=5))
    r = d["data"]["result"]
    return {"sample_ts": r[0]["value"][0], "value": float(r[0]["value"][1])} if r else {"value": None}
with out.open("x") as f:
    while not stop.exists():
        t0m, t0w = time.monotonic(), time.time()
        rec = {"wall": t0w, "mono": t0m}
        try:
            rec.update(grafana(int(t0w * 1000)) if kind == "grafana" else prometheus())
        except Exception as e:                      # never echo request bodies (auth header)
            rec["error"] = type(e).__name__ + ": " + str(e)[:120]
        rec["wall_done"], rec["mono_done"] = time.time(), time.monotonic()
        f.write(json.dumps(rec) + "\n"); f.flush()
        time.sleep(max(0.0, 1.0 - (time.monotonic() - t0m)))
