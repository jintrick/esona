"""esona の見本ページ（/styleguide/<部品キー>）を単独で開ける HTML に書き出す（スキル css-handoff の道具）。

使い方: .venv/Scripts/python .claude/skills/css-handoff/export_styleguide_html.py <部品キー> <出力フォルダ>
CSS は <style> に埋め込み、スクリプトは外す。tokens-color・tokens-scale は書き出し対象外。
"""
from __future__ import annotations

import sys
from pathlib import Path

from html_export import ROOT, standalone

sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import STYLEGUIDE_PAGES_BY_KEY, app  # noqa: E402

EXCLUDED_KEYS = frozenset({"tokens-color", "tokens-scale"})


def _embed_wizard_dialog(client: TestClient, html: str) -> str | None:
    """ウィザード見本ページのダイアログに実際の入力画面を差し込み、開いた状態にする。"""
    wizard = client.get("/styleguide/wizard?calendar_dialog=1")
    if wizard.status_code != 200:
        print(f"[form-wizard] wizard status {wizard.status_code}", file=sys.stderr)
        return None
    dialog_marker = '<dialog class="dialog" data-wizard-demo-dialog'
    content_marker = '<div class="dialog__content" data-wizard-demo-content></div>'
    if dialog_marker not in html or content_marker not in html:
        print("[form-wizard] ウィザードのダイアログ領域が見つかりません", file=sys.stderr)
        return None
    html = html.replace(dialog_marker, f"{dialog_marker} open", 1)
    html = html.replace(
        content_marker,
        f'<div class="dialog__content" data-wizard-demo-content>{wizard.text}</div>',
        1,
    )
    return html


def main() -> int:
    if len(sys.argv) < 3:
        print(
            "使い方: .venv/Scripts/python .claude/skills/css-handoff/export_styleguide_html.py <部品キー> <出力フォルダ>",
            file=sys.stderr,
        )
        return 2

    key = sys.argv[1]
    out_dir = Path(sys.argv[2])
    if key in EXCLUDED_KEYS:
        print(f"{key} は css-handoff の書き出し対象外です", file=sys.stderr)
        return 1
    if key not in STYLEGUIDE_PAGES_BY_KEY:
        available = ", ".join(k for k in STYLEGUIDE_PAGES_BY_KEY if k not in EXCLUDED_KEYS)
        print(f"未知の部品キーです: {key}\n指定できるキー: {available}", file=sys.stderr)
        return 1

    client = TestClient(app)
    response = client.get(f"/styleguide/{key}")
    if response.status_code != 200:
        print(f"[{key}] status {response.status_code}", file=sys.stderr)
        return 1

    html = response.text
    if key == "form-wizard":
        html = _embed_wizard_dialog(client, html)
        if html is None:
            return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"styleguide-{key}.html"
    path.write_text(standalone(html), encoding="utf-8")
    print("written:", path.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
