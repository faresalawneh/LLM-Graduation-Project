#!/usr/bin/env bash
# usage: offline.sh <checkout> <label>; starts the real compose files with no internet
set +e
cd "$1"; L=$2; SHA=3012c64f6f80ef5a6ab91c4bdc50a0eed6fa1f60; PW=x1y2z3x1y2z3
cp monitoring/.env.example monitoring/.env
sed -i "s/^GRAFANA_ADMIN_PASSWORD=.*/GRAFANA_ADMIN_PASSWORD=$PW/;s/^DEMO_IMAGE_TAG=.*/DEMO_IMAGE_TAG=$SHA/" monitoring/.env
printf 'JWT_SECRET=%s\nAPI_ADMIN_PASSWORD=%s\n' "$(openssl rand -hex 32)" "$PW" > api/.env
printf 'services:\n  nvml-exporter:\n    deploy: !reset null\n' > monitoring/ci.yml
export MONITORING_NETWORK=inferscope-demo_monitoring API_IMAGE_TAG=$SHA
M="docker compose -f monitoring/docker-compose.yml -f monitoring/docker-compose.demo.yml -f monitoring/ci.yml --profile local"
A="docker compose -f api/docker-compose.yml"
S="prometheus otel-collector grafana nvml-exporter"
code() { curl -s -m 5 -o /dev/null -w '%{http_code}' "$@"; }
check() {
  for i in $(seq 1 40); do [ "$(code localhost:3000/api/health)" = 200 ] && break; sleep 2; done
  echo "@@ $L | $1 | grafana=$(code localhost:3000/api/health) api=$(code localhost:5000/health) prom=$(code localhost:9090/-/healthy) nvml=$(docker inspect -f '{{.State.Status}}' nvml-exporter 2>/dev/null)"
  echo "@@ $L | $1 | dashboards: $(curl -s -m 5 -u admin:$PW 'localhost:3000/api/search?type=dash-db' | jq -r '.[].uid' 2>/dev/null | while read u; do echo -n "$u=$(code -u admin:$PW localhost:3000/api/dashboards/uid/$u) "; done)"
  DS=$(curl -s -m 5 -u admin:$PW localhost:3000/api/datasources | jq -r '.[0].uid' 2>/dev/null)
  echo "@@ $L | $1 | live 'up' through grafana: $(curl -s -m 5 -u admin:$PW "localhost:3000/api/datasources/proxy/uid/$DS/api/v1/query?query=up" | jq -c '[.data.result[]|{(.metric.job):.value[1]}]|add' 2>/dev/null)"
}
$M pull -q $S 2>&1 | tail -3; $A pull -q 2>&1 | tail -3
$M up -d $S 2>&1 | tail -3; $A up -d 2>&1 | tail -3; sleep 12; check online
$A down 2>&1 | tail -1; $M down 2>&1 | tail -1
IF=$(ip route show default | awk '{print $5; exit}')
sudo iptables -I DOCKER-USER -o "$IF" -j DROP
echo "127.0.0.1 registry-1.docker.io auth.docker.io index.docker.io" | sudo tee -a /etc/hosts >/dev/null
docker pull -q alpine:3.20 >/dev/null 2>&1 && echo "@@ $L | NOT OFFLINE: pull works"
docker run --rm --entrypoint wget grafana/grafana:13.3.2 -T 5 -q -O /dev/null https://grafana.com 2>/dev/null && echo "@@ $L | NOT OFFLINE: container reaches grafana.com"
O=$($M up -d $S 2>&1); echo "@@ $L | offline monitoring up exit=$?"; echo "$O" | grep -i error | head -2
O=$($A up -d 2>&1); echo "@@ $L | offline api up exit=$?"; echo "$O" | grep -i error | head -2
sleep 12; check offline-start
docker logs grafana 2>&1 | grep -iE "piechart|plugin.*(fail|error)|Error:" | tail -2 | cut -c1-250
docker restart grafana prometheus otel-collector nvml-exporter llm-api >/dev/null 2>&1; sleep 15; check offline-restart
exit 0
