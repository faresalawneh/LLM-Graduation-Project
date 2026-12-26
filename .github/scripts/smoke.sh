#!/usr/bin/env bash
# CPU-only integration test on the same archives used for delivery.
set -euo pipefail
if (( $# == 0 )); then
    api_image=llm-observability-api:ci-test
    prom_image=llm-observability-prometheus:ci-test
    graf_image=llm-observability-grafana:ci-test
else
    [[ $# == 4 ]] || exit 2
    for id in "$@"; do
        [[ $id =~ ^sha256:[0-9a-f]{64}$ ]] || exit 2
        [[ $(docker image inspect --format '{{.Id}}' "$id") == "$id" ]] || exit 1
    done
    api_image=$1
    prom_image=$2
    graf_image=$3
    # The fourth image (NVML) is scanned but needs a GPU for runtime testing.
fi
# Only an explicitly unsigned CI candidate may load without a signature.
signature=${EXPECTED_SIGNATURE:-valid}
graf_args=()
case "$signature" in
    valid) ;;
    unsigned) graf_args=(-e "GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS=${EXPECTED_DS_TYPE:?}") ;;
    *) exit 2 ;;
esac
net="ci-$(openssl rand -hex 16)"
docker network create --internal "$net"
trap 'docker rm -fv "$net-api" "$net-prom" "$net-graf" "$net-fixture" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null || true' EXIT
JWT_SECRET=$(openssl rand -hex 32)
API_VIEWER_PASSWORD=$(openssl rand -hex 16)
GF_SECURITY_ADMIN_PASSWORD=$(openssl rand -hex 16)
export JWT_SECRET API_VIEWER_PASSWORD GF_SECURITY_ADMIN_PASSWORD
docker run --pull=never --security-opt=no-new-privileges -d --network "$net" --name "$net-fixture" --network-alias otel-collector \
  "$api_image" python -c '
from http.server import BaseHTTPRequestHandler, HTTPServer
class Metrics(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(b"ttft_ms{scenario=\"steady\"} 42\n")
HTTPServer(("",8889),Metrics).serve_forever()'
docker run --pull=never --security-opt=no-new-privileges -d --network "$net" --name "$net-prom" --network-alias prometheus \
  "$prom_image"
docker run --pull=never --security-opt=no-new-privileges -d --network "$net" --name "$net-api" --network-alias api -e JWT_SECRET -e API_VIEWER_PASSWORD \
  -e PROMETHEUS_URL=http://prometheus:9090 "$api_image"
docker run --pull=never --security-opt=no-new-privileges -d --network "$net" --name "$net-graf" --network-alias grafana -e GF_SECURITY_ADMIN_PASSWORD \
  ${graf_args[@]+"${graf_args[@]}"} "$graf_image"
docker exec -i -e EXPECTED_DS_TYPE="${EXPECTED_DS_TYPE:-prometheus}" -e EXPECTED_SIGNATURE="$signature" -e API_VIEWER_PASSWORD -e GF_SECURITY_ADMIN_PASSWORD "$net-fixture" python - <<'PYTHON'
import os
import time
import requests

def check():
    api = "http://api:5000"
    graf = "http://grafana:3000/api"
    admin = ("admin", os.environ["GF_SECURITY_ADMIN_PASSWORD"])
    for url in ("http://prometheus:9090/-/ready", api + "/health", graf + "/health"):
        requests.get(url, timeout=4).raise_for_status()
    login = requests.post(api + "/auth/token", timeout=4, data={
        "username": "viewer", "password": os.environ["API_VIEWER_PASSWORD"]})
    login.raise_for_status()
    token = login.json()["access_token"]
    ds = requests.get(graf + "/datasources/name/Prometheus", auth=admin, timeout=4)
    ds.raise_for_status()
    datasource = ds.json()
    if datasource["type"] != os.environ["EXPECTED_DS_TYPE"] or not datasource["isDefault"]:
        raise RuntimeError("Unexpected default Grafana datasource")
    if datasource["type"] == "alawnehf5-prometheus-datasource":
        plugins = requests.get(graf + "/plugins", auth=admin, timeout=5)
        plugins.raise_for_status()
        expected = os.environ["EXPECTED_SIGNATURE"]
        if not any(p["id"] == datasource["type"] and p.get("signature") == expected
                   and (expected == "unsigned" or p.get("signatureType") == "private")
                   for p in plugins.json()):
            raise RuntimeError(f"Grafana did not report the expected plugin signature: {expected}")
    health = requests.get(graf + "/datasources/uid/" + ds.json()["uid"] + "/health",
                          auth=admin, timeout=5)
    health.raise_for_status()
    if health.json()["status"] != "OK":
        raise RuntimeError("Grafana datasource unavailable")
    query = requests.get(graf + "/datasources/proxy/uid/" + ds.json()["uid"] + "/api/v1/query",
                         auth=admin, params={"query": 'ttft_ms{scenario="steady"}'}, timeout=5)
    query.raise_for_status()
    samples = query.json()["data"]["result"]
    if not samples or float(samples[0]["value"][1]) != 42:
        raise RuntimeError("Grafana did not return the Prometheus fixture")
    # A proxy response alone does not prove that the plugin query backend works.
    now = int(time.time() * 1000)
    backend = requests.post(graf + "/ds/query", auth=admin, timeout=5, json={
        "from": str(now - 60000), "to": str(now),
        "queries": [{"refId": "A", "datasource": {"type": datasource["type"],
                                                   "uid": datasource["uid"]},
                     "expr": 'ttft_ms{scenario="steady"}', "instant": True,
                     "range": False, "format": "time_series", "intervalMs": 1000,
                     "maxDataPoints": 60}]})
    backend.raise_for_status()
    result = backend.json().get("results", {}).get("A", {})
    if result.get("error") or not any(
        values and values[-1] == 42
        for frame in result.get("frames", [])
        for field, values in zip(frame["schema"]["fields"], frame["data"]["values"])
        if field["type"] == "number"
    ):
        raise RuntimeError("Plugin query did not return the fixture value")
    for uid in ("gpu-dcgm", "vllm-serving"):
        response = requests.get(f"{graf}/dashboards/uid/{uid}", auth=admin, timeout=5)
        response.raise_for_status()
        dashboard = response.json()["dashboard"]
        if dashboard.get("uid") != uid or not dashboard.get("panels"):
            raise RuntimeError(f"Missing provisioned panels for {uid}")
    metrics = requests.get(api + "/metrics/summary", timeout=10,
                           headers={"Authorization": "Bearer " + token})
    metrics.raise_for_status()
    if metrics.json()["ttft_ms"]["steady"] != 42:
        raise RuntimeError("Expected fixture metric missing")

deadline = time.monotonic() + 100
while True:
    try:
        check()
        print("Verified Prometheus, both Grafana dashboards and authenticated fixture metric")
        break
    except (requests.RequestException, RuntimeError):
        if time.monotonic() >= deadline:
            raise
        time.sleep(2)
PYTHON
