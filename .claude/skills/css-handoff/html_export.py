"""css-handoff 用のスタンドアロン HTML 変換ヘルパー。"""
from __future__ import annotations

import base64
import mimetypes
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

_MIME_TYPES = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _inline_css_urls(css: str, css_file: Path, static_root: Path) -> str:
    """CSS 内の相対 url(...) 参照を data URL に埋め込む。"""
    static_resolved = static_root.resolve()

    def replace_url(match: re.Match[str]) -> str:
        raw_target = match.group(2).strip()
        if not raw_target or raw_target.startswith(("data:", "http://", "https://", "//", "#")):
            return match.group(0)
        clean_target = raw_target.split("#", 1)[0].split("?", 1)[0]
        asset_path = (css_file.parent / clean_target).resolve()
        try:
            asset_path.relative_to(static_resolved)
        except ValueError:
            return match.group(0)
        if not asset_path.is_file():
            return match.group(0)
        mime = _MIME_TYPES.get(asset_path.suffix.lower()) or mimetypes.guess_type(asset_path.name)[0]
        if not mime:
            return match.group(0)
        encoded = base64.b64encode(asset_path.read_bytes()).decode("ascii")
        return f'url("data:{mime};base64,{encoded}")'

    return re.sub(r'url\((["\']?)([^)"\']+)\1\)', replace_url, css)


def _token_preview_style(html: str) -> str:
    """スクリプト除去後も色・文字サイズ・余白の見本が表示されるよう CSS ルールを生成する。"""
    rules: list[str] = []
    for token in dict.fromkeys(re.findall(r'\bdata-token="(--[a-z0-9-]+)"', html)):
        rules.append(f'[data-token="{token}"] {{ background: var({token}); }}')
    for token in dict.fromkeys(re.findall(r'\bdata-font="(--[a-z0-9-]+)"', html)):
        rules.append(f'[data-font="{token}"] {{ font-size: var({token}); }}')
    for token in dict.fromkeys(re.findall(r'\bdata-space="(--[a-z0-9-]+)"', html)):
        rules.append(f'[data-space="{token}"] {{ width: var({token}); }}')
    if not rules:
        return ""
    body = "\n".join(rules)
    return f"<style>\n/* ===== styleguide tokens ===== */\n{body}\n</style>"


def standalone(html: str, root: Path = ROOT) -> str:
    """外部 CSS リンクを <style> に埋め込み、<script> を取り除く。"""
    static_root = root / "app" / "static"

    def inline(m: re.Match[str]) -> str:
        href = m.group(1).split("?")[0]
        rel = href.split("/static/", 1)[1]
        css_file = static_root / rel
        css = _inline_css_urls(css_file.read_text(encoding="utf-8"), css_file, static_root)
        return f"<style>\n/* ===== app/static/{rel} ===== */\n{css}\n</style>"

    html = re.sub(r'<link rel="stylesheet" href="([^"]+)">', inline, html)
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    token_style = _token_preview_style(html)
    if token_style:
        if "</head>" in html:
            html = html.replace("</head>", f"{token_style}\n</head>", 1)
        else:
            html = f"{token_style}\n{html}"
    return html
