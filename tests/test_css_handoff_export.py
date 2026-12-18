"""css-handoff の書き出し（.claude/skills/css-handoff/export_print_html.py）が、印刷できる帳票すべてを書き出せること。"""
from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
from pathlib import Path

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app.doctype import FORM_DEFINITIONS
from app.main import app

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
    rendered = TestClient(app).get("/styleguide/crumbs")
    assert rendered.status_code == 200
    rendered_soup = BeautifulSoup(rendered.text, "html.parser")
    expected_rel_paths = [
        f"app/{link['href'].split('?', 1)[0].lstrip('/')}"
        for link in rendered_soup.select('head link[rel="stylesheet"]')
    ]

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

    style_blocks: list[tuple[str, str]] = []
    for style in soup.select("style"):
        match = re.match(r"^\s*/\* ===== ([^*]+?) ===== \*/\n([\s\S]*)$", style.get_text())
        assert match is not None
        style_blocks.append((match.group(1), match.group(2).strip()))

    assert [name for name, _ in style_blocks] == expected_rel_paths
    for rel_path, css_body in style_blocks:
        if rel_path == "app/static/css/icons.css":
            assert "../icons/" not in css_body
            home_svg = base64.b64encode((ROOT / "app/static/icons/home.svg").read_bytes()).decode("ascii")
            assert f'url("data:image/svg+xml;base64,{home_svg}")' in css_body
        else:
            assert css_body == (ROOT / rel_path).read_text(encoding="utf-8").strip()

    wizard_result = subprocess.run(
        [sys.executable, str(STYLEGUIDE_EXPORT_TOOL), "form-wizard", str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", env=utf8_env, cwd=ROOT, timeout=60,
    )
    assert wizard_result.returncode == 0, wizard_result.stderr
    wizard_soup = BeautifulSoup((tmp_path / "styleguide-form-wizard.html").read_text(encoding="utf-8"), "html.parser")
    wizard_dialog = wizard_soup.select_one("dialog[data-wizard-demo-dialog][open]")
    assert wizard_dialog is not None
    assert wizard_dialog.select_one("[data-wizard-demo-content] form") is not None

    for excluded in ("tokens-color", "tokens-scale"):
        excluded_result = subprocess.run(
            [sys.executable, str(STYLEGUIDE_EXPORT_TOOL), excluded, str(tmp_path)],
            capture_output=True, text=True, encoding="utf-8", env=utf8_env, cwd=ROOT, timeout=60,
        )
        assert excluded_result.returncode != 0
        assert not (tmp_path / f"styleguide-{excluded}.html").exists()

    bad = subprocess.run(
        [sys.executable, str(STYLEGUIDE_EXPORT_TOOL), "no-such-component", str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", env=utf8_env, cwd=ROOT, timeout=60,
    )
    assert bad.returncode != 0
    assert not (tmp_path / "styleguide-no-such-component.html").exists()
