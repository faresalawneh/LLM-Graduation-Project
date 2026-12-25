#!/usr/bin/env bash
# usage: otel.sh <checkout> <version> ; real image + real config + real Prometheus
set +e
R=$1; V=$2; I=otel/opentelemetry-collector-contrib:$V; docker network create t >/dev/null
docker pull -q $I; echo "@@ $V digest $(docker inspect -f '{{index .RepoDigests 0}}' $I)"
docker run -d --name otel-collector --network t -p 4318:4318 -p 8889:8889 -v "$R/monitoring/otel/otel-collector-config.yml:/etc/otelcol/config.yml" $I --config=/etc/otelcol/config.yml >/dev/null
docker run -d --name prometheus --network t -p 9090:9090 -v "$R/monitoring/prometheus/prometheus.yml:/etc/prometheus/prometheus.yml" prom/prometheus:v3.16.0 >/dev/null
sleep 10; echo "@@ $V running=$(docker inspect -f '{{.State.Running}}' otel-collector)"; docker logs otel-collector 2>&1 | grep -iE "error|invalid" | head -3
python3 ci-check/send.py; sleep 15
for m in ttft_ms request_latency_ms throughput_tokens_per_sec; do echo "@@ $V prometheus: $(curl -s "localhost:9090/api/v1/query?query=$m" | jq -c '[.data.result[]|.metric+{v:.value[1]}]')"; done
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v "$PWD:/o" aquasec/trivy:0.69.3 image -q --scanners vuln --format json -o /o/$V.json $I
jq -r --arg v $V '[.Results[]?.Vulnerabilities[]?|{i:.VulnerabilityID,s:.Severity,f:(.FixedVersion//"")}]|unique_by(.i)|"@@ \($v) unique CVEs: critical=\([.[]|select(.s=="CRITICAL")]|length) high=\([.[]|select(.s=="HIGH")]|length) medium=\([.[]|select(.s=="MEDIUM")]|length) low=\([.[]|select(.s=="LOW")]|length)\n@@ \($v) critical/high: \([.[]|select(.s=="CRITICAL" or .s=="HIGH")|.i+" fix "+.f]|.[0:12]|join("; "))"' $V.json
exit 0
