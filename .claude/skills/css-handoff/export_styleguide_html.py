"""esona の見本ページ（/styleguide/<部品キー>）を単独で開ける HTML に書き出す（スキル css-handoff の道具）。

使い方: .venv/Scripts/python .claude/skills/css-handoff/export_styleguide_html.py <部品キー> <出力フォルダ>
CSS は <style> に埋め込み、スクリプトは外す。
"""
from __future__ import annotations

import sys
from pathlib import Path

from html_export import ROOT, standalone

sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import STYLEGUIDE_PAGES_BY_KEY, app  # noqa: E402


def main() -> int:
    if len(sys.argv) < 3:
        print(
            "使い方: .venv/Scripts/python .claude/skills/css-handoff/export_styleguide_html.py <部品キー> <出力フォルダ>",
            file=sys.stderr,
        )
        return 2

    key = sys.argv[1]
    out_dir = Path(sys.argv[2])
    if key not in STYLEGUIDE_PAGES_BY_KEY:
        available = ", ".join(STYLEGUIDE_PAGES_BY_KEY)
        print(f"未知の部品キーです: {key}\n指定できるキー: {available}", file=sys.stderr)
        return 1

    response = TestClient(app).get(f"/styleguide/{key}")
    if response.status_code != 200:
        print(f"[{key}] status {response.status_code}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"styleguide-{key}.html"
    path.write_text(standalone(response.text), encoding="utf-8")
    print("written:", path.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
