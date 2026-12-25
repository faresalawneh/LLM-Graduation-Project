# Offline image rollback rehearsal

Use a trusted manifest from the previous successful release and check out its
approved revision. Supply the full EXPECTED_SHA and DOCKERHUB_NAMESPACE from
the approval record. The namespace is the same Docker Hub account that CI
calls DOCKERHUB_USERNAME. Use the previous demo configuration and secrets.
Run from the repository root with Docker Compose v2 and jq.

```bash
export DEMO_IMAGE_TAG="${EXPECTED_SHA:?}" API_IMAGE_TAG="$EXPECTED_SHA"
export MONITORING_NETWORK=inferscope-demo_monitoring
bash .github/scripts/render-release.sh manifest.json rollback
docker compose -f monitoring/docker-compose.yml -f monitoring/docker-compose.demo.yml \
  -f rollback/monitoring.json --profile local config --images
docker compose -f api/docker-compose.yml -f rollback/api.json config --images
```

Use a new output directory each time. The two generated overrides select
all four project images by digest and disable installing additional Grafana
plugins at startup. These commands only render configuration. They do not
authenticate a manifest, pull images, start services, or restore data.
The Compose defaults and existing demo launcher remain unchanged.
Retain the matching mounted configuration, third-party pins, model and
volume backups separately. Verify availability and compatibility before
an actual rollback. Never use a failed run's candidate archives as a release.

## Offline version planning

The first approved manifest needs a manually chosen stable `version` at the
top level and in each image entry. Retain it as the baseline. Obtain the two
commit IDs and registry namespace independently. For a subsequent candidate,
declare the intended compatibility level for each changed digest in a JSON
file. For example, if only the API digest changed and the change is a bug fix,
use `{"api":"patch"}`. Then run the following from the repository root.

```bash
python3 .github/scripts/plan_versions.py previous.json candidate.json changes.json \
  --previous-sha "$PREVIOUS_SHA" --candidate-sha "$CANDIDATE_SHA" \
  --namespace "$DOCKERHUB_NAMESPACE"
```

The command prints a proposed manifest. Each changed image gets the selected
patch, minor or major increment. The largest increment applies to the system.
Unchanged digests retain their versions. Changes in labels, base layers or
other build inputs can change digests even when application code is identical.
In particular, the current full main build stamps a new revision on every
image. Use the actual digest comparison when preparing the changes file.
No tags, approvals, registry writes or releases result from this command.
Require trusted inputs and successful scan and integration results before
approving any proposal.

Run the planner in a checkout with both commits and their connecting history.
It checks ancestry and compares the complete trees, including deletions and
both sides of moves. Every affected image must have a new digest. Unknown
shared paths require all images to change. An unchanged digest still needs a
trusted prior manifest and fresh security and integration evidence.

### Check a previous publication

With authenticated read access via gh and complete Git history, run
`python3 .github/scripts/baseline.py "$RUN_ID" "$APPROVED_SHA" "$DOCKERHUB_NAMESPACE"`
from the candidate checkout. Supply the approved main push run and SHA
independently. The command checks the publisher job, archive checksum and
manifest before listing digest references for fresh scans. It reads GitHub
and never pulls or publishes images. A missing or expired artifact means
use a full build. This report does not authorize reuse, establish semantic
versions or replace integration. The live main workflow still builds all images.

### Initialize version history from an approved publication

The publisher records immutable references without assigning version numbers.
Obtain an independently approved JSON record containing the full commit
`sha`, system `version`, and an `images` object with all four service names.
Each entry needs its complete `reference` (repository@sha256:digest) and
`version`. Use stable MAJOR.MINOR.PATCH numbers. Keep this approval record
outside untrusted candidate changes.

```bash
python3 .github/scripts/baseline.py "$RUN_ID" "$APPROVED_SHA" "$DOCKERHUB_NAMESPACE" \
  --seed approved-versions.json > previous.new.json
```

Only use the output after a successful exit. This checks the record against
the downloaded publication and copies only version numbers. It cannot
authenticate whoever supplied the approval record. Retain the result for
offline planning. Never replace an existing baseline with a failed command's output.

### Recheck unchanged image candidates

From a clean checkout with Docker, jq and Trivy 0.69.3, run
`python3 .github/scripts/baseline.py "$RUN_ID" "$APPROVED_SHA" "$DOCKERHUB_NAMESPACE" --rescan`.
This opt-in diagnostic pulls Linux amd64 images by digest into the local
Docker cache. It runs Trivy in a temporary directory without inherited
TRIVY_* settings and checks the report against Docker's local image ID
using the CI policy. It stops at the first failure. On success, scanned_ids
lists the local IDs checked. An empty mapping means no images were scanned.
This does not start containers, publish tags or authorize deployment.
The full CI scan and integration gates remain mandatory for delivery.

### Reconcile versions after two successful publications

Use the last approved release as the starting point. Git ancestry alone
cannot establish which releases were approved. Obtain both run IDs, commit
SHAs and the namespace independently. Run from a checkout containing the
full history between those revisions.

```bash
python3 .github/scripts/baseline.py "$PREVIOUS_RUN" "$PREVIOUS_SHA" "$DOCKERHUB_NAMESPACE" \
  --advance approved-versions.json "$NEXT_RUN" "$NEXT_SHA" changes.json
```

This read-only mode downloads both release manifests, verifies that each
artifact was created during the matching successful publisher job, and
checks version increments against the changed digests and Git diff.
A rerun that retains only an earlier attempt's artifact cannot be used.
The output is a proposal for review. No registry tags or approvals change.

### Preview independent Docker tags

Append `--preview-tags snapshot.json` to the offline version planning command
to check the proposed service tags before any promotion. Provide a JSON
object with one entry per service. Keys are full proposed tags such as
`example/llm-observability-api:v1.0.10`. Values are observed registry manifest
digests, or JSON null for confirmed absence. Never treat an authentication
or network error as absence. Use this after initial version tags exist.

The preview lists missing tags for changed images under `create` and exact
matches under `keep`. A missing unchanged tag, conflicting digest, or
incomplete snapshot aborts the preview. This command makes no network
requests or registry changes. A snapshot can go stale. Any future writer
must enforce tag immutability at the registry before promotion.

### Registry protection before enabling independent tags

Confirm the publishing namespace independently of the Compose default.
For each public project repository, [Docker Hub tag settings](https://docs.docker.com/docker-hub/repos/manage/hub-images/immutable-tags/)
support **Specific tags are immutable**. The proposed RE2 rule is
`^v[0-9]+[.][0-9]+[.][0-9]+$`. It covers stable version tags and leaves
the current publisher's mutable `latest` and commit tags unchanged.

Add `--check-hub` to the planner to read the four public repository settings.
It requires exactly that rule and rejects unrecognized policies, including
all-tags immutability which would block updates to latest. Equivalent regexes
need separate review. No credentials are sent. This opt-in preflight does
not change Docker Hub settings or enable publication.

### Rehearse a mixed image set

Use an isolated Docker host with trusted builds from the candidate checkout.
Load each changed service as `llm-observability-<service>:ci-test` with the CI
source and revision labels. Labels alone cannot authenticate a build.
Use `--rehearse` instead of `--rescan` to pull unchanged images from the
verified publication, scan all four images, then run the CPU smoke test by
local image ID. NVML is scanned only. The test starts temporary containers
on an internal Docker network and does not push images or change CI gates.

### Prepare a publication handoff for offline review

After the initial version tags exist, collect the registry snapshot described
above. Use the same verified inputs as for version reconciliation.

```bash
python3 .github/scripts/baseline.py "$PREVIOUS_RUN" "$PREVIOUS_SHA" "$DOCKERHUB_NAMESPACE" \
  --advance approved-versions.json "$NEXT_RUN" "$NEXT_SHA" changes.json \
  --handoff snapshot.json
```

Preparation requires read access to GitHub and public Docker Hub metadata.
The command verifies both publications, checks the proposed tags against the
snapshot and requires the exact version protection rule on every repository.
Only retain stdout after a successful exit. Review `previous_sha`, the full
`proposal` and `tags.create` and `tags.keep` offline alongside both run IDs
and the original snapshot. The command never writes registry tags or grants
approval. Recheck live tag state and protection before any future promotion.
