import os
import shutil
import subprocess
import unittest
from unittest.mock import patch

from check_registry import verify


class RegistryTests(unittest.TestCase):
    @patch("check_registry.request")
    def test_private_only(self, request):
        valid = dict(name="llm-observability-grafana-private", namespace="example", is_private=True)
        for changes in [{}, {"is_private": False}, {"is_private": "true"},
                        {"namespace": "other"}, {"name": "llm-observability-grafana"}]:
            request.side_effect = [{"access_token": "test"}, {**valid, **changes}]
            if changes:
                with self.assertRaises(ValueError):
                    verify("example", "test")
            else:
                verify("example", "test")
                request.assert_called_with(
                    "GET", "/v2/namespaces/example/repositories/llm-observability-grafana-private",
                    token="test")

    @patch("check_registry.request", side_effect=RuntimeError("HTTP 404"))
    def test_unavailable(self, request):
        with self.assertRaises(RuntimeError):
            verify("example", "test")

    def test_archive_identity(self):
        script = """
docker() {
    case "$1:${4:-}" in
        load:*) return 0 ;;
        image:*Id*) echo "$LOADED_ID" ;;
        image:*revision*) echo "$LOADED_REV" ;;
        *) return 2 ;;
    esac
}
source .github/scripts/load-signed.sh grafana.tar
"""
        image = "sha256:" + "a"*64
        sha = "b"*40
        for loaded, rev, ok in [(image, sha, True), ("sha256:" + "c"*64, sha, False),
                                (image, "d"*40, False)]:
            env = dict(os.environ, GITHUB_SHA=sha, SIGNED_IMAGE_ID=image,
                       LOADED_ID=loaded, LOADED_REV=rev)
            result = subprocess.run([shutil.which("bash"), "-c", script], env=env, capture_output=True)
            self.assertEqual(result.returncode == 0, ok, result.stderr)
