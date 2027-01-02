"""実際に描画した画面を html-validate に渡して UI 規約を確認する。"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from fastapi import Request
from fastapi.testclient import TestClient

from app import config, db, importer, rehab_transport, store
from app.calendars import japan_today
from app.doctype import FORM_DEFINITIONS
from app.main import STYLEGUIDE_PAGES, _render_print, app, summary_url
from tests.admission_mock import mock_admission_import_queries

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parent.parent
HTML_LINTER = ROOT / "tools" / "ui-lint" / "validate-rendered-html.mjs"


@pytest.fixture(scope="module")
def client():
    assert config.imedic_db().name == "imedic_dev", "i-MEDIC の開発 DB は imedic_dev に限定してください"
    assert config.app_db().name.startswith("esona_app_test"), "アプリ用のテスト DB は esona_app_test で始まる名前に限定してください"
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


def test_styleguide_toast_examples_work_on_the_rendered_page(client):
    response = client.get("/styleguide/toast")
    assert response.status_code == 200

    result = subprocess.run(
        ["node", "tests/js/run-styleguide-toast.js"],
        cwd=ROOT, input=response.text, text=True, encoding="utf-8",
        capture_output=True, check=False, timeout=20,
    )

    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_styleguide_form_rows_examples_work_on_the_rendered_page(client):
    response = client.get("/styleguide/form-rows")
    assert response.status_code == 200

    result = subprocess.run(
        ["node", "tests/js/run-form-rows.js"],
        cwd=ROOT, input=response.text, text=True, encoding="utf-8",
        capture_output=True, check=False, timeout=20,
    )

    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_daily_log_list_create_dialog_works_on_the_rendered_page(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"２Fフロア": ["２Fフロア"], "３Fフロア": ["３Fフロア"]}')
    response = client.get("/daily_log/", params={"month": "2026-09"})
    assert response.status_code == 200
    payload = json.dumps({"page": response.text, "floor": "２Fフロア", "today": japan_today().isoformat()})

    result = subprocess.run(
        ["node", "tests/js/run-daily-log-records.js"],
        cwd=ROOT, input=payload, text=True, encoding="utf-8",
        capture_output=True, check=False, timeout=20,
    )

    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_admission_calendar_deleted_switch_works_on_the_rendered_page(client, monkeypatch):
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    next_month = (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    deleted_rows = [
        {
            "ptid": 80999991,
            "rireki_id": str(record_id),
            "calendar_date": date,
            "admission_category": "S",
            "is_cancelled": True,
            "room_name": "架空居室1-2",
            "resident_name": "削除予定の試験利用者",
        }
        for record_id, date in ((99111, today.replace(day=10)), (99112, next_month.replace(day=10)))
    ]
    monkeypatch.setattr(importer, "fetch_admission_calendar", lambda *_: [dict(row) for row in deleted_rows])
    monkeypatch.setattr(importer, "fetch_waiting_list_schedule_dates", lambda *_: {})

    response = client.get("/calendars/admissions")
    assert response.status_code == 200
    month_response = client.get(f"/calendars/admissions/month?month={next_month:%Y-%m}")
    assert month_response.status_code == 200
    payload = json.dumps({"page": response.text, "month": month_response.text})

    result = subprocess.run(
        ["node", "tests/js/run-calendar-deleted-switch.js"],
        cwd=ROOT, input=payload, text=True, encoding="utf-8",
        capture_output=True, check=False, timeout=20,
    )

    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_rendered_application_pages_follow_ui_rules(client, ptid, cleanup, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"２Fフロア": ["２Fフロア"], "３Fフロア": ["３Fフロア"]}')
    pages: list[dict[str, str]] = []

    def get_page(name: str, path: str, status_code: int = 200):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == status_code, f"{name} の応答が想定外です"
        assert "text/html" in response.headers.get("content-type", ""), f"{name} が HTML ではありません"
        pages.append({"name": name, "html": response.text})
        return response.text

    get_page("home-select", "/")
    dashboard = get_page("dashboard", "/home/0")
    # ダッシュボードのポップアップに利用者選択の断片を入れた状態も検査する
    picker = client.get("/ns_summary/pick")
    assert picker.status_code == 200
    pages.append({"name": "dashboard-picker-dialog",
                  "html": _insert_into_empty_element(dashboard, "picker-dialog-content", picker.text)})
    get_page("settings-home-groups", "/settings/home-groups")
    get_page("settings-rehab-transport", "/settings/rehab-transport")
    get_page("settings-home-intro", "/settings/home-intro")
    intro_conflict = client.post("/settings/home-intro", data={"_save_version": "0", "description": "入力"})
    assert intro_conflict.status_code == 409
    pages.append({"name": "settings-home-intro-conflict", "html": intro_conflict.text})
    # リハ送迎の設定を保存できなかった画面（422・409）
    for name, data, status in (
        ("rehab-transport-error", {"transports-0-saved": "1"}, 422),
        ("rehab-transport-conflict", {"_save_version": "0"}, 409),
    ):
        response = client.post("/settings/rehab-transport", data=data)
        assert response.status_code == status
        pages.append({"name": name, "html": response.text})
    # 項目が無いグループと、グループの設定を保存できなかった画面（422・409）
    with db.app_cursor() as cur:
        cur.execute("INSERT INTO home_group (name, position) "
                    "SELECT '見本', COALESCE(MAX(position), 0) + 1 FROM home_group RETURNING id")
        empty_group_id = cur.fetchone()["id"]
    try:
        get_page("home-group-empty", f"/home/{empty_group_id}")
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM home_group WHERE id = %s", (empty_group_id,))
    for name, data, status in (
        ("home-groups-error", {"groups-0-id": "", "groups-0-items": "page:residents"}, 422),
        ("home-groups-conflict", {"groups-0-id": "", "groups-0-name": "見本", "_save_version": "0"}, 409),
    ):
        response = client.post("/settings/home-groups", data=data)
        assert response.status_code == status
        pages.append({"name": name, "html": response.text})
    get_page("calendars-index", "/calendars/")
    calendars_admissions = get_page("calendars-admissions", "/calendars/admissions")
    calendars_visits = get_page("calendars-visits", "/calendars/visits")
    get_page("resident-detail", f"/residents/{ptid}")
    get_page("resident-list", "/residents/")
    creatinine_page = get_page("creatinine-clearance", "/tools/creatinine-clearance/")
    # クレアチニンクリアランスのポップアップに計算のフォームの断片を入れた状態も検査する（ptid は利用者の名簿にある人）
    creatinine_form = client.get(f"/tools/creatinine-clearance/{ptid}")
    assert creatinine_form.status_code == 200
    pages.append({"name": "creatinine-clearance-dialog",
                  "html": _insert_into_empty_element(creatinine_page, "creatinine-clearance-content", creatinine_form.text)})
    # BMI の計算の固定の URL のページと、ポップアップに読み込む計算の断片も検査する（ptid は利用者の名簿にある人）
    bmi_page = get_page("bmi", "/tools/bmi/")
    bmi_form = client.get(f"/tools/bmi/{ptid}")
    assert bmi_form.status_code == 200
    pages.append({"name": "bmi-dialog",
                  "html": _insert_into_empty_element(bmi_page, "bmi-content", bmi_form.text)})
    # 処方薬の一覧のページと、開発用DBの処方がある基準日の表を入れたポップアップも検査する
    prescriptions_page = get_page("prescriptions", "/tools/prescriptions/")
    prescriptions_table = client.get(f"/tools/prescriptions/{ptid}", params={"as_of": "2026-09-01"})
    assert prescriptions_table.status_code == 200
    pages.append({"name": "prescriptions-dialog",
                  "html": _insert_into_empty_element(prescriptions_page, "prescriptions-content",
                                                     prescriptions_table.text)})
    get_page("prescriptions-print", f"/tools/prescriptions/print?ptid={ptid}&as_of=2026-09-01")
    # 療養録（完全版）の固定の URL のページ、ポップアップに読み込む断片を入れた状態、印刷用のページも検査する
    ryoyoroku_page = get_page("ryoyoroku", "/tools/ryoyoroku/")
    ryoyoroku_fragment = client.get(f"/tools/ryoyoroku/{ptid}")
    assert ryoyoroku_fragment.status_code == 200
    pages.append({"name": "ryoyoroku-dialog",
                  "html": _insert_into_empty_element(ryoyoroku_page, "ryoyoroku-content", ryoyoroku_fragment.text)})
    get_page("ryoyoroku-print", f"/tools/ryoyoroku/print?ptid={ptid}")
    weight_list = get_page("weight-list", "/weights/")
    # 体重推移表のポップアップにカードの断片を入れた状態も検査する（ptid は利用者の名簿にある人）
    weight_card = client.get(f"/weights/{ptid}")
    assert weight_card.status_code == 200
    pages.append({"name": "weight-list-card-dialog",
                  "html": _insert_into_empty_element(weight_list, "weight-card-content", weight_card.text)})
    # 体重推移表の印刷（個別・全体・簡易全体）。ptid は名簿にある人
    for kind in ("individual", "all", "summary"):
        get_page(f"weight-print-{kind}", f"/weights/print?kind={kind}&ptids={ptid}&period=all")
    get_page("nursing-records-empty", f"/residents/{ptid}/ns_summary")
    get_page("care-records-empty", f"/residents/{ptid}/cw_summary")
    get_page("disease-records-empty", f"/residents/{ptid}/specified_disease")
    get_page("styleguide", "/styleguide")
    for sg_page in STYLEGUIDE_PAGES:
        get_page(f"styleguide-{sg_page.key}", f"/styleguide/{sg_page.key}")
    get_page("nursing-care-schedule", "/nursing-care-schedule/")
    get_page("floor-tools-index", "/floor-tools/")
    get_page("floor-vitals", "/floor-tools/vitals/")
    get_page(
        "floor-vitals-print-bath",
        "/floor-tools/vitals/print?ward=２Fフロア&format=bath&start=2026-11-21&weekdays=2&weekdays=5",
    )
    get_page(
        "floor-vitals-print-bp-spo2",
        "/floor-tools/vitals/print?ward=２Fフロア&format=bp&start=2026-11-21&weekdays=2&spo2=1",
    )
    get_page(
        "floor-vitals-print-vital",
        "/floor-tools/vitals/print?ward=２Fフロア&format=vital&start=2026-11-21",
    )

    for key in ("kango", "kaigo", "specified_disease", "discharge_info"):
        get_page(f"{key}-blank-input", summary_url(key, ptid) + "?blank=1")
    get_page("visit-new-input", summary_url("visit", ptid))
    visit_dialog = client.get(f"{summary_url('visit', ptid)}?calendar_dialog=1")
    assert visit_dialog.status_code == 200
    pages.append({
        "name": "visit-dialog",
        "html": _insert_into_empty_element(calendars_visits, "calendar-dialog-content", visit_dialog.text),
    })
    waiting_dialog = client.get(f"/calendars/admissions/new/{ptid}?calendar_dialog=1")
    assert waiting_dialog.status_code == 200
    pages.append({
        "name": "waiting_list-dialog",
        "html": _insert_into_empty_element(calendars_admissions, "calendar-dialog-content", waiting_dialog.text),
    })
    waiting_action = BeautifulSoup(waiting_dialog.text, "html.parser").select_one("form[data-calendar-form]")["action"]
    waiting_created = client.post(waiting_action, data={})
    assert waiting_created.status_code == 200, waiting_created.text
    waiting_id = waiting_created.json()["summary_id"]
    cleanup.append(waiting_id)
    get_page("waiting_list-edit", summary_url("waiting_list", ptid, waiting_id))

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
        "discharge_guidance": {"written_on": "2026-11-18", "writer": "テスト記載者", "医師名": "架空医師"},
    }
    for key, payload in payloads.items():
        response = client.post(summary_url(key, ptid), data=payload, follow_redirects=False)
        assert response.status_code == 303, f"{key} のテスト用サマリーを保存できません"
        summary_id = int(response.headers["location"].split("#", 1)[0].rsplit("/", 1)[-1])
        cleanup.append(summary_id)
        get_page(f"{key}-edit", summary_url(key, ptid, summary_id))
        get_page(f"{key}-records", f"/residents/{ptid}/{FORM_DEFINITIONS[key].slug}")
        printed_html = get_page(f"{key}-print", summary_url(key, ptid, summary_id, "print"))
        if key == "discharge_info":
            assert 'data-print-form="discharge-info"' in printed_html
            assert 'data-print-id="section-1-resident-name"' in printed_html
            assert 'data-print-id="section-1-birth-date"' in printed_html
            assert 'data-print-id="section-1-resident-kana"' in printed_html

    nurse_info = client.post(
        summary_url("nurse_info", ptid),
        data={"written_on": "2026-11-18", "writer": "テスト記載者", "keika": "架空の経過"},
        follow_redirects=False,
    )
    assert nurse_info.status_code == 303, "nurse_info のテスト用の記録を保存できません"
    nurse_info_id = int(nurse_info.headers["location"].split("#", 1)[0].rsplit("/", 1)[-1])
    cleanup.append(nurse_info_id)
    get_page("nurse_info-edit", summary_url("nurse_info", ptid, nurse_info_id))
    get_page("nurse_info-print", summary_url("nurse_info", ptid, nurse_info_id, "print"))

    # 退所連絡票は、imedic_dev の実際の退所の予定から開く。
    month = client.get("/calendars/discharges/month?month=2026-08").text
    discharge_path = BeautifulSoup(month, "html.parser").select_one("[data-calendar-edit]")["href"]
    discharge_calendar = get_page("calendars-discharges", "/calendars/discharges")

    def add_dialog(name: str) -> None:
        response = client.get(f"{discharge_path}?calendar_dialog=1")
        assert response.status_code == 200, response.text
        pages.append({
            "name": name,
            "html": _insert_into_empty_element(discharge_calendar, "calendar-dialog-content", response.text),
        })

    add_dialog("discharge_contact-new-dialog")
    record_url = f"{discharge_path}?calendar_dialog=1"
    opened = client.get(record_url).text
    wizard_id = BeautifulSoup(opened, "html.parser").select_one('[name="_wizard_id"]')["value"]
    answers = {"_wizard_id": wizard_id, "_external_summary_id": "", "discharge_transport": "公用車"}
    answers["request_medicine"] = "1"   # 付記のページと、空の付記の警告を出す
    step = opened
    while "data-wizard-review" not in step:
        if 'data-wizard-page="document-notes"' in step:
            pages.append({
                "name": "discharge_contact-notes-page",
                "html": _insert_into_empty_element(discharge_calendar, "calendar-dialog-content", step),
            })
        moved = client.post(record_url, data={**answers, "_wizard_action": "next"})
        assert moved.status_code == 200, moved.text
        step = client.get(moved.json()["next_url"]).text
    pages.append({
        "name": "discharge_contact-review",
        "html": _insert_into_empty_element(discharge_calendar, "calendar-dialog-content", step),
    })
    created = client.post(record_url, data={**answers, "_wizard_action": "confirm"})
    assert created.status_code == 200, created.text
    discharge_id = created.json()["summary_id"]
    cleanup.append(discharge_id)
    add_dialog("discharge_contact-saved-dialog")
    discharge_ptid = int(discharge_path.split("/")[-2])
    get_page("discharge_contact-edit", summary_url("discharge_contact", discharge_ptid, discharge_id))
    get_page("discharge_contact-print", summary_url("discharge_contact", discharge_ptid, discharge_id, "print"))

    # 送迎予定表。予定の行と日付の不一致の印が出るように、架空の予定に結び付けた記録を作る。
    transport_today = japan_today()
    cleanup.append(store.create(
        "admission", ptid,
        {"resident_name": "架空利用者", "room_name": "201", "admission_transport": "公用車",
         "pickup_departure_date": transport_today.isoformat(), "pickup_departure_time": "09:00"},
        {"basic": {}, "diseases": []}, external_record_id="990360",
    ))
    monkeypatch.setattr(importer, "fetch_transport_schedules", lambda *_: {(ptid, "990360"): {
        "is_short_stay": True, "admission_date": transport_today + dt.timedelta(days=1), "discharge_date": None,
    }})
    # リンクの無いリハ送迎の行も出るように、今日の曜日の設定を一時的に保存する
    rehab_version, rehab_saved = rehab_transport.read_settings()
    rehab_transport.save_settings(
        [rehab_transport.RehabTransport(transport_today.isoweekday(), dt.time(9, 30), "リハ迎え", "架空の文")],
        expected_version=rehab_version,
    )
    try:
        get_page("calendars-transport", "/calendars/transport")
    finally:
        rehab_transport.save_settings(rehab_saved, expected_version=rehab_transport.read_settings()[0])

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


def _value_of(definition):
    """項目の種類に合う架空の値。印刷に出る行と欄がなるべく全部そろうように選ぶ。"""
    if definition.kind == "date":
        return "2026-11-05"
    if definition.kind == "time":
        return "09:05"
    if definition.kind == "number":
        return 3
    if definition.kind == "check":
        return True
    if definition.kind == "multi":
        return list(definition.options[:2])
    if definition.kind == "choice":
        return "あり" if "あり" in definition.options else definition.options[0]
    return f"値{definition.key}"


def test_common_print_pages_with_missing_values_follow_ui_rules():
    """欠損の組み合わせでも、入力値が対応する印刷項目に届く。"""
    import random
    from app.forms.saved_form_copy import copied_print_schema
    from tests.html_query import has_no_print_hidden_attribute

    pages = []
    basic = {"resident_number": "6080", "name": "架空 太郎", "kana": "カクウ タロウ",
             "birth_date": "1940-01-01", "sex": "男", "care_level": "要介護3"}
    request = Request({"type": "http", "app": app, "method": "GET", "path": "/", "headers": [],
                       "query_string": b"", "router": app.router, "root_path": "", "scheme": "http",
                       "server": ("testserver", 80)})
    randomizer = random.Random(307)
    for key in ("kango", "kaigo", "nurse_info", "discharge_guidance", "specified_disease"):
        form = FORM_DEFINITIONS[key]
        copy = form.saved_form_copy
        source_fields = FORM_DEFINITIONS[copy.source_form].schema.all_fields if copy and not copy.choice else {}
        mappings = dict(copy.fields) if copy and not copy.choice else {}
        unit_overrides = {part.value_key for root in form.print_sections or () for part in root.walk() if part.unit}
        for iteration in range(3):
            values = {}
            for name, target in form.schema.all_fields.items():
                definition = source_fields.get(mappings.get(name), target)
                if target.kind == "calculated" and name not in mappings:
                    continue
                if iteration and randomizer.randrange(3) == 0:
                    values[name] = None
                elif definition.kind == "check":
                    values[name] = iteration != 1
                elif definition.kind == "number":
                    values[name] = 0 if iteration == 1 else 3
                else:
                    values[name] = _value_of(definition)
            effective = copied_print_schema(form, values, FORM_DEFINITIONS)
            prepared = form.prepare_values(values)
            response = _render_print(request, form, {"id": 1, "ptid": 1, "written_on": None, "created_at": None},
                                     prepared, basic, [], {})
            html_text = response.body.decode("utf-8")
            page = BeautifulSoup(html_text, "html.parser")
            assert "None" not in page.get_text()
            resident = page.select_one('[data-print-id="resident"]')
            name = resident.select_one('[data-print-id="resident-name"] [data-print-role="value"]')
            assert name.select_one("rb").get_text() == basic["name"]
            assert name.select_one("rt").get_text() == basic["kana"]
            assert name.find_next_sibling().get_text() == "様"
            assert has_no_print_hidden_attribute(name)
            for field, expected in (("resident-birth-date", "昭和 15年 1月 1日"),
                                    ("resident-sex", basic["sex"]), ("resident-care-level", basic["care_level"])):
                value_node = resident.select_one(f'[data-print-id="{field}"] [data-print-role="value"]')
                assert value_node.get_text() == expected
                assert has_no_print_hidden_attribute(value_node)
            excluded = {"written_on", "writer_floor", "writer", form.print_title_field}
            if key == "nurse_info":
                excluded -= {"written_on", "writer_floor", "writer"}
            for name, value in values.items():
                if name in excluded or value is None:
                    continue
                field = effective.all_fields[name]
                if field.kind == "calculated":
                    continue
                node = page.select_one(f'[data-print-id="{name}"]')
                assert node is not None, f"{key}.{name} の印刷項目がありません"
                rendered = node.select_one('[data-print-role="value"]')
                assert rendered is not None, f"{key}.{name} の値要素がありません"
                if field.kind == "check":
                    if value is False:
                        expected = "" if name.startswith("vac_") else "なし"
                        assert rendered.get_text().strip() == expected
                        assert node.get("data-print-state") == "unchecked"
                    else:
                        assert rendered.get_text().strip() not in ("", "なし")
                        assert node.get("data-print-state") == "filled"
                elif field.kind == "multi" and isinstance(value, list):
                    assert [item.get_text() for item in rendered.select("li")] == value
                elif field.kind == "date":
                    assert rendered.get_text().strip() == "2026/11/5"
                elif field.kind == "time":
                    assert rendered.get_text().strip() == "9:05"
                elif field.kind == "number":
                    assert rendered.get_text().strip() == str(value)
                    if field.unit and name not in unit_overrides:
                        unit = rendered.find_next_sibling(attrs={"data-print-role": "unit"})
                        assert unit is not None and unit.get_text() == field.unit
                else:
                    assert str(value) in rendered.get_text(), f"{key}.{name} の値が失われました"
            pages.append({"name": f"{key}-print-{iteration}", "html": html_text})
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


def _insert_into_empty_element(html_text: str, element_id: str, fragment_html: str) -> str:
    """空の要素の中に断片を差し込んだ HTML。アプリが出した文字はひとつも書き換えない。

    検査器は属性の生の文字も読むため、解析し直した木からは書き出さず、位置の特定にだけ解析を使う。
    """
    element = BeautifulSoup(html_text, "html.parser").select_one(f"#{element_id}")
    assert element is not None, f'id="{element_id}" の要素が見つかりません'
    assert not element.contents, f'id="{element_id}" の要素が空ではありません'
    # html.parser の行は改行文字 "\n" だけで数える
    lines = html_text.split("\n")
    tag_start = sum(len(line) + 1 for line in lines[:element.sourceline - 1]) + element.sourcepos
    position = html_text.index(">", tag_start) + 1
    assert html_text.startswith(f"</{element.name}>", position), f'id="{element_id}" の中身の位置が特定できません'
    return html_text[:position] + fragment_html + html_text[position:]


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
    summary_id = int(created.headers["location"].split("#", 1)[0].rsplit("/", 1)[-1])
    cleanup.append(summary_id)
    get_page("daily-log-records", "/daily_log/", month="2026-09")
    get_page("daily-log-edit", f"/daily_log/{summary_id}")
    edit = BeautifulSoup(pages[-1]["html"], "html.parser")
    # 「看護処置状況を開く」のポップアップに入る断片も検査する
    nursing_url = json.loads(edit.select_one("[data-nursing-care-url]")["data-nursing-care-url"])
    nursing = client.get(nursing_url)
    assert nursing.status_code == 200, "看護処置状況の断片を開けません"
    pages.append({
        "name": "daily-log-nursing-care-dialog",
        "html": _insert_into_empty_element(pages[-1]["html"], "nursing-care-content", nursing.text),
    })
    print_url = edit.select_one("[data-calendar-print]")["data-calendar-print"]
    printed = client.get(print_url)
    assert printed.status_code == 200
    assert BeautifulSoup(printed.text, "html.parser").select_one("[data-print-document]")
    pages.append({"name": "daily-log-print", "html": printed.text})
    _validate_rendered_pages(pages)


def test_rendered_admission_dialog_states_follow_ui_rules(client, monkeypatch, cleanup):
    calendar_response = client.get("/calendars/admissions", follow_redirects=False)
    assert calendar_response.status_code == 200
    def wrap_dialog(name: str, fragment_html: str) -> dict[str, str]:
        return {
            "name": name,
            "html": _insert_into_empty_element(calendar_response.text, "calendar-dialog-content", fragment_html),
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
    visited_pages: set[str] = set()
    while 'data-wizard-review' not in current.text:
        page_key = re.search(r'data-wizard-page="([^"]+)"', current.text).group(1)
        visited_pages.add(page_key)
        pages.append(wrap_dialog(f"admission-wizard-{page_key}", current.text))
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
    assert "data-external-guidance=" in reopened.text
    pages.append(wrap_dialog("admission-saved-dialog", reopened.text))

    # ウィザードの見直し画面から変更できる残りのページ（schedule 等）もすべて検証する。
    reopened_wizard_id = re.search(r'name="_wizard_id" value="([^"]+)"', reopened.text).group(1)
    for button in BeautifulSoup(reopened.text, "html.parser").select('button[name="_wizard_action"][value^="change:"]'):
        page_key = button["value"].split(":", 1)[1]
        if page_key in visited_pages:
            continue
        change_res = client.post(path, data={
            "_wizard_id": reopened_wizard_id,
            "_wizard_action": button["value"],
            "_external_summary_id": str(summary_id),
        })
        assert change_res.status_code == 200, change_res.text
        page_res = client.get(change_res.json()["next_url"])
        assert page_res.status_code == 200, page_res.text
        pages.append(wrap_dialog(f"admission-wizard-{page_key}", page_res.text))

    printed = client.get(summary_url("admission", ptid, summary_id, "print"))
    assert printed.status_code == 200
    pages.append({"name": "admission-print", "html": printed.text})

    admission_form = FORM_DEFINITIONS["admission"]
    admission_transport_html = _render_print(
        Request({"type": "http", "method": "GET", "path": "/", "headers": []}),
        admission_form,
        {"id": summary_id, "ptid": ptid, "written_on": None, "created_at": None},
        {
            "resident_id": ptid, "resident_name": "開発用花子", "admission_category": "S",
            "admission_date": "2026-12-01", "admission_time": "10:00", "arrival_time": "09:40",
            "discharge_date": "2026-12-05", "discharge_time": "15:00", "room_name": "2-01",
            "admission_transport": "公用車", "discharge_transport": "公用車",
            "pickup_departure_date": "2026-12-01", "pickup_departure_time": "09:30",
            "pickup_destination": "見本駅", "pickup_wheelchair": "普通",
            "dropoff_departure_date": "2026-12-05", "dropoff_departure_time": "15:00",
            "dropoff_destination": "自宅", "dropoff_wheelchair": "なし",
            "ventilator": True, "sputum_suction": False,
            "written_on": "2026-11-27", "writer": "架空看護師",
        },
        basic={"ptid": ptid, "name": "開発用花子"},
        diseases=[],
    ).body.decode("utf-8")
    pages.append({"name": "admission-print-with-transport", "html": admission_transport_html})

    visit_form = FORM_DEFINITIONS["visit"]
    visit_html = _render_print(
        Request({"type": "http", "method": "GET", "path": "/", "headers": []}),
        visit_form,
        {"id": 1, "ptid": ptid, "written_on": None, "created_at": None},
        {
            "visit_date": "2026-12-03", "departure_time": "09:45", "appointment_time": "10:30",
            "resident_id": ptid, "resident_name": "開発用花子", "resident_floor": "2F",
            "transport": "公用車あり", "wheelchair": "車椅子", "hospital": "見本病院", "department": "内科",
            "family_meeting_place": "施設", "visit_reason": "架空の検査", "notes": "架空の備考",
            "written_on": "2026-11-26", "writer": "架空看護師",
        },
        basic={"ptid": ptid, "name": "開発用花子"},
        diseases=[],
    ).body.decode("utf-8")
    pages.append({"name": "visit-print", "html": visit_html})

    full_page = client.get(summary_url("admission", ptid, summary_id))
    assert full_page.status_code == 200
    pages.append({"name": "admission-full-page", "html": full_page.text})

    full_url = summary_url("admission", ptid, summary_id)
    wizard_id = BeautifulSoup(full_page.text, "html.parser").select_one('[name="_wizard_id"]')["value"]
    change = client.post(full_url, data={"_wizard_id": wizard_id, "_wizard_action": "change:notes"}, follow_redirects=False)
    assert change.status_code == 303
    notes_page = client.get(change.headers["location"])
    next_page = client.post(change.headers["location"], data={
        "_wizard_id": wizard_id, "_wizard_action": "next", "notes": "変更した備考",
    }, follow_redirects=False)
    assert notes_page.status_code == 200
    assert next_page.status_code == 303
    changed_review = client.get(next_page.headers["location"])
    assert changed_review.status_code == 200

    header_result = subprocess.run(
        ["node", "tests/js/run-record-header.js"],
        cwd=ROOT, text=True, encoding="utf-8", capture_output=True, check=False, timeout=20,
        input=json.dumps({
            "calendarHtml": calendar_response.text,
            "fragmentHtml": reopened.text,
            "fullHtml": full_page.text,
            "changedHtml": changed_review.text,
            "messages": [action.message for action in FORM_DEFINITIONS["admission"].external_record_guidance],
            "printUrl": summary_url("admission", ptid, summary_id, "print"),
        }),
    )
    assert header_result.returncode == 0, f"{header_result.stdout}\n{header_result.stderr}"

    edit_id = re.search(r'name="_wizard_id" value="([^"]+)"', reopened.text).group(1)
    change = client.post(path, data={
        "_wizard_id": edit_id, "_wizard_action": "change:transport",
        "_external_summary_id": str(summary_id),
    })
    assert change.status_code == 200, change.text
    transport_url = change.json()["next_url"]
    transport_page = client.get(transport_url)
    assert transport_page.status_code == 200
    pages.append(wrap_dialog("admission-wizard-transport-edit", transport_page.text))
    invalid_transport = client.post(transport_url, data={
        "_wizard_id": edit_id, "_wizard_action": "next",
        "_external_summary_id": str(summary_id), "admission_transport": "公用車",
    })
    assert invalid_transport.status_code == 200, invalid_transport.text
    pickup_url = invalid_transport.json()["next_url"]
    pickup_page = client.get(pickup_url)
    assert pickup_page.status_code == 200
    pages.append(wrap_dialog("admission-wizard-pickup", pickup_page.text))
    invalid_update = client.post(pickup_url, data={
        "_wizard_id": edit_id, "_wizard_action": "next",
        "_external_summary_id": str(summary_id), "pickup_departure_time": "09:00",
    })
    assert invalid_update.status_code == 422
    pages.append(wrap_dialog("admission-unsaved-error-dialog", invalid_update.text))

    settings_icons = client.get("/settings/icons")
    assert settings_icons.status_code == 200
    pages.append({"name": "settings-icons", "html": settings_icons.text})

    _validate_rendered_pages(pages)


def test_styleguide_index_and_component_pages_isolate_css_and_crumbs(client):
    index = client.get("/styleguide")
    assert index.status_code == 200
    index_soup = BeautifulSoup(index.text, "html.parser")
    hrefs = {a["href"] for a in index_soup.select("main a[href^='/styleguide/']")}
    expected_hrefs = {f"/styleguide/{page.key}" for page in STYLEGUIDE_PAGES}
    assert hrefs == expected_hrefs

    assert client.get("/styleguide/no-such-component").status_code == 404

    forbidden_css_by_representative = {
        "crumbs": {
            "/static/css/pages/summary-form.css",
            "/static/css/pages/calendar.css",
            "/static/css/pages/print.css",
        },
        "badge": {
            "/static/css/pages/summary-form.css",
            "/static/css/pages/calendar.css",
            "/static/css/pages/print.css",
        },
        "form-controls": {
            "/static/css/pages/calendar.css",
            "/static/css/pages/print.css",
        },
        "print-node": {
            "/static/css/pages/summary-form.css",
            "/static/css/pages/calendar.css",
        },
        "form-wizard": {
            "/static/css/pages/print.css",
        },
    }

    for key, forbidden_css in forbidden_css_by_representative.items():
        res = client.get(f"/styleguide/{key}")
        assert res.status_code == 200
        soup = BeautifulSoup(res.text, "html.parser")
        css_paths = {
            link["href"].split("?", 1)[0]
            for link in soup.select('head link[rel="stylesheet"]')
        }
        assert css_paths.isdisjoint(forbidden_css)

    for page in STYLEGUIDE_PAGES:
        res = client.get(f"/styleguide/{page.key}")
        assert res.status_code == 200
        soup = BeautifulSoup(res.text, "html.parser")

        crumbs = soup.select_one("body > header.app-bar [data-ui='crumbs']")
        assert crumbs is not None
        links = crumbs.select("a")
        assert [a["href"] for a in links] == ["/", "/styleguide"]
        assert links[1].get_text(strip=True) == "見本"
        assert crumbs.select_one("[aria-current='page']").get_text(strip=True) == page.title

    crumbs_res = client.get("/styleguide/crumbs")
    crumbs_soup = BeautifulSoup(crumbs_res.text, "html.parser")
    assert crumbs_soup.select_one("main .app-bar [data-ui='crumbs']") is not None


def test_rendered_daycare_absence_pages_follow_ui_rules(client, monkeypatch):
    """デイケア休み連絡の一覧（未処理・処理済みの履歴）と、ホームのお知らせに件数の断片を差し込んだ画面を検査する。"""
    from app import daycare_absence, main

    ptid = 800_000_123
    records: dict[tuple, dict] = {}

    def record(no: int, body: str, date: dt.date = dt.date(2026, 12, 28)) -> dict:
        return {
            "kikan_cd": "1000", "ptid": ptid, "jigyosyo_no": "1151280015", "syurui_cd": "16",
            "keikakiroku_no": no, "st_no": 0, "kisai_date": date, "kisai_time": "10:00", "body": body,
            "writer_name": "架空の職員", "resident_name": "架空 太郎", "resident_number": "900000123",
        }

    def put(item: dict) -> None:
        records[daycare_absence.key_of(item)] = item

    monkeypatch.setattr(importer, "fetch_daycare_absences", lambda *args, **kwargs: [dict(r) for r in records.values()])
    monkeypatch.setattr(main, "_operator", lambda request: {"operator_id": "U001", "display_name": "架空の職員"})
    try:
        # 未処理（新しい記録）、本文が更新された処理済み、取り消された処理済み、処理済みの4つを作る
        new = record(1, "【休み連絡】1/5は休みます")
        updated = record(2, "【休み連絡】1/6は休みます")
        cancelled = record(3, "【休み連絡】1/7は休みます")
        done = record(4, "【休み連絡】1/8は休みます", date=dt.date(2026, 12, 1))
        for item in (new, updated, cancelled, done):
            put(item)
        operator = {"operator_id": "U001", "display_name": "架空の職員"}
        for item in (updated, cancelled, done):
            daycare_absence.check_record(daycare_absence.key_of(item), 0, daycare_absence.digest_of(item["body"]), operator)
        records[daycare_absence.key_of(updated)] = {**updated, "body": "【休み連絡】1/9は休みます"}
        del records[daycare_absence.key_of(cancelled)]
        put(new)

        pages: list[dict[str, str]] = []
        pages.append({"name": "daycare-absence-pending", "html": client.get("/daycare-absence/").text})
        pages.append({"name": "daycare-absence-done", "html": client.get("/daycare-absence/?view=done&month=2026-12").text})
        fragment = client.get("/daycare-absence/notice").text
        dashboard = client.get("/home/0").text
        dashboard_with_notice = re.sub(
            r'(<div data-async-notice="/daycare-absence/notice"[^>]*>).*?(</div>)',
            lambda match: match.group(1) + fragment + match.group(2), dashboard, count=1, flags=re.S,
        )
        pages.append({"name": "dashboard-daycare-notice", "html": dashboard_with_notice})
        _validate_rendered_pages(pages)
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM daycare_absence_check WHERE ptid = %s", (ptid,))


def test_rendered_renal_dose_pages_follow_ui_rules(client, monkeypatch):
    """腎機能低下のお知らせ断片を差し込んだ利用者のページと用法用量一覧ページを検査する。"""
    import datetime as dt

    rows = db.imedic_query("active_residents_roster.sql")
    assert rows
    ptid = int(rows[0]["ptid"])
    today = dt.date.today()

    monkeypatch.setattr(
        importer,
        "fetch_latest_ccr",
        lambda _ptid: importer.CcrRecord(value=45.0, value_text="45", recorded_date=today, quote="CCr=45ml/min"),
    )
    monkeypatch.setattr(
        importer,
        "fetch_prescriptions",
        lambda _ptid, _since: (
            [
                importer.Prescription(
                    ptid=ptid,
                    drug_name="架空レボフロキサシン錠500mg",
                    category="regular",
                    amount_text="1",
                    amount_unit="錠",
                    amount_kind="daily",
                    use_count=None,
                    usage_text="1日1回朝食後",
                    dose_breakdown=None,
                    order_date=today,
                    start_date=today,
                    end_date=today + dt.timedelta(days=5),
                    days_supplied=5,
                    is_brought_in=False,
                    is_eye_drops=False,
                    is_oral=True,
                    drug_price_code="6241013F3100",
                )
            ],
            [],
        ),
    )

    resident_html = client.get(f"/residents/{ptid}").text
    fragment = client.get(f"/residents/{ptid}/renal-dose-notice").text
    resident_with_notice = re.sub(
        r'(<div data-async-notice="/residents/' + str(ptid) + r'/renal-dose-notice"[^>]*>).*?(</div>)',
        lambda match: match.group(1) + fragment + match.group(2),
        resident_html,
        count=1,
        flags=re.S,
    )
    guide_html = client.get("/renal-dose-guide/").text
    _validate_rendered_pages([
        {"name": "resident-renal-dose-notice", "html": resident_with_notice},
        {"name": "renal-dose-guide", "html": guide_html},
    ])
