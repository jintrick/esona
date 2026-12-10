"""css-handoff の書き出し（.claude/skills/css-handoff/export_print_html.py）が、印刷できる帳票すべてを書き出せること。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from app.doctype import FORM_DEFINITIONS

ROOT = Path(__file__).resolve().parents[1]
EXPORT_TOOL = ROOT / ".claude" / "skills" / "css-handoff" / "export_print_html.py"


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
