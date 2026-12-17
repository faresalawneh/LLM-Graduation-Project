"""The committed OpenAPI export (docs/openapi.json) matches the code."""
import json

from export_openapi import OUTPUT, render


def test_committed_openapi_matches_code():
    assert OUTPUT.exists(), "docs/openapi.json is missing: run `python export_openapi.py` in api/"
    committed = json.loads(OUTPUT.read_text(encoding="utf-8"))
    current = json.loads(render())
    assert committed == current, (
        "docs/openapi.json is out of date: run `python export_openapi.py` in api/ and commit the result"
    )


def test_openapi_lists_every_route():
    paths = json.loads(OUTPUT.read_text(encoding="utf-8"))["paths"]
    assert set(paths) == {
        "/auth/token",
        "/health",
        "/metrics/summary",
        "/gpu",
        "/vllm",
        "/thresholds",
        "/thresholds/{threshold_id}",
    }
