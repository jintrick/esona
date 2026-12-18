"""css-handoff の書き出し（.claude/skills/css-handoff/export_print_html.py）が、印刷できる帳票すべてを書き出せること。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from bs4 import BeautifulSoup

from app.doctype import FORM_DEFINITIONS

ROOT = Path(__file__).resolve().parents[1]
EXPORT_TOOL = ROOT / ".claude" / "skills" / "css-handoff" / "export_print_html.py"
STYLEGUIDE_EXPORT_TOOL = ROOT / ".claude" / "skills" / "css-handoff" / "export_styleguide_html.py"


def test_export_writes_every_printable_form(tmp_path):
    # 道具は読み込み時に app.db の関数を差し替えるので、他のテストを汚さないよう別プロセスで動かす。
    result = subprocess.run(
        [sys.executable, str(EXPORT_TOOL), str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", cwd=ROOT, timeout=180,
    )
    printable = [key for key, form in FORM_DEFINITIONS.items() if form.printable]
    missing = [key for key in printable if not (tmp_path / f"print-{key}.html").exists()]
    assert missing == [], (
        f"書き出されなかった帳票: {missing}\n"
        f"（見本の値のファイル .claude/skills/css-handoff/sample-values/<帳票キー>.json が無い、"
        f"または書き出しに失敗した）\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert result.returncode == 0, result.stderr
    assert not list(tmp_path.glob("error-*.html"))


def test_export_styleguide_writes_standalone_html_with_commented_styles(tmp_path):
    utf8_env = {**os.environ, "PYTHONUTF8": "1"}
    result = subprocess.run(
        [sys.executable, str(STYLEGUIDE_EXPORT_TOOL), "crumbs", str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", env=utf8_env, cwd=ROOT, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    out_file = tmp_path / "styleguide-crumbs.html"
    assert out_file.exists()

    soup = BeautifulSoup(out_file.read_text(encoding="utf-8"), "html.parser")
    assert soup.select('link[rel="stylesheet"]') == []
    assert soup.select("script") == []
    styles = [style.get_text() for style in soup.select("style")]
    assert len(styles) >= 5
    for css_text in styles:
        assert css_text.lstrip().startswith("/* ===== app/static/")
    joined = "\n".join(styles)
    assert "app/static/css/pages/styleguide.css" in joined
    assert "app/static/css/pages/summary-form.css" not in joined
    assert "app/static/css/pages/calendar.css" not in joined
    assert "app/static/css/pages/print.css" not in joined

    bad = subprocess.run(
        [sys.executable, str(STYLEGUIDE_EXPORT_TOOL), "no-such-component", str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", env=utf8_env, cwd=ROOT, timeout=60,
    )
    assert bad.returncode != 0
    assert not (tmp_path / "styleguide-no-such-component.html").exists()
