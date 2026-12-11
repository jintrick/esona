"""実際に描画した画面を html-validate に渡して UI 規約を確認する。"""

from __future__ import annotations

import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.doctype import FORM_DEFINITIONS
from app.main import app, summary_url
from tests.admission_mock import mock_admission_import_queries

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

    dashboard = get_page("dashboard", "/")
    # ダッシュボードのポップアップに利用者選択の断片を入れた状態も検査する
    picker = client.get("/ns_summary/pick")
    assert picker.status_code == 200
    slot_start, slot_end = _find_element_content_span(dashboard, "picker-dialog-content")
    pages.append({"name": "dashboard-picker-dialog", "html": dashboard[:slot_start] + picker.text + dashboard[slot_end:]})
    get_page("calendars-index", "/calendars/")
    get_page("calendars-admissions", "/calendars/admissions")
    get_page("calendars-visits", "/calendars/visits")
    get_page("resident-detail", f"/residents/{ptid}")
    get_page("resident-picker", "/residents/")
    get_page("nursing-records-empty", f"/residents/{ptid}/ns_summary")
    get_page("care-records-empty", f"/residents/{ptid}/cw_summary")
    get_page("disease-records-empty", f"/residents/{ptid}/specified_disease")
    get_page("styleguide", "/styleguide")
    get_page("nursing-care-schedule", "/nursing-care-schedule/")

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
        "discharge_info": {"written_on": "2026-12-03"},
    }
    for key, payload in payloads.items():
        response = client.post(summary_url(key, ptid), data=payload, follow_redirects=False)
        assert response.status_code == 303, f"{key} のテスト用サマリーを保存できません"
        match = re.search(r"/(\d+)/print$", response.headers["location"])
        assert match, f"{key} の保存後に印刷画面へ移動しません"
        summary_id = int(match.group(1))
        cleanup.append(summary_id)
        get_page(f"{key}-edit", summary_url(key, ptid, summary_id))
        get_page(f"{key}-records", f"/residents/{ptid}/{FORM_DEFINITIONS[key].slug}")
        printed_html = get_page(f"{key}-print", summary_url(key, ptid, summary_id, "print"))
        if key == "discharge_info":
            assert 'data-print-form="discharge-info"' in printed_html
            assert 'data-print-id="section-1-resident-name"' in printed_html
            assert 'data-print-id="section-1-birth-date"' in printed_html
            assert 'data-print-id="section-1-resident-kana"' in printed_html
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
    # 帳票ごとの利用者選択のページ（/<帳票>/）へのリンクは、どの画面にも残っていない
    for page in pages:
        for form in (f for f in FORM_DEFINITIONS.values() if f.subject == "resident"):
            assert f'href="/{form.slug}/"' not in page["html"], f"{page['name']} に /{form.slug}/ へのリンクがあります"
    _validate_rendered_pages(pages)


def _validate_rendered_pages(pages: list[dict[str, str]]) -> None:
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


class _ElementContentSpanParser(HTMLParser):
    def __init__(self, html_text: str, target_id: str) -> None:
        super().__init__(convert_charrefs=False)
        self._target_id = target_id
        self._line_offsets = [0]
        for line in html_text.splitlines(keepends=True):
            self._line_offsets.append(self._line_offsets[-1] + len(line))
        self._target_tag: str | None = None
        self._depth = 0
        self._content_start: int | None = None
        self.content_span: tuple[int, int] | None = None

    def _offset(self) -> int:
        line, col = self.getpos()
        return self._line_offsets[line - 1] + col

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._depth > 0:
            if tag == self._target_tag:
                self._depth += 1
            return
        if dict(attrs).get("id") == self._target_id:
            self._target_tag = tag
            self._depth = 1
            self._content_start = self._offset() + len(self.get_starttag_text() or "")

    def handle_endtag(self, tag: str) -> None:
        if self._depth == 0 or tag != self._target_tag:
            return
        self._depth -= 1
        if self._depth == 0 and self._content_start is not None:
            self.content_span = (self._content_start, self._offset())


def _find_element_content_span(html_text: str, element_id: str) -> tuple[int, int]:
    parser = _ElementContentSpanParser(html_text, element_id)
    parser.feed(html_text)
    parser.close()
    assert parser.content_span is not None, f'id="{element_id}" の要素が見つかりません'
    return parser.content_span


def test_rendered_daily_log_pages_follow_ui_rules(client, monkeypatch, cleanup):
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"２Fフロア": ["２Fフロア"]}')
    query = {"floor": "２Fフロア", "date": "2026-09-01"}
    pages: list[dict[str, str]] = []

    def get_page(name: str, path: str, **params):
        response = client.get(path, params=params, follow_redirects=False)
        assert response.status_code == 200, f"{name} の応答が想定外です"
        pages.append({"name": name, "html": response.text})

    get_page("daily-log-records-empty", "/daily_log/", month="2026-09")
    get_page("daily-log-new", "/daily_log/new", **query)
    created = client.post("/daily_log/new", params=query, data={"nurse_staff": "3"}, follow_redirects=False)
    assert created.status_code == 303
    summary_id = int(re.fullmatch(r"/daily_log/(\d+)/print", created.headers["location"]).group(1))
    cleanup.append(summary_id)
    get_page("daily-log-records", "/daily_log/", month="2026-09")
    get_page("daily-log-edit", f"/daily_log/{summary_id}")
    get_page("daily-log-print", f"/daily_log/{summary_id}/print")
    _validate_rendered_pages(pages)


def test_rendered_admission_dialog_states_follow_ui_rules(client, monkeypatch, cleanup):
    calendar_response = client.get("/calendars/admissions", follow_redirects=False)
    assert calendar_response.status_code == 200
    slot_start, slot_end = _find_element_content_span(calendar_response.text, "calendar-dialog-content")

    def wrap_dialog(name: str, fragment_html: str) -> dict[str, str]:
        return {
            "name": name,
            "html": (
                calendar_response.text[:slot_start]
                + fragment_html
                + calendar_response.text[slot_end:]
            ),
        }

    ptid, record_id, _, record, _ = mock_admission_import_queries(
        monkeypatch, admission_category="新",
    )
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    pages: list[dict[str, str]] = []

    active = client.get(path)
    assert active.status_code == 200
    assert 'data-wizard-page="transport"' in active.text
    pages.append(wrap_dialog("admission-active-dialog", active.text))

    record["is_cancelled"] = True
    cancelled_no_reason = client.get(path)
    assert cancelled_no_reason.status_code == 200
    assert "data-copy-panel" not in cancelled_no_reason.text
    pages.append(wrap_dialog("admission-cancelled-no-reason-dialog", cancelled_no_reason.text))

    record["is_cancelled"] = False
    wizard_id = re.search(r'name="_wizard_id" value="([^"]+)"', active.text).group(1)
    url = path
    current = active
    while 'data-wizard-review' not in current.text:
        page_key = re.search(r'data-wizard-page="([^"]+)"', current.text).group(1)
        answers = {
            "transport": {"admission_transport": "家族", "discharge_transport": "家族"},
            "medication": {"medication": "保存済みの薬"},
            "notes": {"notes": "保存済みの備考"},
            "written": {"written_on": "2026-11-27"},
        }.get(page_key, {})
        saved = client.post(url, data={"_wizard_id": wizard_id, "_wizard_action": "next", **answers})
        assert saved.status_code == 200, saved.text
        url = saved.json()["next_url"]
        current = client.get(url)
        assert current.status_code == 200, current.text
    saved = client.post(url, data={"_wizard_id": wizard_id, "_wizard_action": "confirm"})
    assert saved.status_code == 200, saved.text
    summary_id = saved.json()["summary_id"]
    cleanup.append(summary_id)

    reopened = client.get(path)
    assert reopened.status_code == 200
    assert "data-copy-panel" in reopened.text
    assert 'data-external-guidance="application-cancellation"' in reopened.text
    pages.append(wrap_dialog("admission-saved-dialog", reopened.text))

    edit_id = re.search(r'name="_wizard_id" value="([^"]+)"', reopened.text).group(1)
    change = client.post(path, data={
        "_wizard_id": edit_id, "_wizard_action": "change:transport",
        "_external_summary_id": str(summary_id),
    })
    assert change.status_code == 200, change.text
    transport_url = change.json()["next_url"]
    transport_page = client.get(transport_url)
    invalid_transport = client.post(transport_url, data={
        "_wizard_id": edit_id, "_wizard_action": "next",
        "_external_summary_id": str(summary_id), "admission_transport": "公用車",
    })
    assert invalid_transport.status_code == 200, invalid_transport.text
    pickup_url = invalid_transport.json()["next_url"]
    pickup_page = client.get(pickup_url)
    invalid_update = client.post(pickup_url, data={
        "_wizard_id": edit_id, "_wizard_action": "next",
        "_external_summary_id": str(summary_id), "pickup_departure_time": "09:00",
    })
    assert invalid_update.status_code == 422
    pages.append(wrap_dialog("admission-unsaved-error-dialog", invalid_update.text))

    _validate_rendered_pages(pages)
