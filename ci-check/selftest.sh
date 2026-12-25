#!/usr/bin/env bash
# Runs tools/offline_check.sh on a machine with no GPU: vllm and nvml-exporter are replaced by a stub.
set +e
cd "$1"; SHA=e988d02317e2f7d3940fd64c0d5b1bd1b3d24192; PW=x1y2z3x1y2z3
cp monitoring/.env.example monitoring/.env
sed -i "s/^GRAFANA_ADMIN_PASSWORD=.*/GRAFANA_ADMIN_PASSWORD=$PW/;s/^DEMO_IMAGE_TAG=.*/DEMO_IMAGE_TAG=$SHA/;s/^HF_HUB_OFFLINE=.*/HF_HUB_OFFLINE=1/" monitoring/.env
printf 'JWT_SECRET=%s\nAPI_ADMIN_PASSWORD=%s\n' "$(openssl rand -hex 32)" "$PW" > api/.env
cat > /tmp/stub.py <<'P'
from http.server import *
N=0
class H(BaseHTTPRequestHandler):
    def do_GET(s): s.r('vllm:generation_tokens_total %d\n'%N if s.path=='/metrics' else '{}')
    def do_POST(s):
        global N; N+=32; s.rfile.read(int(s.headers['Content-Length'])); s.r('{}')
    def r(s,b): s.send_response(200); s.send_header('Content-Type','text/plain'); s.end_headers(); s.wfile.write(b.encode())
import sys; ThreadingHTTPServer(('',int(sys.argv[1])),H).serve_forever()
P
python3 - <<'P'
p='monitoring/docker-compose.demo.yml'; s=open(p).read()
s=s.replace("    pull_policy: missing\n","    pull_policy: missing\n    deploy: !reset null\n    entrypoint: [python3,/stub.py,'9400']\n    volumes: ['/tmp/stub.py:/stub.py']\n",1)
s=s.replace("  vllm:\n","  vllm:\n    image: python:3.12-alpine\n    deploy: !reset null\n    healthcheck: !reset null\n    entrypoint: [python3,/stub.py,'8000']\n    command: !reset null\n    volumes: !override ['/tmp/stub.py:/stub.py']\n",1)
open(p,'w').write(s)
P
export MONITORING_NETWORK=inferscope-demo_monitoring API_IMAGE_TAG=$SHA
docker compose -f monitoring/docker-compose.yml -f monitoring/docker-compose.demo.yml --profile local pull -q; docker compose -f api/docker-compose.yml pull -q
docker compose -f monitoring/docker-compose.yml -f monitoring/docker-compose.demo.yml --profile local config | grep -A3 "environment" | grep HF_
IF=$(ip route show default | awk '{print $5; exit}')
( sleep 15; sudo iptables -I DOCKER-USER -o "$IF" -j DROP; echo "127.0.0.1 registry-1.docker.io auth.docker.io index.docker.io grafana.com" | sudo tee -a /etc/hosts >/dev/null ) &
bash tools/offline_check.sh /tmp/out.txt; echo "exit $?"
echo "secret in log: $(grep -c $PW /tmp/out.txt)"
exit 0
