# Supply sha and namespace from trusted configuration, never from the manifest.
def valid_image($service):
  ($namespace + "/llm-observability-" + $service) as $repo |
  # Preserve historical official-image manifests for rollback.
  (.repository == $repo or ($service == "grafana" and .repository == ($repo + "-private"))) and
  (.digest | test("^sha256:[0-9a-f]{64}\\z")) and
  .reference == (.repository + "@" + .digest);

["api", "grafana", "nvml-exporter", "prometheus"] as $services |
. as $manifest |
($sha | test("^[0-9a-f]{40}\\z")) and .sha == $sha and
($namespace | test("^[a-z0-9][a-z0-9_-]*\\z")) and
(.images | keys == $services) and
all($services[]; . as $name | $manifest.images[$name] | valid_image($name))
