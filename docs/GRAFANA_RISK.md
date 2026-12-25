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

## Official downgrade assessment

Checked Linux amd64 releases older than 13.4.0 from the
[Grafana catalog](https://grafana.com/api/plugins/prometheus/versions) plus
[13.1.8](https://github.com/grafana/grafana-prometheus-datasource/releases/tag/v13.1.8)
and [13.2.0](https://github.com/grafana/grafana-prometheus-datasource/releases/tag/v13.2.0)
from upstream. For all 16 packages below, the archive SHA-256 matched
the distribution metadata, the manifest signature verified with the
[Grafana key](https://grafana.com/api/plugins/ci/keys), and the Linux
executable matched the manifest hash. Versions come from embedded binary
build strings. Ranges include both endpoints.

| Plugin | Go | x/net |
|---|---|---|
| 13.2.7, 13.3.0–13.3.2 | 1.27.3 | 0.63.0 |
| 13.2.4–13.2.6 | 1.27.3 | 0.61.0 |
| 13.2.2–13.2.3 | 1.27.1 | 0.59.0 |
| 13.1.8–13.1.9, 13.2.0–13.2.1 | 1.26.7 | 0.58.0 |
| 13.1.7 | 1.26.5 | 0.56.0 |
| 13.1.6 | 1.26.4 | 0.56.0 |
| 13.1.5 | 1.26.4 | 0.55.0 |

The catalog's 5.0.0 archive lacked a Linux amd64 backend and 0.0.1 had
no listed package. No candidate met the Go and x/net remediation levels
from the [current scan](https://github.com/faresalawneh/LLM-Graduation-Project/actions/runs/51287427468/job/158431375601).
This is a dependency screen. No older image was installed, scanned with
Trivy or integration-tested. Keep the current pin and release hold.

## Private datasource integration rehearsal

The isolated package check uses a provisional organization ID. For a trial
copy of provisioning only, run from the repository root with a fresh path:

```bash
python3 .github/scripts/private_provisioning.py inferscope /tmp/inferscope-provisioning
```

Replace the example slug with the actual Grafana organization and align
the package ID and backend registration before signing. Use the output only
in a separate test image with the matching signed plugin and approved root
URL. Leave Grafana signature verification enabled. The renderer does not
install, sign or authenticate plugins. With the isolated test archives
loaded, set EXPECTED_DS_TYPE to the printed plugin ID for smoke.sh.
The standard test expects prometheus. Both paths require the default
datasource, health, proxy response and backend query returning the fixture
value. This does not measure browser rendering or dashboard latency.

## Local signed CI path

The [isolated trial](https://github.com/faresalawneh/LLM-Graduation-Project/actions/runs/51397238511)
verified the private signature, image policy and backend query for
`alawnehf5-prometheus-datasource` at `http://localhost:3000/`.

Signed integration runs for protected main pushes that build images and for
owner pushes selecting Grafana on `feature/cicd-v2`. The same patched build
also runs on that branch�s PR into main when the upstream repository owns
both branches, the owner authored the PR, and the owner both initiated and
triggered an opened or synchronize event. This executes on the PR merge tree.
Forks, other actors and reopened PRs cannot take this path. The signing
step repeats these checks before receiving the token.

All trusted paths scan the plugin and image, verify the image ID, exercise
the stack and reload the candidate locally to check its identity and revision.

On main, the same runner publishes after successful tests, scans and integration.
The signed archive stays in runner temporary storage and is removed after
verification. Never export the signed image, plugin or signing context as a
GitHub artifact or shared build cache. Scan reports and release metadata are
public. The release manifest contains digest references, not image layers.
Feature pushes and PRs never log in to Docker Hub or publish images.

Before merging, confirm internal distribution rights, restrict workflow
changes through PR review, and provision a **private** Docker Hub repository
named `llm-observability-grafana-private` under `DOCKERHUB_USERNAME`.
The Docker Hub PAT must allow repository metadata reads and image pushes.
Missing credentials, missing repository, or unverified privacy stop all
publication before the first push. Keep the repository private and give
intended readers authenticated pull access. Historical manifests still
resolve the original Grafana repository for rollback.

Signing remains restricted to http://localhost:3000/. Keep the signing token
restricted to trusted workflows. No vulnerability exemptions are applied.

## Unsigned CI path

Other pushes, PRs and manual dispatches that select Grafana have no signing
access. They build the same patched plugin and image without the token
([#130](https://github.com/faresalawneh/LLM-Graduation-Project/issues/130)).
The plugin and image pass the same scans and the same integration test. Only
that test container allows this one plugin to load unsigned; the image itself
does not contain the setting. The image stays on the runner and cannot reach the
publication steps, which require the signed path.

A change to `docker/grafana/Dockerfile` outside the signed path still builds and
scans the official image, and fails while that image has blocking findings.
The weekly scan also keeps checking the official image, so it shows when an
upstream fix arrives.
