# Grafana Prometheus datasource — release risk review

**Decision proposed on 2026-12-23: hold delivery. No exception approved.**

## Evidence and scope

The [Trivy job at c90486c](https://github.com/faresalawneh/LLM-Graduation-Project/actions/runs/51252556886/job/158316419520)
identified six HIGH package findings across five unique CVEs in
`usr/share/grafana/data/plugins-bundled/prometheus/gpx_grafana-prometheus-datasource_linux_amd64`.
The scanner reported the following remediation levels for this build.

| Component | Observed | Target for this line | CVEs |
|---|---|---|---|
| golang.org/x/net | 0.63.0 | 0.64.0 | CVE-2026-97044 |
| Go standard library | 1.27.3 | 1.27.5 | CVE-2026-97044, CVE-2026-97048, CVE-2026-97049, CVE-2026-97050, CVE-2026-97053 |

The [integration job](https://github.com/faresalawneh/LLM-Graduation-Project/actions/runs/51252556886/job/158317319811)
passed with the datasource installed. Removing it produced a [404 on the health check](https://github.com/faresalawneh/LLM-Graduation-Project/actions/runs/51238687878/job/158271674635).
Neither result establishes exploitability. The image under review comes from
[the candidate Dockerfile](../docker/grafana/Dockerfile). The laptop demo
has separate image defaults and requires separate verification.

## Trust and alternatives

- [Upstream releases](https://github.com/grafana/grafana-prometheus-datasource/releases)
  reached v13.4.0 and the [catalog](https://grafana.com/api/plugins/prometheus/versions)
  listed 13.3.2. Both [13.4.0](https://github.com/grafana/grafana-prometheus-datasource/blob/v13.4.0/go.mod)
  and [13.3.2](https://github.com/grafana/grafana-prometheus-datasource/blob/v13.3.2/go.mod)
  declare x/net 0.63.0. Verify compiled versions by scanning the actual image.
- A rebuild changes files covered by the signed manifest. The [signing guide](https://grafana.com/developers/plugin-tools/publish-a-plugin/sign-a-plugin)
  requires publisher authorization. No authority to sign as the owner of
  [prometheus](https://github.com/grafana/grafana-prometheus-datasource/blob/v13.4.0/src/plugin.json)
  was established. A separately identified private plugin requires a compatible
  organization ID, matching deployment URLs and fresh integration testing.
  Preserve [signature verification](https://grafana.com/docs/grafana/latest/administration/plugin-management/plugin-sign/).

## Exposure and decision criteria

The candidate uses UID 472 and a fixed, non-editable Prometheus proxy.
The isolated CI network is test-only. [Base Compose](../monitoring/docker-compose.yml)
publishes 3000 and 9090 without restricting host interfaces. Actual firewall
rules, reachability, query permissions and exposure of affected code paths
are unverified. The available evidence does not support accepting residual risk.

Prefer a patched, signed upstream artifact. Verify signer and artifact digest,
rebuild, rescan all images, and repeat the datasource health, proxy sample,
dashboard and authenticated API checks. Record the resulting commit and run.

If a temporary exception is considered, require a separate explicit decision
with named owner, exact immutable candidate digest, binary and package/CVE pairs
above, verified network and access controls, expiry in UTC, rollback procedure
and a review date. Reject new findings, changed images and expired decisions.
Keep full reports and weekly scanning. Remove any future exception when a
verified fix arrives. This document grants no waiver and changes no gate.
