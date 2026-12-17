"""Write the API's OpenAPI document to docs/openapi.json.

The document is what FastAPI serves at /openapi.json and what Swagger UI at
/docs renders. test_openapi.py fails when the committed file no longer matches
the code, so rerun this after changing a route or a model:

    cd api
    python export_openapi.py

Run it with the API's pinned packages (api/requirements.txt), the same ones CI
tests and the image ships; another FastAPI version can write a different file.
"""
import json
import os
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent.parent / "docs" / "openapi.json"


def render() -> str:
    """Return the OpenAPI document as the text that is committed."""
    # auth.py reads these at import. The values do not appear in the document;
    # setdefault keeps any real ones already in the environment.
    for name in ("JWT_SECRET", "API_ADMIN_PASSWORD", "API_VIEWER_PASSWORD"):
        os.environ.setdefault(name, "unused-for-the-export-" + "x" * 32)
    from app import app

    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
    print(f"wrote {OUTPUT}")
