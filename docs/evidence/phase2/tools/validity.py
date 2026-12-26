#!/usr/bin/env python3
"""Checks of docs/PHASE2_RUNBOOK.md section 4 for one run. Read-only. Written before any Phase 2 run.
Usage: validity.py KIND ART_DIR VLLM_LOG CONSOLE_LOG STATE_JSON MLFLOW_DB OUT.json
STATE_JSON: {"exit":int,"restarts_before":int,"restarts_after":int,"oom_after":"false","server_model_revision":..,"server_tokenizer_revision":..}
Each check is PASS, FAIL or "not evaluable" (missing evidence). Valid = every check PASS."""
import ast, json, re, sqlite3, sys
from datetime import datetime, timezone
from pathlib import Path
REV = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
EXPECT = {"steady": 72, "burst": 9483}
kind, art, vlog, clog, state, db, out = sys.argv[1], *(Path(a) for a in sys.argv[2:8])
st = json.loads(state.read_text()); n = EXPECT[kind]; checks = {}
def check(name, fn):
    try: ok, detail = fn()
    except Exception as e: ok, detail = None, f"{type(e).__name__}: {e}"
    checks[name] = {"result": "not evaluable" if ok is None else "PASS" if ok else "FAIL", "evidence": detail}
utc = lambda s: datetime.fromtimestamp(s, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
export = json.loads((art/"profile_export_aiperf.json").read_text())
recs = [json.loads(l) for l in (art/"profile_export.jsonl").read_text().splitlines() if l.strip()]
alog = (art/"logs/aiperf.log").read_text(errors="replace"); console = clog.read_text(errors="replace")
vtext = vlog.read_text(errors="replace")
params = metrics = tags = {}; run_id = status = None
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
row = con.execute("select p.run_uuid, r.status from params p join runs r on r.run_uuid=p.run_uuid where p.key='artifact_dir' and p.value=?", (str(art),)).fetchone()
if row:
    run_id, status = row
    params, metrics, tags = (dict(con.execute(f"select key,value from {t} where run_uuid=?", (run_id,))) for t in ("params", "latest_metrics", "tags"))
norm = lambda p: "".join(p) if isinstance(p, list) else p
check("exit 0", lambda: (st["exit"] == 0, st["exit"]))
check("no vLLM restart", lambda: (st["restarts_after"] == st["restarts_before"], [st["restarts_before"], st["restarts_after"]]))
check("no out-of-memory", lambda: (str(st["oom_after"]).lower() == "false" and float(metrics["vllm_oom_killed"]) == 0,
      {"docker OOMKilled": st["oom_after"], "mlflow vllm_oom_killed": metrics.get("vllm_oom_killed")}))
def clock():
    s = json.loads((art/"clock_summary.json").read_text())
    if s.get("clock_skew_max_pct") is None or s["result"] == "not evaluable": return None, s
    return s["result"] == "pass" and s["samples_over_limit"] == 0, s
check("clock skew at most 0.5 % in every sample", clock)
check("0 reader errors", lambda: (alog.count("Failed to load conversation") == 0 and not json.loads((art/"stall_guard.json").read_text())["guard_fired"],
      {"'Failed to load conversation' lines": alog.count("Failed to load conversation"), "stall guard": json.loads((art/"stall_guard.json").read_text())}))
bad = sum(bool(r.get("error")) or bool(r["metadata"].get("was_cancelled")) for r in recs)
check("0 request errors", lambda: (bad == 0 and (export.get("error_request_count") or {"avg": 0})["avg"] == 0, {"records with error or cancelled": bad, "error_summary": export.get("error_summary")}))
check("record count equals the trace", lambda: (len(recs) == n and export["request_count"]["avg"] == n and len({r["metadata"]["conversation_id"] for r in recs}) == n,
      {"records": len(recs), "expected": n}))
def prompts():
    sent = {e["session_id"]: norm(e["payloads"][0]["prompt"]) for e in json.loads((art/"inputs.json").read_text())["data"]}
    got = {}
    for line in vtext.splitlines():
        m = re.search(r"Received request cmpl-([0-9a-f-]{36})-\d+: prompt: (.*), params: SamplingParams\(", line)
        if m: got[m.group(1)] = norm(ast.literal_eval(m.group(2)))
    if not got: return None, "no 'Received request' lines in the vLLM log"
    ids = [(r["metadata"]["x_request_id"], r["metadata"]["conversation_id"]) for r in recs]
    ok = sum(got.get(i) == sent[c] for i, c in ids)
    return ok == n == len(ids), {"matched": ok, "of": len(ids), "extra vLLM requests": len(set(got) - {i for i, _ in ids})}
check("every prompt vLLM received matches the trace", prompts)
def revs():
    v = {"server model": st["server_model_revision"], "server tokenizer": st["server_tokenizer_revision"],
         "client tokenizer (mlflow)": params.get("client_tokenizer_revision"), "server model (mlflow)": params.get("model_revision")}
    if None in v.values(): return None, v
    return all(x == REV for x in v.values()), v
check("revision 989aa79 on server and client", revs)
hub = {k: t.count("huggingface.co") for k, t in (("run log", console), ("aiperf.log", alog))}
check("no Hub request in run log or aiperf.log", lambda: (sum(hub.values()) == 0, {**hub, "vLLM log (not a condition)": vtext.count("huggingface.co")}))
def mlflow_ok():
    if not run_id: return None, "no MLflow run for this artifact directory"
    need = {"status": status, "params": len(params), "metrics": len(metrics), "ttft p95": metrics.get("Time_to_First_Token_ms.p95"), "restarts": metrics.get("vllm_restarts_during_run")}
    if kind == "steady": need["o2_result"] = tags.get("o2_result")
    ok = status == "FINISHED" and all(v is not None for v in need.values()) and need.get("o2_result", "x") != "unavailable"
    return ok, need
check("MLflow run complete" + (", with the O2 result" if kind == "steady" else ""), mlflow_ok)
t, lat = export["time_to_first_token"], export["request_latency"]
ttft = [r["metrics"]["time_to_first_token"]["value"] for r in recs if "time_to_first_token" in r.get("metrics", {})]
ev = sorted([(r["metadata"]["request_start_ns"], 1) for r in recs] + [(r["metadata"]["request_end_ns"], -1) for r in recs])
cur = top = 0
for _, d in ev: cur += d; top = max(top, cur)
start, end = (datetime.fromisoformat(export[k]).timestamp() for k in ("start_time", "end_time"))
res = {"kind": kind, "artifact_dir": art.name, "mlflow_run_id": run_id, "mlflow_status": status, "valid": all(c["result"] == "PASS" for c in checks.values()),
 "window_utc": [utc(start), utc(end)], "requests": len(recs), "errors": bad,
 "ttft_ms": {k: t[k] for k in ("p50", "p95", "p99", "max")}, "latency_p95_ms": lat["p95"],
 "requests_ttft_over_1000ms": sum(v > 1000 for v in ttft), "ttft_values": len(ttft), "max_in_flight": top,
 "restarts_during_run": st["restarts_after"] - st["restarts_before"], "clock_skew_max_pct": (checks["clock skew at most 0.5 % in every sample"]["evidence"] or {}).get("clock_skew_max_pct"),
 "git": {k: params.get(k) for k in ("git_sha", "git_dirty", "stack_env", "max_concurrency", "trace_original_sha256", "vllm_image_digest", "aiperf_version")},
 "o2": {k: v for d in (tags, metrics) for k, v in d.items() if k.startswith("o2")}, "checks": checks}
out.open("x").write(json.dumps(res, indent=2) + "\n")
print(json.dumps({k: v for k, v in res.items() if k != "checks"}, indent=1))
for k, c in checks.items(): print(f"{c['result']:14} {k}: {json.dumps(c['evidence'])[:260]}")
