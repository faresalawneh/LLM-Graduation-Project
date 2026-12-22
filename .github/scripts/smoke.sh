#!/usr/bin/env bash
# CPU-only integration test on the same archives used for delivery.
set -euo pipefail
net="ci-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
trap 'docker rm -fv "$net-api" "$net-prom" "$net-graf" "$net-fixture" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null || true' EXIT
docker network create "$net"
JWT_SECRET=$(openssl rand -hex 32)
API_VIEWER_PASSWORD=$(openssl rand -hex 16)
GF_SECURITY_ADMIN_PASSWORD=$(openssl rand -hex 16)
export JWT_SECRET API_VIEWER_PASSWORD GF_SECURITY_ADMIN_PASSWORD
docker run -d --network "$net" --name "$net-fixture" --network-alias otel-collector \
  llm-observability-api:ci-test python -c '
from http.server import BaseHTTPRequestHandler, HTTPServer
class Metrics(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(b"ttft_ms{scenario=\"steady\"} 42\n")
HTTPServer(("",8889),Metrics).serve_forever()'
docker run -d --network "$net" --name "$net-prom" --network-alias prometheus \
  -p 127.0.0.1:9090:9090 llm-observability-prometheus:ci-test
docker run -d --network "$net" --name "$net-api" -e JWT_SECRET -e API_VIEWER_PASSWORD \
  -e PROMETHEUS_URL=http://prometheus:9090 -p 127.0.0.1:5000:5000 llm-observability-api:ci-test
docker run -d --network "$net" --name "$net-graf" -e GF_SECURITY_ADMIN_PASSWORD \
  -e GF_INSTALL_PLUGINS= -p 127.0.0.1:3000:3000 llm-observability-grafana:ci-test
for endpoint in 9090/-/ready 5000/health 3000/api/health; do
  curl -fsS --retry 20 --retry-delay 2 --retry-all-errors --max-time 5 "http://127.0.0.1:$endpoint"
done
api=http://127.0.0.1:5000
token=$(curl -fsS -d "username=viewer&password=$API_VIEWER_PASSWORD" "$api/auth/token" | jq -er .access_token)
grafana() { curl -fsS -u "admin:$GF_SECURITY_ADMIN_PASSWORD" "http://127.0.0.1:3000/api/$1"; }
uid=$(grafana datasources/name/Prometheus | jq -er .uid)
grafana "datasources/uid/$uid/health" | jq -e '.status == "OK"'
for i in {1..15}; do
  if curl -fsS -H "Authorization: Bearer $token" "$api/metrics/summary" | jq -e '.ttft_ms.steady == 42'; then
    exit 0
  fi
  sleep 2
done
echo 'Fixture metric missing from authenticated API response' >&2
exit 1
