FROM grafana/grafana:13.4.1@sha256:5733544633c2af3000acf7cb689848aaa9a87f8562d15e3f27b3f0f1341263a7 AS bundled
# Select by top-level plugin ID, retaining the upstream directory and manifest.
USER 0
RUN apk add --no-cache jq && mkdir /selected
RUN set -eu; cd /usr/share/grafana/data; \
    find . -name plugin.json > /tmp/plugins; count=0; \
    while IFS= read -r file; do \
      if jq -e '.id == "prometheus" and .type == "datasource"' "$file" >/dev/null; then \
        plugin=$(dirname "$file"); dest="/selected/$plugin"; \
        mkdir -p "$dest"; cp -a "$plugin/." "$dest/"; count=$((count + 1)); \
      fi; \
    done < /tmp/plugins; test "$count" -eq 1

FROM grafana/grafana:13.4.1-slim@sha256:71d6021847b5a4699e9cc1559a90325e978189fff475cd5008d8e7be248dfe91
# Refresh Alpine security fixes, then restore the upstream runtime UID.
USER 0
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client libcrypto3 libssl3
COPY --from=bundled /selected/ /usr/share/grafana/data/
USER 472

ENV GF_PLUGINS_PREINSTALL_DISABLED=true
# No admin password in the image; pass GF_SECURITY_ADMIN_PASSWORD at run time.

COPY monitoring/grafana/provisioning /etc/grafana/provisioning
