"""Render /styleguide index and component pages, and extract shared macro names from _ui.html for UI lint."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from jinja2 import nodes

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import BASE, STYLEGUIDE_PAGES, app, templates  # noqa: E402


def main() -> int:
    ui_source = (BASE / "templates" / "_ui.html").read_text(encoding="utf-8")
    ast = templates.env.parse(ui_source)
    components = sorted({macro.name for macro in ast.find_all(nodes.Macro)})
    if not components:
        print(json.dumps({"error": "No shared macros found in app/templates/_ui.html"}))
        return 1

    client = TestClient(app)
    targets = [("styleguide", "/styleguide")] + [
        (f"styleguide-{page.key}", f"/styleguide/{page.key}") for page in STYLEGUIDE_PAGES
    ]
    pages: list[dict[str, str]] = []
    for name, path in targets:
        response = client.get(path)
        if response.status_code != 200 or not response.text.strip():
            print(json.dumps({"error": f"Failed to render {path}: status={response.status_code}"}))
            return 1
        pages.append({"name": name, "html": response.text})

    print(json.dumps({"pages": pages, "components": components}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
