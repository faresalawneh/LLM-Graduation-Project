"""One AIPerf process, one metric, several worker data points (count, total seconds). Mimics exported_instance=records_manager."""
import json, time, urllib.request
start = time.time_ns(); NOW = str(start + 10**9)
PTS = [("worker_a", 10, 3.0), ("worker_b", 40, 8.0), ("worker_c", 50, 20.0)]   # 300, 200, 400 ms; true mean 310 ms
def hist(name, unit, f):
    return {"name": name, "unit": unit, "histogram": {"aggregationTemporality": 2, "dataPoints": [{
        "startTimeUnixNano": str(start - 10**6 * c), "timeUnixNano": NOW, "count": str(c), "sum": f(s, c), "bucketCounts": [str(c), "0"], "explicitBounds": [1000.0],
        "attributes": [{"key": "worker.id", "value": {"stringValue": w}}]} for w, c, s in PTS]}}
ms = [hist("gen_ai.client.operation.time_to_first_chunk", "s", lambda s, c: s), hist("gen_ai.client.operation.duration", "s", lambda s, c: 2 * s), hist("aiperf.output_token_throughput_per_user", "tok/s", lambda s, c: 50.0 * c)]
b = {"resourceMetrics": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "aiperf"}}, {"key": "service.instance.id", "value": {"stringValue": "records_manager"}}, {"key": "scenario", "value": {"stringValue": "burst"}}]}, "scopeMetrics": [{"scope": {"name": "aiperf"}, "metrics": ms}]}]}
for i in range(20):
    try: urllib.request.urlopen(urllib.request.Request("http://localhost:4318/v1/metrics", json.dumps(b).encode(), {"Content-Type": "application/json"}), timeout=10); break
    except OSError: time.sleep(1)
