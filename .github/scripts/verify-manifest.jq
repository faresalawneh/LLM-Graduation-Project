# Supply sha and namespace from trusted configuration, never from the manifest.
def valid_image($service):
  ($namespace + "/llm-observability-" + $service) as $repo |
  .repository == $repo and
  (.digest | test("^sha256:[0-9a-f]{64}\\z")) and
  .reference == ($repo + "@" + .digest);

["api", "grafana", "nvml-exporter", "prometheus"] as $services |
. as $manifest |
($sha | test("^[0-9a-f]{40}\\z")) and .sha == $sha and
($namespace | test("^[a-z0-9][a-z0-9_-]*\\z")) and
(.images | keys == $services) and
all($services[]; . as $name | $manifest.images[$name] | valid_image($name))
