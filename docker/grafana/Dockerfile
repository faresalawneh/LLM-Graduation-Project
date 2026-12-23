FROM grafana/grafana:13.4.1@sha256:5733544633c2af3000acf7cb689848aaa9a87f8562d15e3f27b3f0f1341263a7
# Refresh Alpine security fixes, then restore the upstream runtime UID.
USER 0
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client libcrypto3 libssl3
USER 472

ENV GF_INSTALL_PLUGINS=grafana-piechart-panel
# No admin password in the image; pass GF_SECURITY_ADMIN_PASSWORD at run time.

COPY monitoring/grafana/provisioning /etc/grafana/provisioning