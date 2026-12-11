FROM prom/prometheus:v3.16.0

COPY monitoring/prometheus/prometheus.yml /etc/prometheus/prometheus.yml
# Same path as the mount in monitoring/docker-compose.yml.
COPY monitoring/prometheus/rules/ /etc/prometheus/rules/
