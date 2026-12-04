"""実際に描画した画面を html-validate に渡して UI 規約を確認する。"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.main import app, summary_url

ROOT = Path(__file__).resolve().parent.parent
HTML_LINTER = ROOT / "tools" / "ui-lint" / "validate-rendered-html.mjs"


@pytest.fixture(scope="module")
def client():
    assert config.imedic_db().name == "imedic_dev", "i-MEDIC の開発 DB は imedic_dev に限定してください"
    assert config.app_db().name.startswith("resona_app_test"), "アプリ用のテスト DB は resona_app_test で始まる名前に限定してください"
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def ptid(client) -> int:
    rows = db.imedic_query("active_residents_roster.sql")
    assert rows, "テスト画面に使う在所者がいません"
    db.init_app_db()
    with db.app_cursor() as cursor:
        cursor.execute("SELECT DISTINCT ptid FROM summary")
        used = {int(row["ptid"]) for row in cursor.fetchall()}
    available = [int(row["ptid"]) for row in rows if int(row["ptid"]) not in used]
    assert available, "サマリーが未作成の在所者がいません"
    return available[0]


@pytest.fixture()
def cleanup():
    created: list[int] = []
    yield created
    with db.app_cursor() as cursor:
        cursor.execute("DELETE FROM summary_revision WHERE summary_id = ANY(%s)", (created,))
        cursor.execute("DELETE FROM summary WHERE id = ANY(%s)", (created,))


def test_rendered_application_pages_follow_ui_rules(client, ptid, cleanup):
    pages: list[dict[str, str]] = []

    def get_page(name: str, path: str, status_code: int = 200):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == status_code, f"{name} の応答が想定外です"
        assert "text/html" in response.headers.get("content-type", ""), f"{name} が HTML ではありません"
        pages.append({"name": name, "html": response.text})
        return response.text

    get_page("dashboard", "/")
    get_page("resident-detail", f"/residents/{ptid}")
    get_page("resident-picker", "/residents/")
    get_page("nursing-picker", "/ns_summary/")
    get_page("care-picker", "/cw_summary/")
    get_page("disease-picker", "/specified_disease/")
    get_page("styleguide", "/styleguide")

    for key in ("kango", "kaigo", "specified_disease", "discharge_info"):
        get_page(f"{key}-blank-input", summary_url(key, ptid) + "?blank=1")

    payloads = {
        "kango": {"written_on": "2026-11-18", "writer": "テスト記載者", "writer_floor": "2F"},
        "kaigo": {"written_on": "2026-11-18", "writer": "テスト記載者", "writer_floor": "2F"},
        "specified_disease": {
            "treatment_from": "2026-11-18",
            "treatment_to": "2026-11-20",
            "disease_name": "肺炎",
            "urine_test": "1",
        },
        "discharge_info": {"written_on": "2026-12-03", "writer": "架空職員"},
    }
    for key, payload in payloads.items():
        response = client.post(summary_url(key, ptid), data=payload, follow_redirects=False)
        assert response.status_code == 303, f"{key} のテスト用サマリーを保存できません"
        match = re.search(r"/(\d+)/print$", response.headers["location"])
        assert match, f"{key} の保存後に印刷画面へ移動しません"
        summary_id = int(match.group(1))
        cleanup.append(summary_id)
        get_page(f"{key}-edit", summary_url(key, ptid, summary_id))
        printed_html = get_page(f"{key}-print", summary_url(key, ptid, summary_id, "print"))
        if key == "discharge_info":
            assert 'data-print-form="discharge-info"' in printed_html
            assert 'data-print-id="section-1-resident-name"' in printed_html
            assert 'data-print-id="section-1-birth-date"' in printed_html
            assert 'data-print-id="section-1-resident-kana"' in printed_html
            writer_cell = re.search(
                r'<div\b(?=[^>]*\bdata-print-id="document-sender-writer")[^>]*>(.*?)</div>',
                printed_html,
                re.DOTALL,
            )
            assert writer_cell
            assert payloads[key]["writer"] in writer_cell.group(1)
        else:
            identity = re.search(
                r'<dl class="resident-identity"[^>]*data-ui="resident_identity"[^>]*>(.*?)</dl>',
                printed_html,
                re.DOTALL,
            )
            assert identity, f"{key} の印刷 HTML が共通基本情報部品を使っていません"
            labels = re.findall(r'<dt class="field-label">([^<]+)</dt>', identity.group(1))
            assert labels == ["氏名", "生年月日", "性別", "要介護度"], f"{key} の基本情報順が揃っていません"
            assert re.search(
                r'<ruby\b[^>]*>\s*<rb>[^<]+</rb>\s*<rt\b[^>]*>[^<]+</rt>\s*</ruby>',
                identity.group(1),
            ), f"{key} の印刷 HTML にフリガナのルビがありません"

    invalid = client.post(
        summary_url("kango", ptid),
        data={"keika": "あ" * 1301},
        follow_redirects=False,
    )
    assert invalid.status_code == 422, "看護サマリーの検証エラー画面が返りません"
    pages.append({"name": "nursing-validation-error", "html": invalid.text})
    helper = subprocess.run(
        ["node", str(HTML_LINTER)],
        cwd=ROOT,
        input=json.dumps(pages, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        check=False,
        timeout=30,
    )
    output = helper.stdout.decode("utf-8", errors="replace")
    assert helper.returncode == 0, f"描画 HTML の規約検査で問題を検出しました: {output}"
    report = json.loads(output)
    assert report["checked"] == len(pages)
    assert report["findings"] == []
