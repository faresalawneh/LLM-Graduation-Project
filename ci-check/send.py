"""Send AIPerf-shaped cumulative OTLP histograms to a local Collector."""
import json, sys, time, urllib.request
NAMES = {"gen_ai.client.operation.time_to_first_chunk": ("s", [0.2, 0.3, 0.7]),
         "gen_ai.client.operation.duration": ("s", [2.0, 4.0, 9.0]),
         "aiperf.output_token_throughput_per_user": ("tok/s", [50.0, 60.0, 100.0]),
         "aiperf.http.something_else": ("s", [1.0])}
start = time.time_ns()
def payload(n, scenario):
    ms = []
    for name, (unit, vals) in NAMES.items():
        v = vals[:n] or vals
        ms.append({"name": name, "unit": unit, "histogram": {"aggregationTemporality": 2, "dataPoints": [{
            "startTimeUnixNano": str(start), "timeUnixNano": str(time.time_ns()), "count": str(len(v)), "sum": sum(v),
            "bucketCounts": [str(len(v)), "0"], "explicitBounds": [1000.0],
            "attributes": [{"key": "gen_ai.request.model", "value": {"stringValue": "qwen"}}]}]}})
    return {"resourceMetrics": [{"resource": {"attributes": [
        {"key": "service.name", "value": {"stringValue": "aiperf"}},
        {"key": "service.instance.id", "value": {"stringValue": "w1"}},
        {"key": "scenario", "value": {"stringValue": scenario}}]},
        "scopeMetrics": [{"scope": {"name": "aiperf"}, "metrics": ms}]}]}
for sc in ("steady", "burst"):
    for n in (1, 2, 3):
        r = urllib.request.Request("http://localhost:4318/v1/metrics", json.dumps(payload(n, sc)).encode(), {"Content-Type": "application/json"})
        print(sc, n, urllib.request.urlopen(r, timeout=10).status, end="; ")
        time.sleep(0.5)
print()
