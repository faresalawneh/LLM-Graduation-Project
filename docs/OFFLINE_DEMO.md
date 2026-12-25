# Offline demo

How to start the demo stack and the API on the defence laptop with no internet.
Everything is downloaded once, online. After that, starting and restarting use
only what is stored on the laptop.

The `gp2-demo` tag (`3012c64`) was made before this change. At that commit
Grafana installs a plugin at start, and the API and `nvml-exporter` images are
checked on Docker Hub at every `up`, so the tagged version still needs internet
to start.

## Preparation, with internet

1. Set `DEMO_IMAGE_TAG` and `GRAFANA_ADMIN_PASSWORD` in `monitoring/.env`, and
   the values in `api/.env`, as described in the [README](../README.md#reproducing-the-demo).
   Use a commit whose images CI has published.
2. Download the images and start both once. The first start also downloads the
   model into the `inferscope-demo_hf_cache` volume.

   ```bash
   cd monitoring
   docker compose -f docker-compose.yml -f docker-compose.demo.yml --profile local pull
   STACK_ENV=demo ./stack_up.sh
   cd ..
   export MONITORING_NETWORK=inferscope-demo_monitoring API_IMAGE_TAG=<DEMO_IMAGE_TAG>
   docker compose -f api/docker-compose.yml pull
   docker compose -f api/docker-compose.yml up -d
   ```

3. Set `HF_HUB_OFFLINE=1` in `monitoring/.env`, so vLLM loads only the cached model.
4. For a load run, start one smoke run online first, so the client also has its
   tokenizer and Python packages.

## Start and check, without internet

```bash
cd monitoring && STACK_ENV=demo ./stack_up.sh && cd ..
docker compose -f api/docker-compose.yml up -d

curl -s http://localhost:3000/api/health      # Grafana
curl -s http://localhost:5000/health          # API
curl -s http://localhost:9090/api/v1/targets  # Prometheus targets
```

Use the same `MONITORING_NETWORK` and `API_IMAGE_TAG` as in the preparation.
Then open both dashboards at `http://localhost:3000`.

`tools/offline_check.sh` does the start, a restart and these checks by itself. Run
it in a terminal, disconnect the internet when it asks, and it writes the result
to `monitoring/logs/offline_check.txt`.

## What still needs internet

| Action | Why |
|---|---|
| First start on a machine, or after a change of image tag | Images are not cached yet |
| First start with a new `hf_cache` volume | The model is not cached yet |
| Building images, including the dev `nvml-exporter` the first time | Base images and packages are downloaded |
| Updating the API's `:latest` image | `docker compose -f api/docker-compose.yml pull` |

Do not remove the images or the `inferscope-demo_hf_cache` volume before the
demo: they cannot be downloaded again without internet.
