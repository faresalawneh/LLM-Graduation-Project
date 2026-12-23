FROM grafana/grafana:13.4.1-slim@sha256:71d6021847b5a4699e9cc1559a90325e978189fff475cd5008d8e7be248dfe91
# Refresh Alpine security fixes, then restore the upstream runtime UID.
USER 0
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client libcrypto3 libssl3
USER 472

ENV GF_PLUGINS_PREINSTALL_DISABLED=true
# No admin password in the image; pass GF_SECURITY_ADMIN_PASSWORD at run time.

COPY monitoring/grafana/provisioning /etc/grafana/provisioning