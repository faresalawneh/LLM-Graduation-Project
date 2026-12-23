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
