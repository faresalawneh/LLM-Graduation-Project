# Rebuild both v3.17.0 executables until the upstream image contains patched Go and x/net.
FROM golang:1.27.5-bookworm@sha256:d545147393d9f53226bb60624f0f53a6173493c9d3eb456ec800e15b9152036e AS patched
WORKDIR /src
ADD --checksum=sha256:b6bb29827b35b44c6c14114111fc6a956ee9c712d84c40b2cfe7793d4119fb24 https://codeload.github.com/prometheus/prometheus/tar.gz/09044a3c117f4690a75518ae0ef591a9c7181939 /tmp/src.tar.gz
ADD --checksum=sha256:7ccce00ce1179e1b9efb28c82b63b6bed11b6503be9a371cb364f6be9cb84d01 https://github.com/prometheus/prometheus/releases/download/v3.17.0/prometheus-web-ui-3.17.0.tar.gz /tmp/ui.tar.gz
ENV GOWORK=off GOTOOLCHAIN=local CGO_ENABLED=0
RUN tar -xzf /tmp/src.tar.gz --strip-components=1 && \
    tar -xzf /tmp/ui.tar.gz -C web/ui && bash scripts/compress_assets.sh && \
    test -s web/ui/static/mantine-ui/index.html.gz
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    go mod edit -require=golang.org/x/net@v0.64.0 && \
    go build -p 2 -mod=mod -trimpath -tags netgo,builtinassets \
      -ldflags="-s -w -X github.com/prometheus/common/version.Version=3.17.0-inferscope.1 -X github.com/prometheus/common/version.Revision=09044a3c117f4690a75518ae0ef591a9c7181939" \
      -o /out/ ./cmd/prometheus ./cmd/promtool && go mod verify && \
    /out/prometheus --version && /out/promtool --version

FROM prom/prometheus:v3.17.0@sha256:a6f2ddb4d32d78318cb4b13444db5bc15121785be19b74599ae1067a9a20761c
COPY --from=patched /out/prometheus /out/promtool /bin/
COPY --chmod=0644 monitoring/prometheus/prometheus.yml /etc/prometheus/prometheus.yml
RUN /bin/promtool check config /etc/prometheus/prometheus.yml
