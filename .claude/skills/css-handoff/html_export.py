"""css-handoff 用のスタンドアロン HTML 変換ヘルパー。"""
from __future__ import annotations

import base64
import mimetypes
import os
import re
from pathlib import Path
from urllib.parse import quote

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


def standalone(html: str, root: Path = ROOT, *, linked_css: str | None = None, out_dir: Path | None = None) -> str:
    """外部 CSS リンクを <style> に埋め込み、<script> を取り除く。

    linked_css（app/static からの相対パス）の CSS だけは埋め込まず、out_dir から元のファイルへの相対リンクにする。
    元のファイルを上書きして HTML を再読み込みすると、見た目が変わる。
    """
    static_root = root / "app" / "static"

    def inline(m: re.Match[str]) -> str:
        href = m.group(1).split("?")[0]
        rel = href.split("/static/", 1)[1]
        css_file = static_root / rel
        if rel == linked_css and out_dir is not None:
            link = quote(Path(os.path.relpath(css_file.resolve(), out_dir.resolve())).as_posix())
            return f'<link rel="stylesheet" href="{link}">'
        css = _inline_css_urls(css_file.read_text(encoding="utf-8"), css_file, static_root)
        return f"<style>\n/* ===== app/static/{rel} ===== */\n{css}\n</style>"

    html = re.sub(r'<link rel="stylesheet" href="([^"]+)">', inline, html)
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    return html
