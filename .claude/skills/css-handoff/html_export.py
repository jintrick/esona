"""css-handoff 用のスタンドアロン HTML 変換ヘルパー。"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def standalone(html: str, root: Path = ROOT) -> str:
    """外部 CSS リンクを <style> に埋め込み、<script> を取り除く。"""
    def inline(m: re.Match[str]) -> str:
        href = m.group(1).split("?")[0]
        rel = href.split("/static/", 1)[1]
        css = (root / "app" / "static" / rel).read_text(encoding="utf-8")
        return f"<style>\n/* ===== app/static/{rel} ===== */\n{css}\n</style>"

    html = re.sub(r'<link rel="stylesheet" href="([^"]+)">', inline, html)
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    return html
