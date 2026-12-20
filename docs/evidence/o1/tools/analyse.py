"""O1 analysis: applies the matching rules of local/o1/design.txt (fixed before the run).
Usage: analyse.py RUN_DIR  -> RUN_DIR/o1_per_request.csv and a printed summary."""
import csv, json, statistics, sys
from pathlib import Path

run = Path(sys.argv[1])
recs = [json.loads(l) for l in (run / "aiperf/profile_export.jsonl").read_text().splitlines() if l.strip()]
done = []
for r in recs:
    m = r.get("metadata") or {}
    err = r.get("error") or m.get("error")
    done.append({"end_ns": m.get("request_end_ns"), "start_ns": m.get("request_start_ns"), "error": err})
done.sort(key=lambda d: d["end_ns"])
ok = [d for d in done if d["end_ns"] is not None and not d["error"]]

def load(name):
    rows = [json.loads(l) for l in (run / name).read_text().splitlines() if l.strip()]
    return [r for r in rows if "error" not in r]

G = load("poll_grafana.jsonl")
P = load("poll_prometheus.jsonl")
gval = lambda r: float(r["last_value"]) if r.get("points") else 0.0        # empty result counts as 0 (addendum 2)
pval = lambda r: r["value"] if r.get("value") is not None else 0.0        # empty result counts as 0 (addendum 2)
STEP = 0.5 / 60                                                           # half of one completion in a 60 s rate

def first_after(rows, val, c, limit, need):
    before = [r for r in rows if r["wall_done"] < c]
    if not before:
        return None, None
    base = val(before[-1])
    for r in rows:
        if c <= r["wall"] and r["wall_done"] < limit and need(val(r), base):
            return r, base
    return None, base

out = []
for k, d in enumerate(ok, 1):
    c = d["end_ns"] / 1e9
    limit = ok[k]["end_ns"] / 1e9 if k < len(ok) else c + 60
    g, gb = first_after(G, gval, c, limit, lambda v, b: v - b >= STEP)
    p, pb = first_after(P, pval, c, limit, lambda v, b: v > b)
    out.append({
        "k": k, "completion_utc_s": round(c, 3),
        "grafana_obs_s": round(g["wall_done"], 3) if g else "",
        "grafana_value_before": gb, "grafana_value_at_obs": g["last_value"] if g else "",
        "grafana_delay_s": round(g["wall_done"] - c, 3) if g else "UNMATCHED",
        "prometheus_obs_s": round(p["wall_done"], 3) if p else "",
        "prometheus_value_before": pb, "prometheus_value_at_obs": p["value"] if p else "",
        "prometheus_sample_ts": p["sample_ts"] if p else "",
        "prometheus_delay_s": round(p["wall_done"] - c, 3) if p else "UNMATCHED",
    })
with (run / "o1_per_request.csv").open("x", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)

def summ(key):
    v = [r[key] for r in out if isinstance(r[key], float)]
    return {"matched": len(v), "unmatched": len(out) - len(v),
            "median_s": round(statistics.median(v), 3) if v else None, "max_s": round(max(v), 3) if v else None}
summary = {"records": len(done), "completed_ok": len(ok), "errors": len(done) - len(ok),
           "grafana": summ("grafana_delay_s"), "prometheus": summ("prometheus_delay_s"),
           "grafana_polls": len(G), "prometheus_polls": len(P),
           "grafana_poll_errors": sum(1 for l in (run / "poll_grafana.jsonl").read_text().splitlines() if '"error"' in l),
           "prometheus_poll_errors": sum(1 for l in (run / "poll_prometheus.jsonl").read_text().splitlines() if '"error"' in l)}
(run / "o1_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
for r in out:
    print(r["k"], r["completion_utc_s"], "G", r["grafana_delay_s"], "P", r["prometheus_delay_s"])
print(json.dumps(summary, indent=2))
