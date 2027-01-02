"""結合テスト（i-MEDIC は imedic_dev、アプリ用 DB は実行ごとの esona_app_test_*）。

i-MEDIC 側は読み取りのみ。独自データ側に作ったサマリーはテスト後に消す。
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from itertools import groupby
from pathlib import Path
from threading import Barrier
from typing import Any, NamedTuple

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import access_admission_import, access_import, db, importer, main as application, store
from app.calendars import CalendarDefinition
from app.doctype import FORM_DEFINITIONS, FORM_SLUGS, FORMS, SLUG_OF
from app.doctype.admission.admission import build_bbs_message
from app.forms.definition import FormDefinition, FormHooks
from app.forms.errors import FormErrors
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section, ValueCondition
from app.forms.printing import display, format_12h_time
from app.forms import population
from app.db.optimistic_lock import SaveConflict
from app.main import app, summary_url
from tests.admission_mock import mock_admission_import_queries as _mock_admission_import_queries
from tests.html_query import control_value, field_value, field_values


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def ptid() -> int:
    """サマリーがまだ1件も無い在所者を使う（画面から試しに保存したデータと干渉させない）。"""
    rows = db.imedic_query("active_residents_roster.sql")
    assert rows, "在所者が取得できない"
    db.init_app_db()
    with db.app_cursor() as cur:
        cur.execute("SELECT DISTINCT ptid FROM summary")
        used = {int(r["ptid"]) for r in cur.fetchall()}
    free = [int(r["ptid"]) for r in rows if int(r["ptid"]) not in used]
    assert free, "サマリーの無い在所者がいない"
    return free[0]


@pytest.fixture()
def cleanup():
    created: list[int] = []
    yield created
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM summary_revision WHERE summary_id = ANY(%s)", (created,))
        cur.execute("DELETE FROM summary WHERE id = ANY(%s)", (created,))


def _calendar_wizard_advance(client, url, wizard_id, *, summary_id=None, **answers):
    data = {"_wizard_id": wizard_id, "_wizard_action": "next", **answers}
    if summary_id is not None:
        data["_external_summary_id"] = str(summary_id)
    response = client.post(url, data=data)
    assert response.status_code == 200, response.text
    next_url = response.json().get("next_url")
    assert next_url
    page = client.get(next_url)
    assert page.status_code == 200, page.text
    return next_url, page


def _calendar_wizard_review(client, path, first_page, answers_by_page, *, summary_id=None):
    url, page, wizard_id, _ = _calendar_wizard_trace(
        client, path, first_page, answers_by_page, summary_id=summary_id,
    )
    assert 'data-wizard-review' in page.text
    return url, page, wizard_id


def _calendar_wizard_trace(client, path, first_page, answers_by_page, *, summary_id=None):
    wizard_id = _wizard_session_id(first_page)
    url, page = path, first_page
    page_keys = []
    while 'data-wizard-review' not in page.text:
        match = re.search(r'data-wizard-page="([^"]+)"', page.text)
        assert match, page.text
        page_keys.append(match.group(1))
        answers = answers_by_page.get(match.group(1), {})
        url, page = _calendar_wizard_advance(
            client, url, wizard_id, summary_id=summary_id, **answers,
        )
    return url, page, wizard_id, tuple(page_keys)


def _calendar_wizard_page(client, path, first_page, wanted_key, answers_by_page, *, summary_id=None):
    wizard_id = _wizard_session_id(first_page)
    url, page = path, first_page
    while 'data-wizard-review' not in page.text:
        match = re.search(r'data-wizard-page="([^"]+)"', page.text)
        assert match, page.text
        if match.group(1) == wanted_key:
            return url, page, wizard_id
        url, page = _calendar_wizard_advance(
            client, url, wizard_id, summary_id=summary_id,
            **answers_by_page.get(match.group(1), {}),
        )
    raise AssertionError(f"ページ {wanted_key!r} が通過しませんでした")


def _calendar_wizard_confirm(client, url, wizard_id, *, summary_id=None):
    data = {"_wizard_id": wizard_id, "_wizard_action": "confirm"}
    if summary_id is not None:
        data["_external_summary_id"] = str(summary_id)
    response = client.post(url, data=data)
    assert response.status_code == 200, response.text
    return response.json()


def _checked_floor(html_text: str) -> str | None:
    """利用者選択のフロアの切り替えで、チェックされている値（「すべて」は空文字）。"""
    radio = _soup(html_text).select_one('input[type="radio"][name="ward"]:checked')
    return None if radio is None else radio["value"]


def _soup(html_text: str) -> BeautifulSoup:
    return BeautifulSoup(html_text, "html.parser")


def _guidance_messages(html_text: str) -> list[str]:
    """帳票の画面に出る予定の操作のボタンが持つ案内（出る順）。"""
    return [json.loads(button["data-external-guidance"])
            for button in _soup(html_text).select("[data-external-guidance]")]


def _admission_guidance_messages() -> list[str]:
    return [action.message for action in FORM_DEFINITIONS["admission"].external_record_guidance]


def _record_screen(html_text: str) -> dict[str, Any]:
    """入所連絡票の画面の作り（帯・見直しの区分・下のボタン列）。ポップアップと全画面で比べる。"""
    soup = _soup(html_text)
    header = soup.select_one("[data-form-header]")
    review = soup.select_one("[data-wizard-review]")
    return {
        "title": header.select_one(".page-title").get_text(" ", strip=True),
        "header": [(field["data-key"], field.get_text(" ", strip=True))
                   for field in header.select("[data-dialog-header] [data-key]")],
        "guidance": _guidance_messages(html_text),
        "review": [section["aria-labelledby"] for section in review.select("section[aria-labelledby]")],
        "changes": [button["value"] for button in review.select('button[name="_wizard_action"]')],
        "actions": [
            (control.name, control.get("value"), control.get("data-calendar-print"),
             control.has_attr("data-calendar-delete"))
            for control in soup.select(".form-actions > *")
        ],
    }


def _save_version(page):
    return field_value(_soup(page.text), "_save_version")


def _open_save_version(client, url):
    page = client.get(url)
    assert page.status_code == 200, page.text
    return _save_version(page)


def test_imedic_connection_is_read_only():
    with db.imedic_cursor() as cur:
        cur.execute("SELECT current_setting('transaction_read_only')")
        assert cur.fetchone()["current_setting"] == "on"


def test_access_import_is_idempotent_even_after_the_imported_form_is_deleted(ptid):
    db.init_app_db()
    source_id = f"test:issue57:{uuid.uuid4().hex}"
    imported = {
        "source_id": source_id,
        "ptid": ptid,
        "values": {"written_on": "2026-10-09", "writer": "架空職員", "visit_date": "2026-12-03"},
        "provenance": {"visit_date": {"origin": "access", "recorded_on": "2026-10-09"}},
        "snapshot": {"basic": {}, "diseases": []},
        "created_at": dt.datetime(2026, 10, 9, 8, 15, tzinfo=dt.timezone(dt.timedelta(hours=9))),
        "updated_at": dt.datetime(2026, 11, 24, 16, 30, tzinfo=dt.timezone(dt.timedelta(hours=9))),
    }
    try:
        assert store.import_access_rows([imported]) == 1
        with db.app_cursor() as cur:
            cur.execute("SELECT id, origin, created_at, updated_at FROM summary WHERE access_source_id = %s", (source_id,))
            saved = dict(cur.fetchone())
        assert saved["origin"] == "access"
        assert saved["created_at"].astimezone(dt.timezone.utc).isoformat() == "2026-10-08T23:15:00+00:00"
        assert saved["updated_at"].astimezone(dt.timezone.utc).isoformat() == "2026-11-24T07:30:00+00:00"
        assert store.import_access_rows([imported]) == 0
        assert store.delete(saved["id"], "visit", expected_version=store.get(saved["id"])["version"])
        assert store.import_access_rows([imported]) == 0
        assert store.access_source_ids([source_id]) == {source_id}
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE access_source_id = %s", (source_id,))


def test_admission_candidate_query_matches_real_imedic_dev_history():
    with db.imedic_cursor() as cur:
        cur.execute(
            "SELECT DISTINCT ON (del_flg) ptid, date_s, del_flg "
            "FROM ktbl_riyorireki "
            "WHERE syurui_cd IN ('22', '25', '52') AND del_flg IN (0, 1) "
            "ORDER BY del_flg, date_s DESC, ptid, rireki_id"
        )
        samples = [dict(row) for row in cur.fetchall()]
        expected: dict[tuple[int, dt.date, bool], set[str]] = {}
        for sample in samples:
            key = (sample["ptid"], sample["date_s"], sample["del_flg"] == 1)
            cur.execute(
                "SELECT rireki_id::text AS record_id FROM ktbl_riyorireki "
                "WHERE ptid = %s AND date_s = %s AND del_flg = %s "
                "AND syurui_cd IN ('22', '25', '52') ORDER BY rireki_id",
                (sample["ptid"], sample["date_s"], sample["del_flg"]),
            )
            expected[key] = {row["record_id"] for row in cur.fetchall()}

    assert samples, "imedic_dev に入所・SS の利用履歴がありません"
    candidates = importer.fetch_admission_import_candidates([
        {
            "ptid": sample["ptid"],
            "admission_date": sample["date_s"],
            "cancelled": sample["del_flg"] == 1,
        }
        for sample in samples
    ])
    actual = {
        key: set(record_ids)
        for key, record_ids in access_admission_import._candidate_map(candidates).items()
    }

    assert actual == expected
    for candidate in candidates:
        key = (
            candidate["ptid"],
            candidate["admission_date"],
            candidate["is_cancelled"],
        )
        expected_count = len(expected[key])
        assert candidate["candidate_count"] == expected_count
        assert candidate["match_status"] == (
            "matched" if expected_count == 1 else "multiple_candidates"
        )


def test_access_patient_match_query_handles_zero_padding_and_ambiguous_numbers():
    with db.app_cursor() as cur:
        cur.execute(
            "CREATE TEMPORARY TABLE tbl_ptcnv "
            "(ptid bigint NOT NULL, pt_num text NOT NULL, ik_kbn text, kikan_cd text)"
        )
        cur.executemany(
            "INSERT INTO tbl_ptcnv (ptid, pt_num, ik_kbn, kikan_cd) VALUES (%s, %s, %s, %s)",
            [
                (71, "00421", "0", "A"),
                (71, "421", "1", "B"),
                (82, "0422", "0", "A"),
                (83, "422", "1", "A"),
            ],
        )

        rows = db.run_sql(cur, "access_patient_matches.sql", access_ids=[421, 422, 423])

    actual = {access_id: [] for access_id in (421, 422, 423)}
    for row in rows:
        if row["ptid"] is not None:
            actual[int(row["access_id"])].append(int(row["ptid"]))

    assert actual == {421: [71], 422: [82, 83], 423: []}


def test_access_patient_matches_agree_with_independent_imedic_dev_lookup():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute(
            "SELECT pt_num, array_agg(DISTINCT ptid ORDER BY ptid) AS ptids "
            "FROM tbl_ptcnv WHERE pt_num ~ '^[0-9]+$' "
            "GROUP BY pt_num ORDER BY length(pt_num), pt_num LIMIT 5"
        )
        samples = [dict(row) for row in cur.fetchall()]
        cur.execute(
            "SELECT max(pt_num::bigint) + 1 AS unmatched_id "
            "FROM tbl_ptcnv WHERE pt_num ~ '^[0-9]+$'"
        )
        unmatched_id = int(cur.fetchone()["unmatched_id"])

    assert samples, "imedic_dev に数字の pt_num がありません"
    access_ids = [int(sample["pt_num"]) for sample in samples] + [unmatched_id]
    expected = {
        int(sample["pt_num"]): sorted({int(ptid) for ptid in sample["ptids"]})
        for sample in samples
    }
    expected[unmatched_id] = []

    assert importer.fetch_access_patient_matches(access_ids) == expected


def test_admission_access_import_skips_deleted_external_records_and_is_idempotent():
    db.init_app_db()
    existing_ptid = 9_000_000_221
    imported_ptid = 9_000_000_222
    deleted_record_id = f"issue21-deleted-{uuid.uuid4().hex}"
    imported_record_id = f"issue21-imported-{uuid.uuid4().hex}"
    deleted_source_id = f"legacy:入所:deleted-{uuid.uuid4().hex}"
    imported_source_id = f"legacy:入所:imported-{uuid.uuid4().hex}"
    created_ids = []
    deleted_summary_id = store.create(
        "admission", existing_ptid,
        {"written_on": "2026-11-25", "notes": "元の入力"},
        {"basic": {}, "diseases": []},
        external_record_id=deleted_record_id,
    )
    created_ids.append(deleted_summary_id)

    def imported_row(ptid, source_id, record_id):
        return {
            "ptid": ptid,
            "source_id": source_id,
            "external_record_id": record_id,
            "values": {"written_on": "2026-11-25", "notes": "Access入力"},
            "provenance": {},
            "snapshot": {"basic": {}, "diseases": []},
        }

    try:
        assert store.delete(deleted_summary_id, "admission", expected_version=store.get(deleted_summary_id)["version"])
        assert store.existing_external_record_keys(
            "admission", [(existing_ptid, deleted_record_id)],
        ) == {(existing_ptid, deleted_record_id)}
        assert store.import_access_rows(
            [imported_row(existing_ptid, deleted_source_id, deleted_record_id)],
            "admission", conflict_target="all_unique_constraints",
        ) == 0

        row = imported_row(imported_ptid, imported_source_id, imported_record_id)
        assert store.import_access_rows(
            [row], "admission", conflict_target="all_unique_constraints",
        ) == 1
        assert store.import_access_rows(
            [row], "admission", conflict_target="all_unique_constraints",
        ) == 0
        imported_summary = store.by_external_key("admission", imported_ptid, imported_record_id)
        assert imported_summary is not None
        created_ids.append(imported_summary["id"])
        assert store.delete(imported_summary["id"], "admission", expected_version=store.get(imported_summary["id"])["version"])
        assert store.import_access_rows(
            [row], "admission", conflict_target="all_unique_constraints",
        ) == 0

        with db.app_cursor() as cur:
            cur.execute(
                "SELECT origin, field_values ->> 'notes' AS notes, deleted_at "
                "FROM summary WHERE id = %s",
                (deleted_summary_id,),
            )
            saved = dict(cur.fetchone())
        assert saved["origin"] == "app"
        assert saved["notes"] == "元の入力"
        assert saved["deleted_at"] is not None
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary_revision WHERE summary_id = ANY(%s)", (created_ids,))
            cur.execute("DELETE FROM summary WHERE id = ANY(%s)", (created_ids,))


def test_prepared_access_row_saves_without_translating_its_shape(ptid):
    db.init_app_db()
    source = {
        "ID": f"FICTIONAL-{uuid.uuid4().hex}",
        "last_update": dt.datetime(2026, 11, 24, 16, 30),
        "利用者ID": 421,
        "氏名": "Access name must not be used",
        "フロア": "Access floor must not be used",
        "定期か緊急": "緊急",
        "病院名": "見本病院",
        "科": "内科",
        "受診日": dt.datetime(2026, 12, 3),
        "予定月": None,
        "受診内容": "架空の検査",
        "診療情報提供書": True,
        "予約時間": dt.datetime(2026, 12, 3, 10, 30),
        "出発時間": dt.datetime(2026, 12, 3, 9, 45),
        "送迎方法": "家族送迎",
        "車椅子": "車椅子",
        "公用車手配": False,
        "家族待合せ場所": "病院",
        "備考": "架空の備考",
        "入力者名": "架空職員",
        "create_date": dt.datetime(2026, 10, 9, 8, 15),
    }
    resident = importer.Imported(
        basic={"ptid": ptid}, diseases=[], items={
            importer.VisitImportKey.RESIDENT_ID: importer.ImportedValue(
                ptid, "2026-11-20", "利用者台帳", status="present",
            ),
            importer.VisitImportKey.RESIDENT_NAME: importer.ImportedValue(
                "架空利用者", "2026-11-20", "利用者台帳", status="present",
            ),
            importer.VisitImportKey.RESIDENT_FLOOR: importer.ImportedValue(
                "2階", "2026-11-22", "病床配置", status="present",
            ),
        },
    )
    result = access_import.prepare_import([source], {421: [ptid]}, {ptid: resident})
    assert result["rejects"] == {}
    assert len(result["rows"]) == 1
    row = result["rows"][0]
    assert "written_on" not in row
    assert row["ptid"] == ptid
    assert row["values"]["written_on"] == "2026-10-09"

    try:
        assert store.import_access_rows([row]) == 1
        with db.app_cursor() as cur:
            cur.execute(
                "SELECT written_on, field_values ->> 'written_on' AS value_written_on, writer "
                "FROM summary WHERE access_source_id = %s",
                (row["source_id"],),
            )
            saved = dict(cur.fetchone())
        assert saved["written_on"] == dt.date(2026, 10, 9)
        assert saved["value_written_on"] == "2026-10-09"
        assert saved["writer"] == "架空職員"
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE access_source_id = %s", (row["source_id"],))


def test_calendar_lists_same_day_appointments_in_departure_order():
    db.init_app_db()
    ptid = 9_000_000_057
    summary_ids = []
    try:
        with db.app_cursor() as cur:
            for departure_time in ("11:00", "08:30", "09:45"):
                cur.execute(
                    "INSERT INTO summary (form_type, ptid, field_values, imedic_snapshot) "
                    "VALUES ('visit', %s, %s::jsonb, '{}'::jsonb) RETURNING id",
                    (ptid, json.dumps({"visit_date": "2026-11-25", "departure_time": departure_time})),
                )
                summary_ids.append(cur.fetchone()["id"])

        rows = store.list_for_calendar(
            "visit", "visit_date", "planned_month", dt.date(2026, 11, 1), dt.date(2026, 12, 1),
            "2026-11", "departure_time",
        )
        appointments = [row for row in rows if row["id"] in summary_ids]
        assert [row["field_values"]["departure_time"] for row in appointments] == ["08:30", "09:45", "11:00"]
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE id = ANY(%s)", (summary_ids,))


def _radio_values(root, name: str) -> list[str]:
    return [radio.get("value", "") for radio in root.select(f'input[type="radio"][name="{name}"]')]


def _grouped_radio_values(root, name: str) -> dict[str, list[str]]:
    """選択肢のまとまりの見出し → その中の radio の値。"""
    groups: dict[str, list[str]] = {}
    for group in root.select("span.choices-group"):
        title = "".join(node.get_text() for node in group.select(".choices-group__title")).strip()
        if values := _radio_values(group, name):
            groups.setdefault(title, []).extend(values)
    return groups


def _is_checked(root, name: str, value: str) -> bool:
    assert root.select_one(f'input[name="{name}"][value="{value}"]') is not None, f"{name}={value} の欄が無い"
    return value in field_values(root, name)


def _error_summary_roles(root) -> list[str]:
    return [node.get("role", "") for node in root.select("section.error-summary")]


def _has_field_error(root, key: str) -> bool:
    return root.select_one(f'div.form-field.has-error[data-key="{key}"]') is not None


def test_resident_list_and_detail(client, ptid):
    assert client.get("/").status_code == 200
    r = client.get(f"/residents/{ptid}")
    assert r.status_code == 200


@pytest.mark.parametrize("form_key", ["kango", "kaigo", "specified_disease"])
def test_create_edit_keeps_history(client, ptid, cleanup, form_key):
    new = client.get(summary_url(form_key, ptid))
    assert new.status_code == 200

    r = client.post(summary_url(form_key, ptid),
                    data={"written_on": "2026-11-16", "writer": "テスト記載者", "writer_floor": "2F"},
                    follow_redirects=False)
    assert r.status_code == 303
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", r.headers["location"]).group(1))
    cleanup.append(summary_id)

    printed = client.get(summary_url(form_key, ptid, summary_id, "print"))
    assert printed.status_code == 200
    if FORM_DEFINITIONS[form_key].show_writer:
        assert "テスト記載者" in printed.text
    else:
        assert "テスト記載者" not in printed.text

    # 上書きすると、直前の内容が控えに残る
    edit_url = summary_url(form_key, ptid, summary_id)
    r = client.post(edit_url,
                    data={"written_on": "2026-11-16", "writer": "修正後の記載者", "writer_floor": "2F",
                          "_save_version": _open_save_version(client, edit_url)},
                    follow_redirects=False)
    assert r.status_code == 303
    with db.app_cursor() as cur:
        cur.execute("SELECT writer FROM summary WHERE id = %s", (summary_id,))
        assert cur.fetchone()["writer"] == "修正後の記載者"
        cur.execute("SELECT writer FROM summary_revision WHERE summary_id = %s", (summary_id,))
        assert [x["writer"] for x in cur.fetchall()] == ["テスト記載者"]


def test_stale_and_invalid_summary_updates_keep_saved_values_and_history(client, ptid, cleanup):
    summary_id = store.create("kango", ptid, {"keika": "初回の記録"}, {"basic": {}, "diseases": []})
    cleanup.append(summary_id)
    url = summary_url("kango", ptid, summary_id)
    first = _open_save_version(client, url)
    second = _open_save_version(client, url)

    assert client.post(url, data={
        "_save_version": first, "keika": "先に保存した経過",
    }, follow_redirects=False).status_code == 303

    invalid = client.post(url, data={"_save_version": second, "keika": "あ" * 1301})
    assert invalid.status_code == 422
    draft = "後から入力した経過"
    for submitted in ({"_save_version": _save_version(invalid)}, {}, {"_save_version": "not-a-version"}):
        rejected = client.post(url, data={**submitted, "keika": draft}, follow_redirects=False)
        assert rejected.status_code == 409
        assert draft in rejected.text
        assert url in _main_link_targets(rejected.text)

    assert store.get(summary_id)["field_values"]["keika"] == "先に保存した経過"
    with db.app_cursor() as cur:
        cur.execute("SELECT field_values FROM summary_revision WHERE summary_id = %s", (summary_id,))
        assert [row["field_values"]["keika"] for row in cur.fetchall()] == ["初回の記録"]


@pytest.mark.parametrize(("is_doctor", "expected"), [(True, "職員医師"), (False, "架空医師"), (None, "架空医師")])
def test_specified_disease_prefills_doctor_from_operator_role(client, ptid, monkeypatch, is_doctor, expected):
    from app import main

    monkeypatch.setenv("SPECIFIED_DISEASE_DOCTOR_NAME", "架空医師")
    operator = {"display_name": "職員医師", "doctor": is_doctor, "terminal_name": "test", "occurred_at": "2026-11-17"}
    monkeypatch.setattr(main, "_operator", lambda request: operator)

    page = client.get(summary_url("specified_disease", ptid) + "?blank=1")

    assert page.status_code == 200
    assert f'name="doctor_name" value="{expected}"' in page.text
    if is_doctor:
        assert 'name="doctor_name" value="架空医師"' not in page.text


def test_specified_disease_screen_receives_the_decided_disease_drug_guidance(client, ptid):
    page = client.get(summary_url("specified_disease", ptid) + "?blank=1")

    assert page.status_code == 200
    guidance = json.loads(page.context["disease_drugs"])
    assert guidance["帯状疱疹"] == ["バラシクロビル錠５００ｍｇ"]
    assert "クラリスロマイシン錠２００ｍｇ" in guidance["肺炎"]
    assert "バクトラミン配合錠" in guidance["尿路感染症"]
    assert "バクトラミン配合錠" in guidance["蜂窩織炎"]
    assert guidance["慢性心不全の増悪"] == []
    assert all("フラジール内服錠２５０ｍｇ" not in drugs for drugs in guidance.values())


def test_specified_disease_screen_embeds_guidance_and_offers_every_guided_drug(client, ptid):
    page = client.get(summary_url("specified_disease", ptid) + "?blank=1")

    assert page.status_code == 200
    rendered = _soup(page.text)
    guidance_script = rendered.select_one("script#disease-drugs")
    assert guidance_script is not None
    guidance = json.loads(guidance_script.string)
    assert guidance["帯状疱疹"] == ["バラシクロビル錠５００ｍｇ"]
    assert "クラリスロマイシン錠２００ｍｇ" in guidance["肺炎"]
    assert "バクトラミン配合錠" not in guidance["肺炎"]
    assert "バクトラミン配合錠" in guidance["尿路感染症"]
    assert "バクトラミン配合錠" in guidance["蜂窩織炎"]
    assert guidance["慢性心不全の増悪"] == []
    guided_drugs = {drug for drugs in guidance.values() for drug in drugs}
    assert "フラジール内服錠２５０ｍｇ" not in guided_drugs
    for field_key in ("drug_1", "drug_2"):
        assert guided_drugs <= set(_radio_values(rendered, field_key))
        assert not (set(_grouped_radio_values(rendered, field_key)) & guided_drugs)


def test_specified_disease_drug_groups_keep_headings_non_selectable_and_blank_form_has_empty_infusions(
    client, ptid, cleanup,
):
    page = client.get(summary_url("specified_disease", ptid) + "?blank=1")
    assert page.status_code == 200
    rendered = _soup(page.text)

    assert {"肺炎", "慢性心不全の増悪", ""} <= set(_radio_values(rendered, "disease_name"))
    guidance = json.loads(rendered.select_one("script#disease-drugs").string)
    for field_key in ("drug_1", "drug_2"):
        groups = _grouped_radio_values(rendered, field_key)
        group_of = {drug: title for title, drugs in groups.items() for drug in drugs}
        # 案内の薬はどれもまとまりの中にある。肺炎の薬（抗菌薬）は同じまとまりで、帯状疱疹の薬は別のまとまり
        assert {drug for drugs in guidance.values() for drug in drugs} <= set(group_of)
        antibiotic_groups = {group_of[drug] for drug in guidance["肺炎"]}
        assert len(antibiotic_groups) == 1
        assert group_of[guidance["帯状疱疹"][0]] not in antibiotic_groups
        assert "" in _radio_values(rendered, field_key)
        assert not (set(groups) & set(_radio_values(rendered, field_key)))

    for key in (
        "lactec_d_amount", "lactec_d_days", "lactec_amount", "lactec_days",
        "ceftriaxone_amount", "ceftriaxone_days", "unasyn_amount", "unasyn_times", "unasyn_days",
    ):
        assert field_value(rendered, key) == ""

    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) FROM summary WHERE ptid = %s AND form_type = 'specified_disease'", (ptid,))
        before = cur.fetchone()["count"]
    rejected = client.post(
        summary_url("specified_disease", ptid),
        data={
            "treatment_from": "2024-05-01",
            "treatment_to": "2024-05-03",
            "disease_name": "帯状疱疹",
            "drug_1": "抗菌薬（内服）",
        },
        follow_redirects=False,
    )
    if rejected.status_code == 303:
        cleanup.append(int(re.search(r"/\d+/(\d+)(?:#saved)?$", rejected.headers["location"]).group(1)))
    assert rejected.status_code == 422
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) FROM summary WHERE ptid = %s AND form_type = 'specified_disease'", (ptid,))
        assert cur.fetchone()["count"] == before


def test_specified_disease_recalculates_derived_values_and_uses_its_print_sheet(client, ptid, cleanup, monkeypatch):
    from app import main

    monkeypatch.setenv("FACILITY_NAME", "架空施設フッター")
    r = client.post(summary_url("specified_disease", ptid), data={
        "diagnosis_date": "2024-03-10",
        "treatment_from": "2024-03-10",
        "treatment_to": "2024-03-12",
        "disease_name": "肺炎",
        "urine_test": "1",
        "drug_1": "クラリスロマイシン錠２００ｍｇ",
        "drug_1_delay": "1",
        "drug_2": "セファクロルカプセル２５０ｍｇ",
        "drug_2_delay": "3",
        "drug_2_days": "999",
        "drug_2_period": "1999/1/1 ～ 1999/1/1",
    }, follow_redirects=False)
    assert r.status_code == 303
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", r.headers["location"]).group(1))
    cleanup.append(summary_id)

    # 控えの年齢と印刷時の共通取得値を分け、古い控えが使われないことを確認する。
    with db.app_cursor() as cur:
        cur.execute("""
            UPDATE summary
            SET imedic_snapshot = jsonb_set(imedic_snapshot, '{basic,age}', to_jsonb(42), true)
            WHERE id = %s
        """, (summary_id,))
    monkeypatch.setattr(main.importer, "fetch_basic", lambda _: {"age": 99})
    printed = client.get(summary_url("specified_disease", ptid, summary_id, "print"))

    assert printed.status_code == 200
    assert "架空施設フッター" in printed.text
    edit = client.get(summary_url("specified_disease", ptid, summary_id))
    assert edit.status_code == 200
    assert "肺炎" in edit.text
    assert 'class="source-reference"' not in edit.text
    printed_soup = BeautifulSoup(printed.text, "html.parser")
    age = printed_soup.select_one('[data-print-id="resident-age"]')
    assert age.select_one('[data-print-role="value"]').get_text() == "99"
    assert age.select_one('[data-print-role="unit"]').get_text() == "歳"
    printed_soup = _soup(printed.text)
    assert printed_soup.select_one('[data-print-id="drug_2_period_from"] [data-print-role="value"]').get_text(strip=True) == "2024/3/13"
    assert printed_soup.select_one('[data-print-id="drug_2_period_to"] [data-print-role="value"]').get_text(strip=True) == "2024/3/15"
    assert "1999/1/1" not in printed.text and "999日分" not in printed.text
    with db.app_cursor() as cur:
        cur.execute("SELECT field_values FROM summary WHERE id = %s", (summary_id,))
        saved = cur.fetchone()["field_values"]
    assert "drug_2_days" not in saved and "drug_2_period" not in saved


@pytest.mark.parametrize("failure", [LookupError, psycopg2.OperationalError])
def test_specified_disease_print_uses_snapshot_age_when_latest_age_lookup_fails(
        client, ptid, cleanup, monkeypatch, failure):
    from app import main

    created = client.post(summary_url("specified_disease", ptid), data={
        "diagnosis_date": "2024-03-10",
        "treatment_from": "2024-03-10",
        "treatment_to": "2024-03-12",
    }, follow_redirects=False)
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", created.headers["location"]).group(1))
    cleanup.append(summary_id)
    with db.app_cursor() as cur:
        cur.execute("""
            UPDATE summary
            SET imedic_snapshot = jsonb_set(imedic_snapshot, '{basic,age}', to_jsonb(42), true)
            WHERE id = %s
        """, (summary_id,))

    def fail_age_lookup(_ptid):
        raise failure("test i-MEDIC lookup failure")

    monkeypatch.setattr(main.importer, "fetch_basic", fail_age_lookup)
    printed = client.get(summary_url("specified_disease", ptid, summary_id, "print"))

    assert printed.status_code == 200
    printed_soup = BeautifulSoup(printed.text, "html.parser")
    age = printed_soup.select_one('[data-print-id="resident-age"]')
    assert age.select_one('[data-print-role="value"]').get_text() == "42"
    assert age.select_one('[data-print-role="unit"]').get_text() == "歳"


@pytest.mark.parametrize("invalid", [
    {"treatment_from": "2024-05-02", "treatment_to": "2024-05-01"},
    {"drug_1_delay": "-1"},
    {"lactec_d_days": "1.5"},
    {"drug_2_delay": "NaN"},
    {"treatment_from": "9999-12-30", "treatment_to": "9999-12-31", "drug_2_delay": "1"},
])
def test_specified_disease_rejects_invalid_calculation_inputs_without_saving(client, ptid, cleanup, invalid):
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) FROM summary WHERE ptid = %s AND form_type = 'specified_disease'", (ptid,))
        before = cur.fetchone()["count"]

    data = {"treatment_from": "2024-05-01", "treatment_to": "2024-05-03", **invalid}
    response = client.post(summary_url("specified_disease", ptid), data=data, follow_redirects=False)
    if response.status_code == 303:
        cleanup.append(int(re.search(r"/\d+/(\d+)(?:#saved)?$", response.headers["location"]).group(1)))

    assert response.status_code == 422
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) FROM summary WHERE ptid = %s AND form_type = 'specified_disease'", (ptid,))
        assert cur.fetchone()["count"] == before


def test_specified_disease_does_not_carry_diagnosis_treatment_or_delay_dates(client, ptid, cleanup, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "_operator", lambda request: None)
    created = client.post(summary_url("specified_disease", ptid), data={
        "disease_name": "肺炎",
        "urine_test": "1",
        "diagnosis_date": "2025-02-01",
        "treatment_from": "2025-02-01",
        "treatment_to": "2025-02-05",
        "drug_1": "クラリスロマイシン錠２００ｍｇ",
        "drug_1_delay": "2",
        "lactec_d_days": "4",
        "lactec_d_delay": "1",
        "lactec_d_amount": "1",
        "lactec_amount": "1",
        "ceftriaxone_amount": "1",
        "unasyn_amount": "1",
        "unasyn_times": "2",
        "nebulizer_days": "5",
    }, follow_redirects=False)
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", created.headers["location"]).group(1))
    cleanup.append(summary_id)

    page = client.get(summary_url("specified_disease", ptid) + f"?base={summary_id}")
    assert page.status_code == 200
    for key in ("diagnosis_date", "treatment_from", "drug_1_delay",
                "lactec_d_days", "lactec_d_delay", "lactec_d_amount", "lactec_amount",
                "ceftriaxone_amount", "unasyn_amount", "unasyn_times", "nebulizer_days"):
        assert re.search(rf'name="{key}" value=""', page.text), key
    # 治療終了日は前回から引き継がず、新規作成時の当日を初期値にする。
    assert f'name="treatment_to" value="{dt.date.today().isoformat()}"' in page.text
    assert 'name="drug_1" value="クラリスロマイシン錠２００ｍｇ" checked' in page.text



def _imported(**kw) -> importer.Imported:
    values = kw.get("values", {})
    partial = kw.get("partial", {})
    items = {}
    for keys, _, _, label, date_kind, _, _ in importer.SOURCE_UNITS:
        for key in keys:
            if key in values:
                items[key] = importer.ImportedValue(
                    value=values[key], recorded_on="2026-11-20", source_label=label,
                    date_kind=date_kind, status="present",
                )
            elif key in partial:
                items[key] = importer.ImportedValue(
                    recorded_on="2026-11-20", source_label=label, date_kind=date_kind,
                    status="partial", partial=partial[key],
                )
    return importer.Imported(basic={}, diseases=[], items=items)


def test_imedic_value_wins_over_previous_even_when_empty():
    """i-MEDIC 上「褥瘡なし」なら、前回のサマリーに部位が残っていても引き継がない。"""
    from app.forms.population import initial_values
    base = {"written_on": "2025-01-01", "field_values": {"jokuso_part": ["仙骨部"], "jokuso_other": "尾骨部", "kyuin": "あり"}}
    imp = _imported(values={"jokuso_part": [], "jokuso_other": ""})
    values, origin, _, _ = initial_values(FORM_DEFINITIONS["kango"], imp, base)
    assert values["jokuso_part"] == [] and values["jokuso_other"] == ""
    assert origin["jokuso_part"] == "imedic"
    assert values["kyuin"] == "あり" and origin["kyuin"] == "prev"   # i-MEDIC に無い項目は前回から


def test_partial_import_merges_with_previous():
    """オムツの有無だけ i-MEDIC に従い、i-MEDIC が知らない選択肢（パッドなど）は前回から引き継ぐ。"""
    from app.forms.population import initial_values
    base = {"written_on": "2025-01-01", "field_values": {"hai_day_wear": ["オムツ", "パッド"], "hai_night_wear": ["パッド"]}}
    imp = _imported(partial={"hai_day_wear": (set(), {"オムツ"}), "hai_night_wear": ({"オムツ"}, set())})
    values, origin, _, provenance = initial_values(FORM_DEFINITIONS["kaigo"], imp, base)
    assert values["hai_day_wear"] == ["パッド"]              # i-MEDIC 上オムツなし → 前回のオムツは外す
    assert values["hai_night_wear"] == ["オムツ", "パッド"]  # i-MEDIC 上オムツあり → 加える
    assert origin["hai_day_wear"] == "prev"
    assert provenance["hai_night_wear"]["selections"] == {
        "オムツ": {
            "origin": "imedic", "recorded_on": "2026-11-20", "source_label": "排せつ支援計画",
            "date_kind": "評価日", "status": "partial", "note": "",
        },
        "パッド": {
            "origin": "prev", "recorded_on": "2025-01-01", "source_label": "前回サマリー",
            "date_kind": "記載日", "status": "present", "note": "",
        },
    }


# 帳票ごとの、引き継ぎ確認に使う項目: (自動で引き継ぐ選択項目, その値, 文章欄)
CARRY_CASES = {"kango": ("kyuin", "あり", "keika"), "kaigo": ("pajama", "あり", "mondai")}


@pytest.mark.parametrize("form_key", ["kango", "kaigo"])
def test_new_summary_carries_over_previous(client, ptid, cleanup, form_key):
    choice_key, choice_value, text_key = CARRY_CASES[form_key]
    r = client.post(summary_url(form_key, ptid), follow_redirects=False, data={
        "written_on": "2026-10-03", "writer": "前回の記載者", "writer_floor": "3F",
        choice_key: choice_value, text_key: "前回書いた文章です。",
    })
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", r.headers["location"]).group(1))
    cleanup.append(summary_id)

    page = client.get(summary_url(form_key, ptid)).text
    # 選択項目は自動で引き継ぎ、「前回の値」の印が付く
    assert f'name="{choice_key}" value="{choice_value}" checked' in page
    assert re.search(rf'class="form-field kind-choice carried" data-key="{choice_key}"', page)
    # その時点限りの項目（記載者・フロア）は引き継がない
    assert 'name="writer_floor" value="3F" checked' not in page
    # 文章欄は自動では入れず、参考表示と「写す」ボタンを出す
    assert re.search(rf'<textarea[^>]*id="f_{text_key}"[^>]*></textarea>', page)
    assert f'id="prev_{text_key}">前回書いた文章です。</div>' in page

    # 白紙で始める
    blank = client.get(summary_url(form_key, ptid) + "?blank=1").text
    assert f'name="{choice_key}" value="{choice_value}" checked' not in blank
    assert "前回書いた文章です。" not in blank

    # 履歴の任意の1件を元にする
    based = client.get(summary_url(form_key, ptid) + f"?base={summary_id}")
    assert based.status_code == 200
    other = "kaigo" if form_key == "kango" else "kango"
    # 他の帳票のサマリーを元に指定しても、それは使わない（エラーにもしない）
    mismatched = client.get(summary_url(other, ptid) + f"?base={summary_id}")
    assert mismatched.status_code == 200 and "前回書いた文章です。" not in mismatched.text


def test_validation_rejects_too_long_text_and_renders_linked_error_summary(client, ptid, cleanup):
    clean_page = client.get(summary_url("kango", ptid) + "?blank=1")
    clean_rendered = _soup(clean_page.text)
    assert clean_page.status_code == 200
    assert not _error_summary_roles(clean_rendered)

    long_text = "あ" * 1301
    r = client.post(summary_url("kango", ptid), data={"keika": long_text}, follow_redirects=False)
    assert r.status_code == 422
    assert long_text in r.text
    rendered = _soup(r.text)
    assert _error_summary_roles(rendered) == ["alert"]
    links = rendered.select('section.error-summary a[href^="#item-"]')
    assert [link["href"] for link in links] == ["#item-keika"]
    assert rendered.select_one("#item-keika") is not None  # リンクの移動先がある

    created = client.post(
        summary_url("kango", ptid), data={"keika": "保存済みの経過"}, follow_redirects=False,
    )
    assert created.status_code == 303
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", created.headers["location"]).group(1))
    cleanup.append(summary_id)
    edit_url = summary_url("kango", ptid, summary_id)
    updated = client.post(edit_url, data={
        "keika": long_text, "_save_version": _open_save_version(client, edit_url),
    }, follow_redirects=False)
    assert updated.status_code == 422
    assert long_text in updated.text
    assert store.get(summary_id)["field_values"]["keika"] == "保存済みの経過"


def test_new_input_shows_latest_height_and_weight_from_both_sources(client):
    """The form uses the newest of nutrition assessment and vital records for each value."""
    assert db.config.imedic_db().name == "imedic_dev"
    assert db.config.app_db().name.startswith("esona_app_test")
    candidates = db.imedic_query("active_residents_roster.sql")[:60]
    source_sql = """
        WITH p AS (SELECT %(ptid)s::numeric AS ptid),
        vital_height AS (
            SELECT r.result::numeric AS value, r.jissiymd AS measured_on
            FROM tbl_result r JOIN p ON p.ptid = r.ptid
            WHERE r.kensaid::text = '900000007'
              AND r.result ~ '^[0-9]+([.][0-9]+)?$'
              AND r.result::numeric BETWEEN 100 AND 200
            ORDER BY r.jissiymd DESC, r.seq DESC LIMIT 1
        ),
        assessed_height AS (
            SELECT a.height AS value, a.jishi_date AS measured_on
            FROM etbl3_eiyo_ass_d a
            JOIN tbl_kikan_m k ON k.kikan_cd = a.kikan_cd
            JOIN p ON p.ptid = a.ptid
            WHERE a.height > 0
            ORDER BY a.jishi_date DESC NULLS LAST, a.cre_date DESC, a.rireki_id DESC LIMIT 1
        ),
        vital_weight AS (
            SELECT r.result::numeric AS value, r.jissiymd AS measured_on
            FROM tbl_result r JOIN p ON p.ptid = r.ptid
            WHERE r.kensaid::text = '900000008'
              AND r.result ~ '^[0-9]+([.][0-9]+)?$'
              AND r.result::numeric BETWEEN 20 AND 150
            ORDER BY r.jissiymd DESC, r.jissitime DESC NULLS LAST, r.seq DESC LIMIT 1
        ),
        assessed_weight AS (
            SELECT a.weight AS value, a.jishi_date AS measured_on
            FROM etbl3_eiyo_ass_d a
            JOIN tbl_kikan_m k ON k.kikan_cd = a.kikan_cd
            JOIN p ON p.ptid = a.ptid
            WHERE a.weight > 0
            ORDER BY a.jishi_date DESC NULLS LAST, a.cre_date DESC, a.rireki_id DESC LIMIT 1
        )
        SELECT vital_height.value AS vital_height, vital_height.measured_on AS vital_height_date,
               assessed_height.value AS assessed_height, assessed_height.measured_on AS assessed_height_date,
               vital_weight.value AS vital_weight, vital_weight.measured_on AS vital_weight_date,
               assessed_weight.value AS assessed_weight, assessed_weight.measured_on AS assessed_weight_date
        FROM p
        LEFT JOIN vital_height ON true
        LEFT JOIN assessed_height ON true
        LEFT JOIN vital_weight ON true
        LEFT JOIN assessed_weight ON true
    """

    expected = None
    ptid = None
    with db.imedic_cursor() as cur:
        for resident in candidates:
            candidate_id = int(resident["ptid"])
            cur.execute(source_sql, {"ptid": candidate_id})
            row = cur.fetchone()
            has_both_sources = all(row[key] is not None for key in (
                "vital_height", "vital_height_date", "assessed_height", "assessed_height_date",
                "vital_weight", "vital_weight_date", "assessed_weight", "assessed_weight_date",
            ))
            if not has_both_sources:
                continue

            height_source = "vital" if row["vital_height_date"] > row["assessed_height_date"] else "assessed"
            weight_source = "vital" if row["vital_weight_date"] >= row["assessed_weight_date"] else "assessed"
            if height_source == weight_source:
                continue
            expected = {
                "height": (row[f"{height_source}_height"], row[f"{height_source}_height_date"]),
                "weight": (row[f"{weight_source}_weight"], row[f"{weight_source}_weight_date"]),
            }
            ptid = candidate_id
            break

    assert expected is not None and ptid is not None, "No dev resident has measurements from both sources"
    page = client.get(summary_url("kango", ptid) + "?blank=1")
    assert page.status_code == 200
    values = page.context["values"]
    refs = page.context["refs"]
    for key, (value, measured_on) in expected.items():
        assert float(values[key]) == float(value)
        expected_date = f"{measured_on.year}/{measured_on.month}/{measured_on.day}"
        assert refs[key] == f"i-MEDIC（身体測定） 測定日 {expected_date}"


def _some_logged_ip() -> tuple[str, str]:
    """操作ログで最も新しい行の (IPアドレス, 職員名)。値はテストの中だけで使い、表示しない。"""
    with db.imedic_cursor() as cur:
        cur.execute("SELECT ip_addr, user_name FROM sytbl_log WHERE coalesce(user_id, '') <> '' "
                    "AND coalesce(user_name, '') <> '' ORDER BY log_datetime DESC, log_no DESC LIMIT 1")
        row = cur.fetchone()
    return row["ip_addr"], row["user_name"]


def test_current_operator_is_latest_log_row_for_the_terminal():
    ip, name = _some_logged_ip()
    op = importer.current_operator(ip, max_age_hours=24 * 365 * 5)
    assert op is not None and op["display_name"] == name
    assert isinstance(op["doctor"], bool)
    # その端末の最新の操作であること（最新の要件）
    with db.imedic_cursor() as cur:
        cur.execute("SELECT max(log_datetime) AS m FROM sytbl_log WHERE ip_addr = %s AND coalesce(user_id, '') <> ''", (ip,))
        assert op["occurred_at"] == cur.fetchone()["m"].isoformat()
        cur.execute("""
            SELECT COALESCE(j.jobcd = 1, false) AS is_doctor
            FROM tbl_user_m u
            LEFT JOIN tbl_job_m j ON j.jobcd = u.kjobcd AND j.kikan_cd = u.kikan_cd AND j.ik_kbn = '1'
            WHERE u.userid = %s
            ORDER BY u.sid DESC LIMIT 1
        """, (op["operator_id"],))
        assert op["doctor"] is cur.fetchone()["is_doctor"]
    assert importer.current_operator("203.0.113.250", 12) is None      # 操作ログに無いIP
    assert importer.current_operator(None, 12) is None


def test_writer_is_prefilled_from_operation_log(client, ptid, monkeypatch):
    ip, name = _some_logged_ip()
    monkeypatch.setenv("DEV_CLIENT_IP", ip)
    monkeypatch.setenv("OPERATOR_MAX_AGE_HOURS", str(24 * 365 * 5))
    page = client.get(summary_url("kango", ptid) + "?blank=1").text
    assert f'name="writer" value="{name}"' in page

    monkeypatch.setenv("DEV_CLIENT_IP", "203.0.113.250")
    page = client.get(summary_url("kango", ptid) + "?blank=1").text
    assert 'name="writer" value=""' in page


def test_ward_name_to_floor():
    assert importer.ward_to_floor("３Fフロア") == "3F"
    assert importer.ward_to_floor("２Fフロア") == "2F"
    assert importer.ward_to_floor("４Fフロア") == "4F"
    assert importer.ward_to_floor("新館１Fフロア") == "1F"
    assert importer.ward_to_floor("新館２Fフロア") is None      # ２Fフロアと区別できない
    assert importer.ward_to_floor("") is None and importer.ward_to_floor(None) is None


def test_floor_is_prefilled_only_on_new(client, ptid, cleanup, monkeypatch):
    """職員マスタに初期表示フロアがある職員なら、新規作成時にフロアが選ばれている。修正時は変えない。"""
    with db.imedic_cursor() as cur:   # 初期表示フロアが登録されている職員の、最新の操作行
        cur.execute("""
            SELECT l.ip_addr, b.sub_str6 FROM sytbl_log l
            JOIN ktbl_user_sub b ON b.userid = l.user_id AND coalesce(b.sub_kbn6, '') <> ''
            WHERE coalesce(l.user_name, '') <> ''
              AND l.log_datetime = (SELECT max(x.log_datetime) FROM sytbl_log x WHERE x.ip_addr = l.ip_addr AND coalesce(x.user_id, '') <> '')
            ORDER BY l.log_datetime DESC LIMIT 1""")
        row = cur.fetchone()
    assert row, "初期表示フロアのある職員の操作ログが無い"
    floor = importer.ward_to_floor(row["sub_str6"])
    assert floor in ("1F", "2F", "3F", "4F")
    monkeypatch.setenv("DEV_CLIENT_IP", row["ip_addr"])
    monkeypatch.setenv("OPERATOR_MAX_AGE_HOURS", str(24 * 365 * 5))

    page = client.get(summary_url("kaigo", ptid) + "?blank=1").text
    assert f'name="writer_floor" value="{floor}" checked' in page

    # 修正画面では、保存済みの内容のまま（フロア未選択で保存したものに、後から入れない）
    r = client.post(summary_url("kaigo", ptid), data={"written_on": "2026-11-16"}, follow_redirects=False)
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", r.headers["location"]).group(1))
    cleanup.append(summary_id)
    edit = client.get(summary_url("kaigo", ptid, summary_id)).text
    assert f'name="writer_floor" value="{floor}" checked' not in edit


@pytest.mark.parametrize("url", ["/calendars/admissions/new", "/calendars/visits/new", "/ns_summary/pick"])
def test_picker_returns_503_when_residents_cannot_be_read(client, monkeypatch, url):
    def unreachable():
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_resident_directory", unreachable)
    picker = client.get(url)
    assert picker.status_code == 503


def test_calendar_index_lists_every_registered_calendar(client):
    page = client.get("/calendars/")
    assert page.status_code == 200
    assert 'href="/calendars/visits"' in page.text
    assert 'href="/calendars/admissions"' in page.text


@pytest.mark.parametrize(
    ("ptid", "previous_date", "category"),
    [(80999991, None, "新規"), (80999992, dt.date(2024, 4, 1), "再利用")],
)
def test_waiting_list_is_registered_and_managed_from_admissions_calendar(
    client, monkeypatch, cleanup, ptid, previous_date, category,
):
    basic = {
        "ptid": ptid, "resident_number": "735", "name": "架空利用者", "kana": "ｶｸｳﾘﾖｳｼｬ", "birth_date": None,
        "age": None, "sex": None, "address": None, "care_level": None,
        "key_person_name": None, "key_person_relationship": None,
        "key_person_phone_1": None, "key_person_phone_2": None,
    }
    monkeypatch.setattr(importer, "fetch_basic", lambda requested_ptid: basic)
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [{
        "ptid": ptid, "resident_number": "735", "name": basic["name"], "kana": basic["kana"],
        "ward_name": "", "room": None, "bed": None, "age": None, "sex": "",
        "in_residence": False, "admission_date": None, "discharge_date": None, "registration_date": None,
    }, {
        "ptid": ptid + 1, "resident_number": "900", "name": "在所中の方", "kana": "ザイショ",
        "ward_name": "２Fフロア", "room": None, "bed": None, "age": None, "sex": "",
        "in_residence": True, "admission_date": None, "discharge_date": None, "registration_date": None,
    }])

    def imedic_query(sql_file, **params):
        if sql_file == "waiting_list_import.sql":
            return [{"previous_admission_date": previous_date}]
        if sql_file in ("waiting_list_schedules.sql", "resident_family_contacts.sql"):
            return []
        raise AssertionError(f"Unexpected i-MEDIC query: {sql_file}")

    monkeypatch.setattr(db, "imedic_query", imedic_query)
    monkeypatch.setattr(importer, "fetch_admission_calendar", lambda *_: [])

    picker = client.get("/calendars/admissions/new")
    assert picker.status_code == 200
    rows = {row["data-ptid"]: row for row in _soup(picker.text).select("tr[data-ptid]")}
    assert "hidden" not in rows[str(ptid)].attrs                  # 在所中でない人は、初めから並ぶ
    assert "hidden" in rows[str(ptid + 1)].attrs                  # 在所中の人は並ばない

    form_path = f"/calendars/admissions/new/{ptid}?calendar_dialog=1"
    form = client.get(form_path)
    assert form.status_code == 200
    assert 'data-calculated="resident_id" data-ui="field_control">735</span>' in form.text
    assert 'data-calculated="resident_name" data-ui="field_control">架空利用者</span>' in form.text
    assert f'data-calculated="admission_category" data-ui="field_control">{category}</span>' in form.text
    assert 'name="notes"' in form.text
    assert 'name="resident_id"' not in form.text
    assert 'name="resident_name"' not in form.text
    assert 'name="admission_category"' not in form.text

    notes = "1行目\n2行目"
    action_match = re.search(
        r'<form[^>]*action="([^"]+)"[^>]*data-calendar-form', form.text,
    )
    assert action_match
    form_action = html.unescape(action_match.group(1))
    saved = client.post(form_action, data={"notes": notes})
    assert saved.status_code == 200, saved.text
    saved_result = saved.json()
    summary_id = saved_result["summary_id"]
    cleanup.append(summary_id)
    assert saved_result["print_url"] == ""
    assert store.get(summary_id)["field_values"] == {
        "resident_id": "735",
        "resident_name": "架空利用者",
        "admission_category": category,
        "notes": notes,
    }

    for month in ("2026-09", "2026-12"):
        page = client.get(f"/calendars/admissions/month?month={month}")
        assert page.status_code == 200
        assert "架空利用者" in page.text
        assert f'href="/waiting_list/{ptid}/{summary_id}?calendar_dialog=1"' in page.text
    calendar = client.get("/calendars/admissions")
    assert 'data-calendar-create data-date=""' in calendar.text

    edit_path = f"/waiting_list/{ptid}/{summary_id}?calendar_dialog=1"
    reopened = client.get(edit_path)
    assert reopened.status_code == 200
    copy_match = re.search(r'<textarea[^>]*data-copy-text[^>]*>(.*?)</textarea>', reopened.text, re.S)
    assert copy_match is not None
    assert html.unescape(copy_match.group(1)) == (
        f"入所連絡:[{category}・待機]\n[ID]735\n[氏名]架空利用者\n[備考]{notes}"
    )
    assert 'data-copy-byte-limit="400"' in reopened.text
    assert 'data-copy-trigger' in reopened.text
    copy_button = re.search(r'<button[^>]*data-copy-trigger[^>]*>(.*?)</button>', reopened.text, re.S)
    assert copy_button is not None

    resident_page = client.get(f"/residents/{ptid}")
    assert resident_page.status_code == 200
    assert client.get("/waiting_list/").status_code == 404
    assert client.get(f"/waiting_list/{ptid}").status_code == 405
    assert client.get(f"/waiting_list/{ptid}/{summary_id}/print").status_code == 404
    full_edit = client.get(f"/waiting_list/{ptid}/{summary_id}")
    assert full_edit.status_code == 200

    old_version = _save_version(reopened)
    edited = client.post(edit_path, data={"notes": "更新後の備考", "_save_version": _save_version(full_edit)})
    assert edited.status_code == 200, edited.text
    assert store.get(summary_id)["field_values"]["notes"] == "更新後の備考"
    assert store.get(summary_id)["field_values"]["admission_category"] == category
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) AS count FROM summary_revision WHERE summary_id = %s", (summary_id,))
        assert cur.fetchone()["count"] == 1

    delete_path = f"/calendars/admissions/documents/{summary_id}/delete"
    for stale in ({"_save_version": old_version}, {}, {"_save_version": "invalid"}):
        rejected = client.post(delete_path, data=stale)
        assert rejected.status_code == 409
        assert store.get(summary_id)["field_values"]["notes"] == "更新後の備考"
    deleted = client.post(delete_path, data={"_save_version": _open_save_version(client, edit_path)})
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert store.get(summary_id) is None


def test_waiting_list_calendar_hides_scheduled_residents_from_saved_date(client, monkeypatch, cleanup):
    created_on = dt.datetime(2026, 10, 10, 15, 0, tzinfo=dt.timezone.utc)
    records = (
        (80999981, dt.date(2026, 10, 11)),
        (80999982, dt.date(2026, 10, 10)),
        (80999983, None),
    )
    saved_ids = []
    for index, (ptid, _) in enumerate(records):
        saved_ids.append(store.create(
            "waiting_list", ptid,
            {
                "resident_id": ptid, "resident_name": f"架空利用者{index + 1}",
                "admission_category": "新規", "notes": None,
            },
            {"basic": {"ptid": ptid, "name": f"架空利用者{index + 1}"}, "diseases": []},
            created_at=created_on,
        ))
    cleanup.extend(saved_ids)
    monkeypatch.setattr(importer, "fetch_admission_calendar", lambda *_: [])
    monkeypatch.setattr(importer, "fetch_waiting_list_schedule_dates", lambda _: {
        records[0][0]: dt.date(2026, 10, 11),
        records[1][0]: dt.date(2026, 10, 10),
    })

    for month in ("2026-09", "2026-12"):
        page = client.get(f"/calendars/admissions/month?month={month}")
        assert page.status_code == 200
        assert "架空利用者1" not in page.text
        assert "架空利用者2" in page.text
        assert "架空利用者3" in page.text
    assert all(store.get(summary_id) for summary_id in saved_ids)


def test_waiting_list_schedule_import_matches_latest_active_imedic_dates():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT DISTINCT ptid
            FROM ktbl_riyorireki
            WHERE syurui_cd IN ('22', '25', '52') AND del_flg IN (0, 1)
        """)
        ptids = [int(row["ptid"]) for row in cur.fetchall()]

        cur.execute("""
            SELECT ptid, date_s
            FROM (
                SELECT ptid, date_s,
                       row_number() OVER (
                           PARTITION BY ptid ORDER BY date_s DESC, rireki_id DESC
                       ) AS row_rank
                FROM ktbl_riyorireki
                WHERE syurui_cd IN ('22', '25', '52') AND del_flg = 0
                  AND date_s IS NOT NULL
            ) AS ranked
            WHERE row_rank = 1
        """)
        expected_dates = {
            int(row["ptid"]): row["date_s"]
            for row in cur.fetchall()
        }

        cur.execute("""
            SELECT count(*) FILTER (WHERE active_count > 1) AS multiple_active_residents,
                   count(*) FILTER (
                       WHERE latest_cancelled_date > latest_active_date
                   ) AS canceled_after_active_residents
            FROM (
                SELECT ptid,
                       count(*) FILTER (WHERE del_flg = 0) AS active_count,
                       max(date_s) FILTER (WHERE del_flg = 0) AS latest_active_date,
                       max(date_s) FILTER (WHERE del_flg = 1) AS latest_cancelled_date
                FROM ktbl_riyorireki
                WHERE syurui_cd IN ('22', '25', '52') AND del_flg IN (0, 1)
                GROUP BY ptid
            ) AS grouped
        """)
        coverage = dict(cur.fetchone())

    assert ptids, "imedic_dev に入所・SS履歴がありません"
    assert expected_dates, "imedic_dev に取り消されていない入所・SS履歴がありません"
    assert coverage["multiple_active_residents"] > 0, "imedic_dev に複数の有効な入所・SS履歴を持つ利用者がいません"
    assert coverage["canceled_after_active_residents"] > 0, "imedic_dev に有効予定より後日の取り消し予定がありません"

    actual_dates = importer.fetch_waiting_list_schedule_dates(ptids)
    if len(actual_dates) != len(expected_dates):
        pytest.fail("入所・SS予定の対象利用者が SQL の独立集計と一致しません")
    for ptid, expected_date in expected_dates.items():
        if actual_dates.get(ptid) != expected_date:
            pytest.fail("利用者ごとの最新の有効な入所・SS日が一致しません")


def test_waiting_list_with_only_pre_registration_imedic_schedule_remains_visible(client, cleanup):
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT ptid
            FROM ktbl_riyorireki
            WHERE syurui_cd IN ('22', '25', '52') AND del_flg = 0
            ORDER BY date_s DESC, ptid
            LIMIT 1
        """)
        candidate = cur.fetchone()
    assert candidate is not None, "imedic_dev に有効な入所・SS予定がありません"

    ptid = int(candidate["ptid"])
    latest_schedule = importer.fetch_waiting_list_schedule_dates([ptid]).get(ptid)
    assert latest_schedule is not None, "imedic_dev の有効予定日を待機者用 SQL から取得できません"
    registered_on = latest_schedule + dt.timedelta(days=1)
    japan = dt.timezone(dt.timedelta(hours=9))
    created_at = dt.datetime.combine(registered_on, dt.time(12), tzinfo=japan)
    resident_name = "実データ照合用の架空利用者"
    summary_id = store.create(
        "waiting_list", ptid,
        {
            "resident_id": ptid, "resident_name": resident_name,
            "admission_category": "新規", "notes": None,
        },
        {"basic": {"ptid": ptid, "name": resident_name}, "diseases": []},
        created_at=created_at,
    )
    cleanup.append(summary_id)

    page = client.get(f"/calendars/admissions/month?month={latest_schedule:%Y-%m}")
    assert page.status_code == 200
    if resident_name not in page.text:
        pytest.fail("登録日より前の有効予定で待機者が欄から消えました")


class _CalendarGrid(NamedTuple):
    entries: dict[str, list[str]]
    no_print_entries: list[str]
    unsaved_entries: list[str]
    hidden_entries: list[str]


def _calendar_grid(html_text: str) -> _CalendarGrid:
    grid = _CalendarGrid({}, [], [], [])
    for cell in _soup(html_text).select('section[role="gridcell"]'):
        entries = grid.entries.setdefault(cell.get("aria-label", ""), [])
        for item in cell.select("li.calendar-entry"):
            label = item.select_one(".calendar-entry__label")
            text = " ".join(label.get_text().split()) if label else " ".join(item.get_text().split())
            entries.append(text)
            if "no-print" in item.get("class", []):
                grid.no_print_entries.append(text)
            if item.has_attr("hidden"):
                grid.hidden_entries.append(text)
            if "calendar-entry--unsaved" in item.get("class", []):
                grid.unsaved_entries.append(text)
    return grid


def _expected_admission_calendar_rows(start_date: dt.date) -> list[dict]:
    end_date = (start_date.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    query = """
        SELECT r.date_s, r.time_s, r.ptid, r.rireki_id, r.syurui_cd,
               r.del_flg = 1 AS is_cancelled,
               p.pt_name,
               (
                   SELECT NULLIF(BTRIM(room.room_name), '')
                   FROM tbl_inout io
                   JOIN tbl_bedj bed
                     ON bed.ptid = io.ptid AND bed.ioid = io.ioid
                    AND bed.ik_kbn = io.ik_kbn AND bed.kikan_cd = io.kikan_cd
                    AND bed.io_seq = io.io_seq AND bed.rec_sts = '0'
                    AND bed.ent_date <= r.date_s AND bed.out_date >= r.date_s
                   JOIN tbl_room_m room
                     ON room.byoutou_id = bed.byoutou_id
                    AND bed.room_id = room.room_id::text
                    AND room.st_ymd <= r.date_s AND room.ed_ymd >= r.date_s
                   WHERE io.ptid = r.ptid AND io.io_nyuin_ymd = r.date_s
                     AND io.io_kbn = '0' AND io.rec_sts = '0'
                   ORDER BY bed.bed_ymd DESC, room.st_ymd DESC
                   LIMIT 1
               ) AS room_name
        FROM ktbl_riyorireki r
        JOIN tbl_ptinf p ON p.ptid = r.ptid
        WHERE r.date_s >= %(start_date)s AND r.date_s < %(end_date)s
          AND r.syurui_cd IN ('52', '22', '25') AND r.del_flg IN (0, 1)
        ORDER BY r.date_s, r.time_s ASC NULLS LAST, r.ptid, r.rireki_id
    """
    with db.imedic_cursor() as cur:
        cur.execute(query, {"start_date": start_date, "end_date": end_date})
        rows = [dict(row) for row in cur.fetchall()]
        if not rows:
            return rows
        ptids = list({row["ptid"] for row in rows})
        cur.execute(
            "SELECT ptid, date_s, syurui_cd, del_flg FROM ktbl_riyorireki "
            "WHERE ptid = ANY(%s) AND date_s < %s",
            (ptids, end_date),
        )
        history_by_ptid: dict[Any, list[dict]] = {}
        for history in cur.fetchall():
            history_by_ptid.setdefault(history["ptid"], []).append(dict(history))

    supported_services = {"52", "22", "25"}
    for row in rows:
        row["has_previous_stay"] = any(
            history["date_s"] < row["date_s"]
            and history["syurui_cd"] in supported_services
            and history["del_flg"] == 0
            for history in history_by_ptid.get(row["ptid"], [])
        )
    return rows


def _admission_display(row: dict, category: str | None = None) -> str:
    if category is None:
        category = "S" if row["syurui_cd"] in {"22", "25"} else (
            "再" if row["has_previous_stay"] else "新"
        )
    parts = [f"[{category}]"]
    if row["room_name"]:
        parts.append(row["room_name"])
    if row["pt_name"]:
        parts.append(row["pt_name"])
    return " ".join(parts)


def test_admission_calendar_matches_september_imedic_records(client):
    assert db.config.imedic_db().name == "imedic_dev"
    assert db.config.app_db().name.startswith("esona_app_test")
    start_date = dt.date(2026, 9, 1)
    expected_rows = _expected_admission_calendar_rows(start_date)
    assert expected_rows, "No September admission records are available in imedic_dev"

    response = client.get("/calendars/admissions/month?month=2026-09")
    assert response.status_code == 200
    rendered = _calendar_grid(response.text)
    expected_by_day: dict[str, list[str]] = {}
    for row in expected_rows:
        expected_by_day.setdefault(row["date_s"].strftime("%Y年%m月%d日"), []).append(_admission_display(row))

    actual_by_day = {date: values for date, values in rendered.entries.items() if values}
    assert actual_by_day == expected_by_day
    assert {value.split("]", 1)[0] + "]" for values in actual_by_day.values() for value in values} == {"[S]", "[新]", "[再]"}

    repeat_entry = next(
        row for row in expected_rows
        if row["syurui_cd"] == "52" and row["has_previous_stay"]
    )
    new_entry = next(
        row for row in expected_rows
        if row["syurui_cd"] == "52" and not row["has_previous_stay"]
    )
    assert _admission_display(repeat_entry, category="再") in rendered.entries[
        repeat_entry["date_s"].strftime("%Y年%m月%d日")
    ]
    assert _admission_display(new_entry, category="新") in rendered.entries[
        new_entry["date_s"].strftime("%Y年%m月%d日")
    ]
    assert "data-calendar-create" not in response.text
    assert "data-calendar-edit" in response.text
    assert "data-new-url=" not in response.text
    for row in expected_rows:
        assert f'href="/calendars/admissions/records/{int(row["ptid"])}/{row["rireki_id"]}"' in response.text

    page = client.get("/calendars/admissions?month=2001-01")
    current = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    current_month = f"{current.year}年{current.month}月"
    assert page.status_code == 200
    assert current_month in page.text
    assert 'onclick="window.print()"' in page.text

    assert client.get("/calendars/ss").status_code == 404
    assert client.get("/calendars/admissions/new").status_code == 200
    assert client.get("/calendars/admissions/new/421").status_code == 404
    assert client.post("/calendars/admissions/documents/1/delete").status_code == 403


def _entry_matches_resident_and_time(text: str, name: str, t: dt.time | None) -> bool:
    if name and name.strip() not in text:
        return False
    if t is not None and re.search(rf"(?<!\d)0?{t.hour}\D+0?{t.minute}(?!\d)", text) is None:
        return False
    return True


def test_discharge_calendar_entry_points_and_page_icon(client):
    index = _soup(client.get("/calendars/").text)
    assert index.select_one('a[href="/calendars/discharges"]') is not None

    icons = _soup(client.get("/settings/icons").text)
    assert icons.select_one("tr#item-calendar_discharges") is not None

    page = client.get("/calendars/discharges")
    assert page.status_code == 200
    soup = _soup(page.text)
    assert soup.select_one("[data-calendar-show-deleted]") is None
    assert soup.select_one("[data-calendar-create]") is None
    assert client.get("/calendars/discharges/new").status_code == 404


def test_discharge_calendar_matches_august_imedic_records(client):
    assert db.config.imedic_db().name == "imedic_dev"
    start_date = dt.date(2026, 8, 1)
    end_date = dt.date(2026, 9, 1)
    with db.imedic_cursor() as cur:
        cur.execute(
            """
            SELECT ptid, rireki_id, syurui_cd, date_e, time_e, del_flg, next_kbn
            FROM ktbl_riyorireki
            WHERE date_e >= %(start_date)s AND date_e < %(end_date)s
            """,
            {"start_date": start_date, "end_date": end_date},
        )
        august_rows = [dict(row) for row in cur.fetchall()]
        ptids = list({row["ptid"] for row in august_rows})
        cur.execute(
            "SELECT ptid, pt_name FROM tbl_ptinf WHERE ptid = ANY(%(ptids)s)",
            {"ptids": ptids},
        )
        names_by_ptid = {row["ptid"]: (row["pt_name"] or "").strip() for row in cur.fetchall()}
        cur.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM ktbl_riyorireki
            WHERE syurui_cd = '52' AND del_flg = 0 AND date_e = DATE '3000-01-01'
            """
        )
        in_stay_cnt = cur.fetchone()["cnt"]

    long_term_active = [r for r in august_rows if r["syurui_cd"] == "52" and r["del_flg"] == 0]
    long_term_deleted = [r for r in august_rows if r["syurui_cd"] == "52" and r["del_flg"] == 1]
    death_rows = [r for r in long_term_active if r["next_kbn"] == 4]
    active_ptids = {r["ptid"] for r in long_term_active}
    deleted_only_names = {
        names_by_ptid[r["ptid"]]
        for r in long_term_deleted
        if r["ptid"] not in active_ptids and names_by_ptid.get(r["ptid"])
    }
    ss_only_names = {
        names_by_ptid[r["ptid"]]
        for r in august_rows
        if r["syurui_cd"] in ("22", "25") and r["del_flg"] == 0
        and r["ptid"] not in active_ptids and names_by_ptid.get(r["ptid"])
    }

    assert long_term_active
    assert death_rows
    assert long_term_deleted
    assert ss_only_names
    assert in_stay_cnt > 0

    response = client.get("/calendars/discharges/month?month=2026-08")
    assert response.status_code == 200
    rendered = _calendar_grid(response.text)

    expected_counts_by_day: dict[str, int] = {}
    for row in long_term_active:
        day_label = row["date_e"].strftime("%Y年%m月%d日")
        expected_counts_by_day[day_label] = expected_counts_by_day.get(day_label, 0) + 1
    actual_counts_by_day = {day: len(entries) for day, entries in rendered.entries.items() if entries}
    assert actual_counts_by_day == expected_counts_by_day

    all_entries_text = "\n".join(entry for entries in rendered.entries.values() for entry in entries)
    for ss_name in ss_only_names:
        assert ss_name not in all_entries_text
    for deleted_name in deleted_only_names:
        assert deleted_name not in all_entries_text

    for row in long_term_active:
        day_entries = rendered.entries[row["date_e"].strftime("%Y年%m月%d日")]
        name = names_by_ptid[row["ptid"]]
        assert any(_entry_matches_resident_and_time(entry, name, row["time_e"]) for entry in day_entries)

    soup = _soup(response.text)
    assert soup.select("li[data-calendar-deleted]") == []
    assert rendered.hidden_entries == []
    assert sorted(link["href"] for link in soup.select("[data-calendar-edit]")) == sorted(
        f"/calendars/discharges/records/{int(row['ptid'])}/{row['rireki_id']}" for row in long_term_active
    )

    # 番兵値 3000-01-01 の在所中行が 3000年1月 のカレンダーに出ないことを確認する。
    sentinel_month = _calendar_grid(client.get("/calendars/discharges/month?month=3000-01").text)
    assert all(not entries for entries in sentinel_month.entries.values())


def test_discharge_calendar_reflects_updated_date_and_removal_on_reload(client, monkeypatch):
    current_rows = [
        {
            "ptid": 421,
            "rireki_id": 88001,
            "calendar_date": dt.date(2026, 12, 5),
            "discharge_time": dt.time(9, 5),
            "resident_name": "架空退所者",
        }
    ]
    real_imedic_query = db.imedic_query

    def fake_imedic_query(sql_file: str, **params):
        if sql_file == "calendar_discharges.sql":
            return [dict(row) for row in current_rows]
        return real_imedic_query(sql_file, **params)

    monkeypatch.setattr(db, "imedic_query", fake_imedic_query)

    first = _calendar_grid(client.get("/calendars/discharges/month?month=2026-12").text)
    assert len(first.entries["2026年12月05日"]) == 1
    assert _entry_matches_resident_and_time(first.entries["2026年12月05日"][0], "架空退所者", dt.time(9, 5))

    current_rows[0] = {
        **current_rows[0],
        "calendar_date": dt.date(2026, 12, 12),
    }
    moved = _calendar_grid(client.get("/calendars/discharges/month?month=2026-12").text)
    assert moved.entries["2026年12月05日"] == []
    assert len(moved.entries["2026年12月12日"]) == 1
    assert _entry_matches_resident_and_time(moved.entries["2026年12月12日"][0], "架空退所者", dt.time(9, 5))

    current_rows.clear()
    removed = _calendar_grid(client.get("/calendars/discharges/month?month=2026-12").text)
    assert removed.entries["2026年12月12日"] == []


def test_daycare_calendar_matches_imedic_records(client):
    assert db.config.imedic_db().name == "imedic_dev"

    home = _soup(client.get("/home/0").text)
    assert home.select_one('a[href="/calendars/daycare"]') is not None

    index = _soup(client.get("/calendars/").text)
    assert index.select_one('a[href="/calendars/daycare"]') is not None

    icons = _soup(client.get("/settings/icons").text)
    assert icons.select_one("tr#item-calendar_daycare") is not None

    page = client.get("/calendars/daycare")
    assert page.status_code == 200
    page_soup = _soup(page.text)
    assert page_soup.select_one("[data-calendar-show-deleted]") is not None
    assert page_soup.select_one("[data-calendar-create]") is None
    assert client.get("/calendars/daycare/new").status_code == 404

    start_date = dt.date(2026, 8, 1)
    end_date = dt.date(2026, 9, 1)
    with db.imedic_cursor() as cur:
        cur.execute(
            """
            SELECT r.ptid, r.rireki_id, r.syurui_cd, r.date_s, r.date_e,
                   COALESCE(NULLIF(BTRIM(p.pt_name), ''), '') AS resident_name
            FROM ktbl_riyorireki r
            JOIN tbl_ptinf p ON p.ptid = r.ptid
            WHERE r.syurui_cd IN ('16', '66')
              AND r.del_flg = 0
            """,
        )
        all_daycare = [dict(row) for row in cur.fetchall()]

    by_ptid: dict[int, list[dict]] = {}
    for row in all_daycare:
        by_ptid.setdefault(int(row["ptid"]), []).append(row)

    sentinel = dt.date(3000, 1, 1)
    expected_events: list[tuple[dt.date, str, str]] = []
    for row in all_daycare:
        peers = by_ptid[int(row["ptid"])]
        if start_date <= row["date_s"] < end_date:
            is_switched_start = any(
                other["syurui_cd"] != row["syurui_cd"]
                and other["date_e"] < sentinel
                and other["date_e"] <= row["date_s"] <= other["date_e"] + dt.timedelta(days=1)
                for other in peers
            )
            if not is_switched_start:
                expected_events.append((row["date_s"], "開始", row["resident_name"]))
        if row["date_e"] < sentinel and start_date <= row["date_e"] < end_date:
            is_switched_end = any(
                other["syurui_cd"] != row["syurui_cd"]
                and row["date_e"] <= other["date_s"] <= row["date_e"] + dt.timedelta(days=1)
                for other in peers
            )
            if not is_switched_end:
                expected_events.append((row["date_e"], "終了", row["resident_name"]))

    assert expected_events

    response = client.get("/calendars/daycare/month?month=2026-08")
    assert response.status_code == 200
    rendered = _calendar_grid(response.text)

    expected_counts_by_day: dict[str, int] = {}
    expected_by_day: dict[str, list[tuple[str, str]]] = {}
    for event_date, kind, name in expected_events:
        day_label = event_date.strftime("%Y年%m月%d日")
        expected_counts_by_day[day_label] = expected_counts_by_day.get(day_label, 0) + 1
        expected_by_day.setdefault(day_label, []).append((kind, name))

    actual_counts_by_day = {day: len(entries) for day, entries in rendered.entries.items() if entries}
    assert actual_counts_by_day == expected_counts_by_day

    for day_label, expected_items in expected_by_day.items():
        day_entries = rendered.entries[day_label]
        for kind, name in expected_items:
            assert any(kind in entry and name in entry for entry in day_entries)

    soup = _soup(response.text)
    # 開始予定には event_type=start、終了予定には event_type=end の編集リンクが付く
    for entry in soup.select("li.calendar-entry"):
        link = entry.select_one("[data-calendar-edit]")
        assert link is not None
        if "[終了]" in entry.get_text():
            assert "event_type=end" in (link.get("href") or "")
        elif "[開始]" in entry.get_text():
            assert "event_type=start" in (link.get("href") or "")

    sentinel_month = _calendar_grid(client.get("/calendars/daycare/month?month=3000-01").text)
    assert all(not entries for entries in sentinel_month.entries.values())


def test_daycare_calendar_sql_excludes_transitions_deleted_and_sentinel(monkeypatch):
    with db.app_cursor() as cur:
        cur.execute(
            """
            CREATE TEMP TABLE ktbl_riyorireki (
                ptid numeric,
                rireki_id numeric,
                syurui_cd varchar,
                date_s date,
                date_e date,
                del_flg numeric
            ) ON COMMIT DROP
            """
        )
        cur.execute(
            """
            CREATE TEMP TABLE tbl_ptinf (
                ptid numeric,
                pt_name varchar
            ) ON COMMIT DROP
            """
        )
        cur.executemany(
            "INSERT INTO tbl_ptinf (ptid, pt_name) VALUES (%s, %s)",
            [
                (9101, "利用者A"),
                (9102, "利用者B"),
                (9103, "利用者C"),
                (9104, "利用者D"),
                (9105, "利用者E"),
                (9106, "利用者F"),
                (9107, "利用者G"),
                (9108, "利用者H"),
                (9109, "利用者I"),
                (9110, "利用者J"),
            ],
        )
        sentinel = dt.date(3000, 1, 1)
        cur.executemany(
            """
            INSERT INTO ktbl_riyorireki (ptid, rireki_id, syurui_cd, date_s, date_e, del_flg)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            [
                # 通常開始・終了
                (9101, 1, "16", dt.date(2026, 8, 3), dt.date(2026, 8, 5), 0),
                # 利用中番兵値 3000-01-01
                (9102, 2, "66", dt.date(2026, 8, 6), sentinel, 0),
                # 削除済み
                (9103, 3, "16", dt.date(2026, 8, 7), dt.date(2026, 8, 8), 1),
                # 削除済み行が隣接する有効行を消さない
                (9104, 4, "16", dt.date(2026, 7, 31), dt.date(2026, 8, 9), 1),
                (9104, 5, "66", dt.date(2026, 8, 10), sentinel, 0),
                # 16 -> 66 当日切り替わり
                (9105, 6, "16", dt.date(2026, 7, 1), dt.date(2026, 8, 11), 0),
                (9105, 7, "66", dt.date(2026, 8, 11), sentinel, 0),
                # 66 -> 16 翌日切り替わり
                (9106, 8, "66", dt.date(2026, 7, 1), dt.date(2026, 8, 14), 0),
                (9106, 9, "16", dt.date(2026, 8, 15), sentinel, 0),
                # 16 -> 66 2日空き
                (9107, 10, "16", dt.date(2026, 7, 1), dt.date(2026, 8, 17), 0),
                (9107, 11, "66", dt.date(2026, 8, 19), sentinel, 0),
                # 同一 syurui_cd 翌日
                (9108, 12, "16", dt.date(2026, 7, 1), dt.date(2026, 8, 21), 0),
                (9108, 13, "16", dt.date(2026, 8, 22), sentinel, 0),
                # 他 syurui_cd '52'
                (9109, 14, "52", dt.date(2026, 8, 23), dt.date(2026, 8, 25), 0),
                # 月を跨ぐ切り替わり
                (9110, 15, "16", dt.date(2026, 7, 1), dt.date(2026, 7, 31), 0),
                (9110, 16, "66", dt.date(2026, 8, 1), dt.date(2026, 8, 31), 0),
                (9110, 17, "16", dt.date(2026, 9, 1), sentinel, 0),
            ],
        )

        @contextmanager
        def _temp_imedic_cursor():
            yield cur

        monkeypatch.setattr(db, "imedic_cursor", _temp_imedic_cursor)
        actual = importer.fetch_daycare_calendar(dt.date(2026, 8, 1), dt.date(2026, 9, 1))

    assert [
        (int(r["ptid"]), int(r["rireki_id"]), r["event_type"], r["calendar_date"], r["resident_name"], bool(r["is_cancelled"]))
        for r in actual
    ] == [
        (9101, 1, "start", dt.date(2026, 8, 3), "利用者A", False),
        (9101, 1, "end", dt.date(2026, 8, 5), "利用者A", False),
        (9102, 2, "start", dt.date(2026, 8, 6), "利用者B", False),
        (9103, 3, "start", dt.date(2026, 8, 7), "利用者C", True),
        (9104, 5, "start", dt.date(2026, 8, 10), "利用者D", False),
        (9107, 10, "end", dt.date(2026, 8, 17), "利用者G", False),
        (9107, 11, "start", dt.date(2026, 8, 19), "利用者G", False),
        (9108, 12, "end", dt.date(2026, 8, 21), "利用者H", False),
        (9108, 13, "start", dt.date(2026, 8, 22), "利用者H", False),
    ]


def test_daycare_calendar_reflects_updated_dates_on_reload(client, monkeypatch):
    current_rows = [
        {
            "ptid": 421,
            "rireki_id": 88001,
            "event_type": "start",
            "calendar_date": dt.date(2026, 12, 5),
            "resident_name": "架空通所者",
        },
        {
            "ptid": 421,
            "rireki_id": 88001,
            "event_type": "end",
            "calendar_date": dt.date(2026, 12, 20),
            "resident_name": "架空通所者",
        },
    ]
    real_imedic_query = db.imedic_query

    def fake_imedic_query(sql_file: str, **params):
        if sql_file == "calendar_daycare.sql":
            return [dict(row) for row in current_rows]
        return real_imedic_query(sql_file, **params)

    monkeypatch.setattr(db, "imedic_query", fake_imedic_query)

    first = _calendar_grid(client.get("/calendars/daycare/month?month=2026-12").text)
    assert len(first.entries["2026年12月05日"]) == 1
    assert "開始" in first.entries["2026年12月05日"][0]
    assert "架空通所者" in first.entries["2026年12月05日"][0]
    assert len(first.entries["2026年12月20日"]) == 1
    assert "終了" in first.entries["2026年12月20日"][0]
    assert "架空通所者" in first.entries["2026年12月20日"][0]

    current_rows[0] = {**current_rows[0], "calendar_date": dt.date(2026, 12, 12)}
    current_rows[1] = {**current_rows[1], "calendar_date": dt.date(2026, 12, 25)}
    moved = _calendar_grid(client.get("/calendars/daycare/month?month=2026-12").text)
    assert moved.entries["2026年12月05日"] == []
    assert moved.entries["2026年12月20日"] == []
    assert len(moved.entries["2026年12月12日"]) == 1
    assert "開始" in moved.entries["2026年12月12日"][0]
    assert len(moved.entries["2026年12月25日"]) == 1
    assert "終了" in moved.entries["2026年12月25日"][0]

    current_rows.clear()
    removed = _calendar_grid(client.get("/calendars/daycare/month?month=2026-12").text)
    assert removed.entries["2026年12月12日"] == []
    assert removed.entries["2026年12月25日"] == []


def test_summary_basic_uses_care_certification_effective_on_admission_date():
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT r.ptid, r.date_s AS admission_date
            FROM ktbl_riyorireki r
            WHERE r.syurui_cd IN ('52', '22', '25')
              AND r.del_flg = 0
              AND r.date_s < CURRENT_DATE
              AND EXISTS (
                  SELECT 1
                  FROM tbl_ptinf person
                  WHERE person.ptid = r.ptid
                    AND person.pt_birthday IS NOT NULL
                    AND date_part('year', age(CURRENT_DATE, person.pt_birthday))
                        IS DISTINCT FROM date_part('year', age(r.date_s, person.pt_birthday))
              )
              AND EXISTS (
                  SELECT 1
                  FROM ktbl_pthkninf h
                  WHERE h.ptid = r.ptid
                    AND h.kaigodo IS NOT NULL
                    AND h.st_date <= r.date_s
                    AND COALESCE(h.end_date, DATE '3000-01-01') >= r.date_s
              )
              AND EXISTS (
                  SELECT 1
                  FROM ktbl_pthkninf later
                  WHERE later.ptid = r.ptid
                    AND later.st_date > r.date_s
                    AND later.kaigodo IS NOT NULL
                    AND later.kaigodo IS DISTINCT FROM (
                        SELECT h.kaigodo
                        FROM ktbl_pthkninf h
                        WHERE h.ptid = r.ptid
                          AND h.kaigodo IS NOT NULL
                          AND h.st_date <= r.date_s
                          AND COALESCE(h.end_date, DATE '3000-01-01') >= r.date_s
                        ORDER BY h.st_date DESC NULLS LAST, h.nintei_date DESC NULLS LAST
                        LIMIT 1
                    )
              )
            ORDER BY r.date_s DESC, r.ptid
            LIMIT 1
        """)
        target = cur.fetchone()
    assert target is not None, "入所日に有効な認定を持つ匿名化テストデータが必要です"

    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT h.kaigodo, h.st_date, h.end_date
            FROM ktbl_pthkninf h
            WHERE h.ptid = %s
              AND h.kaigodo IS NOT NULL
              AND h.st_date <= %s
              AND COALESCE(h.end_date, DATE '3000-01-01') >= %s
            ORDER BY h.st_date DESC NULLS LAST, h.nintei_date DESC NULLS LAST
            LIMIT 1
        """, (target["ptid"], target["admission_date"], target["admission_date"]))
        expected = cur.fetchone()
        cur.execute("""
            SELECT kaigodo
            FROM ktbl_pthkninf
            WHERE ptid = %s AND kaigodo IS NOT NULL
            ORDER BY st_date DESC NULLS LAST, nintei_date DESC NULLS LAST
            LIMIT 1
        """, (target["ptid"],))
        latest = cur.fetchone()
        cur.execute("""
            SELECT date_part('year', age(CURRENT_DATE, pt_birthday))::int AS age
            FROM tbl_ptinf
            WHERE ptid = %s
        """, (target["ptid"],))
        expected_current_age = cur.fetchone()["age"]
    actual = importer.fetch_basic(target["ptid"], as_of_date=target["admission_date"])

    assert actual["care_level_in_effect"] is True
    assert actual["care_level_code"] == str(expected["kaigodo"])
    assert actual["care_level_code"] != str(latest["kaigodo"])
    assert actual["care_level_from"] == expected["st_date"].isoformat()
    assert actual["care_level_until"] == (expected["end_date"].isoformat() if expected["end_date"] else None)
    assert actual["age"] == expected_current_age


def test_summary_basic_falls_back_to_latest_care_certification_with_period():
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT r.ptid, r.date_s AS admission_date
            FROM ktbl_riyorireki r
            WHERE r.syurui_cd IN ('52', '22', '25')
              AND r.del_flg = 0
              AND EXISTS (
                  SELECT 1 FROM ktbl_pthkninf h
                  WHERE h.ptid = r.ptid AND h.kaigodo IS NOT NULL
              )
              AND NOT EXISTS (
                  SELECT 1 FROM ktbl_pthkninf h
                  WHERE h.ptid = r.ptid
                    AND h.kaigodo IS NOT NULL
                    AND h.st_date <= r.date_s
                    AND COALESCE(h.end_date, DATE '3000-01-01') >= r.date_s
              )
            ORDER BY r.date_s DESC, r.ptid
            LIMIT 1
        """)
        target = cur.fetchone()
        assert target is not None, "有効期間が入所日と重ならない匿名化テストデータが必要です"
        cur.execute("""
            SELECT kaigodo, st_date, end_date
            FROM ktbl_pthkninf
            WHERE ptid = %s AND kaigodo IS NOT NULL
            ORDER BY st_date DESC NULLS LAST, nintei_date DESC NULLS LAST
            LIMIT 1
        """, (target["ptid"],))
        expected = cur.fetchone()
    actual = importer.fetch_basic(target["ptid"], as_of_date=target["admission_date"])

    assert actual["care_level_in_effect"] is False
    assert actual["care_level_code"] == str(expected["kaigodo"])
    assert actual["care_level_from"] == expected["st_date"].isoformat()
    assert actual["care_level_until"] == (expected["end_date"].isoformat() if expected["end_date"] else None)


def test_discharge_info_as_of_import_excludes_later_assessments_and_calculates_age():
    assert db.config.imedic_db().name == "imedic_dev"
    as_of = dt.date(2026, 8, 1)
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT j.ptid
            FROM ktbl_ptjiritu j
            JOIN tbl_ptinf p ON p.ptid = j.ptid AND p.pt_birthday IS NOT NULL
            WHERE j.jiritu_kbn = 35 AND j.st_ymd IS NOT NULL
            GROUP BY j.ptid
            HAVING count(*) FILTER (WHERE j.st_ymd <= %s) > 0
               AND count(*) FILTER (WHERE j.st_ymd > %s) > 0
            ORDER BY j.ptid
            LIMIT 1
        """, (as_of, as_of))
        target = cur.fetchone()
        if target is None:
            pytest.skip("基準日の前後に寝たきり度評価がある匿名化テストデータがありません")
        ptid = int(target["ptid"])
        cur.execute("""
            SELECT j.st_ymd
            FROM ktbl_ptjiritu j
            WHERE j.ptid = %s AND j.jiritu_kbn = 35 AND j.st_ymd <= %s
            ORDER BY j.st_ymd DESC, j.seq DESC
            LIMIT 1
        """, (ptid, as_of))
        expected_assessment = cur.fetchone()
        cur.execute("""
            SELECT date_part('year', age(%s, pt_birthday))::int AS age
            FROM tbl_ptinf WHERE ptid = %s
        """, (as_of, ptid))
        expected_age = cur.fetchone()["age"]

    actual = importer.fetch_discharge_info_import(ptid, None, as_of)
    item = actual.items[importer.ImportKey.NETAKIRI]
    assert item.recorded_on == expected_assessment["st_ymd"].isoformat()
    assert item.value in importer.NETAKIRI_CHOICES
    assert actual.basic["age"] == expected_age


def _discharge_print_cell(response, identifier: str) -> str:
    assert response.status_code == 200
    cell = _soup(response.text).select_one(f'[data-print-id="{identifier}"]')
    assert cell is not None
    return cell.get_text()


def test_discharge_info_prints_independence_levels_from_discharge_date(client, cleanup):
    assert db.config.imedic_db().name == "imedic_dev"
    # 匿名化済みの2026-07-13退所例。8月28日の再評価で両方の値が変わる。
    url = summary_url("discharge_info", 10001537)
    entry = client.get(url, params={"blank": "true"})
    assert entry.status_code == 200
    data = {"written_on": "2026-07-13", "writer": "架空職員"}
    for key in ("netakiri", "ninchi"):
        checked = re.search(rf'name="{key}" value="([^"]*)" checked', entry.text)
        assert checked is not None
        data[key] = html.unescape(checked.group(1))

    saved = client.post(url, data=data, follow_redirects=False)
    assert saved.status_code == 303
    print_url = saved.headers["location"].split("#", 1)[0] + "/print"
    cleanup.append(int(print_url.split("/")[-2]))
    printed = client.get(print_url)
    senior = _discharge_print_cell(printed, "section-1-senior-independence")
    dementia = _discharge_print_cell(printed, "section-1-dementia-independence")
    assert "A2" in senior and "C2" not in senior
    assert "Ⅱb" in dementia and "Ⅲb" not in dementia


def test_discharge_info_prints_selected_documents_and_omits_deselected_details(client, ptid, cleanup):
    url = summary_url("discharge_info", ptid)
    assessment = "アセスメントシート（フェイスシート）"
    plan = "施設サービス計画（1）～（3）"
    adl_name, reference_name = "移動支援の記録", "訪問看護への申し送り"
    data = {
        "written_on": "2026-07-13", "writer": "架空職員",
        "adl_documents": [assessment, "その他"], "adl_other_document": adl_name,
        "reference_documents": [plan, "その他"], "reference_other_document": reference_name,
    }
    entry = client.get(url)
    assert entry.status_code == 200
    assert f'name="adl_documents" value="{assessment}"' in entry.text
    assert f'name="reference_documents" value="{plan}"' in entry.text
    assert 'name="adl_other_document"' in entry.text
    assert 'name="reference_other_document"' in entry.text

    saved = client.post(url, data=data, follow_redirects=False)
    assert saved.status_code == 303
    print_url = saved.headers["location"].split("#", 1)[0] + "/print"
    cleanup.append(int(print_url.split("/")[-2]))
    printed = client.get(print_url)
    adl = _discharge_print_cell(printed, "section-7-adl-document-options")
    reference = _discharge_print_cell(printed, "section-8-reference-document-options")
    assert assessment in adl and adl_name in adl and reference_name not in adl
    assert reference_name in reference and adl_name not in reference
    assert "アセスメントシート" not in reference
    assert not {"■", "□"}.intersection(adl + reference)

    edited = client.post(
        print_url.removesuffix("/print"),
        data={**data, "reference_documents": [plan],
              "_save_version": _open_save_version(client, print_url.removesuffix("/print"))},
        follow_redirects=False,
    )
    assert edited.status_code == 303
    reference = _discharge_print_cell(client.get(print_url), "section-8-reference-document-options")
    assert reference_name not in reference


def test_discharge_info_event_date_uses_latest_completed_long_stay():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            WITH latest_long_stay AS (
                SELECT r.ptid, r.date_s, r.date_e,
                       row_number() OVER (
                           PARTITION BY r.ptid
                           ORDER BY r.date_s DESC, r.rireki_id DESC
                       ) AS row_rank
                FROM ktbl_riyorireki r
                WHERE r.syurui_cd = '52'
                  AND r.del_flg = 0
            )
            SELECT latest.ptid, latest.date_s, latest.date_e, inout.io_ymd2
            FROM latest_long_stay latest
            JOIN tbl_inout inout
              ON inout.ptid = latest.ptid
             AND inout.io_nyuin_ymd = latest.date_s
             AND inout.rec_sts = '0'
             AND inout.io_kbn = '0'
            WHERE latest.row_rank = 1
              AND latest.date_e < DATE '3000-01-01'
              AND EXISTS (
                  SELECT 1
                  FROM ktbl_riyorireki short_stay
                  WHERE short_stay.ptid = latest.ptid
                    AND short_stay.syurui_cd IN ('22', '25')
                    AND short_stay.del_flg = 0
                    AND short_stay.date_s > latest.date_e
              )
            ORDER BY latest.ptid
            LIMIT 1
        """)
        expected = cur.fetchone()
        if expected is None:
            pytest.skip("短期入所後に退所済みの長期入所履歴を持つ匿名化データがありません")

    assert expected["io_ymd2"] == expected["date_e"]
    assert importer.fetch_discharge_info_event_date(int(expected["ptid"])) == expected["io_ymd2"]


def test_discharge_info_as_of_import_selects_life_assessment_on_or_before_date():
    assert db.config.imedic_db().name == "imedic_dev"
    as_of = dt.date(2026, 6, 1)
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT ptid
            FROM ktbl_life_kagaku_2024
            WHERE evaluate_date IS NOT NULL
            GROUP BY ptid
            HAVING count(*) FILTER (
                WHERE regexp_replace(evaluate_date::text, '[^0-9]', '', 'g') <= to_char(%s, 'YYYYMMDD')
                  AND thicken::text IN ('0', '1', '2', '3')
            ) > 0
               AND count(*) FILTER (
                WHERE regexp_replace(evaluate_date::text, '[^0-9]', '', 'g') > to_char(%s, 'YYYYMMDD')
            ) > 0
            ORDER BY ptid
            LIMIT 1
        """, (as_of, as_of))
        target = cur.fetchone()
        if target is None:
            pytest.skip("基準日の前後に LIFE 科学的介護評価がある匿名化テストデータがありません")
        ptid = int(target["ptid"])
        cur.execute("""
            SELECT to_date(regexp_replace(evaluate_date::text, '[^0-9]', '', 'g'), 'YYYYMMDD') AS record_date,
                   thicken
            FROM ktbl_life_kagaku_2024
            WHERE ptid = %s
              AND regexp_replace(evaluate_date::text, '[^0-9]', '', 'g') <= to_char(%s, 'YYYYMMDD')
            ORDER BY regexp_replace(evaluate_date::text, '[^0-9]', '', 'g') DESC,
                     make_ymd DESC, make_time DESC
            LIMIT 1
        """, (ptid, as_of))
        expected = cur.fetchone()

    actual = importer.fetch_discharge_info_import(ptid, None, as_of)
    item = actual.items[importer.ImportKey.DISCHARGE_THICKEN]
    assert item.recorded_on == expected["record_date"].isoformat()
    assert item.value == importer.DISCHARGE_THICKEN[int(expected["thicken"])]


def test_discharge_info_as_of_import_uses_certification_covering_the_date():
    assert db.config.imedic_db().name == "imedic_dev"
    as_of = dt.date(2026, 9, 10)
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT ptid, kaigodo, st_date, end_date
            FROM ktbl_pthkninf
            WHERE kaigodo IS NOT NULL
              AND sakjokbn::text IS DISTINCT FROM '1'
              AND st_date <= %s
              AND COALESCE(end_date, DATE '3000-01-01') >= %s
            ORDER BY ptid, st_date DESC NULLS LAST, nintei_date DESC NULLS LAST
            LIMIT 1
        """, (as_of, as_of))
        expected = cur.fetchone()
        if expected is None:
            pytest.skip("基準日を含む認定期間がある匿名化テストデータがありません")

    actual = importer.fetch_discharge_info_import(int(expected["ptid"]), None, as_of)
    assert actual.basic["care_level_in_effect"] is True
    assert actual.basic["care_level_code"] == str(expected["kaigodo"])
    assert actual.basic["care_level_from"] == expected["st_date"].isoformat()
    assert actual.basic["care_level_until"] == (expected["end_date"].isoformat() if expected["end_date"] else None)


def test_discharge_info_as_of_import_leaves_care_level_empty_without_effective_certification():
    assert db.config.imedic_db().name == "imedic_dev"
    as_of = dt.date(2026, 9, 10)
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT ptid
            FROM ktbl_pthkninf
            WHERE kaigodo IS NOT NULL
            GROUP BY ptid
            HAVING count(*) FILTER (
                WHERE sakjokbn::text IS DISTINCT FROM '1'
                  AND st_date <= %s
                  AND COALESCE(end_date, DATE '3000-01-01') >= %s
            ) = 0
            ORDER BY ptid
            LIMIT 1
        """, (as_of, as_of))
        target = cur.fetchone()
        if target is None:
            pytest.skip("基準日に有効な非取消認定がない利用者が匿名化テストデータにありません")

    basic = importer.fetch_basic(int(target["ptid"]), as_of_date=as_of, strict_as_of=True)
    assert basic["care_level_code"] is None
    assert basic["care_level_in_effect"] is False
    actual = importer.fetch_discharge_info_import(int(target["ptid"]), None, as_of)
    assert actual.basic["care_level_in_effect"] is False
    assert actual.basic["care_level_code"] is None
    assert actual.basic["care_level_from"] is None
    assert actual.basic["care_level_until"] is None


def test_discharge_info_as_of_import_skips_cancelled_certification():
    assert db.config.imedic_db().name == "imedic_dev"
    as_of = dt.date(2026, 9, 10)
    with db.imedic_cursor() as cur:
        cur.execute("""
            WITH effective AS (
                SELECT ptid, kaigodo, st_date, end_date, nintei_date,
                       sakjokbn::text AS cancellation_status
                FROM ktbl_pthkninf
                WHERE kaigodo IS NOT NULL
                  AND st_date <= %s
                  AND COALESCE(end_date, DATE '3000-01-01') >= %s
            ), all_ranked AS (
                SELECT effective.*,
                       row_number() OVER (
                           PARTITION BY ptid
                           ORDER BY st_date DESC NULLS LAST, nintei_date DESC NULLS LAST
                       ) AS row_rank
                FROM effective
            ), valid_ranked AS (
                SELECT effective.*,
                       row_number() OVER (
                           PARTITION BY ptid
                           ORDER BY st_date DESC NULLS LAST, nintei_date DESC NULLS LAST
                       ) AS row_rank
                FROM effective
                WHERE cancellation_status IS DISTINCT FROM '1'
            )
            SELECT valid.ptid, valid.kaigodo, valid.st_date, valid.end_date
            FROM all_ranked cancelled
            JOIN valid_ranked valid ON valid.ptid = cancelled.ptid AND valid.row_rank = 1
            WHERE cancelled.row_rank = 1
              AND cancelled.cancellation_status = '1'
              AND (cancelled.st_date, cancelled.nintei_date)
                    > (valid.st_date, valid.nintei_date)
            ORDER BY valid.ptid
            LIMIT 1
        """, (as_of, as_of))
        expected = cur.fetchone()
        if expected is None:
            pytest.skip("基準日を含む取消認定と非取消認定があり、取消認定の方が新しい匿名化データがありません")

    actual = importer.fetch_discharge_info_import(int(expected["ptid"]), None, as_of)
    assert actual.basic["care_level_in_effect"] is True
    assert actual.basic["care_level_code"] == str(expected["kaigodo"])
    assert actual.basic["care_level_from"] == expected["st_date"].isoformat()
    assert actual.basic["care_level_until"] == (expected["end_date"].isoformat() if expected["end_date"] else None)


def test_discharge_info_uses_latest_matching_primary_caregiver_family_row():
    assert db.config.imedic_db().name == "imedic_dev"
    as_of = dt.date(2026, 6, 1)
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT p.ptid, family.kazoku_age, family.dokyo_kbn, family.make_ymd
            FROM ktbl_ptprofile p
            JOIN LATERAL (
                SELECT k.kazoku_age, k.dokyo_kbn, k.make_ymd
                FROM ktbl_r4_needs_kazoku k
                JOIN tbl_kikan_m facility ON facility.kikan_cd = k.kikan_cd
                WHERE k.ptid = p.ptid
                  AND k.kazoku_name = p.kg1_name
                  AND k.make_ymd <= %s
                ORDER BY k.make_ymd DESC, k.needs_seq DESC, k.rireki_id DESC
                LIMIT 1
            ) family ON TRUE
            WHERE p.kg1_flg::text = '1'
              AND EXISTS (
                  SELECT 1
                  FROM ktbl_r4_needs_kazoku later
                  JOIN tbl_kikan_m facility ON facility.kikan_cd = later.kikan_cd
                  WHERE later.ptid = p.ptid
                    AND later.kazoku_name = p.kg1_name
                    AND later.make_ymd > %s
              )
            ORDER BY p.ptid
            LIMIT 1
        """, (as_of, as_of))
        expected = cur.fetchone()
        if expected is None:
            pytest.skip("基準日前後にキーパーソンと一致する家族行がある匿名化テストデータがありません")

    actual = importer.fetch_discharge_info_import(int(expected["ptid"]), None, as_of)
    age = actual.items[importer.DischargeImportKey.FAMILY_AGE]
    living = actual.items[importer.DischargeImportKey.FAMILY_LIVING_TOGETHER]
    assert age.value == expected["kazoku_age"]
    assert age.recorded_on == expected["make_ymd"].isoformat()
    if str(expected["dokyo_kbn"]) in {"1", "2"}:
        assert living.value is (str(expected["dokyo_kbn"]) == "1")
    else:
        assert living.value is None


def test_discharge_info_hospitalizations_use_the_six_month_window():
    assert db.config.imedic_db().name == "imedic_dev"
    as_of = dt.date(2026, 9, 10)
    window_start = dt.date(2026, 3, 10)
    with db.imedic_cursor() as cur:
        cur.execute("""
            WITH event_dates AS (
                SELECT life.ptid,
                       regexp_replace(COALESCE(hospital.event_date, '')::text, '[^0-9]', '', 'g') AS date_text
                FROM ktbl_life_kagaku_2024 life
                CROSS JOIN LATERAL (VALUES
                    (life.emrgcy_hosptl_dt_01), (life.emrgcy_hosptl_dt_02),
                    (life.emrgcy_hosptl_dt_03), (life.emrgcy_hosptl_dt_04),
                    (life.emrgcy_hosptl_dt_05)
                ) AS hospital(event_date)
            )
            SELECT ptid
            FROM event_dates
            WHERE date_text ~ '^[0-9]{8}$'
            GROUP BY ptid
            HAVING count(*) FILTER (
                WHERE date_text BETWEEN to_char(%s::date - INTERVAL '6 months', 'YYYYMMDD')
                                    AND to_char(%s::date, 'YYYYMMDD')
            ) > 0
            ORDER BY ptid
            LIMIT 1
        """, (as_of, as_of))
        target = cur.fetchone()
        if target is None:
            pytest.skip("基準日前後に LIFE 救急搬送日がある匿名化テストデータがありません")
        ptid = int(target["ptid"])
        cur.execute("""
            SELECT emrgcy_hosptl_dt_01, emrgcy_hosptl_dt_02,
                   emrgcy_hosptl_dt_03, emrgcy_hosptl_dt_04, emrgcy_hosptl_dt_05
            FROM ktbl_life_kagaku_2024
            WHERE ptid = %s
        """, (ptid,))
        source_rows = cur.fetchall()

    event_dates = set()
    for row in source_rows:
        for column in (
            "emrgcy_hosptl_dt_01", "emrgcy_hosptl_dt_02", "emrgcy_hosptl_dt_03",
            "emrgcy_hosptl_dt_04", "emrgcy_hosptl_dt_05",
        ):
            raw = row[column]
            digits = re.sub(r"[^0-9]", "", str(raw or ""))
            if len(digits) == 8:
                try:
                    event_dates.add(dt.date.fromisoformat(
                        f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"
                    ))
                except ValueError:
                    continue
    expected_dates = sorted(date for date in event_dates if window_start <= date <= as_of)
    assert expected_dates

    actual = importer.fetch_discharge_info_import(ptid, None, as_of)
    hospitalized = actual.items[importer.DischargeImportKey.HOSPITALIZED]
    frequency = actual.items[importer.DischargeImportKey.HOSPITAL_FREQUENCY]
    start = actual.items[importer.DischargeImportKey.HOSPITAL_FROM]
    until = actual.items[importer.DischargeImportKey.HOSPITAL_UNTIL]
    assert hospitalized.value == "あり"
    assert frequency.value == ("１回" if len(expected_dates) == 1 else "２回以上")
    assert start.value == expected_dates[0].isoformat()
    assert until.value is None


def test_discharge_info_hospitalizations_exclude_later_life_assessments():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            WITH assessment_events AS (
                SELECT life.ptid,
                       CASE WHEN assessment.date_text ~ '^[0-9]{8}$'
                            THEN to_date(assessment.date_text, 'YYYYMMDD') END AS evaluated_on,
                       CASE WHEN event.date_text ~ '^[0-9]{8}$'
                            THEN to_date(event.date_text, 'YYYYMMDD') END AS event_on
                FROM ktbl_life_kagaku_2024 life
                CROSS JOIN LATERAL (
                    SELECT regexp_replace(COALESCE(life.evaluate_date, life.make_ymd)::text,
                                          '[^0-9]', '', 'g') AS date_text
                ) assessment
                CROSS JOIN LATERAL (VALUES
                    (life.emrgcy_hosptl_dt_01), (life.emrgcy_hosptl_dt_02),
                    (life.emrgcy_hosptl_dt_03), (life.emrgcy_hosptl_dt_04),
                    (life.emrgcy_hosptl_dt_05)
                ) hospital(event_date)
                CROSS JOIN LATERAL (
                    SELECT regexp_replace(COALESCE(hospital.event_date, '')::text,
                                          '[^0-9]', '', 'g') AS date_text
                ) event
            ),
            candidate_dates AS (
                SELECT DISTINCT evaluated_on AS as_of_date
                FROM assessment_events
                WHERE evaluated_on BETWEEN DATE '2025-01-01' AND DATE '2026-09-10'
            ),
            window_events AS (
                SELECT dates.as_of_date, events.ptid, events.event_on,
                       bool_or(events.evaluated_on <= dates.as_of_date) AS available_by_as_of,
                       bool_or(events.evaluated_on > dates.as_of_date) AS available_after
                FROM candidate_dates dates
                JOIN assessment_events events
                  ON events.evaluated_on IS NOT NULL
                 AND events.event_on BETWEEN dates.as_of_date - INTERVAL '6 months'
                                          AND dates.as_of_date
                GROUP BY dates.as_of_date, events.ptid, events.event_on
            ),
            candidate_cases AS (
                SELECT as_of_date, ptid,
                       count(*) FILTER (WHERE available_by_as_of)::int AS expected_count,
                       min(event_on) FILTER (WHERE available_by_as_of) AS expected_from,
                       count(*) FILTER (
                           WHERE available_after AND NOT available_by_as_of
                       ) AS future_only_count
                FROM window_events
                GROUP BY as_of_date, ptid
            )
            SELECT as_of_date, ptid, expected_count, expected_from
            FROM candidate_cases
            WHERE expected_count > 0 AND future_only_count > 0
            ORDER BY as_of_date DESC, ptid
            LIMIT 1
        """)
        expected = cur.fetchone()
        if expected is None:
            pytest.skip("基準日前の救急搬送と、それを増やす基準日後の LIFE 評価がある匿名化テストデータがありません")

    as_of = expected["as_of_date"]
    actual_rows = db.imedic_query(
        "discharge_info_hospitalizations.sql",
        ptid=int(expected["ptid"]),
        as_of_date=as_of,
    )
    actual = actual_rows[0]
    assert actual["hospitalization_count"] == expected["expected_count"]
    assert actual["hospitalization_from"] == expected["expected_from"]


def test_admission_import_uses_the_selected_record_and_its_event_care_level():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            WITH admission_rows AS (
                SELECT r.ptid, r.rireki_id, r.date_s, p.pt_birthday AS birth_date,
                       to_char(r.time_s, 'HH24:MI') AS admission_time,
                       CASE WHEN r.syurui_cd IN ('22', '25') AND r.date_e < DATE '3000-01-01'
                            THEN r.date_e END AS discharge_date,
                       CASE WHEN r.syurui_cd IN ('22', '25') AND r.date_e < DATE '3000-01-01'
                            THEN to_char(r.time_e, 'HH24:MI') END AS discharge_time,
                       r.syurui_cd, r.before_kbn,
                       NULLIF(BTRIM(to_jsonb(r)->>'before_kkn_name'), '') AS before_facility,
                       p.pt_name AS resident_name,
                       CASE
                           WHEN r.syurui_cd IN ('22', '25') THEN 'S'
                           WHEN EXISTS (
                               SELECT 1 FROM ktbl_riyorireki previous
                               WHERE previous.ptid = r.ptid
                                 AND previous.date_s < r.date_s
                                 AND previous.syurui_cd IN ('52', '22', '25')
                                 AND previous.del_flg = 0
                           ) THEN '再'
                           ELSE '新'
                       END AS admission_category,
                       (
                           SELECT NULLIF(BTRIM(rm.room_name), '')
                           FROM tbl_inout io
                           JOIN tbl_bedj bed
                             ON bed.ptid = io.ptid AND bed.ioid = io.ioid
                            AND bed.ik_kbn = io.ik_kbn AND bed.kikan_cd = io.kikan_cd
                            AND bed.io_seq = io.io_seq AND bed.rec_sts = '0'
                            AND bed.ent_date <= r.date_s AND bed.out_date >= r.date_s
                           JOIN tbl_room_m rm
                             ON rm.byoutou_id = bed.byoutou_id
                            AND bed.room_id = rm.room_id::text
                            AND rm.st_ymd <= r.date_s AND rm.ed_ymd >= r.date_s
                           WHERE io.ptid = r.ptid AND io.io_nyuin_ymd = r.date_s
                             AND io.io_kbn = '0' AND io.rec_sts = '0'
                           ORDER BY bed.ent_date DESC, bed.bed_ymd DESC, bed.io_seq DESC,
                                    bed.ioid DESC, rm.st_ymd DESC
                           LIMIT 1
                       ) AS room_name
                FROM ktbl_riyorireki r
                JOIN tbl_ptinf p ON p.ptid = r.ptid
                WHERE r.syurui_cd IN ('52', '22', '25') AND r.del_flg = 0
            ), dated_admissions AS (
                SELECT admission_rows.*,
                       care.kaigodo_code, care.care_level,
                       row_number() OVER (
                           PARTITION BY admission_rows.ptid
                           ORDER BY admission_rows.date_s DESC, admission_rows.rireki_id DESC
                       ) AS recency,
                       count(*) OVER (PARTITION BY admission_rows.ptid) AS admission_count
                FROM admission_rows
                LEFT JOIN LATERAL (
                    SELECT h.kaigodo::text AS kaigodo_code, k.kaigodo_name AS care_level
                    FROM ktbl_pthkninf h
                    LEFT JOIN ktbl_kbngendo_m k
                      ON k.kaigodo_cd::text = h.kaigodo::text
                    WHERE h.ptid = admission_rows.ptid
                      AND h.kaigodo IS NOT NULL
                      AND h.st_date <= admission_rows.date_s
                      AND COALESCE(h.end_date, DATE '3000-01-01') >= admission_rows.date_s
                    ORDER BY h.st_date DESC NULLS LAST, h.nintei_date DESC NULLS LAST
                    LIMIT 1
                ) care ON TRUE
            )
            SELECT target.ptid, target.rireki_id::text AS record_id,
                   target.date_s, target.admission_time, target.discharge_date,
                   target.discharge_time, target.admission_category, target.room_name,
                   target.resident_name, target.before_kbn, target.before_facility,
                   target.kaigodo_code, target.care_level,
                   newest.admission_time AS newest_admission_time,
                   newest.room_name AS newest_room_name,
                   newest.kaigodo_code AS newest_kaigodo_code
            FROM dated_admissions target
            JOIN dated_admissions newest ON newest.ptid = target.ptid AND newest.recency = 1
            WHERE target.recency > 1
              AND target.admission_count = 2
              AND target.birth_date IS NOT NULL
              AND date_part('year', age(CURRENT_DATE, target.birth_date))
                    IS DISTINCT FROM date_part('year', age(target.date_s, target.birth_date))
              AND target.admission_time IS DISTINCT FROM newest.admission_time
              AND target.room_name IS NOT NULL
              AND target.room_name IS DISTINCT FROM newest.room_name
              AND target.kaigodo_code IS NOT NULL
              AND target.kaigodo_code IN ('21', '22', '23', '24', '25')
              AND target.kaigodo_code IS DISTINCT FROM newest.kaigodo_code
              AND newest.kaigodo_code IS NOT NULL
              AND newest.kaigodo_code IN ('21', '22', '23', '24', '25')
            ORDER BY target.date_s DESC, target.ptid, target.rireki_id
            LIMIT 1
        """)
        expected = cur.fetchone()
        assert expected is not None, "複数の入所履歴で時刻・居室・認定が異なる imedic_dev のテストデータが必要です"
        cur.execute("""
            SELECT date_part('year', age(CURRENT_DATE, pt_birthday))::int AS age
            FROM tbl_ptinf
            WHERE ptid = %s
        """, (expected["ptid"],))
        expected_current_age = cur.fetchone()["age"]
        cur.execute("""
            SELECT MIN(NULLIF(BTRIM(pt_num), '')) AS resident_number
            FROM tbl_ptcnv
            WHERE ptid = %s
            GROUP BY ptid
            HAVING COUNT(DISTINCT NULLIF(BTRIM(pt_num), '')) = 1
        """, (expected["ptid"],))
        expected["resident_number"] = cur.fetchone()["resident_number"]
    assert expected["admission_time"] != expected["newest_admission_time"]
    assert expected["room_name"] != expected["newest_room_name"]
    assert expected["kaigodo_code"] != expected["newest_kaigodo_code"]

    actual = importer.fetch_admission_import(int(expected["ptid"]), expected["record_id"])
    values = {key: item.value for key, item in actual.items.items()}
    rank_by_code = {f"2{level}": level for level in range(1, 6)}
    assert values[importer.AdmissionImportKey.RESIDENT_ID] == expected["resident_number"]
    assert values[importer.AdmissionImportKey.RESIDENT_NAME] == expected["resident_name"]
    assert values[importer.AdmissionImportKey.CATEGORY] == expected["admission_category"]
    assert values[importer.AdmissionImportKey.ADMISSION_DATE] == expected["date_s"].isoformat()
    assert values[importer.AdmissionImportKey.ADMISSION_TIME] == expected["admission_time"]
    assert values[importer.AdmissionImportKey.DISCHARGE_DATE] == (
        expected["discharge_date"].isoformat() if expected["discharge_date"] else None
    )
    assert values[importer.AdmissionImportKey.DISCHARGE_TIME] == expected["discharge_time"]
    assert values[importer.AdmissionImportKey.ROOM] == expected["room_name"]
    assert values[importer.AdmissionImportKey.CARE_LEVEL] == expected["care_level"]
    assert values[importer.AdmissionImportKey.CARE_LEVEL_RANK] == rank_by_code[expected["kaigodo_code"]]
    assert values[importer.AdmissionImportKey.BEFORE_FACILITY] == expected["before_facility"]
    assert actual.basic["age"] == expected_current_age


def test_admission_calendar_includes_canceled_and_excludes_other_service_records(client):
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT date_trunc('month', date_s)::date AS month
            FROM ktbl_riyorireki
            WHERE date_s >= DATE '2026-01-01' AND date_s < DATE '2026-10-01'
            GROUP BY 1
            HAVING count(*) FILTER (WHERE syurui_cd IN ('52', '22', '25') AND del_flg = 0) > 0
               AND count(*) FILTER (WHERE syurui_cd IN ('52', '22', '25') AND del_flg = 1) > 0
               AND count(*) FILTER (WHERE syurui_cd NOT IN ('52', '22', '25')) > 0
            ORDER BY 1 LIMIT 1
        """)
        month_row = cur.fetchone()
        month_start = month_row["month"] if month_row else None
    assert month_start is not None, "No month has active, canceled, and other-service records in imedic_dev"

    expected_rows = _expected_admission_calendar_rows(month_start)
    response = client.get(f"/calendars/admissions/month?month={month_start:%Y-%m}")
    assert response.status_code == 200
    rendered = _calendar_grid(response.text)
    expected_by_day: dict[str, list[str]] = {}
    for row in expected_rows:
        expected_by_day.setdefault(row["date_s"].strftime("%Y年%m月%d日"), []).append(_admission_display(row))
    assert {date: values for date, values in rendered.entries.items() if values} == expected_by_day
    expected_canceled = {_admission_display(row) for row in expected_rows if row["is_cancelled"]}
    assert expected_canceled
    assert set(rendered.no_print_entries) == expected_canceled
    assert set(rendered.hidden_entries) == expected_canceled


def test_admission_calendar_marks_entries_without_saved_form_as_unsaved(client, monkeypatch, cleanup):
    ptid, record_id, _, record, _ = _mock_admission_import_queries(monkeypatch)
    scheduled = {
        "ptid": ptid, "rireki_id": record_id, "calendar_date": dt.date(2026, 12, 1),
        "admission_category": "S", "is_cancelled": False,
        "room_name": record["room_name"], "resident_name": "架空利用者",
    }
    canceled = {
        **scheduled, "rireki_id": "99002", "calendar_date": dt.date(2026, 12, 3),
        "is_cancelled": True, "resident_name": "架空取消者",
    }
    monkeypatch.setattr(importer, "fetch_admission_calendar", lambda *_: [dict(scheduled), dict(canceled)])
    monkeypatch.setattr(importer, "fetch_waiting_list_schedule_dates", lambda *_: {})

    def drawn_unsaved_states() -> dict[str, bool]:
        response = client.get("/calendars/admissions/month?month=2026-12")
        assert response.status_code == 200
        grid = _calendar_grid(response.text)
        drawn = [entry for entries in grid.entries.values() for entry in entries]
        return {
            name: any(name in entry for entry in grid.unsaved_entries)
            for name in ("架空利用者", "架空取消者")
            if any(name in entry for entry in drawn)
        }

    assert drawn_unsaved_states() == {"架空利用者": True, "架空取消者": True}

    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    review_url, _, wizard_id = _calendar_wizard_review(client, path, client.get(path), {
        "written": {"written_on": "2026-11-27", "writer": "太字試験の記載者"},
    })
    summary_id = _calendar_wizard_confirm(client, review_url, wizard_id)["summary_id"]
    cleanup.append(summary_id)
    assert drawn_unsaved_states() == {"架空利用者": False, "架空取消者": True}

    assert store.delete(summary_id, "admission", expected_version=store.get(summary_id)["version"])
    assert drawn_unsaved_states() == {"架空利用者": True, "架空取消者": True}


def test_admission_calendar_fetch_returns_canceled_and_replacement_for_same_resident():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT cancelled.ptid,
                   cancelled.date_s AS cancelled_date,
                   cancelled.rireki_id AS cancelled_id,
                   active.date_s AS active_date,
                   active.rireki_id AS active_id
            FROM ktbl_riyorireki AS cancelled
            JOIN ktbl_riyorireki AS active
              ON active.ptid = cancelled.ptid
             AND active.date_s > cancelled.date_s
            WHERE cancelled.del_flg = 1
              AND active.del_flg = 0
              AND cancelled.syurui_cd IN ('52', '22', '25')
              AND active.syurui_cd IN ('52', '22', '25')
            ORDER BY cancelled.date_s, active.date_s, cancelled.ptid,
                     cancelled.rireki_id, active.rireki_id
            LIMIT 1
        """)
        pair = cur.fetchone()
    assert pair is not None, "No canceled and active admission pair is available in imedic_dev"

    months = {
        pair["cancelled_date"].replace(day=1),
        pair["active_date"].replace(day=1),
    }
    fetched_rows = []
    for month_start in sorted(months):
        next_month = (month_start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        fetched_rows.extend(importer.fetch_admission_calendar(month_start, next_month))

    expected = {
        (pair["cancelled_date"], str(pair["cancelled_id"]), True),
        (pair["active_date"], str(pair["active_id"]), False),
    }
    actual = {
        (row["calendar_date"], str(row["rireki_id"]), row["is_cancelled"])
        for row in fetched_rows
        if row["ptid"] == pair["ptid"]
    }
    assert expected <= actual


def test_admission_calendar_classifies_preventive_ss_as_ss(client):
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT date_trunc('month', date_s)::date AS month
            FROM ktbl_riyorireki
            WHERE date_s >= DATE '2020-01-01' AND date_s < DATE '2026-10-01'
              AND syurui_cd = '25' AND del_flg = 0
            GROUP BY 1 ORDER BY 1 LIMIT 1
        """)
        month_row = cur.fetchone()
        month_start = month_row["month"] if month_row else None
    assert month_start is not None, "No active preventive SS record is available in imedic_dev"

    expected_rows = _expected_admission_calendar_rows(month_start)
    assert expected_rows
    expected = [
        row for row in expected_rows
        if row["syurui_cd"] == "25" and not row["is_cancelled"]
    ]
    response = client.get(f"/calendars/admissions/month?month={month_start:%Y-%m}")
    assert response.status_code == 200
    rendered = _calendar_grid(response.text)
    displayed = [value for values in rendered.entries.values() for value in values]
    assert any(_admission_display(row) in displayed for row in expected)


def test_long_term_stay_after_only_canceled_or_other_service_history_is_new(client):
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT ptid, date_s, rireki_id
            FROM ktbl_riyorireki
            WHERE date_s < DATE '2026-10-01' AND syurui_cd = '52' AND del_flg = 0
            ORDER BY date_s, ptid, rireki_id
        """)
        candidates = [dict(row) for row in cur.fetchall()]
        ptids = list({row["ptid"] for row in candidates})
        cur.execute(
            "SELECT ptid, date_s, syurui_cd, del_flg FROM ktbl_riyorireki "
            "WHERE ptid = ANY(%s) AND date_s < DATE '2026-10-01'",
            (ptids,),
        )
        history_by_ptid: dict[Any, list[dict]] = {}
        for history in cur.fetchall():
            history_by_ptid.setdefault(history["ptid"], []).append(dict(history))

    supported_services = {"52", "22", "25"}
    candidate = next((
        row for row in candidates
        if not any(
            history["date_s"] < row["date_s"]
            and history["syurui_cd"] in supported_services
            and history["del_flg"] == 0
            for history in history_by_ptid.get(row["ptid"], [])
        )
        and any(
            history["date_s"] < row["date_s"]
            and (history["del_flg"] == 1 or history["syurui_cd"] not in supported_services)
            for history in history_by_ptid.get(row["ptid"], [])
        )
    ), None)
    assert candidate is not None, "No long-term admission follows only canceled or unrelated records in imedic_dev"

    month_start = candidate["date_s"].replace(day=1)
    expected_rows = _expected_admission_calendar_rows(month_start)
    entry = next(
        row for row in expected_rows
        if row["ptid"] == candidate["ptid"]
        and row["date_s"] == candidate["date_s"]
        and row["rireki_id"] == candidate["rireki_id"]
    )
    response = client.get(f"/calendars/admissions/month?month={month_start:%Y-%m}")
    assert response.status_code == 200
    rendered = _calendar_grid(response.text)
    entries_for_day = rendered.entries[candidate["date_s"].strftime("%Y年%m月%d日")]

    assert _admission_display(entry, category="新") in entries_for_day
    assert _admission_display(entry, category="再") not in entries_for_day


def test_long_term_stay_after_only_ss_history_is_repeat(client):
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT target.ptid, target.date_s, target.rireki_id
            FROM ktbl_riyorireki target
            WHERE target.date_s >= DATE '2020-01-01'
              AND target.date_s < DATE '2026-10-01'
              AND target.syurui_cd = '52' AND target.del_flg = 0
              AND EXISTS (
                  SELECT 1 FROM ktbl_riyorireki previous
                  WHERE previous.ptid = target.ptid
                    AND previous.date_s < target.date_s
                    AND previous.syurui_cd IN ('22', '25')
                    AND previous.del_flg = 0
              )
              AND NOT EXISTS (
                  SELECT 1 FROM ktbl_riyorireki previous
                  WHERE previous.ptid = target.ptid
                    AND previous.date_s < target.date_s
                    AND (
                        previous.syurui_cd IS DISTINCT FROM '22'
                        AND previous.syurui_cd IS DISTINCT FROM '25'
                        OR previous.del_flg IS DISTINCT FROM 0
                    )
              )
            ORDER BY target.date_s, target.ptid, target.rireki_id
            LIMIT 1
        """)
        candidate = cur.fetchone()
    assert candidate is not None, "No long-term admission after only active SS history is available in imedic_dev"

    month_start = candidate["date_s"].replace(day=1)
    entry = next(
        row for row in _expected_admission_calendar_rows(month_start)
        if row["ptid"] == candidate["ptid"]
        and row["date_s"] == candidate["date_s"]
        and row["rireki_id"] == candidate["rireki_id"]
    )
    response = client.get(f"/calendars/admissions/month?month={month_start:%Y-%m}")
    assert response.status_code == 200
    rendered = _calendar_grid(response.text)
    entries_for_day = rendered.entries[candidate["date_s"].strftime("%Y年%m月%d日")]

    assert _admission_display(entry, category="再") in entries_for_day
    assert _admission_display(entry, category="新") not in entries_for_day


def test_long_term_stay_after_only_active_other_services_is_new(client):
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT ptid, date_s, rireki_id
            FROM ktbl_riyorireki
            WHERE date_s < DATE '2026-10-01' AND syurui_cd = '52' AND del_flg = 0
            ORDER BY date_s, ptid, rireki_id
        """)
        candidates = [dict(row) for row in cur.fetchall()]
        ptids = list({row["ptid"] for row in candidates})
        cur.execute(
            "SELECT ptid, date_s, syurui_cd, del_flg FROM ktbl_riyorireki "
            "WHERE ptid = ANY(%s) AND date_s < DATE '2026-10-01'",
            (ptids,),
        )
        history_by_ptid: dict[Any, list[dict]] = {}
        for history in cur.fetchall():
            history_by_ptid.setdefault(history["ptid"], []).append(dict(history))

    supported_services = {"52", "22", "25"}
    candidate = None
    candidate_history: list[dict] = []
    for admission in candidates:
        older_records = [
            history for history in history_by_ptid.get(admission["ptid"], [])
            if history["date_s"] < admission["date_s"]
        ]
        if older_records and all(
            history["syurui_cd"] not in supported_services and history["del_flg"] == 0
            for history in older_records
        ):
            candidate = admission
            candidate_history = older_records
            break
    assert candidate is not None, "No long-term admission follows only active unrelated services in imedic_dev"
    assert candidate_history
    assert all(history["syurui_cd"] not in supported_services for history in candidate_history)
    assert all(history["del_flg"] == 0 for history in candidate_history)

    month_start = candidate["date_s"].replace(day=1)
    expected_rows = _expected_admission_calendar_rows(month_start)
    entry = next(
        row for row in expected_rows
        if row["ptid"] == candidate["ptid"]
        and row["date_s"] == candidate["date_s"]
        and row["rireki_id"] == candidate["rireki_id"]
    )
    response = client.get(f"/calendars/admissions/month?month={month_start:%Y-%m}")
    assert response.status_code == 200
    rendered = _calendar_grid(response.text)
    entries_for_day = rendered.entries[candidate["date_s"].strftime("%Y年%m月%d日")]

    assert _admission_display(entry, category="新") in entries_for_day
    assert _admission_display(entry, category="再") not in entries_for_day


def test_admission_calendar_omits_an_undetermined_room(client, monkeypatch):
    monkeypatch.setattr(importer, "fetch_admission_calendar", lambda *_: [{
        "ptid": 421,
        "rireki_id": 99001,
        "calendar_date": dt.date(2026, 11, 12),
        "admission_category": "S",
        "room_name": None,
        "resident_name": "架空利用者",
    }])
    response = client.get("/calendars/admissions/month?month=2026-11")

    assert response.status_code == 200
    rendered = _calendar_grid(response.text)
    assert rendered.entries["2026年11月12日"] == ["[S] 架空利用者"]
    assert "data-calendar-create" not in response.text
    assert 'href="/calendars/admissions/records/421/99001"' in response.text


def test_admission_external_form_saves_and_reopens_the_imedic_snapshot(client, monkeypatch, cleanup):
    ptid, record_id, basic, record, query = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"

    initial = client.get(path)
    assert initial.status_code == 200
    assert 'data-wizard-page="transport"' in initial.text
    assert 'name="pickup_destination"' not in initial.text
    assert 'name="dropoff_destination"' not in initial.text
    assert store.by_external_key("admission", ptid, record_id) is None

    # The scheduled import changes after the wizard starts. Browser-sent values
    # with calculated field names must not replace the server-held import.
    record["admission_time"] = "11:45"
    record["room_name"] = "架空居室9-1"
    basic["kaigodo_cd"] = "24"
    basic["kaigodo_name"] = "要介護4"
    answers = {
        "transport": {
            "admission_transport": "家族",
            "discharge_transport": "公用車",
            "arrival_time": "10:30",
            "admission_date": "2099-01-01",
            "admission_time": "23:59",
            "room_name": "改ざん居室",
            "before_status": "改ざん状態",
        },
        "dropoff": {
            "dropoff_departure_date": "2026-12-07",
            "dropoff_departure_time": "10:00",
            "dropoff_destination": "架空送り先",
            "dropoff_wheelchair": "普通",
            "dropoff_companions": "架空同乗者",
            "dropoff_notes": "架空備考",
            "discharge_date": "2099-01-02",
            "discharge_time": "23:58",
            "care_level": "要介護1",
        },
        "medication": {"medication": "持参薬の記入例"},
        "notes": {"notes": "予定に関する記入例"},
        "heavy-care": {"ventilator": "1"},
        "written": {"written_on": "2026-11-27", "writer": "架空職員"},
    }
    review_url, review, wizard_id = _calendar_wizard_review(client, path, initial, answers)
    assert 'data-wizard-review' in review.text
    assert store.by_external_key("admission", ptid, record_id) is None
    # 取り込んだ値は確認の一覧とは別の区分に、入力画面と同じ取り込み値の項目として出る。
    listed = _soup(review.text)
    assert "imported" in listed.select_one('[data-wizard-imported] .form-field[data-print-id="admission_time"]')["class"]
    assert listed.select_one('[data-wizard-review] [data-print-id="admission_time"]') is None
    result = _calendar_wizard_confirm(client, review_url, wizard_id)
    summary_id = result["summary_id"]
    cleanup.append(summary_id)

    summary = store.get(summary_id)
    values = summary["field_values"]
    assert summary["external_record_ptid"] == ptid
    assert summary["external_record_id"] == record_id
    assert values["ventilator"] is True
    assert values["dropoff_destination"] == "架空送り先"
    assert values["dropoff_departure_time"] == "10:00"
    assert values["resident_id"] == basic["resident_number"]
    assert values["resident_name"] == "架空利用者"
    assert values["resident_address"] == "架空住所1-2"
    assert values["admission_category"] == "S"
    assert values["admission_date"] == "2026-12-01"
    assert values["admission_time"] == "10:15"
    assert values["discharge_date"] == "2026-12-07"
    assert values["discharge_time"] == "10:00"
    assert values["room_name"] == "架空居室1-2"
    assert values["care_level"] == "要介護5"
    assert values["before_status"] == "医療機関（協力）"
    assert values["before_facility"] == "架空医療機関"
    for key in ("admission_date", "admission_time", "room_name", "before_status"):
        provenance = summary["field_provenance"][key]
        assert provenance["origin"] == "imedic"
        assert provenance["recorded_on"] == "2026-12-01"
        assert provenance["source_label"] == "入所・SS の予定"
    assert store.by_external_key("admission", ptid, record_id)["id"] == summary_id

    record["admission_time"] = "12:30"
    record["room_name"] = "架空居室8-1"
    basic["kaigodo_cd"] = "23"
    basic["kaigodo_name"] = "要介護3"

    reopened = client.get(path)
    assert reopened.status_code == 200
    assert 'data-wizard-review' in reopened.text
    reopened_soup = _soup(reopened.text)
    assert reopened_soup.select_one('[data-wizard-imported] [data-print-id="admission_time"]')
    for value in ("12:30", "架空居室8-1", "要介護3", "医療機関（協力）"):
        assert value in reopened.text
    notice = reopened_soup.select_one("[data-external-changes-notice]")
    assert notice is not None
    assert "10:15" in notice.text and "12:30" in notice.text
    assert "架空居室1-2" in notice.text and "架空居室8-1" in notice.text
    assert "要介護5" in notice.text and "要介護3" in notice.text
    assert reopened_soup.select_one("textarea[data-copy-text]") is None
    assert reopened_soup.select_one("form[data-wizard-persisted-dirty]") is not None
    assert "架空送り先" in reopened.text

    blocked_print = client.get(summary_url("admission", ptid, summary_id, "print"))
    assert blocked_print.status_code == 409

    reopened_wizard_id = reopened_soup.select_one('input[name="_wizard_id"]')["value"]
    resaved = _calendar_wizard_confirm(client, path, reopened_wizard_id, summary_id=summary_id)
    assert resaved["summary_id"] == summary_id

    after_resave = client.get(path)
    assert after_resave.status_code == 200
    after_soup = _soup(after_resave.text)
    assert after_soup.select_one("[data-external-changes-notice]") is None
    saved_message = after_soup.select_one("textarea[data-copy-text]")
    assert saved_message is not None
    assert "架空居室8-1" in saved_message.text
    assert "医療機関（協力）" in saved_message.text

    printed = client.get(summary_url("admission", ptid, summary_id, "print"))
    assert printed.status_code == 200
    printable_text = html.unescape(re.sub(r"<[^>]*>", "", printed.text))
    assert "12時30分" in re.sub(r"\s+", "", printable_text)
    for value in ("架空居室8-1", "医療機関（協力）", "架空医療機関"):
        assert value in printed.text

    change = client.post(path, data={"_wizard_id": _wizard_session_id(after_resave),
                                     "_wizard_action": "change:notes",
                                     "_external_summary_id": str(summary_id)})
    assert change.status_code == 200
    notes_url = change.json()["next_url"]
    notes_page = client.get(notes_url)
    edited_url, edit_review = _calendar_wizard_advance(
        client, notes_url, _wizard_session_id(after_resave), summary_id=summary_id,
        notes="更新後の記入例",
    )
    assert "12:30" in edit_review.text and "架空居室8-1" in edit_review.text
    _calendar_wizard_confirm(client, edited_url, _wizard_session_id(after_resave), summary_id=summary_id)
    current = store.get(summary_id)
    assert current["field_values"]["notes"] == "更新後の記入例"
    assert current["field_values"]["admission_time"] == "12:30"
    assert current["field_values"]["room_name"] == "架空居室8-1"

    assert store.by_external_key("admission", ptid, record_id)["id"] == summary_id

    # A second schedule uses the current import while the first stays on its saved snapshot.
    monkeypatch.setattr(db, "imedic_query", query)
    fresh_record_id = "99002"
    record["rireki_id"] = fresh_record_id
    fresh = client.get(f"/calendars/admissions/records/{ptid}/{fresh_record_id}?calendar_dialog=1")
    assert fresh.status_code == 200
    assert 'data-wizard-page="transport"' in fresh.text
    assert 'data-calculated="admission_time" data-ui="field_control">12:30</span>' in fresh.text
    assert 'data-calculated="room_name"' not in fresh.text
    assert store.by_external_key("admission", ptid, fresh_record_id) is None


def test_admission_transport_wizard_saves_on_confirmation_and_keeps_editing(client, monkeypatch, cleanup):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch, admission_category="新")
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    initial = client.get(path)
    assert initial.status_code == 200
    assert 'data-wizard-page="transport"' in initial.text
    assert 'name="pickup_destination"' not in initial.text
    assert 'name="dropoff_destination"' not in initial.text
    wizard_id = _wizard_session_id(initial)

    pickup_url, pickup_page = _calendar_wizard_advance(
        client, path, wizard_id, admission_transport="公用車", discharge_transport="公用車",
    )
    assert 'name="pickup_destination"' in pickup_page.text
    assert 'name="dropoff_destination"' not in pickup_page.text
    assert store.by_external_key("admission", ptid, record_id) is None

    dropoff_url, dropoff_page = _calendar_wizard_advance(
        client, pickup_url, wizard_id,
        pickup_departure_date="2026-11-30", pickup_departure_time="07:15",
        pickup_destination="迎え先の例", pickup_wheelchair="普通",
        pickup_companions="同乗者の例", pickup_notes="迎え備考",
    )
    assert 'name="pickup_destination"' not in dropoff_page.text
    assert 'name="dropoff_destination"' in dropoff_page.text
    copy_test = subprocess.run(
        ["node", "tests/js/run-generated-admission-copy.js"],
        cwd=Path(__file__).resolve().parents[1],
        input=json.dumps({"html": dropoff_page.text, "copiedValues": {
            "dropoff_destination": "迎え先の例",
            "dropoff_wheelchair": "普通",
            "dropoff_companions": "同乗者の例",
            "dropoff_notes": "迎え備考",
        }}),
        text=True, encoding="utf-8", capture_output=True, check=False, timeout=20,
    )
    assert copy_test.returncode == 0, f"{copy_test.stdout}\n{copy_test.stderr}"

    answers = {
        "dropoff": {
            "dropoff_departure_date": "2026-12-07", "dropoff_departure_time": "16:45",
            "dropoff_destination": "送り先の例", "dropoff_wheelchair": "ストレッチャー",
            "dropoff_companions": "送り同乗者", "dropoff_notes": "送り備考",
        },
        "medication": {}, "notes": {}, "written": {"written_on": "2026-11-27"},
    }
    review_url, review = dropoff_url, dropoff_page
    while 'data-wizard-review' not in review.text:
        page_key = re.search(r'data-wizard-page="([^"]+)"', review.text).group(1)
        review_url, review = _calendar_wizard_advance(
            client, review_url, wizard_id, **answers.get(page_key, {}),
        )
    saved = _calendar_wizard_confirm(client, review_url, wizard_id)
    summary_id = saved["summary_id"]
    cleanup.append(summary_id)
    values = store.get(summary_id)["field_values"]
    assert values["pickup_destination"] == "迎え先の例"
    assert values["dropoff_destination"] == "送り先の例"
    assert values["notes"] is None

    edit_page = client.get(path)
    edit_id = _wizard_session_id(edit_page)
    changed = client.post(path, data={"_wizard_id": edit_id, "_wizard_action": "change:transport",
                                     "_external_summary_id": str(summary_id)})
    assert changed.status_code == 200
    transport_url = changed.json()["next_url"]
    family_review_url, family_review = _calendar_wizard_advance(
        client, transport_url, edit_id, summary_id=summary_id,
        admission_transport="家族", discharge_transport="家族",
    )
    assert 'data-wizard-review' in family_review.text
    assert "迎え先の例" not in family_review.text
    assert "送り先の例" not in family_review.text
    _calendar_wizard_confirm(client, family_review_url, edit_id, summary_id=summary_id)
    saved_values = store.get(summary_id)["field_values"]
    assert saved_values["pickup_destination"] == "迎え先の例"
    assert saved_values["dropoff_destination"] == "送り先の例"


def test_hidden_admission_values_survive_normal_create_and_edit(
    client, admission_input_probe, ptid, cleanup,
):
    form = admission_input_probe("regular")
    path = f"/{form.slug}/{ptid}"
    created = client.post(path, data={
        "admission_transport": "公用車",
        "pickup_departure_date": "2026-12-10",
        "pickup_departure_time": "09:00",
        "pickup_destination": "保存済みの迎え先",
    }, follow_redirects=False)
    assert created.status_code == 303, created.text
    summary_id = int(created.headers["location"].split("#", 1)[0].rsplit("/", 1)[1])
    cleanup.append(summary_id)

    updated = client.post(f"{path}/{summary_id}", data={
        "_save_version": _open_save_version(client, f"{path}/{summary_id}"),
        "admission_transport": "家族",
        "pickup_departure_date": "not-a-date",
    }, follow_redirects=False)
    assert updated.status_code == 303, updated.text
    saved = store.get(summary_id)["field_values"]
    assert saved["pickup_departure_date"] == "2026-12-10"
    assert saved["pickup_departure_time"] == "09:00"
    assert saved["pickup_destination"] == "保存済みの迎え先"

    reopened = client.get(f"{path}/{summary_id}")
    rendered = _soup(reopened.text)
    assert field_value(rendered, "pickup_destination") == "保存済みの迎え先"

    returned = client.post(f"{path}/{summary_id}", data={
        "_save_version": _save_version(reopened),
        "admission_transport": "公用車",
        "pickup_departure_date": "2026-12-10",
        "pickup_departure_time": "09:00",
        "pickup_destination": field_value(rendered, "pickup_destination"),
    }, follow_redirects=False)
    assert returned.status_code == 303, returned.text
    public_form = client.get(f"{path}/{summary_id}")
    rendered = _soup(public_form.text)
    assert field_value(rendered, "pickup_departure_date") == "2026-12-10"
    assert field_value(rendered, "pickup_destination") == "保存済みの迎え先"
    pickup_time = re.search(r'<select[^>]*name="pickup_departure_time"[^>]*>(.*?)</select>', public_form.text, re.S)
    assert pickup_time and 'value="09:00" selected' in pickup_time.group(1)

    fresh = client.post(path, data={
        "admission_transport": "家族",
        "pickup_departure_date": "not-a-date",
    }, follow_redirects=False)
    assert fresh.status_code == 303, fresh.text
    fresh_id = int(fresh.headers["location"].split("#", 1)[0].rsplit("/", 1)[1])
    cleanup.append(fresh_id)
    assert store.get(fresh_id)["field_values"].get("pickup_departure_date") is None

    long_hidden_destination = "あ" * 256
    hidden_create = client.post(path, data={
        "admission_transport": "家族",
        "pickup_destination": long_hidden_destination,
    }, follow_redirects=False)
    assert hidden_create.status_code == 303, hidden_create.text
    hidden_summary_id = int(hidden_create.headers["location"].split("#", 1)[0].rsplit("/", 1)[1])
    cleanup.append(hidden_summary_id)
    assert store.get(hidden_summary_id)["field_values"]["pickup_destination"] == long_hidden_destination

    hidden_form = client.get(f"{path}/{hidden_summary_id}")
    rendered = _soup(hidden_form.text)
    assert field_value(rendered, "pickup_destination") == long_hidden_destination




def test_wizard_keeps_hidden_admission_values_and_restores_them_when_reselected(
    client, admission_input_probe, ptid, cleanup,
):
    form = admission_input_probe("wizard")
    path = f"/{form.slug}/{ptid}?blank=1"
    started = client.get(path)
    wizard_id = _wizard_session_id(started)
    path, pickup_page = _wizard_advance(client, path, wizard_id, admission_transport="公用車")
    assert 'name="pickup_destination"' in pickup_page.text
    path, review = _wizard_advance(client, path, wizard_id, pickup_destination="ウィザードの迎え先")
    assert "ウィザードの迎え先" in review.text

    changed = client.post(path, data={"_wizard_id": wizard_id, "_wizard_action": "change:transport"})
    assert changed.status_code == 200, changed.text
    path, family_review = _wizard_advance(
        client, path, wizard_id, admission_transport="家族",
    )
    assert "ウィザードの迎え先" not in family_review.text
    saved = _wizard_submit(client, path, wizard_id, action="confirm")
    assert saved.status_code == 303, saved.text
    summary_id = int(saved.headers["location"].split("#", 1)[0].rsplit("/", 1)[1])
    cleanup.append(summary_id)
    assert store.get(summary_id)["field_values"]["pickup_destination"] == "ウィザードの迎え先"

    edit_url = f"/{form.slug}/{ptid}/{summary_id}"
    edit = client.get(edit_url)
    edit_wizard_id = _wizard_session_id(edit)
    changed = _wizard_submit(client, edit_url, edit_wizard_id, action="change:transport")
    assert changed.status_code == 303, changed.text
    path, restored_page = _wizard_advance(
        client, changed.headers["location"], edit_wizard_id, admission_transport="公用車",
    )
    rendered = _soup(restored_page.text)
    assert field_value(rendered, "pickup_destination") == "ウィザードの迎え先"


def test_admission_cancellation_reason_tracks_imedic_state_and_blocks_print(client, monkeypatch, cleanup):
    ptid, record_id, _, record, _ = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"

    active = client.get(path)
    assert active.status_code == 200
    assert 'data-wizard-page="transport"' in active.text
    assert 'name="cancel_reason"' not in active.text
    assert 'data-external-guidance=' not in active.text

    record["is_cancelled"] = True
    cancelled = client.get(path)
    assert cancelled.status_code == 200
    notice = FORM_DEFINITIONS["admission"].build_copy_message_view(
        {}, {"cancelled": True}, has_saved_record=False,
    ).notice
    assert notice
    assert notice not in html.unescape(cancelled.text)
    review_url, review_without_reason, wizard_id = _calendar_wizard_review(client, path, cancelled, {
        "transport": {"admission_transport": "家族", "discharge_transport": "家族"},
        "medication": {}, "notes": {}, "heavy-care": {},
        "written": {"written_on": "2026-11-27"},
        "cancellation": {},
    })
    assert notice in html.unescape(review_without_reason.text)
    changed = client.post(review_url, data={"_wizard_id": wizard_id, "_wizard_action": "change:cancellation"})
    assert changed.status_code == 200, changed.text
    reason_page = client.get(changed.json()["next_url"])
    assert 'data-wizard-page="cancellation"' in reason_page.text
    assert notice not in html.unescape(reason_page.text)
    review_url, review = _calendar_wizard_advance(
        client, changed.json()["next_url"], wizard_id, cancel_reason="ご本人の都合",
    )
    assert 'data-wizard-review' in review.text
    assert store.by_external_key("admission", ptid, record_id) is None
    summary_id = _calendar_wizard_confirm(client, review_url, wizard_id)["summary_id"]
    cleanup.append(summary_id)
    assert store.get(summary_id)["field_values"]["cancel_reason"] == "ご本人の都合"

    reopened = client.get(path)
    assert reopened.status_code == 200
    assert 'data-calendar-print=' not in reopened.text
    assert _guidance_messages(reopened.text) == []
    copy_text = re.search(r'data-copy-text[^>]*>(.*?)</textarea>', reopened.text, re.S)
    assert copy_text is not None
    assert "ご本人の都合" in html.unescape(copy_text.group(1))
    assert client.get(summary_url("admission", ptid, summary_id, "print")).status_code == 409

    # A value sent from a page where the cancellation answer is absent cannot be saved.
    record["is_cancelled"] = False
    active_record_id = "99002"
    record["rireki_id"] = active_record_id
    active_path = f"/calendars/admissions/records/{ptid}/{active_record_id}?calendar_dialog=1"
    active_start = client.get(active_path)
    assert active_start.status_code == 200
    active_url, active_review, active_wizard_id = _calendar_wizard_review(
        client, active_path, active_start, {
            "transport": {"admission_transport": "家族", "cancel_reason": "現在の予定からの偽装値"},
            "medication": {}, "notes": {}, "written": {"written_on": "2026-11-27"},
        },
    )
    assert _guidance_messages(active_review.text) == _admission_guidance_messages()
    active_id = _calendar_wizard_confirm(client, active_url, active_wizard_id)["summary_id"]
    cleanup.append(active_id)
    assert store.get(active_id)["field_values"]["cancel_reason"] is None


def test_admission_external_import_failure_is_clear_and_does_not_save(client, monkeypatch, cleanup):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}"
    initial = client.get(f"{path}?calendar_dialog=1")
    assert initial.status_code == 200
    review_url, _review, wizard_id = _calendar_wizard_review(client, f"{path}?calendar_dialog=1", initial, {
        "transport": {"admission_transport": "家族", "discharge_transport": "家族"},
        "medication": {}, "notes": {}, "written": {"written_on": "2026-11-27"},
    })

    def unavailable(*_args, **_kwargs):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(db, "imedic_query", unavailable)
    response = client.post(review_url, data={
        "_wizard_id": wizard_id,
        "_wizard_action": "confirm",
    })
    saved = store.by_external_key("admission", ptid, record_id)
    if saved is not None:
        cleanup.append(saved["id"])
    assert response.status_code == 503
    assert saved is None


@pytest.mark.parametrize(("admission_transport", "discharge_transport", "expect_transport"), [
    ("家族", "タクシー", False),
    ("公用車", "家族", True),
    ("家族", "公用車", True),
    ("公用車", "公用車", True),
])
def test_admission_calendar_print_uses_saved_values_and_conditional_transport(
    client, monkeypatch, cleanup, admission_transport, discharge_transport, expect_transport,
):
    ptid, record_id, _, record, _ = _mock_admission_import_queries(monkeypatch)
    record["room_name"] = "4-12"
    record["discharge_date"] = None
    record["discharge_time"] = None
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    answers = {
        "transport": {
            "admission_transport": admission_transport,
            "discharge_transport": discharge_transport,
        },
        "pickup": {
            "pickup_departure_date": "2026-12-02", "pickup_departure_time": "07:15",
            "pickup_destination": "試験の迎え先", "pickup_wheelchair": "リクライニング",
            "pickup_companions": "試験の迎え同乗者", "pickup_notes": "試験の迎え備考",
        },
        "dropoff": {
            "dropoff_departure_date": "2026-12-07", "dropoff_departure_time": "16:45",
            "dropoff_destination": "試験の送り先", "dropoff_wheelchair": "ストレッチャー",
            "dropoff_companions": "試験の送り同乗者", "dropoff_notes": "試験の送り備考",
        },
        "medication": {"medication": "試験の持参薬"},
        "notes": {"notes": "試験の連絡事項"},
        "heavy-care": {"ventilator": "1", "stoma_care": "1"},
        "written": {"written_on": "2026-11-27", "writer": "印刷試験の記載者"},
    }
    review_url, _review, wizard_id = _calendar_wizard_review(client, path, first_page, answers)
    result = _calendar_wizard_confirm(client, review_url, wizard_id)
    cleanup.append(result["summary_id"])

    reopened = client.get(path)
    assert reopened.status_code == 200
    print_url = html.unescape(re.search(r'data-calendar-print="([^"]+)"', reopened.text).group(1))
    assert print_url == summary_url("admission", ptid, result["summary_id"], "print")
    printed = client.get(print_url)
    assert printed.status_code == 200
    assert '<article class="print-document" data-print-document>' in printed.text
    soup = BeautifulSoup(printed.text, "html.parser")
    floor_cell = soup.select_one('[data-print-id="admission-floor"]')
    assert floor_cell is not None
    assert floor_cell.select_one('[data-print-role="value"]').get_text() == "4"
    assert floor_cell.select_one('[data-print-role="unit"]').get_text() == "F"
    assert soup.select_one('[data-print-id="resident-id"] .print-value').get_text() == "721"
    assert soup.select_one('[data-print-id="resident-room"] .print-value').get_text() == "4-12"
    assert soup.select_one('[data-print-id="resident-name"] .print-value').get_text() == "架空利用者"
    assert soup.select_one('[data-print-id="admission-medication"] .print-value').get_text() == "試験の持参薬"

    admission_date = soup.select_one('[data-print-id="admission-date"]')
    assert [el.get_text() for el in admission_date.select('[data-print-role="value"]')][:3] == ["2026", "12", "1"]
    assert [el.get_text() for el in admission_date.select('[data-print-role="unit"]')] == ["年", "月", "日"]

    assert soup.select_one('[data-print-id="ventilator"]:not([data-print-state="unchecked"]) .print-value').get_text() == "あり"
    assert soup.select_one('[data-print-id="stoma_care"]:not([data-print-state="unchecked"]) .print-value').get_text() == "あり"
    assert soup.select_one('[data-print-id="sputum_suction"][data-print-state="unchecked"] .print-value').get_text() == "なし"

    if expect_transport:
        assert all(value in printed.text for value in ("11", "月", "27", "日", "印刷試験の記載者"))
        assert printed.text.count("印刷試験の記載者") >= 2
        if admission_transport == "公用車":
            pickup_time = soup.select_one('[data-print-id="pickup-ticket-departure-time"]')
            assert [el.get_text() for el in pickup_time.select(".print-value")] == ["7:15"]
        if discharge_transport == "公用車":
            dropoff_time = soup.select_one('[data-print-id="dropoff-ticket-departure-time"]')
            assert [el.get_text() for el in dropoff_time.select(".print-value")] == ["16:45"]
        assert ("試験の迎え先" in printed.text) == (admission_transport == "公用車")
        assert ("試験の送り先" in printed.text) == (discharge_transport == "公用車")
        assert ("試験の迎え同乗者" in printed.text) == (admission_transport == "公用車")
        assert ("試験の送り同乗者" in printed.text) == (discharge_transport == "公用車")


def test_admission_print_omits_unset_heavy_care_fields(client, monkeypatch, cleanup):
    ptid, record_id, _, record, _ = _mock_admission_import_queries(monkeypatch)
    record["admission_category"] = "新"
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    review_url, _review, wizard_id = _calendar_wizard_review(client, path, first_page, {
        "transport": {"admission_transport": "家族", "discharge_transport": "家族"},
        "medication": {"medication": "試験の持参薬"},
        "notes": {"notes": "試験の連絡事項"},
        "written": {"written_on": "2026-11-27", "writer": "印刷試験の記載者"},
    })
    summary_id = _calendar_wizard_confirm(client, review_url, wizard_id)["summary_id"]
    cleanup.append(summary_id)

    printed = client.get(summary_url("admission", ptid, summary_id, "print"))
    assert printed.status_code == 200
    soup = BeautifulSoup(printed.text, "html.parser")
    assert soup.select_one('[data-print-id="heavy-care-row"]') is not None
    assert soup.select('[data-print-id="heavy-care-row"] > [data-print-role="cell"]') == []


def test_admission_print_text_fields_accept_legacy_storage_limits(client, monkeypatch, cleanup):
    ptid, record_id, _, record, _ = _mock_admission_import_queries(monkeypatch)
    record["room_name"] = "4-12"
    medication = "薬" * 255
    notes = "備" * 1024
    pickup_notes = "迎" * 255
    dropoff_notes = "送" * 255
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    review_url, _review, wizard_id = _calendar_wizard_review(client, path, first_page, {
        "transport": {"admission_transport": "公用車", "discharge_transport": "公用車"},
        "pickup": {"pickup_notes": pickup_notes},
        "dropoff": {"dropoff_notes": dropoff_notes},
        "medication": {"medication": medication},
        "notes": {"notes": notes}, "heavy-care": {},
        "written": {"written_on": "2026-11-27", "writer": "印刷試験の記載者"},
    })
    summary_id = _calendar_wizard_confirm(client, review_url, wizard_id)["summary_id"]
    cleanup.append(summary_id)

    printed = client.get(summary_url("admission", ptid, summary_id, "print"))
    assert printed.status_code == 200
    for value in (medication, notes, pickup_notes, dropoff_notes):
        assert value in printed.text


def test_admission_print_text_fields_reject_values_over_legacy_short_text_limit(client, monkeypatch):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    wizard_id = _wizard_session_id(first_page)
    pickup_url, _pickup, _ = _calendar_wizard_page(client, path, first_page, "pickup", {
        "transport": {"admission_transport": "公用車", "discharge_transport": "公用車"},
    })

    invalid_pickup = _wizard_submit(client, pickup_url, wizard_id, pickup_notes="迎" * 256)
    assert invalid_pickup.status_code == 422
    assert 'href="#item-pickup_notes"' in invalid_pickup.text
    assert store.by_external_key("admission", ptid, record_id) is None

    dropoff_url, _dropoff = _calendar_wizard_advance(
        client, pickup_url, wizard_id, pickup_notes="迎" * 255,
    )
    invalid_dropoff = _wizard_submit(client, dropoff_url, wizard_id, dropoff_notes="送" * 256)
    assert invalid_dropoff.status_code == 422
    assert 'href="#item-dropoff_notes"' in invalid_dropoff.text

    medication_url, _medication = _calendar_wizard_advance(
        client, dropoff_url, wizard_id, dropoff_notes="送" * 255,
    )
    invalid_medication = _wizard_submit(client, medication_url, wizard_id, medication="薬" * 256)
    assert invalid_medication.status_code == 422
    assert 'href="#item-medication"' in invalid_medication.text
    assert store.by_external_key("admission", ptid, record_id) is None


def test_external_schedule_first_save_race_creates_one_summary(ptid, cleanup):
    record_id = f"test-{uuid.uuid4()}"
    barrier = Barrier(2)

    def create_summary():
        barrier.wait(timeout=10)
        try:
            return "created", store.create(
                "admission", ptid, {"written_on": "2026-11-27"}, {},
                external_record_id=record_id,
            )
        except SaveConflict as conflict:
            return "duplicate", conflict.existing_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: create_summary(), range(2)))
    created_ids = [summary_id for result, summary_id in results if result == "created"]
    cleanup.extend(created_ids)

    assert sorted(result for result, _ in results) == ["created", "duplicate"]
    # 敗れた側には、先に保存された記録の id が渡る（その記録を開く案内に使う）。
    assert [summary_id for result, summary_id in results if result == "duplicate"] == created_ids
    saved = store.by_external_key("admission", ptid, record_id)
    assert saved is not None and saved["id"] == created_ids[0]


def _admission_review_answers(notes: str) -> dict:
    """入所連絡票の見直す画面まで通す入力（ページごとの答え）。"""
    return {
        "transport": {
            "admission_transport": "家族", "discharge_transport": "公用車",
            "arrival_time": "10:30", "before_status": "医療機関（協力）",
        },
        "dropoff": {
            "dropoff_departure_date": "2026-12-07", "dropoff_departure_time": "10:00",
            "dropoff_destination": "架空送り先", "dropoff_wheelchair": "普通",
            "dropoff_companions": "架空同乗者", "dropoff_notes": "架空備考",
            "care_level": "要介護1",
        },
        "medication": {"medication": "持参薬の記入例"},
        "notes": {"notes": notes},
        "heavy-care": {"ventilator": "1"},
        "written": {"written_on": "2026-11-27", "writer": "架空職員"},
    }


def _save_admission_elsewhere(ptid, record_id, cleanup) -> int:
    """同じ予定の記録が、別の入力で先に保存された状態を作る。"""
    summary_id = store.create("admission", ptid, {"written_on": "2026-11-27"}, {}, external_record_id=record_id)
    cleanup.append(summary_id)
    return summary_id


def _assert_admission_save_conflict(response, ptid, record_id, saved_id: int) -> None:
    """保存の競合の応答の共通の確認。先の記録を開く案内があり、同じ予定の記録は件数が1のまま。

    送った入力が残っているかは、各テストで画面の欄から確かめる（ここでは見ない）。
    """
    assert response.status_code == 409, response.text
    assert response.headers.get("X-Save-Conflict") == "1"
    assert f'href="{summary_url("admission", ptid, saved_id)}"' in response.text
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT id FROM summary WHERE form_type = 'admission' "
            "AND external_record_ptid = %s AND external_record_id = %s",
            (ptid, record_id),
        )
        assert [row["id"] for row in cur.fetchall()] == [saved_id]


def _review_text(page_text: str) -> str:
    """見直す画面に表示された文字（項目の値を含む）。"""
    return "".join(node.get_text() for node in _soup(page_text).select("[data-wizard-review], [data-wizard-imported]"))


def _textarea_value(page_text: str, name: str) -> str:
    """描かれた HTML の、その名前の textarea の中身（送った値がそのまま残っているか）。"""
    value = field_value(_soup(page_text), name)
    assert value is not None, page_text
    return value


def test_admission_wizard_save_after_the_schedule_was_saved_elsewhere_keeps_input(client, monkeypatch, cleanup):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    initial = client.get(path)
    review_url, _review, wizard_id = _calendar_wizard_review(
        client, path, initial, _admission_review_answers("後から入力した備考"),
    )
    saved_id = _save_admission_elsewhere(ptid, record_id, cleanup)

    conflict = client.post(review_url, data={"_wizard_id": wizard_id, "_wizard_action": "confirm"})
    _assert_admission_save_conflict(conflict, ptid, record_id, saved_id)
    assert 'data-wizard-review' in conflict.text
    assert "後から入力した備考" in _review_text(conflict.text)


def test_admission_wizard_started_before_the_schedule_was_saved_elsewhere_continues_then_refuses(
    client, monkeypatch, cleanup,
):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    initial = client.get(path)
    saved_id = _save_admission_elsewhere(ptid, record_id, cleanup)

    # ウィザードの途中の「次へ」は止めず、保存するときに止める。
    review_url, _review, wizard_id = _calendar_wizard_review(
        client, path, initial, _admission_review_answers("途中で保存された後の備考"),
    )
    conflict = client.post(review_url, data={"_wizard_id": wizard_id, "_wizard_action": "confirm"})
    _assert_admission_save_conflict(conflict, ptid, record_id, saved_id)
    assert "途中で保存された後の備考" in _review_text(conflict.text)


def test_admission_form_without_wizard_save_after_the_schedule_was_saved_elsewhere_keeps_input(
    client, monkeypatch, cleanup,
):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    monkeypatch.setitem(FORM_DEFINITIONS, "admission", replace(FORM_DEFINITIONS["admission"], wizard=False))
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    answers = {key: value for page in _admission_review_answers("ウィザードでない備考").values() for key, value in page.items()}
    saved_id = _save_admission_elsewhere(ptid, record_id, cleanup)

    conflict = client.post(path, data={**answers, "_external_summary_id": ""})
    _assert_admission_save_conflict(conflict, ptid, record_id, saved_id)
    assert _textarea_value(conflict.text, "notes") == "ウィザードでない備考"


@pytest.mark.parametrize(("admission_time", "suggestion"), [
    ("10:15", "09:55"), ("00:10", "23:50"), (None, "09:40"),
])
def test_admission_transport_page_shows_time_controls_and_suggestions(client, monkeypatch, admission_time, suggestion):
    ptid, record_id, _, record, _ = _mock_admission_import_queries(monkeypatch)
    record["admission_time"] = admission_time
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    assert first_page.status_code == 200
    assert 'data-wizard-page="transport"' in first_page.text
    row = next(group for group in re.split(r'<div class="field-group(?: |")', first_page.text)
               if 'data-key="admission_transport"' in group)
    arrival = re.search(r'<select[^>]*name="arrival_time"[^>]*>.*?</select>', row, re.S).group()
    assert "data-time-select" in arrival
    assert re.findall(r'<option value="([^"]*)" selected>', arrival) == [""]
    assert re.search(rf'<option value="" selected>--:--</option>\s*<option value="{suggestion}">', arrival)
    antigen = re.search(r'<select[^>]*name="antigen_test_time"[^>]*>.*?</select>', row, re.S).group()
    expected = [f"{hour:02d}:{minute:02d}" for hour in range(8, 18)
                for minute in range(0, 60, 10) if (hour, minute) <= (17, 30)]
    assert re.findall(r'<option value="([^"]+)"', antigen) == expected
    assert re.findall(r'<option value="([^"]*)" selected>', antigen) == [""]
    assert '<option value="10:00">' in antigen

    pickup_url, pickup_page, wizard_id = _calendar_wizard_page(client, path, first_page, "pickup", {
        "transport": {"admission_transport": "公用車", "discharge_transport": "公用車"},
    })
    pickup_date = re.search(r'<input[^>]*name="pickup_departure_date"[^>]*>', pickup_page.text).group()
    pickup_time = re.search(r'<select[^>]*name="pickup_departure_time"[^>]*>.*?</select>', pickup_page.text, re.S).group()
    expected_pickup = {
        "10:15": ("2026-12-01", "09:45"),
        "00:10": ("2026-11-30", "23:40"),
        None: ("", None),
    }[admission_time]
    assert f'value="{expected_pickup[0]}"' in pickup_date
    pickup_selected = re.findall(r'<option value="([^"]*)" selected>', pickup_time)
    assert pickup_selected == ([""] if expected_pickup[1] else [])
    if expected_pickup[1]:
        assert re.search(rf'<option value="" selected>--:--</option>\s*<option value="{expected_pickup[1]}">', pickup_time)
    else:
        assert re.search(r'<option value="">--:--</option>\s*<option value="00:00">', pickup_time)

    _, dropoff_page = _calendar_wizard_advance(client, pickup_url, wizard_id)
    dropoff_date = re.search(r'<input[^>]*name="dropoff_departure_date"[^>]*>', dropoff_page.text).group()
    dropoff_time = re.search(r'<select[^>]*name="dropoff_departure_time"[^>]*>.*?</select>', dropoff_page.text, re.S).group()
    assert 'value="2026-12-07"' in dropoff_date
    assert re.findall(r'<option value="([^"]*)" selected>', dropoff_time) == [""]
    assert '<option value="10:00">' in dropoff_time


def test_admission_medication_and_notes_have_separate_wizard_pages(client, monkeypatch):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    medication_url, medication_page, wizard_id = _calendar_wizard_page(
        client, path, first_page, "medication", {},
    )
    assert 'data-wizard-page="medication"' in medication_page.text
    assert 'data-key="medication"' in medication_page.text
    assert 'data-key="notes"' not in medication_page.text

    _, notes_page = _calendar_wizard_advance(client, medication_url, wizard_id, medication="内服薬の控え")
    assert 'data-wizard-page="notes"' in notes_page.text
    assert 'data-key="notes"' in notes_page.text
    assert 'data-key="medication"' not in notes_page.text


def test_admission_care_level_fallback_shows_period_and_rejects_heavy_care(client, monkeypatch):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(
        monkeypatch,
        care_level_code="24",
        care_level_in_effect=False,
        care_level_from=dt.date(2024, 4, 1),
        care_level_until=dt.date(2025, 3, 31),
    )
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    heavy_url, heavy_page, wizard_id = _calendar_wizard_page(
        client, path, first_page, "heavy-care", {},
    )
    care_level = re.search(r'data-calculated="care_level"[^>]*>(.*?)</span>', heavy_page.text, re.S)
    assert care_level is not None
    for value in ("要介護4", "2024-04-01", "2025-03-31"):
        assert value in html.unescape(care_level.group(1))
    assert 'class="source-reference"' not in heavy_page.text
    assert 'id="f_ventilator" name="ventilator" value="1" disabled' in heavy_page.text

    rejected = _wizard_submit(
        client, heavy_url, wizard_id, ventilator="1", care_level_in_effect="1", care_level_rank="5",
    )
    assert rejected.status_code == 422
    assert store.by_external_key("admission", ptid, record_id) is None


@pytest.mark.parametrize(("category", "has_short_stay_fields"), [("S", True), ("新", False), ("再", False)])
def test_admission_short_stay_pages_follow_category(client, monkeypatch, category, has_short_stay_fields):
    ptid, record_id, basic, record, _ = _mock_admission_import_queries(monkeypatch, admission_category=category)
    basic["pt_name"] = "全ページ照合利用者"
    basic["kaigodo_name"] = "要介護5（加算ページ照合）"
    record.update({
        "date_s": dt.date(2026, 12, 3),
        "admission_time": "13:47",
        "discharge_date": dt.date(2026, 12, 23),
        "discharge_time": "17:26",
        "room_name": "見直し照合居室",
        "before_kbn": "91",
        "before_kkn_name": "迎えページ専用施設名",
    })
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    assert first_page.status_code == 200
    wizard_id = _wizard_session_id(first_page)
    page_views = []
    url, page = path, first_page
    while 'data-wizard-review' not in page.text:
        page_key = re.search(r'data-wizard-page="([^"]+)"', page.text).group(1)
        page_views.append((page_key, page.text))
        answers = {
            "transport": {"admission_transport": "公用車", "discharge_transport": "公用車"},
            "written": {"written_on": "2026-11-27"},
        }.get(page_key, {})
        url, page = _calendar_wizard_advance(client, url, wizard_id, **answers)
    page_keys = tuple(key for key, _ in page_views)
    assert page_keys[0] == "transport"
    assert ("heavy-care" in page_keys) == has_short_stay_fields
    page_views.append(("review", page.text))

    def calculated_value(page_html, key):
        value = _soup(page_html).select_one(f'[data-calculated="{key}"]')
        assert value is not None, f"{key} の取り込み値がページに表示される"
        return value.get_text()

    shared_values = {
        "resident_id": "721",
        "resident_name": "全ページ照合利用者",
        "admission_category": category,
        "admission_date": "2026-12-03",
    }
    for page_key, page_html in page_views:
        for field, expected in shared_values.items():
            assert expected in calculated_value(page_html, field)
        if page_key == "transport":
            assert "13:47" in calculated_value(page_html, "admission_time")
            if has_short_stay_fields:
                assert "2026-12-23" in calculated_value(page_html, "discharge_date")
                assert "17:26" in calculated_value(page_html, "discharge_time")
        elif page_key == "pickup":
            assert "13:47" in calculated_value(page_html, "admission_time")
            assert "未確認（コード 91）" in calculated_value(page_html, "before_status")
            assert "迎えページ専用施設名" in calculated_value(page_html, "before_facility")
        elif page_key == "dropoff" and has_short_stay_fields:
            assert "2026-12-23" in calculated_value(page_html, "discharge_date")
            assert "17:26" in calculated_value(page_html, "discharge_time")
        elif page_key == "heavy-care":
            assert "要介護5（加算ページ照合）" in calculated_value(page_html, "care_level")
        elif page_key == "review":
            assert "見直し照合居室" in _review_text(page_html)




def test_admission_saves_transport_notes_and_checked_antigen_time_and_refuses_delete(client, monkeypatch, cleanup):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    assert first_page.status_code == 200
    assert 'name="antigen_test_time" data-time-select data-toggled-time disabled' in first_page.text
    for field in ("admission_transport", "discharge_transport"):
        assert f'name="{field}"' in first_page.text
    review_url, _review, wizard_id = _calendar_wizard_review(client, path, first_page, {
        "transport": {
            "admission_transport": "その他", "admission_transport_note": "施設車",
            "discharge_transport": "その他", "discharge_transport_note": "Fa(孫2名付添)",
            "antigen_test_time_enabled": "1", "antigen_test_time": "11:20",
        },
        "medication": {}, "notes": {}, "heavy-care": {}, "written": {"written_on": "2026-11-27"},
    })
    summary_id = _calendar_wizard_confirm(client, review_url, wizard_id)["summary_id"]
    cleanup.append(summary_id)
    values = store.get(summary_id)["field_values"]
    assert (values["admission_transport"], values["discharge_transport"], values["antigen_test_time"]) == (
        "その他", "その他", "11:20",
    )
    assert (values["admission_transport_note"], values["discharge_transport_note"]) == (
        "施設車", "Fa(孫2名付添)",
    )

    reopened = client.get(path)
    assert reopened.status_code == 200
    edit_id = _wizard_session_id(reopened)
    change = client.post(path, data={"_wizard_id": edit_id, "_wizard_action": "change:transport",
                                     "_external_summary_id": str(summary_id)})
    assert change.status_code == 200
    transport_url = change.json()["next_url"]
    transport_page = client.get(transport_url)
    assert 'name="antigen_test_time_enabled" value="1" checked' in transport_page.text
    assert 'value="施設車"' in transport_page.text
    assert 'value="Fa(孫2名付添)"' in transport_page.text
    denied = client.post(f"/calendars/admissions/documents/{summary_id}/delete")
    assert denied.status_code == 403
    assert "i-MEDIC" in denied.json()["detail"]
    assert store.get(summary_id) is not None

    review_url, _review = _calendar_wizard_advance(
        client, transport_url, edit_id, summary_id=summary_id,
        admission_transport="その他", admission_transport_note="施設車",
        discharge_transport="その他", discharge_transport_note="Fa(孫2名付添)",
    )
    _calendar_wizard_confirm(client, review_url, edit_id, summary_id=summary_id)
    assert store.get(summary_id)["field_values"]["antigen_test_time"] is None


def test_admission_transport_does_not_save_departure_date_without_a_selected_time(client, monkeypatch, cleanup):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    wizard_id = _wizard_session_id(first_page)
    pickup_url, _pickup, _ = _calendar_wizard_page(client, path, first_page, "pickup", {
        "transport": {"admission_transport": "公用車", "discharge_transport": "公用車"},
    })

    missing_date = _wizard_submit(client, pickup_url, wizard_id, pickup_departure_time="23:40")
    assert missing_date.status_code == 422
    assert store.by_external_key("admission", ptid, record_id) is None

    dropoff_url, _dropoff = _calendar_wizard_advance(
        client, pickup_url, wizard_id, pickup_departure_date="2026-11-30",
    )
    review_url, review, _, _ = _calendar_wizard_trace(
        client, dropoff_url, client.get(dropoff_url), {
            "dropoff": {"dropoff_departure_date": "2026-12-07"},
        },
    )
    assert 'data-wizard-review' in review.text
    summary_id = _calendar_wizard_confirm(client, review_url, wizard_id)["summary_id"]
    cleanup.append(summary_id)
    values = store.get(summary_id)["field_values"]
    assert values["pickup_departure_date"] is None
    assert values["pickup_departure_time"] is None
    assert values["dropoff_departure_date"] is None
    assert values["dropoff_departure_time"] is None


def test_admission_transport_reopens_legacy_values_and_uses_saved_address(client, monkeypatch, cleanup):
    ptid = 80999992
    record_id = "legacy-transport-116"
    summary_id = store.create(
        "admission", ptid,
        {"written_on": "2026-11-27", "admission_transport": "ケアピリカ車", "discharge_transport": "公用車"},
        {"basic": {"address": "架空住所3-4"}},
        external_record_id=record_id,
    )
    cleanup.append(summary_id)
    monkeypatch.setattr(
        db, "imedic_query",
        lambda sql_file, **_: (
            [{"is_cancelled": False, "ptid": ptid, "record_id": str(record_id)}]
            if sql_file == "admission_record.sql"
            else [{"key_ptid": ptid, "key_as_of_date": None, "pt_name": "架空利用者",
                   "resident_number": "80999992", "address": "架空住所3-4"}]
            if sql_file == "summary_basic_batch.sql"
            else []
        ),
    )
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"

    review = client.get(path)
    assert review.status_code == 200
    wizard_id = _wizard_session_id(review)
    changed = client.post(path, data={"_wizard_id": wizard_id, "_wizard_action": "change:transport",
                                     "_external_summary_id": str(summary_id)})
    assert changed.status_code == 200
    transport_page = client.get(changed.json()["next_url"])
    method = re.search(r'<select[^>]*name="admission_transport"[^>]*>.*?</select>', transport_page.text, re.S).group()
    note = re.search(r'<input[^>]*name="admission_transport_note"[^>]*>', transport_page.text).group()
    assert re.search(r'<option value="その他" selected>', method)
    assert 'value="ケアピリカ車"' in note

    second_review = client.get(path)
    second_id = _wizard_session_id(second_review)
    dropoff_change = client.post(path, data={"_wizard_id": second_id, "_wizard_action": "change:dropoff",
                                             "_external_summary_id": str(summary_id)})
    assert dropoff_change.status_code == 200
    dropoff_page = client.get(dropoff_change.json()["next_url"])
    assert 'data-wizard-page="dropoff"' in dropoff_page.text
    copies = [json.loads(html.unescape(raw)) for raw in re.findall(r'data-copy-values="([^"]*)"', dropoff_page.text)]
    assert {"dropoff_destination": "架空住所3-4"} in copies


def test_admission_rejects_heavy_care_values_for_ss_below_care_level_four(client, monkeypatch):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(
        monkeypatch, care_level_code="23", admission_category="S",
    )
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    first_page = client.get(path)
    heavy_url, heavy_page, wizard_id = _calendar_wizard_page(
        client, path, first_page, "heavy-care", {},
    )
    assert 'id="f_ventilator" name="ventilator" value="1" disabled' in heavy_page.text
    rejected = _wizard_submit(client, heavy_url, wizard_id, ventilator="1")
    assert rejected.status_code == 422
    assert store.by_external_key("admission", ptid, record_id) is None


def test_admission_bbs_message_long_stay_formats_all_variants():
    new_with_antigen = build_bbs_message({
        "admission_category": "新",
        "resident_id": 80999991,
        "resident_name": "架空 太郎",
        "room_name": "",
        "admission_date": "2026-12-01",
        "admission_time": "09:30",
        "antigen_test_time": "09:05",
        "arrival_time": "09:10",
        "admission_transport": "公用車",
        "medication": "持参薬1週間分",
        "before_status": "医療機関（協力）",
        "notes": "午前入所",
    })
    assert new_with_antigen == "\n".join([
        "[入所連絡] 新規入所",
        "[I D] 80999991",
        "[氏名] 架空 太郎",
        "[居室] 未定",
        "[入所] 12月1日(火) 9:30(抗原検査:9:05)",
        "[送迎] 公用車",
        "[持参薬]持参薬1週間分",
        "[現状況] 医療機関（協力）",
        "[備考] 午前入所",
    ])

    reuse_with_arrival = build_bbs_message({
        "admission_category": "再",
        "resident_id": 80999992,
        "resident_name": "架空 花子",
        "room_name": "302-1",
        "admission_date": "2026-12-02",
        "admission_time": "14:00",
        "antigen_test_time": "",
        "arrival_time": "13:40",
        "admission_transport": "その他",
        "admission_transport_note": "介護タクシー",
        "medication": "",
        "before_status": "居宅",
        "notes": "",
    })
    assert reuse_with_arrival == "\n".join([
        "[入所連絡] 再利用",
        "[I D] 80999992",
        "[氏名] 架空 花子",
        "[居室] 302-1",
        "[入所] 12月2日(水) 14:00(到着:13:40)",
        "[送迎] 介護タクシー",
        "[持参薬]",
        "[現状況] 居宅",
        "[備考] ",
    ])


def test_admission_bbs_message_short_stay_formats_all_variants():
    same_transport_no_addition = build_bbs_message({
        "admission_category": "S",
        "resident_id": 80999993,
        "resident_name": "架空 次郎",
        "room_name": "",
        "admission_date": "2026-12-01",
        "admission_time": "09:30",
        "arrival_time": "09:10",
        "discharge_date": "2026-12-05",
        "discharge_time": "15:00",
        "admission_transport": "家族",
        "discharge_transport": "家族",
        "medication": "SSでも無視される",
        "before_status": "居宅",
        "notes": "短期利用",
    })
    assert same_transport_no_addition == "\n".join([
        "[入所連絡] SS",
        "[I D] 80999993",
        "[氏名] 架空 次郎",
        "[居室] ",
        "[入所] 12月1日(火) 9:30（到着:9:10）",
        "[退所] 12月5日(土) 15:00",
        "[送迎] 家族（入退所時）",
        "[現状況] 居宅",
        "[備考] 短期利用",
    ])

    diff_transport_with_additions = build_bbs_message({
        "admission_category": "S",
        "resident_id": 80999994,
        "resident_name": "架空 三郎",
        "room_name": "4-12",
        "admission_date": "2026-12-03",
        "admission_time": "10:15",
        "arrival_time": "09:55",
        "discharge_date": "2026-12-07",
        "discharge_time": "10:00",
        "admission_transport": "公用車",
        "discharge_transport": "その他",
        "discharge_transport_note": "Fa(孫2名付添)",
        "before_status": "医療機関（その他）",
        "sputum_suction": True,
        "ventilator": False,
        "stoma_care": True,
        "notes": "加算あり",
    })
    assert diff_transport_with_additions == "\n".join([
        "[入所連絡] SS",
        "[I D] 80999994",
        "[氏名] 架空 三郎",
        "[居室] 4-12",
        "[入所] 12月3日(木) 10:15（到着:9:55）",
        "[退所] 12月7日(月) 10:00",
        "[送迎] 公用車（入所時）, Fa(孫2名付添)（退所時）",
        "[現状況] 医療機関（その他）",
        "[重度療養管理加算] あり",
        "[加算根拠] 常時喀痰吸引 ストーマ処置",
        "[備考] 加算あり",
    ])


def test_admission_dialog_displays_bbs_message_from_saved_values_only(client, monkeypatch, cleanup):
    ptid, record_id, _, record, _ = _mock_admission_import_queries(
        monkeypatch, admission_category="新",
    )
    record["admission_time"] = "09:30"
    record["room_name"] = ""
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"

    first_page = client.get(path)
    assert first_page.status_code == 200
    assert "data-copy-panel" not in first_page.text
    assert "data-external-guidance=" not in first_page.text
    review_url, _review, wizard_id = _calendar_wizard_review(client, path, first_page, {
        "transport": {"admission_transport": "家族", "arrival_time": "09:10"},
        "medication": {"medication": "保存済みの薬"},
        "notes": {"notes": "保存済みの備考"},
        "written": {"written_on": "2026-11-27"},
    })
    summary_id = _calendar_wizard_confirm(client, review_url, wizard_id)["summary_id"]
    cleanup.append(summary_id)

    reopened = client.get(path)
    assert reopened.status_code == 200
    match = re.search(r'<textarea([^>]*)data-copy-text([^>]*)>(.*?)</textarea>', reopened.text, re.S)
    assert match is not None
    attrs = match.group(1) + match.group(2)
    assert 'data-copy-byte-limit="400"' in attrs
    assert "disabled" not in attrs
    assert "readonly" not in attrs
    assert "data-copy-bytes" in reopened.text
    saved_copy = html.unescape(match.group(3))
    for value in ("721", "保存済みの薬", "医療機関（協力）", "保存済みの備考"):
        assert value in saved_copy
    assert re.search(r'<button[^>]*data-copy-trigger(?![^>]*disabled)[^>]*>', reopened.text)
    assert "data-external-guidance=" in reopened.text

    wizard_id = _wizard_session_id(reopened)
    edited_note = "確定前だけの変更備考"
    changed = client.post(path, data={"_wizard_id": wizard_id, "_wizard_action": "change:notes",
                                     "_external_summary_id": str(summary_id)})
    assert changed.status_code == 200
    editing_page = client.get(changed.json()["next_url"])
    assert 'data-wizard-page="notes"' in editing_page.text
    assert "data-copy-panel" not in editing_page.text
    assert "data-external-guidance=" not in editing_page.text
    review_url, review_page = _calendar_wizard_advance(
        client, changed.json()["next_url"], wizard_id, summary_id=summary_id,
        notes=edited_note,
    )
    assert 'data-wizard-review' in review_page.text
    assert "data-external-guidance=" in review_page.text
    saved_copy = re.search(r'<textarea[^>]*data-copy-text[^>]*>(.*?)</textarea>', review_page.text, re.S)
    assert saved_copy is not None
    preconfirmation_copy = html.unescape(saved_copy.group(1))
    for value in ("保存済みの薬", "医療機関（協力）", "保存済みの備考"):
        assert value in preconfirmation_copy
    assert edited_note not in preconfirmation_copy
    assert store.get(summary_id)["field_values"]["notes"] == "保存済みの備考"
    _calendar_wizard_confirm(client, review_url, wizard_id, summary_id=summary_id)
    assert store.get(summary_id)["field_values"]["notes"] == edited_note


def test_resident_list_preselects_the_operators_floor(client, monkeypatch):
    """利用者を選ぶ画面の初期選択は、その端末で最後に操作した職員の初期表示フロア。分からなければ「すべて」。"""
    monkeypatch.setenv("DEV_CLIENT_IP", "203.0.113.250")          # 操作ログに無い端末 → 「すべて」
    page = client.get("/residents/").text
    assert _checked_floor(page) == ""

    with db.imedic_cursor() as cur:   # 初期表示フロアが登録されている職員の、最新の操作行
        cur.execute("""
            SELECT l.ip_addr, b.sub_str6 FROM sytbl_log l
            JOIN ktbl_user_sub b ON b.userid = l.user_id AND coalesce(b.sub_kbn6, '') <> ''
            WHERE coalesce(l.user_name, '') <> ''
              AND l.log_datetime = (SELECT max(x.log_datetime) FROM sytbl_log x WHERE x.ip_addr = l.ip_addr AND coalesce(x.user_id, '') <> '')
            ORDER BY l.log_datetime DESC LIMIT 1""")
        row = cur.fetchone()
    monkeypatch.setenv("DEV_CLIENT_IP", row["ip_addr"])
    monkeypatch.setenv("OPERATOR_MAX_AGE_HOURS", str(24 * 365 * 5))
    page = client.get("/residents/").text
    assert _checked_floor(page) == row["sub_str6"]


# ---------------------------------------------------------------------------
# 利用者選択と、帳票ごとのURL
# ---------------------------------------------------------------------------
def test_resident_list_links_everyone_and_hides_discharged_until_searched(client, monkeypatch):
    monkeypatch.setenv("DEV_CLIENT_IP", "203.0.113.250")          # 操作ログに無い端末 → フロアは「すべて」
    page = client.get("/residents/")
    assert page.status_code == 200
    rows = {row["data-row-link"]: row for row in _soup(page.text).select("tr[data-row-link]")}
    people = {f"/residents/{person['ptid']}": person for person in importer.fetch_resident_directory()}
    assert rows.keys() == people.keys()                           # 退所済みの方も、打って探せるように含む
    for url, person in people.items():
        assert rows[url]["data-id"] == (person["resident_number"] or "")
        assert rows[url].has_attr("hidden") == (not person["in_residence"])


def test_service_weekday_query_reads_distinct_residents_and_excludes_other_schedules(monkeypatch):
    monday = dt.date(2031, 5, 5) - dt.timedelta(days=dt.date(2031, 5, 5).isoweekday() - 1)
    next_monday = monday + dt.timedelta(days=7)
    with db.app_cursor() as cur:
        cur.execute("CREATE TEMP TABLE ktbl_riyorireki (jigyosyo_no varchar, syurui_cd varchar) ON COMMIT DROP")
        cur.execute("CREATE TEMP TABLE ktbl_riyo_head (ptid numeric, service_day date, syurui_cd varchar, del_flg integer, do_jigyosyo_no varchar, service_cd varchar) ON COMMIT DROP")
        cur.execute("INSERT INTO ktbl_riyorireki VALUES ('LOCAL', '52')")
        cur.executemany(
            "INSERT INTO ktbl_riyo_head VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (7001, monday, "16", 0, "LOCAL", "662121"),
                (7001, next_monday, "16", 0, "LOCAL", "662121"),
                (7001, monday + dt.timedelta(days=1), "66", 0, "LOCAL", "662121"),
                (7002, monday + dt.timedelta(days=1), "16", 0, "LOCAL", "662121"),
                (7003, monday, "16", 1, "LOCAL", "662121"),
                (7004, monday, "16", 0, "OTHER", "662121"),
                (7006, monday, "14", 0, "LOCAL", "662121"),
                (7006, monday + dt.timedelta(days=5), "64", 0, "LOCAL", "662121"),
                (7010, monday, "14", 0, "OTHER", "662121"),
                # 日割りの行は通わない日にも並ぶ。7011 は日割りだけ、7002 は通う日の行もある
                *((7011, monday + dt.timedelta(days=i), "66", 0, "LOCAL", "662122") for i in range(7)),
                (7002, monday, "66", 0, "LOCAL", "662112"),
                (7008, monday - dt.timedelta(days=7), "16", 0, "LOCAL", "662121"),
                (7009, monday + dt.timedelta(days=28), "16", 0, "LOCAL", "662121"),
            ],
        )

        from contextlib import contextmanager

        @contextmanager
        def temp_cursor():
            yield cur

        monkeypatch.setattr(db, "imedic_cursor", temp_cursor)
        month = dt.date(2031, 5, 1)
        daycare = importer.fetch_service_weekdays(month, importer.DAYCARE_SERVICE_CODES)
        visit = importer.fetch_service_weekdays(month, importer.HOME_VISIT_SERVICE_CODES)

    assert daycare == {(7001, 1), (7001, 2), (7002, 2), (7002, None), (7011, None)}
    assert visit == {(7006, 1), (7006, 6)}


def test_resident_list_renders_weekday_members_and_counts_with_discharge_room_hidden(client, monkeypatch):
    people = [
        {"ptid": 8101, "resident_number": "101", "name": "在所利用者", "kana": "ｻﾞｲｼｮ", "age": 80,
         "sex": "女", "in_residence": True, "ward_name": "A病棟", "room": "101", "bed": "1",
         "admission_date": "2026-08-01", "discharge_date": None},
        {"ptid": 8102, "resident_number": "102", "name": "退所利用者", "kana": "ﾀｲｼｮ", "age": 81,
         "sex": "男", "in_residence": False, "ward_name": "A病棟", "room": None, "bed": None,
         "admission_date": None, "discharge_date": "2026-07-31"},
        {"ptid": 8103, "resident_number": "103", "name": "別曜日利用者", "kana": "ﾍﾞﾂ", "age": 82,
         "sex": "女", "in_residence": True, "ward_name": "B病棟", "room": "202", "bed": "1",
         "admission_date": "2026-08-01", "discharge_date": None},
    ]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    schedules = {
        importer.DAYCARE_SERVICE_CODES: {(8101, 1), (8102, 1), (8101, 2), (8103, None)},
        importer.HOME_VISIT_SERVICE_CODES: {(8103, 1)},
    }
    monkeypatch.setattr(importer, "fetch_service_weekdays", lambda _month, codes: schedules[codes])
    monkeypatch.setattr(importer, "current_operator", lambda *_args, **_kwargs: None)
    monkeypatch.setenv("DEV_CLIENT_IP", "203.0.113.250")

    page = _soup(client.get("/residents/?ward=daycare-1").text)
    selected = page.select_one('input[name="ward"][value="daycare-1"]')
    assert selected is not None and selected.has_attr("checked")
    choices = {radio["value"]: radio for radio in page.select('input[name="ward"]')}
    assert choices["daycare-1"].parent.select_one(".pill__count").get_text(strip=True) == "2"
    assert choices["daycare-2"].parent.select_one(".pill__count").get_text(strip=True) == "1"
    displayed = [row for row in page.select("tr[data-row-link]") if not row.has_attr("hidden")]
    assert [row["data-row-link"] for row in displayed] == ["/residents/8101", "/residents/8102"]
    discharged = displayed[1]
    assert "is-muted" not in discharged.get("class", [])
    assert discharged.select_one("[data-away]").has_attr("hidden")

    def displayed_links(ward):
        rows = _soup(client.get(f"/residents/?ward={ward}").text).select("tr[data-row-link]")
        return [row["data-row-link"] for row in rows if not row.has_attr("hidden")]

    assert displayed_links("visit-1") == ["/residents/8103"]
    assert displayed_links("daycare-2") == ["/residents/8101"]
    # 「すべて」は、どの曜日の人も、通う曜日が分からない人（8103）も含む
    assert displayed_links("daycare") == ["/residents/8101", "/residents/8102", "/residents/8103"]


def test_popup_pickers_show_last_written_date_for_their_form(client, ptid, cleanup):
    r = client.post(summary_url("kango", ptid), data={"written_on": "2026-10-03"}, follow_redirects=False)
    cleanup.append(int(re.search(r"/\d+/(\d+)(?:#saved)?$", r.headers["location"]).group(1)))
    disease = client.post(summary_url("specified_disease", ptid), data={"written_on": "2026-10-04"}, follow_redirects=False)
    cleanup.append(int(re.search(r"/\d+/(\d+)(?:#saved)?$", disease.headers["location"]).group(1)))

    def picked_row(html, form_slug):
        # 氏名のリンクと行のリンク先は、どちらもその利用者のその帳票の一覧
        row = _soup(html).select_one(f'[data-resident-choice] tr[data-ptid="{ptid}"]')
        assert row is not None, form_slug
        assert row["data-row-link"] == row.select_one("a")["href"] == f"/residents/{ptid}/{form_slug}"
        return row.select("td")[-1].get_text(strip=True)

    assert picked_row(client.get("/ns_summary/pick").text, "ns_summary") == "2026/10/3"
    assert picked_row(client.get("/cw_summary/pick").text, "cw_summary") != "2026/10/3"
    assert picked_row(client.get("/specified_disease/pick").text, "specified_disease") == "2026/10/4"
    assert picked_row(client.get("/ns_summary/pick").text, "ns_summary") != "2026/10/4"


def test_form_urls_are_separated_and_mismatches_go_to_the_resident_page(client, ptid, cleanup):
    assert client.get("/summaries/new", follow_redirects=False).status_code == 404   # 旧URLは廃止
    # 帳票ごとの利用者選択のページは無い（入口はダッシュボードのポップアップ）
    for url in ("/ns_summary/", "/cw_summary/", "/ns_summary"):
        assert client.get(url, follow_redirects=False).status_code == 404, url

    r = client.post(summary_url("kango", ptid), data={"written_on": "2026-11-16"}, follow_redirects=False)
    assert r.status_code == 303
    summary_id = int(re.search(rf"^/ns_summary/{ptid}/(\d+)(?:#saved)?$", r.headers["location"]).group(1))
    cleanup.append(summary_id)
    assert client.get(f"/ns_summary/{ptid}/{summary_id}").status_code == 200
    assert client.get(f"/ns_summary/{ptid}/{summary_id}/print").status_code == 200

    # 帳票や利用者が食い違うURL、存在しないサマリーは、その利用者のページへ送る
    for url in (f"/cw_summary/{ptid}/{summary_id}", f"/cw_summary/{ptid}/{summary_id}/print",
                f"/ns_summary/{ptid + 1}/{summary_id}", f"/ns_summary/{ptid}/999999999"):
        r = client.get(url, follow_redirects=False)
        assert r.status_code == 303, url
        assert r.headers["location"] == "/residents/" + url.split("/")[2]
    r = client.post(f"/cw_summary/{ptid}/{summary_id}", data={"writer": "x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/residents/{ptid}"

    # 利用者のページから、新しいURLへ進める
    page = client.get(f"/residents/{ptid}").text
    assert f'href="/ns_summary/{ptid}/{summary_id}/print"' in page

    disease = client.post(summary_url("specified_disease", ptid), data={"written_on": "2026-11-16"}, follow_redirects=False)
    assert disease.status_code == 303
    disease_id = int(re.search(rf"^/specified_disease/{ptid}/(\d+)(?:#saved)?$", disease.headers["location"]).group(1))
    cleanup.append(disease_id)
    assert client.get(f"/specified_disease/{ptid}/{disease_id}").status_code == 200
    assert client.get(f"/specified_disease/{ptid}/{disease_id}/print").status_code == 200
    mismatch = client.get(f"/ns_summary/{ptid}/{disease_id}", follow_redirects=False)
    assert mismatch.status_code == 303 and mismatch.headers["location"] == f"/residents/{ptid}"
    page = client.get(f"/residents/{ptid}").text
    assert f'href="/specified_disease/{ptid}/{disease_id}/print"' in page


def _crumb_links(page: str) -> list[str]:
    return [link["href"] for link in _soup(page).select('nav[aria-label="現在の場所"] a[href]')]


def _main_link_targets(page: str) -> list[str]:
    return [link["href"] for link in _soup(page).select("main a[href]") if link["href"]]


def _current_crumb(page: str) -> str:
    crumb = _soup(page).select_one('nav[aria-label="現在の場所"] [aria-current="page"]')
    assert crumb is not None
    return crumb.get_text().strip()


def test_form_records_page_lists_only_that_form_and_offers_new(client, ptid, cleanup):
    """利用者ごとの帳票の一覧には、その帳票の記録だけが並び、新規作成と各記録の操作がある。"""
    kango = client.post(summary_url("kango", ptid), data={"written_on": "2026-11-16"}, follow_redirects=False)
    kango_id = int(re.search(r"/(\d+)(?:#saved)?$", kango.headers["location"]).group(1))
    cleanup.append(kango_id)
    kaigo = client.post(summary_url("kaigo", ptid), data={"written_on": "2026-11-17"}, follow_redirects=False)
    kaigo_id = int(re.search(r"/(\d+)(?:#saved)?$", kaigo.headers["location"]).group(1))
    cleanup.append(kaigo_id)

    r = client.get(f"/residents/{ptid}/ns_summary")
    assert r.status_code == 200
    page = r.text
    for href in (summary_url("kango", ptid, kango_id, "print"), summary_url("kango", ptid, kango_id),
                 f"{summary_url('kango', ptid)}?base={kango_id}", summary_url("kango", ptid)):
        assert f'href="{href}"' in page, href
    assert summary_url("kaigo", ptid, kaigo_id) not in page              # 別の帳票の記録は出さない
    assert f"/residents/{ptid}" in _crumb_links(page)
    assert _current_crumb(page) == FORM_DEFINITIONS["kango"].title


def test_form_records_page_without_records_shows_new(client, ptid):
    """記録が無い利用者でも一覧を出し、表の代わりに記録が無いことと、新規作成を示す。"""
    r = client.get(f"/residents/{ptid}/cw_summary")
    assert r.status_code == 200
    main_part = r.text.split("<main", 1)[1]
    assert "<table" not in main_part
    assert summary_url("kaigo", ptid) in _main_link_targets(r.text)   # 新規作成への道がある


def _save_admission_from_calendar(client, ptid, record_id):
    """入所連絡票の記録を、カレンダーのポップアップから保存する（作るのはカレンダーからだけ）。"""
    path = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    review_url, _review, wizard_id = _calendar_wizard_review(client, path, client.get(path), {
        "transport": {"admission_transport": "公用車", "discharge_transport": "公用車"},
        "pickup": {"pickup_notes": "試験の迎え備考"},
        "dropoff": {"dropoff_notes": "試験の送り備考"},
        "medication": {"medication": "試験の持参薬"},
        "notes": {"notes": "試験の連絡事項"}, "heavy-care": {},
        "written": {"written_on": "2026-11-27", "writer": "試験の記載者"},
    })
    return _calendar_wizard_confirm(client, review_url, wizard_id)["summary_id"]


def _copy_text(page: str) -> str | None:
    panel = _soup(page).select_one('[data-ui="copy_panel"] textarea')
    return control_value(panel) if panel else None


def _full_page_wizard_post(client, url, page, action, **answers):
    """全画面のウィザードで1つ操作する。全画面では 303 で次の画面へ移る。"""
    response = client.post(url, data={"_wizard_id": _wizard_session_id(page), "_wizard_action": action, **answers},
                           follow_redirects=False)
    assert response.status_code == 303, response.text
    return response.headers["location"]


def test_form_records_page_for_calendar_forms_has_no_create_actions(client, ptid, monkeypatch, cleanup):
    """カレンダーからだけ作る帳票の一覧は開けるが、作る操作は出さない。記録の表示・印刷・修正は出す。"""
    admission_ptid, record_id, basic, _, query = _mock_admission_import_queries(monkeypatch)
    # 一覧のページは利用者の基本情報（summary_basic.sql）も読むので、同じ架空の利用者を返す。
    monkeypatch.setattr(db, "imedic_query", lambda sql_file, **params: (
        [basic] if sql_file == "summary_basic.sql" else query(sql_file, **params)))
    summary_id = _save_admission_from_calendar(client, admission_ptid, record_id)
    cleanup.append(summary_id)

    r = client.get(f"/residents/{admission_ptid}/admission")
    assert r.status_code == 200
    targets = _main_link_targets(r.text)
    assert summary_url("admission", admission_ptid, summary_id, "print") in targets
    assert summary_url("admission", admission_ptid, summary_id) in targets
    assert summary_url("admission", admission_ptid) not in targets           # 新規作成が無い
    assert not any("?base=" in href for href in targets)                     # これを元に新規作成が無い

    printed = client.get(summary_url("admission", admission_ptid, summary_id, "print")).text
    assert f"/residents/{admission_ptid}/admission" in _crumb_links(printed)
    assert f"/residents/{admission_ptid}/admission" in _main_link_targets(printed)


def test_waiting_list_records_page_has_no_create_actions(client, ptid):
    r = client.get(f"/residents/{ptid}/waiting_list")
    assert r.status_code == 200
    assert f"/waiting_list/{ptid}" not in _main_link_targets(r.text)


def test_form_records_page_for_unknown_resident_is_not_found(client):
    assert client.get("/residents/999999999/ns_summary").status_code == 404


def test_admission_record_can_be_reviewed_and_saved_full_page(client, monkeypatch, cleanup):
    """入所連絡票の保存済みの記録は、全画面でも確認から開いて直し、保存すると印刷へ移る。"""
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    summary_id = _save_admission_from_calendar(client, ptid, record_id)
    cleanup.append(summary_id)
    edit_url = summary_url("admission", ptid, summary_id)

    records_url = f"/residents/{ptid}/admission"
    page = client.get(edit_url)
    assert page.status_code == 200
    assert records_url in _crumb_links(page.text)
    assert 'value="change:notes"' in page.text
    assert "data-calendar-delete" not in page.text

    next_url = _full_page_wizard_post(client, edit_url, page, "change:notes")
    page = client.get(next_url)
    assert page.status_code == 200
    review_url = _full_page_wizard_post(client, next_url, page, "next", notes="全画面で直した連絡事項")
    review = client.get(review_url)
    assert "data-wizard-review" in review.text
    location = _full_page_wizard_post(client, review_url, review, "confirm")
    assert location.split("#", 1)[0] == summary_url("admission", ptid, summary_id)
    assert store.get(summary_id)["field_values"]["notes"] == "全画面で直した連絡事項"


def test_admission_review_shows_actions_in_the_header_and_answers_in_their_own_section(
        client, monkeypatch, cleanup):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    cleanup.append(_save_admission_from_calendar(client, ptid, record_id))

    page = client.get(f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1")

    soup = _soup(page.text)
    header = soup.select_one("[data-form-header]")
    parts = [
        "title" if "page-title" in child.get("class", []) else
        "field" if child.has_attr("data-dialog-header") else
        "action" if child.has_attr("data-dialog-action") else child.name
        for child in header.find_all(recursive=False)
    ]
    assert [part for part, _ in groupby(parts)] == ["title", "field", "action"]
    assert header.select_one(".page-title small") is None
    # 帯には、取り込んだ利用者ID・氏名・区分・入所日が出る
    shown = {value.get_text(strip=True) for value in header.select("[data-dialog-header] [data-calculated]")}
    assert {"721", "架空利用者", "S", "2026-12-01"} <= shown
    assert _guidance_messages(page.text) == _admission_guidance_messages()
    assert not soup.select(".panel [data-dialog-action]")

    review_panel = soup.select_one("section.panel:has([data-wizard-review])")
    changes = soup.select('button[name="_wizard_action"][value^="change:"]')
    assert changes and all(review_panel in button.parents for button in changes)
    panels = soup.select("section.panel")
    assert panels.index(soup.select_one("[data-copy-panel]")) < panels.index(review_panel)
    # 入所日は「予定」の入力ページの答えでもあるので、帯にだけ出る利用者IDと氏名で確かめる
    answers = {value.get_text(strip=True) for value in review_panel.select(".calculated-value")}
    assert answers and not answers & {"721", "架空利用者"}
    assert not soup.select("[data-dialog-close]")
    assert not soup.select(".form-actions a")


def test_full_page_admission_is_built_like_the_dialog(client, monkeypatch, cleanup):
    ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    summary_id = _save_admission_from_calendar(client, ptid, record_id)
    cleanup.append(summary_id)

    dialog = client.get(f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1")
    full = client.get(summary_url("admission", ptid, summary_id))

    screen = _record_screen(full.text)
    assert screen == _record_screen(dialog.text)
    assert screen["guidance"] == _admission_guidance_messages()
    assert summary_url("admission", ptid, summary_id, "print") in [action[2] for action in screen["actions"]]
    assert not _soup(full.text).select(".form-actions a")
    assert f"/residents/{ptid}/admission" in _crumb_links(full.text)


def test_popups_and_wizard_pages_have_no_button_that_closes_from_the_bottom(client, monkeypatch, ptid):
    visit = client.get(f"/calendars/visits/new/{ptid}?calendar_dialog=1&on=2026-12-10")
    waiting = client.get(f"/calendars/admissions/new/{ptid}?calendar_dialog=1")
    admission_ptid, record_id, _, _, _ = _mock_admission_import_queries(monkeypatch)
    entry = client.get(f"/calendars/admissions/records/{admission_ptid}/{record_id}?calendar_dialog=1")
    demo_entry = client.get("/styleguide/wizard?calendar_dialog=1")
    demo_review = client.get("/styleguide/wizard?calendar_dialog=1&source=saved")

    for page in (entry, visit, waiting, demo_entry, demo_review):
        assert page.status_code == 200, page.text
        assert _soup(page.text).select(".form-actions")
        assert not _soup(page.text).select("[data-dialog-close]")
    # 入力途中のページは、見出しの帯に今のまとまりの名前を出す
    assert _soup(entry.text).select_one('.form-actions button[value="next"]')
    assert _soup(entry.text).select_one("[data-form-header] .page-title small").get_text(strip=True)
    assert _soup(demo_review.text).select('section.panel [data-wizard-review] button[value^="change:"]')


@pytest.mark.parametrize("form_key, data", [
    ("visit", {"visit_date": "2026-12-10"}),
    ("waiting_list", {"notes": "試験の備考"}),
])
def test_full_page_shows_the_resident_fields_in_the_header(client, ptid, cleanup, form_key, data):
    saved = client.post(f"{summary_url(form_key, ptid)}?calendar_dialog=1", data=data)
    assert saved.status_code == 200, saved.text
    summary_id = saved.json()["summary_id"]
    cleanup.append(summary_id)

    page = client.get(summary_url(form_key, ptid, summary_id))

    assert page.status_code == 200
    soup = _soup(page.text)
    shown = soup.select_one('[data-form-header] [data-dialog-header] [data-calculated="resident_id"]')
    assert shown.get_text(strip=True) == importer.fetch_basic(ptid)["resident_number"]
    assert not soup.select('form [data-calculated="resident_id"]')


def test_full_page_admission_matches_the_dialog_for_a_cancelled_schedule(client, monkeypatch, cleanup):
    """取り消された予定の記録は、全画面でもカレンダーのポップアップと同じ状態で開き、同じ連絡文になる。
    保存した後は、印刷できない（409）ので修正の画面へ移る。"""
    ptid, record_id, _, record, _ = _mock_admission_import_queries(monkeypatch)
    summary_id = _save_admission_from_calendar(client, ptid, record_id)
    cleanup.append(summary_id)
    edit_url = summary_url("admission", ptid, summary_id)
    dialog_url = f"/calendars/admissions/records/{ptid}/{record_id}?calendar_dialog=1"
    before = _copy_text(client.get(edit_url).text)
    assert before

    record["is_cancelled"] = True
    page = client.get(edit_url)
    dialog = client.get(dialog_url)
    assert _guidance_messages(page.text) == _guidance_messages(dialog.text) == []
    # 取消の理由の段の出し分けと、連絡文の有無がポップアップと同じ
    assert ('value="change:cancellation"' in page.text) == ('value="change:cancellation"' in dialog.text) is True
    assert _copy_text(page.text) == _copy_text(dialog.text)

    next_url = _full_page_wizard_post(client, edit_url, page, "change:cancellation")
    page = client.get(next_url)
    review_url = _full_page_wizard_post(client, next_url, page, "next", cancel_reason="試験の理由")
    review = client.get(review_url)
    location = _full_page_wizard_post(client, review_url, review, "confirm")
    assert location.split("#", 1)[0] == edit_url                                              # 印刷ではなく修正の画面へ

    full_text = _copy_text(client.get(edit_url).text)
    assert full_text and full_text == _copy_text(client.get(dialog_url).text)
    assert full_text != before                                               # 取消を反映した連絡文


def test_form_screens_point_back_to_the_form_records(client, ptid, cleanup):
    """帳票の入力・印刷は、どこから入っても、パンくずと「戻る」がその利用者のその帳票の一覧を指す。"""
    r = client.post(summary_url("kango", ptid), data={"written_on": "2026-11-16"}, follow_redirects=False)
    summary_id = int(re.search(r"/(\d+)(?:#saved)?$", r.headers["location"]).group(1))
    cleanup.append(summary_id)
    records = f"/residents/{ptid}/ns_summary"

    new = client.get(summary_url("kango", ptid) + "?blank=1").text
    edit = client.get(summary_url("kango", ptid, summary_id)).text
    printed = client.get(summary_url("kango", ptid, summary_id, "print")).text
    for page in (new, edit, printed):
        assert records in _crumb_links(page)
    assert not re.search(r"\d", _current_crumb(new))  # まだ記録が無いので、記載日を出さない
    # 最後の段は記載日。書式に依らず、年・月・日の数字がこの順に出ていることを確かめる。
    for page in (edit, printed):
        assert [int(n) for n in re.findall(r"\d+", _current_crumb(page))] == [2026, 11, 16]
    # 本文（パンくずは <main> の外）の戻るリンクが、その帳票の一覧を指す。文言や書き方には依らない。
    assert f"/residents/{ptid}/ns_summary" in _main_link_targets(new)
    assert f"/residents/{ptid}/ns_summary" in _main_link_targets(printed)


def test_resident_page_links_each_row_to_its_form_records(client, ptid, cleanup):
    r = client.post(summary_url("kango", ptid), data={"written_on": "2026-11-16"}, follow_redirects=False)
    cleanup.append(int(re.search(r"/(\d+)(?:#saved)?$", r.headers["location"]).group(1)))
    page = client.get(f"/residents/{ptid}").text
    assert f'href="/residents/{ptid}/ns_summary"' in page


def test_resident_page_buttons_open_each_form_records_page(client, ptid):
    """利用者のページの帳票ごとのボタンは、新規作成の画面ではなく、その利用者のその帳票の一覧へ移る。"""
    targets = _main_link_targets(client.get(f"/residents/{ptid}").text)
    shown = [form for form in FORM_DEFINITIONS.values()
             if form.show_in_resident and form.fetch_external_import is None]
    assert shown
    for form in shown:
        assert f"/residents/{ptid}/{form.slug}" in targets, form.slug
        assert summary_url(form.key, ptid) not in targets, form.slug


def test_calendar_crumbs_start_from_the_calendar_index(client):
    crumbs = _crumb_links(client.get("/calendars/visits").text)
    assert "/calendars/" in crumbs
    assert "/residents/" not in crumbs


@pytest.mark.parametrize(("data", "error_key", "text"), [
    # 慢性心不全の増悪: 投薬は算定対象外（投薬1の欄に出る）
    ({"disease_name": "慢性心不全の増悪", "drug_1": "バクトラミン配合錠", "oxygen_used": "1"},
     "drug_1", "投薬は算定対象外"),
    # 慢性心不全の増悪: 点滴・酸素が無い（ネブライザーは数えない）
    ({"disease_name": "慢性心不全の増悪", "nebulizer_used": "1", "nebulizer_times": "2"},
     "disease_name", "点滴（その他を含む）か酸素"),
    # 肺炎・尿路感染症: 尿・血液・その他検査が無い（処置その他は数えない）
    ({"disease_name": "肺炎", "other_procedure_used": "1"}, "urine_test", "検査"),
    ({"disease_name": "尿路感染症"}, "urine_test", "検査"),
    # 治療期間は連続7日まで（8日目から拒否）
    ({"disease_name": "帯状疱疹", "treatment_to": "2024-05-08"}, "treatment_to", "7日まで"),
])
def test_specified_disease_requirement_errors_block_saving_and_keep_the_input(
        client, ptid, cleanup, data, error_key, text):
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) FROM summary WHERE ptid = %s AND form_type = 'specified_disease'", (ptid,))
        before = cur.fetchone()["count"]

    payload = {"treatment_from": "2024-05-01", "treatment_to": "2024-05-03", **data}
    response = client.post(summary_url("specified_disease", ptid), data=payload, follow_redirects=False)

    assert response.status_code == 422
    assert f'href="#item-{error_key}"' in response.text and f'id="item-{error_key}"' in response.text
    assert text in response.text
    assert 'name="treatment_to" value="' + payload["treatment_to"] + '"' in response.text
    # 送った病名・投薬は、再表示でも選ばれたままになる（見出し付きの選択肢でも同じ）。
    for key in ("disease_name", "drug_1", "drug_2"):
        if key in data:
            assert f'name="{key}" value="{data[key]}" checked' in response.text, key
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) FROM summary WHERE ptid = %s AND form_type = 'specified_disease'", (ptid,))
        assert cur.fetchone()["count"] == before


@pytest.mark.parametrize("data", [
    # 慢性心不全の増悪: 点滴（その他を含む）か酸素のどれか
    {"disease_name": "慢性心不全の増悪", "oxygen_used": "1"},
    {"disease_name": "慢性心不全の増悪", "other_infusion_used": "1"},
    # 肺炎・尿路感染症: 尿・血液・その他検査のどれか
    {"disease_name": "肺炎", "blood_test": "1"},
    {"disease_name": "尿路感染症", "other_test": "1"},
    # 目安に無い薬剤は警告であって保存は止めない
    {"disease_name": "帯状疱疹", "drug_1": "フラジール内服錠２５０ｍｇ"},
    # 7日ちょうどは通る
    {"disease_name": "蜂窩織炎", "urine_test": "1", "treatment_to": "2024-05-07"},
])
def test_specified_disease_saves_when_the_requirement_is_met(client, ptid, cleanup, data):
    payload = {"treatment_from": "2024-05-01", "treatment_to": "2024-05-03", **data}
    response = client.post(summary_url("specified_disease", ptid), data=payload, follow_redirects=False)

    assert response.status_code == 303
    cleanup.append(int(re.search(r"/\d+/(\d+)(?:#saved)?$", response.headers["location"]).group(1)))


@pytest.mark.parametrize(("drug", "group"), [
    ("クラリスロマイシン錠２００ｍｇ", "抗菌薬（内服）"),
    ("フラジール内服錠２５０ｍｇ", "特定感染症治療薬（内服）"),
])
def test_specified_disease_print_shows_drug_name_without_group_heading(client, ptid, cleanup, drug, group):
    """印刷では、薬剤の分類見出しを出さずに薬剤名だけを出す。群ごとに1剤ずつ保存して確かめる。

    尿路感染症の目安に無いフラジールは警告のみで、保存は止まらない。
    """
    created = client.post(summary_url("specified_disease", ptid), data={
        "treatment_from": "2024-05-01",
        "treatment_to": "2024-05-03",
        "disease_name": "尿路感染症",
        "urine_test": "1",
        "drug_1": drug,
    }, follow_redirects=False)
    assert created.status_code == 303
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", created.headers["location"]).group(1))
    cleanup.append(summary_id)

    printed = client.get(summary_url("specified_disease", ptid, summary_id, "print"))

    assert printed.status_code == 200
    assert drug in printed.text and group not in printed.text


def _printed_specified_disease(client, ptid: int, cleanup: list[int], data: dict[str, str]):
    created = client.post(summary_url("specified_disease", ptid), data=data, follow_redirects=False)
    assert created.status_code == 303, created.text
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", created.headers["location"]).group(1))
    cleanup.append(summary_id)
    printed = client.get(summary_url("specified_disease", ptid, summary_id, "print"))
    assert printed.status_code == 200
    return _rendered_report(printed.text)


def test_specified_disease_print_shows_disease_callout_and_medication_pairs(client, ptid, cleanup):
    """病名の枠表示と、投薬1・2ラベルを出さずに薬剤名・期間・日数で出す振る舞いを確かめる。"""
    page = _printed_specified_disease(client, ptid, cleanup, {
        "disease_name": "帯状疱疹",
        "diagnosis_date": "2024-03-10",
        "treatment_from": "2024-03-10",
        "treatment_to": "2024-03-12",
        "drug_1": "バラシクロビル錠５００ｍｇ",
        "drug_1_delay": "1",
        "drug_2": "クラリスロマイシン錠２００ｍｇ",
        "drug_2_delay": "2",
    })

    assert page.callout == "帯状疱疹"
    assert ("disease_name", "帯状疱疹") in page.sections["診断・治療"]
    drugs = page.sections["治療内容"]
    assert ("drug_1", "バラシクロビル錠５００ｍｇ") in drugs
    assert ("drug_1_period_from", "2024/3/11") in drugs
    assert ("drug_1_period_to", "2024/3/13") in drugs
    assert ("drug_1_days", "3日分") in drugs
    assert ("drug_2", "クラリスロマイシン錠２００ｍｇ") in drugs
    assert ("drug_2_period_from", "2024/3/12") in drugs
    assert ("drug_2_period_to", "2024/3/14") in drugs
    assert "投薬1" not in page.html and "投薬2" not in page.html
    record = _soup(page.html).select_one('[data-print-id="medication-1"]')
    displayed = [item.get("data-print-id") for item in record.select(":scope > dl > div")
                 if not item.has_attr("data-print-hidden")]
    assert displayed.index("drug_1") < displayed.index("drug_1_period") < displayed.index("drug_1_days")


def test_specified_disease_print_renders_blood_multiline_other_notes_and_selected_urine(client, ptid, cleanup):
    """血液検査の改行表示、「その他」のラベル非表示、尿検査の選択項目のみの表示を確かめる。"""
    page = _printed_specified_disease(client, ptid, cleanup, {
        "disease_name": "肺炎",
        "treatment_from": "2024-03-10",
        "treatment_to": "2024-03-12",
        "urine_test": "1",
        "urine_blood": "＋",
        "urine_protein": "＋＋",
        "blood_test": "1",
        "blood_test_note": "WBC 12000\nCRP 5.2",
        "other_test": "1",
        "other_test_note": "胸部X線撮影",
        "other_infusion_used": "1",
        "other_infusion_note": "維持輸液 500ml",
        "other_procedure_used": "1",
        "other_procedure_note": "吸引処置",
    })

    tests = page.sections["治療内容"]
    assert ("urine_blood", "＋") in tests and ("urine_protein", "＋＋") in tests
    assert "urine_leukocyte" not in dict(tests)
    assert ("blood_test_note", "WBC 12000\nCRP 5.2") in tests
    assert ("other_test_note", "胸部X線撮影") in tests
    assert ("other_infusion_note", "維持輸液 500ml") in page.sections["治療内容"]
    assert ("other_procedure_note", "吸引処置") in page.sections["治療内容"]


def test_specified_disease_print_shows_blood_status_and_omits_empty_others(client, ptid, cleanup):
    """血液検査はチェックのみで記述が空なら「実施」を出し、その他検査・点滴・処置と未選択の尿検査は省略する。"""
    page = _printed_specified_disease(client, ptid, cleanup, {
        "treatment_from": "2024-03-10",
        "treatment_to": "2024-03-12",
        "urine_test": "1",
        "blood_test": "1",
        "other_test": "1",
        "other_infusion_used": "1",
        "other_procedure_used": "1",
    })

    assert page.callout == ""
    tests = dict(page.sections["治療内容"])
    assert tests.get("blood_test") == "実施"
    for key in ("urine_blood", "urine_leukocyte", "urine_protein", "other_test", "other_test_note"):
        assert key not in tests
    assert "other_infusion_used" not in dict(page.sections["治療内容"])
    assert "other_infusion_note" not in dict(page.sections["治療内容"])
    assert "other_procedure_used" not in dict(page.sections["治療内容"])
    assert "other_procedure_note" not in dict(page.sections["治療内容"])


def test_specified_disease_print_treats_amounts_left_blank_as_empty(client, ptid, cleanup):
    """実施だけを記録して量や回数を空にした記録は、その欄を出さず、実施の欄を出す。"""
    blank = (
        "lactec_d_amount", "lactec_amount", "ceftriaxone_amount", "unasyn_amount", "unasyn_times",
        "oxygen_flow", "nebulizer_times", "nebulizer_days", "nebulizer_saline",
        "nebulizer_bisolvon", "nebulizer_benetolin",
    )
    used = ("lactec_d_used", "lactec_used", "ceftriaxone_used", "unasyn_used", "oxygen_used", "nebulizer_used")
    page = _printed_specified_disease(client, ptid, cleanup, {
        "treatment_from": "2024-03-10",
        "treatment_to": "2024-03-12",
        **{key: "1" for key in used},
        **{key: "" for key in blank},
    })

    printed = {key for key, _ in page.sections["治療内容"]}
    assert not printed & set(blank)
    assert {"oxygen_used", "nebulizer_used"} <= printed


def test_specified_disease_print_splits_medication_and_infusion_periods_into_from_and_to_cells(client, ptid, cleanup):
    """投薬期間・点滴期間の開始日と終了日が同じ行内の別々の欄で印刷され、入力画面の期間表示は変わらないことを確かめる。"""
    created = client.post(summary_url("specified_disease", ptid), data={
        "disease_name": "帯状疱疹",
        "treatment_from": "2024-03-10",
        "treatment_to": "2024-03-12",
        "drug_1": "バラシクロビル錠５００ｍｇ",
        "drug_1_delay": "1",
        "drug_2": "クラリスロマイシン錠２００ｍｇ",
        "drug_2_delay": "2",
        "lactec_d_used": "1",
        "lactec_d_amount": "1",
        "lactec_d_delay": "1",
        "lactec_d_days": "2",
        "lactec_used": "1",
        "lactec_amount": "2",
        "lactec_delay": "0",
        "lactec_days": "0",
        "ceftriaxone_used": "1",
        "ceftriaxone_amount": "1",
        "ceftriaxone_delay": "1",
        "ceftriaxone_days": "3",
        "unasyn_used": "1",
        "unasyn_amount": "1.5",
        "unasyn_times": "2",
        "unasyn_delay": "2",
        "unasyn_days": "1",
    }, follow_redirects=False)
    assert created.status_code == 303, created.text
    summary_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", created.headers["location"]).group(1))
    cleanup.append(summary_id)

    printed = client.get(summary_url("specified_disease", ptid, summary_id, "print"))
    assert printed.status_code == 200
    soup = _soup(printed.text)

    expected_periods = {
        "drug_1_period": ("2024/3/11", "2024/3/13"),
        "drug_2_period": ("2024/3/12", "2024/3/14"),
        "lactec_d_period": ("2024/3/11", "2024/3/12"),
        "lactec_period": ("2024/3/10", "2024/3/12"),
        "ceftriaxone_period": ("2024/3/11", "2024/3/13"),
        "unasyn_period": ("2024/3/12", "2024/3/12"),
    }
    for prefix, (expected_from, expected_to) in expected_periods.items():
        from_cell = soup.select_one(f'[data-print-id="{prefix}_from"]')
        to_cell = soup.select_one(f'[data-print-id="{prefix}_to"]')
        assert from_cell is not None and to_cell is not None, prefix
        assert from_cell.find_parent(attrs={"data-print-id": prefix}) is to_cell.find_parent(attrs={"data-print-id": prefix})
        from_dt = from_cell.select_one("dt")
        to_dt = to_cell.select_one("dt")
        assert from_dt is not None and bool(from_dt.get_text(strip=True))
        assert to_dt is not None and bool(to_dt.get_text(strip=True))
        assert from_dt is not to_dt
        assert from_cell.select_one('[data-print-role="value"]').get_text(strip=True) == expected_from
        assert to_cell.select_one('[data-print-role="value"]').get_text(strip=True) == expected_to

    edit = client.get(summary_url("specified_disease", ptid, summary_id))
    assert edit.status_code == 200
    edit_soup = _soup(edit.text)
    assert edit_soup.select_one('[data-calculated="drug_1_period"]').get_text(strip=True) == "2024/3/11 ～ 2024/3/13"

    # 治療期間が未入力で期間を計算できないときは、開始日・終了日の欄を出さない。
    uncalculated = client.post(summary_url("specified_disease", ptid), data={
        "disease_name": "帯状疱疹",
        "drug_1": "バラシクロビル錠５００ｍｇ",
        "lactec_d_used": "1",
    }, follow_redirects=False)
    assert uncalculated.status_code == 303, uncalculated.text
    uncalculated_id = int(re.search(r"/\d+/(\d+)(?:#saved)?$", uncalculated.headers["location"]).group(1))
    cleanup.append(uncalculated_id)
    uncalculated_soup = _soup(client.get(summary_url("specified_disease", ptid, uncalculated_id, "print")).text)
    for key in ("drug_1_period_from", "drug_1_period_to", "lactec_d_period_from", "lactec_d_period_to"):
        assert uncalculated_soup.select_one(f'[data-print-id="{key}"]')["data-print-state"] == "empty"


# ---------------------------------------------------------------------------
# 看護サマリーの描画済み印刷画面（Issue #33）
# ---------------------------------------------------------------------------

class _RenderedReport(NamedTuple):
    html: str
    callout: str
    # 区分の見出し → 欄ごとの（項目のキー, 値）を印刷の順に並べたもの
    sections: dict[str, list[tuple[str, str]]]


def _rendered_report(html_text: str) -> _RenderedReport:
    page = _soup(html_text)

    def text_of(node) -> str:
        return node.get_text().strip() if node else ""

    sections = {}
    for section in page.select("section.report-section"):
        title = text_of(section.select_one("h2.section-heading"))
        cells = []
        for value in section.select('[data-print-role="value"]'):
            part = value.find_parent(attrs={"data-print-id": True})
            if part is None or part.get("data-print-state") == "empty":
                continue
            if part.find_parent(attrs={"data-print-hidden": "true"}) or part.get("data-print-hidden") == "true":
                continue
            items = value.select("li") if value.name == "ul" else [value]
            unit = value.find_next_sibling(attrs={"data-print-role": "unit"})
            cells.extend((part["data-print-id"], text_of(item) + text_of(unit)) for item in items)
        sections[title] = cells
    return _RenderedReport(html_text, text_of(page.select_one('div[data-ui="report_callout"]')), sections)

def _printed_nursing(client, ptid: int, cleanup: list[int], fields: list[tuple[str, str]]):
    data = {}
    for key, value in fields:
        if key not in data:
            data[key] = value
        elif isinstance(data[key], list):
            data[key].append(value)
        else:
            data[key] = [data[key], value]
    response = client.post(summary_url("kango", ptid), data=data, follow_redirects=False)
    assert response.status_code == 303, response.text
    match = re.search(r"/(\d+)/(\d+)(?:#saved)?$", response.headers["location"])
    assert match
    cleanup.append(int(match.group(2)))
    printed = client.get(response.headers["location"].split("#", 1)[0] + "/print")
    assert printed.status_code == 200
    return _rendered_report(printed.text)


def test_nursing_print_shows_recorded_values_in_their_fields(client, ptid, cleanup):
    """自立度、ワクチン、受診、バイタルは印刷 HTML の各項目の欄に値が出る。"""
    page = _printed_nursing(client, ptid, cleanup, [
        ("written_on", "2026-11-19"),
        ("netakiri", "J2"), ("ninchi", "Ⅱa"), ("hdsr", "21"),
        ("hdsr_date", "2026-11-10"), ("height", "152"), ("weight", "48"),
        ("vac_corona_count", "4"), ("vac_corona_date", "2025-01-10"),
        ("vac_corona_when", "秋"), ("vac_haien_date", "2025-02-03"),
        ("vac_influ_when", "2024年秋"),
        ("inf_hbs", "＋"), ("inf_hcv", "－"), ("inf_wa", "＋"), ("inf_mrsa", "－"),
        ("jushin_2_date", "2026-11-25"), ("jushin_2_hospital", "中央病院"),
        ("jushin_2_dept", "内科"), ("jushin_2_reason", "定期受診"),
        ("jushin_3_reason", "検査結果確認"),
        ("jushin_4_date", "2026-12-01"), ("jushin_4_hospital", "東部医院"),
        ("jushin_4_dept", "整形外科"), ("jushin_4_reason", "結果説明"),
        ("vital_date", "2026-11-05"), ("vital_time", "09:05"),
        ("vital_bt", "36.5"), ("vital_bp_systolic", "120"), ("vital_bp_diastolic", "70"),
        ("vital_p", "72"), ("vital_spo2", "95"), ("balloon", "あり"), ("nyoryo", "1200"),
    ])

    soup = _soup(page.html)
    expected = {
        "netakiri": "J2", "ninchi": "Ⅱa", "hdsr": "21", "hdsr_date": "2026/11/10",
        "height": "152", "weight": "48", "vac_corona_count": "4", "vac_corona_date": "2025/1/10",
        "vac_corona_when": "秋", "vac_haien_date": "2025/2/3", "vac_influ_when": "2024年秋",
        "inf_hbs": "＋", "inf_hcv": "－", "inf_wa": "＋", "inf_mrsa": "－",
        "jushin_2_date": "11/25", "jushin_2_hospital": "中央病院", "jushin_2_dept": "内科",
        "jushin_2_reason": "定期受診", "jushin_3_reason": "検査結果確認", "jushin_4_date": "12/1",
        "jushin_4_hospital": "東部医院", "jushin_4_dept": "整形外科", "jushin_4_reason": "結果説明",
        "vital_date": "2026/11/5", "vital_time": "9:05", "vital_bt": "36.5",
        "vital_bp_systolic": "120", "vital_bp_diastolic": "70", "vital_p": "72", "vital_spo2": "95",
        "nyoryo": "1200",
    }
    for key, value in expected.items():
        from tests.html_query import has_no_print_hidden_attribute
        value_node = soup.select_one(f'[data-print-id="{key}"] [data-print-role="value"]')
        assert value_node.get_text(strip=True) == value
        assert has_no_print_hidden_attribute(value_node), key
    for key, unit in (("height", "cm"), ("weight", "kg"), ("vital_bt", "℃"),
                      ("vital_bp_systolic", "mmHg"), ("vital_bp_diastolic", "mmHg"),
                      ("vital_p", "回/分"), ("vital_spo2", "％"), ("nyoryo", "ml/日")):
        node = soup.select_one(f'[data-print-id="{key}"]')
        assert node.select_one('[data-print-role="unit"]').get_text(strip=True) == unit

def test_nursing_print_shows_food_instructions_and_allergy_statuses(
    client, ptid, cleanup
):
    from tests.html_query import has_no_print_hidden_attribute
    page = _printed_nursing(client, ptid, cleanup, [
        ("written_on", "2026-11-19"),
        ("hoshoku", "15時にヨーグルト"), ("kinshoku", "検査前は禁食"),
        ("allergy_drug", "なし"), ("allergy_food", "なし"),
    ])

    soup = _soup(page.html)
    for key, expected in (("hoshoku", "15時にヨーグルト"), ("kinshoku", "検査前は禁食"),
                          ("allergy_drug", "なし"), ("allergy_food", "なし")):
        node = soup.select_one(f'[data-print-id="{key}"] [data-print-role="value"]')
        assert node.get_text() == expected
        assert has_no_print_hidden_attribute(node)

def test_nursing_print_prints_a_recorded_zero(client, ptid, cleanup):
    keys = (
        "vac_corona_count", "kyuin_count", "chiryoshoku1_kcal", "irou_asa_water",
        "gezai_pico_drops", "haiben_count",
    )
    page = _printed_nursing(client, ptid, cleanup, [
        ("written_on", "2026-11-19"), ("kyuin", "あり"), ("irou", "あり"), ("gezai_pico", "1"),
        *((key, "0") for key in keys),
    ])

    printed = _soup(page.html)
    for key in keys:
        value = printed.select_one(f'[data-print-id="{key}"] [data-print-role="value"]')
        assert value is not None and value.get_text() == "0", key


def test_nursing_print_keeps_unvaccinated_status_without_a_period(client, ptid, cleanup):
    page = _printed_nursing(client, ptid, cleanup, [
        ("written_on", "2026-11-19"), ("vac_influ_none", "1"),
    ])
    status = _soup(page.html).select_one('[data-print-id="vac_influ_none"] [data-print-role="value"]')
    assert status.get_text() == "未接種"


def test_nursing_print_keeps_separate_fields_and_free_text(client, ptid, cleanup):
    """選択と自由記述の値をそれぞれの項目に保持する。"""
    from tests.html_query import has_no_print_hidden_attribute
    page = _printed_nursing(client, ptid, cleanup, [
        ("written_on", "2026-11-19"), ("kyuin", "なし"), ("kyuin_count", "3"),
        ("jokuso_part", "仙骨部"), ("jokuso_part", "その他"), ("jokuso_other", "尾骨部"),
        ("chiryoshoku1", "糖尿食"), ("chiryoshoku1_kcal", "1200"),
        ("shushoku", "その他"), ("shushoku_other", "常食大盛"),
        ("fukushoku", "キザミ"), ("fukuyaku", "その他"), ("fukuyaku_other", "粉砕して服用"),
        ("chiryoshoku2", "腎臓食の内容を施設で調整"), ("sesshu", "不良"),
        ("sesshu_note", "半量を摂取"), ("shochi", "吸引後に口腔ケア"),
        ("shokuji_note", "水分にとろみを付ける"),
        ("keika", "日中は穏やかに過ごされた。"), ("biko", "家族へ電話連絡"),
        ("kazoku_shido", "服薬介助の手順を説明"),
    ])

    soup = _soup(page.html)
    expected = {"kyuin": "なし", "kyuin_count": "3", "jokuso_other": "尾骨部",
                "shochi": "吸引後に口腔ケア", "chiryoshoku1": "糖尿食", "chiryoshoku1_kcal": "1200",
                "shushoku": "その他", "shushoku_other": "常食大盛", "fukushoku": "キザミ",
                "fukuyaku_other": "粉砕して服用", "chiryoshoku2": "腎臓食の内容を施設で調整",
                "sesshu": "不良", "sesshu_note": "半量を摂取", "shokuji_note": "水分にとろみを付ける",
                "keika": "日中は穏やかに過ごされた。", "biko": "家族へ電話連絡",
                "kazoku_shido": "服薬介助の手順を説明"}
    for key, value in expected.items():
        node = soup.select_one(f'[data-print-id="{key}"] [data-print-role="value"]')
        assert node.get_text(strip=True) == value
        assert has_no_print_hidden_attribute(node)
    assert soup.select_one('[data-print-id="suction"]')["data-print-state"] == "none"
    assert soup.select_one('[data-print-id="kyuin"]')["data-print-part"] == "presence"
    assert [item.get_text() for item in soup.select('[data-print-id="jokuso_part"] li')] == ["仙骨部", "その他"]
    assert [item.get_text() for item in soup.select('[data-print-id="fukuyaku"] li')] == ["その他"]

def test_nursing_print_formats_each_pressure_ulcer_choice(client, ptid, cleanup):
    """褥瘡は仙骨部だけ・入力部位だけ・両方の各状態を入力内容だけで表示する。"""
    for choices, other, expected in (
        (["仙骨部"], "", ["仙骨部"]),
        (["その他"], "踵の外側", ["その他", "踵の外側"]),
        (["仙骨部", "その他"], "踵の外側", ["仙骨部", "その他", "踵の外側"]),
    ):
        fields = [("written_on", "2026-11-19")]
        fields.extend(("jokuso_part", choice) for choice in choices)
        if other:
            fields.append(("jokuso_other", other))
        page = _printed_nursing(client, ptid, cleanup, fields)
        assert [value for key, value in page.sections["処置"] if key.startswith("jokuso_")] == expected


def test_nursing_print_retains_absent_gastrostomy_and_balloon_details(client, ptid, cleanup):
    """「なし」と残った補足をそれぞれ HTML に保持する。"""
    page = _printed_nursing(client, ptid, cleanup, [
        ("written_on", "2026-11-19"), ("irou", "なし"),
        ("irou_made", "2024-01-03"), ("irou_asa_name", "メイフロー"),
        ("balloon", "なし"), ("balloon_fr", "16"), ("balloon_changed", "2025-02-01"),
    ])
    soup = _soup(page.html)
    for group, key in (("gastrostomy", "irou"), ("urinary-catheter", "balloon")):
        assert soup.select_one(f'[data-print-id="{group}"]')["data-print-state"] == "none"
        assert soup.select_one(f'[data-print-id="{key}"] [data-print-role="value"]').get_text() == "なし"
    assert soup.select_one('[data-print-id="balloon_fr"] [data-print-role="value"]').get_text() == "16"

def test_nursing_print_renders_gastrostomy_bowel_frequency_and_laxatives(client, ptid, cleanup):
    """胃ろう・排便・下剤は内容に応じた見出し、値、薬剤ごとの行で出る。"""
    from tests.html_query import has_no_print_hidden_attribute
    page = _printed_nursing(client, ptid, cleanup, [
        ("written_on", "2026-11-19"), ("irou", "あり"), ("irou_made", "2024-01-03"),
        ("irou_asa_name", "メイフロー"), ("irou_asa_kcal", "300"),
        ("irou_note", "注入後に白湯を追加"), ("balloon", "あり"), ("balloon_fr", "12"),
        ("balloon_changed", "2026-11-03"), ("nyoryo", "1500"),
        ("haiben_days", "3"), ("haiben_count", "1"), ("haiben_last", "2026-11-18"),
        ("haiben_form", "普通"), ("haiben_amount", "普通"),
        ("haisetsu_note", "排泄後に皮膚を確認"),
        ("gezai_pico", "1"), ("gezai_pico_drops", "10"), ("gezai_pico_days", "3"),
        ("gezai_senno", "1"), ("gezai_senno_tabs", "2"), ("gezai_senno_days", "1"),
        ("gezai_other", "必要時に坐薬"),
    ])
    soup = _soup(page.html)
    expected = {"irou_made": "2024/1/3", "irou_asa_name": "メイフロー", "irou_asa_kcal": "300",
                "irou_note": "注入後に白湯を追加", "balloon_fr": "12", "balloon_changed": "2026/11/3",
                "nyoryo": "1500", "haiben_days": "3", "haiben_count": "1", "haiben_last": "2026/11/18",
                "haiben_form": "普通", "haiben_amount": "普通", "haisetsu_note": "排泄後に皮膚を確認",
                "gezai_pico_days": "3", "gezai_pico_drops": "10", "gezai_senno_days": "1",
                "gezai_senno_tabs": "2", "gezai_other": "必要時に坐薬"}
    for key, value in expected.items():
        node = soup.select_one(f'[data-print-id="{key}"] [data-print-role="value"]')
        assert node.get_text(strip=True) == value
        assert has_no_print_hidden_attribute(node), key

def test_nursing_print_keeps_a_laxative_recorded_without_days_or_amount(client, ptid, cleanup):
    """使用の印だけを記録した下剤も、薬の名前を印刷する。"""
    page = _printed_nursing(client, ptid, cleanup, [("written_on", "2026-11-19"), ("gezai_pico", "1")])
    assert _soup(page.html).select_one('[data-print-id="gezai_pico"] [data-print-role="value"]').get_text() == "あり"


def test_nursing_print_preserves_history_note_below_past_history(client, ptid, cleanup):
    """既往歴の備考は入所中の経過セクションへ混ぜず、入所中の経過だけが記述行として出る。"""
    printed = _printed_nursing(client, ptid, cleanup, [
        ("written_on", "2026-11-19"), ("kiou_note", "小児喘息は完治"),
        ("keika", "バイタル安定している。"),
    ])
    assert printed.sections["入所中の経過"] == [("keika", "バイタル安定している。")]
    note = _soup(printed.html).select_one('[data-print-id="illnesses"] [data-print-id="kiou_note"] [data-print-role="value"]')
    assert note is not None and note.get_text() == "小児喘息は完治"


def test_care_summary_print_renders_sections_and_multiline_free_text(client, ptid, cleanup):
    """介護サマリーも共通の印刷機構で描画され、自由記述は行を改めて（multiline）出る。"""
    response = client.post(
        summary_url("kaigo", ptid),
        data={
            "written_on": "2026-11-19",
            "writer": "見本職員",
            "writer_floor": "2F",
            "shokuji_kaijo": "一部介助",
            "mondai": "夜間の徘徊あり。",
            "riha": "歩行訓練を継続。",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    match = re.search(r"/(\d+)/(\d+)(?:#saved)?$", response.headers["location"])
    assert match
    cleanup.append(int(match.group(2)))

    printed = client.get(response.headers["location"].split("#", 1)[0] + "/print")
    assert printed.status_code == 200
    page = _rendered_report(printed.text)

    assert page.sections["食事"] == [("shokuji_kaijo", "一部介助")]
    soup = _soup(printed.text)
    for key, value in (("mondai", "夜間の徘徊あり。"), ("riha", "歩行訓練を継続。")):
        section = soup.select_one(f'[data-print-id="section-{key}"]')
        assert section.select_one(":scope > div > [data-print-role=value]").get_text() == value
        assert section.select_one("dt") is None
    assert page.sections["入浴"] == []


def test_care_summary_shows_assessment_source_on_input_and_print(client, ptid, cleanup):
    summary_id = store.create(
        "kaigo", ptid, {"shokuji_kaijo": "一部介助"}, {"basic": {}, "diseases": []},
        {"shokuji_kaijo": {
            "origin": "imedic", "source_label": "褥瘡対策ケア計画",
            "date_kind": "評価日", "recorded_on": "2026-11-20", "status": "present",
        }},
    )
    cleanup.append(summary_id)
    for url in (summary_url("kaigo", ptid, summary_id), summary_url("kaigo", ptid, summary_id, "print")):
        page = client.get(url)
        assert page.status_code == 200


def test_directory_and_roster_agree_on_who_is_in_residence():
    """利用者選択の一覧と在所者一覧で、在所中の方が同じ顔ぶれになる（在所中の判定は1つ）。"""
    roster = {r["ptid"] for r in db.imedic_query("active_residents_roster.sql")}
    directory = {r["ptid"] for r in db.imedic_query("resident_directory.sql") if r["in_residence"]}
    assert roster and directory == roster


def test_resident_number_is_imported_for_basic_directory_and_visit():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        cur.execute("""
            SELECT ptid, MIN(NULLIF(BTRIM(pt_num), '')) AS resident_number
            FROM tbl_ptcnv
            GROUP BY ptid
            HAVING COUNT(DISTINCT NULLIF(BTRIM(pt_num), '')) = 1
            ORDER BY ptid
            LIMIT 1
        """)
        expected = cur.fetchone()
    assert expected is not None, "imedic_dev に一意な利用者番号を持つ利用者が必要です"
    ptid = int(expected["ptid"])
    expected_number = expected["resident_number"]

    basic = importer.fetch_basic(ptid)
    assert basic["resident_number"] == expected_number
    assert importer.fetch_resident_display_number(ptid) == expected_number

    directory_row = next(row for row in importer.fetch_resident_directory() if row["ptid"] == ptid)
    assert directory_row["resident_number"] == expected_number

    visit = importer.fetch_visit_resident(ptid)
    assert visit.basic["resident_number"] == expected_number
    assert visit.values[importer.VisitImportKey.RESIDENT_ID] == expected_number


@pytest.mark.parametrize("lookup_result", ["735", None, "unavailable"])
def test_saved_form_display_hides_internal_id_when_resident_number_is_missing_or_unavailable(
    client, ptid, cleanup, monkeypatch, lookup_result,
):
    summary_id = store.create(
        "kango", ptid, {"written_on": "2026-09-10"},
        {"basic": {"ptid": ptid, "name": "架空利用者"}, "diseases": []},
    )
    cleanup.append(summary_id)
    waiting_id = store.create(
        "waiting_list", ptid,
        {"resident_id": ptid, "resident_name": "架空利用者", "admission_category": "新規", "notes": "旧記録"},
        {"basic": {"ptid": ptid, "name": "架空利用者"}, "diseases": []},
    )
    cleanup.append(waiting_id)

    def query(sql_file, **params):
        assert sql_file == "resident_display_number.sql"
        if lookup_result == "unavailable":
            raise psycopg2.OperationalError("database unavailable")
        return [{"resident_number": lookup_result}]

    monkeypatch.setattr(db, "imedic_query", query)
    for path in (
        summary_url("kango", ptid, summary_id),
        summary_url("kango", ptid, summary_id, "print"),
    ):
        response = client.get(path)
        assert response.status_code == 200
        visible_text = BeautifulSoup(response.text, "html.parser").get_text()
        assert str(ptid) not in visible_text
        if lookup_result == "735":
            assert "735" in visible_text
        else:
            assert "735" not in visible_text
        assert store.get(summary_id)["imedic_snapshot"]["basic"] == {
            "ptid": ptid, "name": "架空利用者",
        }

    waiting = client.get(summary_url("waiting_list", ptid, waiting_id))
    assert waiting.status_code == 200
    copy_text = _soup(waiting.text).select_one("[data-copy-text]").get_text()
    assert str(ptid) not in copy_text
    expected_identifier_line = "[ID]735" if lookup_result == "735" else "[ID]\n"
    assert expected_identifier_line in copy_text


def _print_texts_by_id(html_text: str) -> dict[str, str]:
    return {node["data-print-id"]: node.get_text() for node in _soup(html_text).select("[data-print-id]")}


def test_exclusive_multi_option_blocks_create_and_update_while_keeping_input(client, ptid, cleanup):
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) FROM summary WHERE ptid = %s AND form_type = 'discharge_info'", (ptid,))
        before = cur.fetchone()["count"]

    rejected = client.post(
        summary_url("discharge_info", ptid),
        data={"written_on": "2026-12-03", "disability_pension": ["身体", "なし"]},
        follow_redirects=False,
    )
    assert rejected.status_code == 422
    assert 'href="#item-disability_pension"' in rejected.text
    assert 'id="item-disability_pension"' in rejected.text
    assert "has-error" in rejected.text
    rejected_form = _soup(rejected.text)
    assert _is_checked(rejected_form, "disability_pension", "身体")
    assert _is_checked(rejected_form, "disability_pension", "なし")
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) FROM summary WHERE ptid = %s AND form_type = 'discharge_info'", (ptid,))
        assert cur.fetchone()["count"] == before

    created = client.post(
        summary_url("discharge_info", ptid),
        data={
            "written_on": "2026-12-03",
            "disability_pension": ["なし"],
            "dentures": ["部分義歯", "総義歯"],
            "pensions": ["国民年金", "厚生年金"],
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    match = re.search(r"/(\d+)(?:#saved)?$", created.headers["location"])
    assert match
    summary_id = int(match.group(1))
    cleanup.append(summary_id)
    saved_values = store.get(summary_id)["field_values"]
    assert saved_values["disability_pension"] == ["なし"]
    assert saved_values["dentures"] == ["部分義歯", "総義歯"]
    assert saved_values["pensions"] == ["国民年金", "厚生年金"]

    rejected_update = client.post(
        summary_url("discharge_info", ptid, summary_id),
        data={
            "_save_version": _open_save_version(client, summary_url("discharge_info", ptid, summary_id)),
            "written_on": "2026-12-03",
            "disability_pension": ["なし"],
            "dentures": ["部分義歯", "なし"],
        },
        follow_redirects=False,
    )
    assert rejected_update.status_code == 422
    assert 'href="#item-dentures"' in rejected_update.text
    assert 'id="item-dentures"' in rejected_update.text
    assert store.get(summary_id)["field_values"]["dentures"] == ["部分義歯", "総義歯"]


def test_saved_record_with_conflicting_exclusive_multi_options_opens_and_prints(client, ptid, cleanup):
    summary_id = store.create(
        "discharge_info",
        ptid,
        {
            "written_on": "2026-12-03",
            "disability_pension": ["身体", "なし"],
            "dentures": ["総義歯", "なし"],
        },
        {"basic": {"ptid": ptid, "resident_number": "731"}, "diseases": []},
        {},
    )
    cleanup.append(summary_id)

    edit_page = client.get(summary_url("discharge_info", ptid, summary_id))
    assert edit_page.status_code == 200
    edit_form = _soup(edit_page.text)
    for field_name, option in (
        ("disability_pension", "身体"),
        ("disability_pension", "なし"),
        ("dentures", "総義歯"),
        ("dentures", "なし"),
    ):
        assert _is_checked(edit_form, field_name, option)
        if option == "なし":
            control = edit_form.select_one(f'input[name="{field_name}"][value="{option}"]')
            assert control.has_attr("data-exclusive-option")

    print_page = client.get(summary_url("discharge_info", ptid, summary_id, "print"))
    assert print_page.status_code == 200
    print_texts = _print_texts_by_id(print_page.text)
    resident_id = _soup(print_page.text).select_one('[data-print-id="section-1-resident-id"]')
    assert resident_id is not None
    assert resident_id.select_one(".print-value").get_text() == "731"
    assert "身体" in print_texts["section-1-disability-handbook"]
    assert "なし" in print_texts["section-1-disability-handbook"]
    assert "総義歯" in print_texts["section-4-dentures"]
    assert "なし" in print_texts["section-4-dentures"]


def test_discharge_cognition_codes_survive_save_and_reopen(client, ptid, cleanup):
    cognition_values = {
        "cognition_supervision": "1",
        "cognition_orientation": "4",
        "cognition_memory": "2",
        "cognition_execution": "3",
    }
    response = client.post(
        summary_url("discharge_info", ptid),
        data={"written_on": "2026-12-03", **cognition_values},
        follow_redirects=False,
    )
    assert response.status_code == 303
    match = re.search(r"/(\d+)/(\d+)(?:#saved)?$", response.headers["location"])
    assert match
    summary_id = int(match.group(2))
    cleanup.append(summary_id)

    assert {
        key: store.get(summary_id)["field_values"][key]
        for key in cognition_values
    } == cognition_values

    reopened = client.get(summary_url("discharge_info", ptid, summary_id))
    assert reopened.status_code == 200
    rendered = _soup(reopened.text)
    for key, value in cognition_values.items():
        assert _is_checked(rendered, key, value)


@pytest.fixture()
def wizard_probe(client, monkeypatch):
    slug = f"wizard_probe_{uuid.uuid4().hex[:8]}"

    def validate_dates(values):
        errors = FormErrors()
        start = values.get("start_date")
        end = values.get("end_date")
        if start and end and str(end) < str(start):
            errors.add_error("end_date", "試験用の終了日エラー")
        return errors

    schema = FormSchema(
        key="visit",
        title="入力手順の確認用帳票",
        revised="2026年12月",
        fields=(
            FieldDefinition("transport", "送迎方法", "choice", ("公用車", "家族送迎")),
            FieldDefinition("pickup", "迎え先"),
            FieldDefinition("family_contact", "家族への連絡"),
            FieldDefinition("start_date", "開始日", "date"),
            FieldDefinition("end_date", "終了日", "date"),
            FieldDefinition("notes", "連絡事項"),
        FieldDefinition("conditional_date", "追加日", "date"),
        ),
    )
    imported = importer.Imported(basic={}, diseases=[], items={})
    form = FormDefinition(
        schema=schema,
        slug=slug,
        printable=False,
        show_resident_basic=False,
        input_sections=(Section("入力", (
            Group("送迎方法", (Control("transport"),), key="transport"),
            Group(
                "迎え先", (Control("pickup"),),
                visible_when=ValueCondition((("transport", ("公用車",)),)), key="pickup",
            ),
            Group(
                "家族への連絡", (Control("family_contact"),),
                visible_when=ValueCondition((("transport", ("家族送迎",)),)), key="family-contact",
            ),
            Group("開始日", (Control("start_date"),), key="start-date"),
            Group("終了日", (Control("end_date"),), key="end-date"),
            Group("連絡事項", (
                Control("notes"),
                Control(
                    "conditional_date",
                    visible_when=ValueCondition((("notes", ("詳細",)),)),
                ),
            ), key="notes"),
        )),),
        wizard=True,
        fetch_import=lambda _ptid: imported,
        hooks=FormHooks(validate_input=validate_dates),
    )
    monkeypatch.setitem(FORM_DEFINITIONS, form.key, form)
    monkeypatch.setitem(FORMS, form.key, schema)
    monkeypatch.setitem(FORM_SLUGS, slug, form.key)
    monkeypatch.setitem(SLUG_OF, form.key, slug)
    monkeypatch.setattr(application, "_operator", lambda _request: None)
    application._register_form_routes(slug, form.key)
    route_names = {f"{slug}_{suffix}" for suffix in ("pick", "new", "create", "edit", "update", "print")}
    try:
        yield form
    finally:
        application.app.router.routes[:] = [
            route for route in application.app.router.routes if route.name not in route_names
        ]
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM wizard_session WHERE form_type = %s", (form.key,))


@pytest.fixture()
def admission_input_probe(monkeypatch):
    registered_names = []

    def register(mode):
        slug = f"admission_probe_{mode}_{uuid.uuid4().hex[:8]}"
        real_form = FORM_DEFINITIONS["admission"]
        field_keys = (
            "admission_transport",
            "pickup_departure_date",
            "pickup_departure_time",
            "pickup_destination",
        )
        schema = FormSchema(
            key="admission",
            title="入所連絡票の入力経路確認",
            revised=real_form.schema.revised,
            fields=tuple(real_form.schema.all_fields[key] for key in field_keys),
        )
        transport_group = Group("送迎方法", (Control("admission_transport"),), key="transport")
        pickup_group = Group(
            "迎え",
            tuple(Control(key) for key in field_keys[1:]),
            visible_when=ValueCondition((("admission_transport", ("公用車",)),)),
            key="pickup",
        )
        form = replace(
            real_form,
            schema=schema,
            slug=slug,
            input_sections=(Section("入力", (transport_group, pickup_group)),),
            wizard=mode == "wizard",
            wizard_review_fields=(),
            calendar_only_creation=False,
            printable=False,
            show_resident_basic=False,
            fetch_import=lambda _ptid: importer.Imported(basic={}, diseases=[], items={}),
            fetch_external_import=None,
            fetch_external_imports=None,
            fetch_external_state=None,
            hooks=FormHooks(
                prepare_input=real_form.hooks.prepare_input,
                validate_input=real_form.hooks.validate_input,
            ),
        )
        monkeypatch.setitem(FORM_DEFINITIONS, form.key, form)
        monkeypatch.setitem(FORMS, form.key, schema)
        monkeypatch.setitem(FORM_SLUGS, slug, form.key)
        monkeypatch.setitem(SLUG_OF, form.key, slug)
        application._register_form_routes(slug, form.key)
        registered_names.extend(
            f"{slug}_{suffix}" for suffix in ("pick", "new", "create", "edit", "update", "print")
        )
        return form

    yield register
    application.app.router.routes[:] = [
        route for route in application.app.router.routes if route.name not in registered_names
    ]


def _wizard_session_id(response):
    wizard_id = field_value(_soup(response.text), "_wizard_id")
    assert wizard_id
    return wizard_id


def _wizard_submit(client, url, wizard_id, *, action="next", follow_redirects=False, **answers):
    return client.post(
        url,
        data={"_wizard_id": wizard_id, "_wizard_action": action, **answers},
        follow_redirects=follow_redirects,
    )


def _wizard_advance(client, url, wizard_id, **answers):
    response = _wizard_submit(client, url, wizard_id, **answers)
    assert response.status_code == 303, response.text
    next_url = response.headers["location"]
    page = client.get(next_url)
    assert page.status_code == 200, page.text
    return next_url, page


def _complete_wizard_probe(client, form, ptid, *, transport="公用車", branch_value="迎え先の値"):
    path = f"/{form.slug}/{ptid}?blank=1"
    page = client.get(path)
    assert page.status_code == 200, page.text
    wizard_id = _wizard_session_id(page)
    path, page = _wizard_advance(client, path, wizard_id, transport=transport)
    branch_key = "pickup" if transport == "公用車" else "family_contact"
    path, page = _wizard_advance(client, path, wizard_id, **{branch_key: branch_value})
    path, page = _wizard_advance(client, path, wizard_id, start_date="2026-12-10")
    path, page = _wizard_advance(client, path, wizard_id, end_date="2026-12-12")
    path, page = _wizard_advance(client, path, wizard_id, notes="確認用の記録")
    return path, page, wizard_id


def _assert_wizard_cookie_renewed(response):
    cookie = next(
        value for value in response.headers.get_list("set-cookie")
        if value.startswith("esona_browser_session=")
    )
    assert "Max-Age=1209600" in cookie


def test_wizard_session_cookie_is_renewed_when_session_rows_are_written(client, wizard_probe, ptid):
    form = wizard_probe
    path = f"/{form.slug}/{ptid}?blank=1"
    started = client.get(path)
    _assert_wizard_cookie_renewed(started)
    wizard_id = _wizard_session_id(started)

    advanced = _wizard_submit(client, path, wizard_id, transport="公用車")
    _assert_wizard_cookie_renewed(advanced)
    back = _wizard_submit(client, advanced.headers["location"], wizard_id, action="back")
    _assert_wizard_cookie_renewed(back)

    review_path, _review, review_id = _complete_wizard_probe(client, form, ptid)
    changed = _wizard_submit(client, review_path, review_id, action="change:notes")
    _assert_wizard_cookie_renewed(changed)


def test_wizard_back_keeps_submitted_answers_and_review_shows_values(client, wizard_probe, ptid):
    form = wizard_probe
    path = f"/{form.slug}/{ptid}?blank=1"
    page = client.get(path)
    wizard_id = _wizard_session_id(page)
    path, _ = _wizard_advance(client, path, wizard_id, transport="公用車")
    path, _ = _wizard_advance(client, path, wizard_id, pickup="駐車場A")

    backed = _wizard_submit(client, path, wizard_id, action="back", start_date="2026-12-10")
    assert backed.status_code == 303, backed.text
    path = backed.headers["location"]
    previous_page = client.get(path)
    previous_form = _soup(previous_page.text)
    assert field_value(previous_form, "pickup") == "駐車場A"

    path, returned_page = _wizard_advance(client, path, wizard_id, pickup="駐車場A")
    returned_form = _soup(returned_page.text)
    assert not field_value(returned_form, "start_date")
    path, _ = _wizard_advance(client, path, wizard_id, start_date="2026-12-10")
    path, _ = _wizard_advance(client, path, wizard_id, end_date="2026-12-12")
    path, review = _wizard_advance(client, path, wizard_id, notes="確認欄の値")
    assert "駐車場A" in review.text
    assert "確認欄の値" in review.text


def _wizard_buttons(html):
    """ウィザードの操作ボタン（「変更」を除く）を、送る値 → 表示の言葉で返す。"""
    buttons = _soup(html).select('button[name="_wizard_action"][value]')
    return {button["value"]: button.get_text().strip() for button in buttons
            if not button["value"].startswith("change:")}


def test_wizard_change_page_offers_done_and_returns_to_review(client, wizard_probe, ptid):
    form = wizard_probe
    path, review, wizard_id = _complete_wizard_probe(client, form, ptid)
    assert "data-wizard-review" in review.text

    change = _wizard_submit(client, path, wizard_id, action="change:notes")
    path = change.headers["location"]
    page = client.get(path)
    assert _wizard_buttons(page.text) == {"back": "戻る", "next": "完了"}

    path, review = _wizard_advance(client, path, wizard_id, notes="変更後の連絡")
    assert "data-wizard-review" in review.text
    assert "変更後の連絡" in review.text

    change = _wizard_submit(client, path, wizard_id, action="change:transport")
    first = client.get(change.headers["location"])
    assert _wizard_buttons(first.text) == {"back": "戻る", "next": "完了"}


def test_wizard_change_page_back_returns_to_review_and_keeps_submitted_answers(client, wizard_probe, ptid, cleanup):
    form = wizard_probe
    path, _, wizard_id = _complete_wizard_probe(client, form, ptid)
    change = _wizard_submit(client, path, wizard_id, action="change:notes")
    path, _ = _wizard_advance(client, change.headers["location"], wizard_id, notes="送信済みの連絡")

    change = _wizard_submit(client, path, wizard_id, action="change:end-date")
    path = change.headers["location"]
    backed = _wizard_submit(client, path, wizard_id, action="back", end_date="2026-12-30")
    assert backed.status_code == 303, backed.text
    review = client.get(backed.headers["location"])
    assert "data-wizard-review" in review.text
    assert "送信済みの連絡" in review.text
    assert "2026-12-30" not in review.text

    saved = _wizard_submit(client, backed.headers["location"], wizard_id, action="confirm")
    assert saved.status_code == 303, saved.text
    summary_id = int(re.search(rf"/{form.slug}/{ptid}/(\d+)$", saved.headers["location"].split("#", 1)[0]).group(1))
    cleanup.append(summary_id)
    values = store.get(summary_id)["field_values"]
    assert values["notes"] == "送信済みの連絡"
    assert str(values["end_date"]) == "2026-12-12"


def test_wizard_change_asks_new_pages_with_next_until_the_last_one(client, wizard_probe, ptid, monkeypatch, request):
    base = wizard_probe
    kept = {"transport", "pickup", "family_contact", "start_date", "notes"}
    schema = replace(
        base.schema,
        fields=tuple(f for f in base.schema.fields if f.key in kept)
        + (FieldDefinition("family_date", "家族への連絡日", "date"),),
    )
    family = ValueCondition((("transport", ("家族送迎",)),))
    sections = (Section("入力", (
        Group("送迎方法", (Control("transport"),), key="transport"),
        Group("迎え先", (Control("pickup"),),
              visible_when=ValueCondition((("transport", ("公用車",)),)), key="pickup"),
        Group("家族への連絡", (Control("family_contact"),), visible_when=family, key="family-contact"),
        Group("家族への連絡日", (Control("family_date"),), visible_when=family, key="family-date"),
        Group("開始日", (Control("start_date"),), key="start-date"),
        Group("連絡事項", (Control("notes"),), key="notes"),
    )),)
    slug = f"{base.slug}_two_new"
    form = replace(base, schema=schema, input_sections=sections, slug=slug)
    monkeypatch.setitem(FORM_DEFINITIONS, form.key, form)
    monkeypatch.setitem(FORMS, form.key, schema)
    monkeypatch.setitem(FORM_SLUGS, slug, form.key)
    monkeypatch.setitem(SLUG_OF, form.key, slug)
    application._register_form_routes(slug, form.key)
    route_names = {f"{slug}_{suffix}" for suffix in ("pick", "new", "create", "edit", "update", "print")}
    request.addfinalizer(lambda: application.app.router.routes.__setitem__(
        slice(None),
        [route for route in application.app.router.routes if route.name not in route_names],
    ))

    path = f"/{form.slug}/{ptid}?blank=1"
    page = client.get(path)
    wizard_id = _wizard_session_id(page)
    assert _wizard_buttons(page.text) == {"next": "次へ"}
    path, page = _wizard_advance(client, path, wizard_id, transport="公用車")
    assert _wizard_buttons(page.text) == {"back": "戻る", "next": "次へ"}
    path, page = _wizard_advance(client, path, wizard_id, pickup="駐車場A")
    assert "開始日" in page.text
    path, page = _wizard_advance(client, path, wizard_id, start_date="2026-12-10")
    assert "連絡事項" in page.text
    assert _wizard_buttons(page.text) == {"back": "戻る", "next": "次へ"}
    path, review = _wizard_advance(client, path, wizard_id, notes="連絡")
    assert "data-wizard-review" in review.text

    change = _wizard_submit(client, path, wizard_id, action="change:transport")
    path = change.headers["location"]
    assert _wizard_buttons(client.get(path).text) == {"back": "戻る", "next": "完了"}
    path, page = _wizard_advance(client, path, wizard_id, transport="家族送迎")
    assert "家族への連絡" in page.text
    assert _wizard_buttons(page.text) == {"back": "戻る", "next": "次へ"}

    backed = _wizard_submit(client, path, wizard_id, action="back")
    path = backed.headers["location"]
    page = client.get(path)
    assert "送迎方法" in page.text
    # 家族送迎の答えは送信済みで、新たに通るページがこの先にあるので「次へ」。
    assert _wizard_buttons(page.text) == {"back": "戻る", "next": "次へ"}
    path, page = _wizard_advance(client, path, wizard_id, transport="家族送迎")
    path, page = _wizard_advance(client, path, wizard_id, family_contact="母")
    assert "家族への連絡日" in page.text
    assert _wizard_buttons(page.text) == {"back": "戻る", "next": "完了"}
    path, review = _wizard_advance(client, path, wizard_id, family_date="2026-12-11")
    assert "data-wizard-review" in review.text


def test_wizard_branch_change_keeps_skipped_answers_hidden_until_reselected(client, wizard_probe, ptid, cleanup):
    form = wizard_probe
    path, review, wizard_id = _complete_wizard_probe(client, form, ptid, branch_value="古い迎え先")
    change = _wizard_submit(client, path, wizard_id, action="change:transport")
    assert change.status_code == 303, change.text
    path = change.headers["location"]
    transport_page = client.get(path)
    assert "送迎方法" in transport_page.text

    path, family_page = _wizard_advance(client, path, wizard_id, transport="家族送迎")
    assert "家族への連絡" in family_page.text
    path, updated_review = _wizard_advance(client, path, wizard_id, family_contact="新しい連絡先")
    assert "新しい連絡先" in updated_review.text
    assert "古い迎え先" not in updated_review.text

    saved = _wizard_submit(client, path, wizard_id, action="confirm")
    assert saved.status_code == 303, saved.text
    match = re.search(rf"/{form.slug}/{ptid}/(\d+)$", saved.headers["location"].split("#", 1)[0])
    assert match
    summary_id = int(match.group(1))
    cleanup.append(summary_id)
    values = store.get(summary_id)["field_values"]
    assert values["transport"] == "家族送迎"
    assert values["family_contact"] == "新しい連絡先"
    assert values["pickup"] == "古い迎え先"

    edit_page = client.get(f"/{form.slug}/{ptid}/{summary_id}")
    edit_wizard_id = _wizard_session_id(edit_page)
    changed = _wizard_submit(client, f"/{form.slug}/{ptid}/{summary_id}", edit_wizard_id, action="change:transport")
    assert changed.status_code == 303, changed.text
    path = changed.headers["location"]
    path, pickup_page = _wizard_advance(client, path, edit_wizard_id, transport="公用車")
    rendered = _soup(pickup_page.text)
    assert field_value(rendered, "pickup") == "古い迎え先"


def test_hidden_wizard_invalid_value_keeps_saved_value_out_of_review_and_storage(
    client, wizard_probe, ptid, cleanup,
):
    form = wizard_probe
    path = f"/{form.slug}/{ptid}?blank=1"
    started = client.get(path)
    wizard_id = _wizard_session_id(started)
    path, _ = _wizard_advance(client, path, wizard_id, transport="公用車")
    path, _ = _wizard_advance(client, path, wizard_id, pickup="迎え先の値")
    path, _ = _wizard_advance(client, path, wizard_id, start_date="2026-12-10")
    path, _ = _wizard_advance(client, path, wizard_id, end_date="2026-12-12")
    path, review = _wizard_advance(
        client, path, wizard_id, notes="詳細", conditional_date="2026-12-15",
    )
    assert "2026/12/15" in review.text or "2026-12-15" in review.text

    saved = _wizard_submit(client, path, wizard_id, action="confirm")
    assert saved.status_code == 303, saved.text
    match = re.search(rf"/{form.slug}/{ptid}/(\d+)$", saved.headers["location"].split("#", 1)[0])
    assert match
    summary_id = int(match.group(1))
    cleanup.append(summary_id)

    edit_url = f"/{form.slug}/{ptid}/{summary_id}"
    edit_page = client.get(edit_url)
    edit_wizard_id = _wizard_session_id(edit_page)
    changed = _wizard_submit(client, edit_url, edit_wizard_id, action="change:notes")
    assert changed.status_code == 303, changed.text
    next_page = _wizard_submit(
        client,
        changed.headers["location"],
        edit_wizard_id,
        notes="確認用の記録",
        conditional_date="not-a-date",
    )
    assert next_page.status_code == 303, next_page.text
    review = client.get(next_page.headers["location"])
    assert review.status_code == 200
    assert "not-a-date" not in review.text

    confirmed = _wizard_submit(client, next_page.headers["location"], edit_wizard_id, action="confirm")
    assert confirmed.status_code == 303, confirmed.text
    assert store.get(summary_id)["field_values"]["conditional_date"] == "2026-12-15"


def test_wizard_edit_starts_with_saved_answers_and_updates_the_same_record(client, wizard_probe, ptid, cleanup):
    form = wizard_probe
    path, _review, wizard_id = _complete_wizard_probe(client, form, ptid)
    created = _wizard_submit(client, path, wizard_id, action="confirm")
    assert created.status_code == 303, created.text
    match = re.search(rf"/{form.slug}/{ptid}/(\d+)$", created.headers["location"].split("#", 1)[0])
    assert match
    summary_id = int(match.group(1))
    cleanup.append(summary_id)

    edit_path = f"/{form.slug}/{ptid}/{summary_id}"
    edit_page = client.get(edit_path)
    assert edit_page.status_code == 200
    edit_id = _wizard_session_id(edit_page)
    stale_id = _wizard_session_id(client.get(edit_path))
    stale_change = _wizard_submit(client, edit_path, stale_id, action="change:notes")
    stale_path, _ = _wizard_advance(client, stale_change.headers["location"], stale_id, notes="競合した入力")
    assert "迎え先の値" in edit_page.text
    assert "確認用の記録" in edit_page.text

    change = _wizard_submit(client, edit_path, edit_id, action="change:notes")
    assert change.status_code == 303, change.text
    notes_path = change.headers["location"]
    notes_page = client.get(notes_path)
    notes_form = _soup(notes_page.text)
    assert field_value(notes_form, "notes") == "確認用の記録"
    notes_path, _review = _wizard_advance(client, notes_path, edit_id, notes="編集後の記録")

    updated = _wizard_submit(client, notes_path, edit_id, action="confirm")
    assert updated.status_code == 303, updated.text
    assert updated.headers["location"].split("#", 1)[0] == edit_path
    rejected = _wizard_submit(client, stale_path, stale_id, action="confirm")
    assert rejected.status_code == 409
    assert "競合した入力" in rejected.text
    assert edit_path in _main_link_targets(rejected.text)
    assert store.get(summary_id)["field_values"]["notes"] == "編集後の記録"
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) AS count FROM summary_revision WHERE summary_id = %s", (summary_id,))
        assert cur.fetchone()["count"] == 1


def test_wizard_calendar_flow_uses_the_shared_json_save_response(client, wizard_probe, ptid, cleanup, monkeypatch):
    form = wizard_probe
    monkeypatch.setitem(
        application.CALENDARS,
        "visits",
        CalendarDefinition(
            "visits", "入力手順確認カレンダー", form.key,
            "start_date", "notes", "notes", ("notes",),
        ),
    )
    path = f"/calendars/visits/new/{ptid}?calendar_dialog=1&on=2026-12-10"
    page = client.get(path)
    assert page.status_code == 200, page.text
    wizard_id = _wizard_session_id(page)
    post_path = f"/{form.slug}/{ptid}?calendar_dialog=1&on=2026-12-10"

    first = _wizard_submit(client, post_path, wizard_id, transport="公用車")
    assert first.status_code == 200
    current_path = first.json()["next_url"]
    page = client.get(current_path)
    assert page.status_code == 200 and "迎え先" in page.text
    second = _wizard_submit(client, current_path, wizard_id, pickup="カレンダー入力")
    current_path = second.json()["next_url"]
    page = client.get(current_path)
    assert page.status_code == 200 and "開始日" in page.text
    third = _wizard_submit(client, current_path, wizard_id, start_date="2026-12-10")
    current_path = third.json()["next_url"]
    fourth = _wizard_submit(client, current_path, wizard_id, end_date="2026-12-12")
    current_path = fourth.json()["next_url"]
    fifth = _wizard_submit(client, current_path, wizard_id, notes="カレンダー保存")
    current_path = fifth.json()["next_url"]
    client.get(current_path)
    saved = _wizard_submit(client, current_path, wizard_id, action="confirm")

    assert saved.status_code == 200
    result = saved.json()
    assert result["summary_id"]
    assert result["edit_url"].endswith(f"/{ptid}/{result['summary_id']}")
    assert "next_url" not in result
    cleanup.append(result["summary_id"])


def test_wizard_errors_stay_with_their_page_and_confirmation_rechecks(client, wizard_probe, ptid):
    form = wizard_probe
    path = f"/{form.slug}/{ptid}?blank=1"
    page = client.get(path)
    wizard_id = _wizard_session_id(page)
    path, _ = _wizard_advance(client, path, wizard_id, transport="公用車")
    path, _ = _wizard_advance(client, path, wizard_id, pickup="迎え先")
    path, _ = _wizard_advance(client, path, wizard_id, start_date="2026-12-15")

    invalid_end = _wizard_submit(client, path, wizard_id, end_date="2026-12-12")
    assert invalid_end.status_code == 422
    invalid_form = _soup(invalid_end.text)
    assert field_value(invalid_form, "end_date") == "2026-12-12"
    assert _has_field_error(invalid_form, "end_date")

    path, _ = _wizard_advance(client, path, wizard_id, end_date="2026-12-18")
    path, _ = _wizard_advance(client, path, wizard_id, notes="日付を確認")
    change = _wizard_submit(client, path, wizard_id, action="change:start-date")
    assert change.status_code == 303, change.text
    path = change.headers["location"]
    changed_start = _wizard_submit(client, path, wizard_id, start_date="2026-12-20")
    assert changed_start.status_code == 303, changed_start.text
    path = changed_start.headers["location"]

    confirmation = _wizard_submit(client, path, wizard_id, action="confirm")
    assert confirmation.status_code == 422
    end_form = _soup(confirmation.text)
    assert field_value(end_form, "end_date") == "2026-12-18"
    assert _has_field_error(end_form, "end_date")


def test_wizard_confirmation_reparses_each_page_before_saving(client, wizard_probe, ptid):
    form = wizard_probe
    path, _review, wizard_id = _complete_wizard_probe(client, form, ptid)
    with db.app_cursor() as cur:
        cur.execute(
            "UPDATE wizard_session SET payload = jsonb_set(payload, '{values,end_date}', %s::jsonb) "
            "WHERE wizard_id = %s",
            (json.dumps("not-a-date"), wizard_id),
        )

    invalid = _wizard_submit(client, path, wizard_id, action="confirm")

    assert invalid.status_code == 422
    form_values = _soup(invalid.text)
    assert field_value(form_values, "end_date") == "not-a-date"
    assert _has_field_error(form_values, "end_date")


def test_parallel_wizard_sessions_keep_their_own_answers(client, wizard_probe, ptid):
    form = wizard_probe
    path = f"/{form.slug}/{ptid}?blank=1"
    first_start = client.get(path)
    second_start = client.get(path)
    first_id = _wizard_session_id(first_start)
    second_id = _wizard_session_id(second_start)
    assert first_id != second_id

    first_path, first_page = _wizard_advance(client, path, first_id, transport="公用車")
    second_path, second_page = _wizard_advance(client, path, second_id, transport="家族送迎")
    assert "迎え先" in first_page.text
    assert "家族への連絡" in second_page.text

    first_path, _ = _wizard_advance(client, first_path, first_id, pickup="回答A")
    second_path, _ = _wizard_advance(client, second_path, second_id, family_contact="回答B")
    first_path, _ = _wizard_advance(client, first_path, first_id, start_date="2026-12-10")
    second_path, _ = _wizard_advance(client, second_path, second_id, start_date="2026-12-11")
    first_path, _ = _wizard_advance(client, first_path, first_id, end_date="2026-12-12")
    second_path, _ = _wizard_advance(client, second_path, second_id, end_date="2026-12-13")
    first_path, first_review = _wizard_advance(client, first_path, first_id, notes="記録A")
    second_path, second_review = _wizard_advance(client, second_path, second_id, notes="記録B")
    assert "回答A" in first_review.text and "回答B" not in first_review.text
    assert "記録A" in first_review.text and "記録B" not in first_review.text
    assert "回答B" in second_review.text and "回答A" not in second_review.text
    assert "記録B" in second_review.text and "記録A" not in second_review.text


def test_expired_wizard_session_cannot_confirm_or_create_record(client, wizard_probe, ptid):
    form = wizard_probe
    path, _review, wizard_id = _complete_wizard_probe(client, form, ptid)
    with db.app_cursor() as cur:
        cur.execute(
            "UPDATE wizard_session SET expires_at = now() - interval '1 second' WHERE wizard_id = %s",
            (wizard_id,),
        )

    expired = _wizard_submit(client, path, wizard_id, action="confirm")
    assert expired.status_code == 409
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) AS count FROM summary WHERE form_type = %s AND ptid = %s", (form.key, ptid))
        assert cur.fetchone()["count"] == 0


def test_failed_wizard_save_rolls_back_and_keeps_session_available(
    client, wizard_probe, ptid, cleanup, monkeypatch,
):
    form = wizard_probe
    path, _review, wizard_id = _complete_wizard_probe(client, form, ptid)
    create_record = store.create

    def write_then_fail(form_type, resident_id, values, snapshot, provenance=None, *, cursor=None, **kwargs):
        create_record(
            form_type, resident_id, values, snapshot, provenance,
            cursor=cursor, **kwargs,
        )
        raise RuntimeError("test save failure")

    monkeypatch.setattr(store, "create", write_then_fail)
    with pytest.raises(RuntimeError, match="test save failure"):
        _wizard_submit(client, path, wizard_id, action="confirm")

    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) AS count FROM summary WHERE form_type = %s AND ptid = %s", (form.key, ptid))
        assert cur.fetchone()["count"] == 0
        cur.execute("SELECT count(*) AS count FROM wizard_session WHERE wizard_id = %s", (wizard_id,))
        assert cur.fetchone()["count"] == 1

    monkeypatch.setattr(store, "create", create_record)
    saved = _wizard_submit(client, path, wizard_id, action="confirm")
    assert saved.status_code == 303, saved.text
    with db.app_cursor() as cur:
        cur.execute("SELECT id FROM summary WHERE form_type = %s AND ptid = %s", (form.key, ptid))
        cleanup.extend(int(row["id"]) for row in cur.fetchall())


def test_foreign_browser_cannot_submit_and_confirmation_replay_is_single_use(
    client, wizard_probe, ptid, cleanup,
):
    form = wizard_probe
    path, _review, wizard_id = _complete_wizard_probe(client, form, ptid)
    original_browser = client.cookies.get("esona_browser_session")

    with TestClient(app) as another_browser:
        opened = another_browser.get(f"/{form.slug}/{ptid}?blank=1")
        assert opened.status_code == 200
        assert another_browser.cookies.get("esona_browser_session") != original_browser
        foreign_post = _wizard_submit(another_browser, path, wizard_id, action="confirm")
        assert foreign_post.status_code == 409

    other_target_path = path.replace(f"/{ptid}?", f"/{ptid + 1}?")
    mismatched_target = _wizard_submit(client, other_target_path, wizard_id, action="confirm")
    assert mismatched_target.status_code == 409

    confirmed = _wizard_submit(client, path, wizard_id, action="confirm")
    assert confirmed.status_code == 303, confirmed.text
    replayed = _wizard_submit(client, path, wizard_id, action="confirm")
    assert replayed.status_code == 409
    with db.app_cursor() as cur:
        cur.execute("SELECT id FROM summary WHERE form_type = %s AND ptid = %s", (form.key, ptid))
        saved_ids = [int(row["id"]) for row in cur.fetchall()]
    cleanup.extend(saved_ids)
    assert len(saved_ids) == 1


# ---- 退所時指導書: 看護サマリーから写す項目 ----------------------------------------

def _guidance_copied_text(html_text: str, key: str) -> str:
    """入力画面で、写した表示専用の項目に出ている文字。"""
    value = _soup(html_text).select_one(f'[data-calculated="{key}"]')
    assert value is not None, f"{key} の表示が見つからない"
    return value.get_text().strip()


def _saved_kango(ptid: int, cleanup: list[int], **values) -> int:
    summary_id = store.create("kango", ptid, values, {"basic": {}, "diseases": []})
    cleanup.append(summary_id)
    return summary_id


def _create_guidance(client, ptid: int, cleanup: list[int], **extra) -> int:
    response = client.post(
        summary_url("discharge_guidance", ptid),
        data={"written_on": "2026-12-01", "writer": "架空記載者", "医師名": "架空医師", **extra},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    match = re.search(r"/(\d+)(?:#saved)?$", response.headers["location"])
    assert match
    summary_id = int(match.group(1))
    cleanup.append(summary_id)
    return summary_id


def test_discharge_guidance_copies_latest_saved_nursing_summary_and_ignores_submitted_copy(client, ptid, cleanup):
    chosen = _saved_kango(
        ptid, cleanup, written_on="2026-08-10", allergy_drug="セフェム系", gezai_pico=True,
        gezai_pico_drops=10, gezai_pico_days="3", gezai_senno=True, gezai_senno_days="3日",
        fukuyaku=["粉砕", "その他"], vac_corona_date="2026-03-04",
    )
    # 後に作ったが記載日が古い看護サマリーは選ばない。
    _saved_kango(ptid, cleanup, written_on="2026-07-01", allergy_drug="卵")
    deleted = _saved_kango(ptid, cleanup, written_on="2026-09-01", allergy_drug="ペニシリン")
    assert store.delete(deleted, "kango", expected_version=store.get(deleted)["version"])
    _saved_kango(ptid + 1, cleanup, written_on="2026-10-01", allergy_drug="そば")

    page = client.get(summary_url("discharge_guidance", ptid))
    assert page.status_code == 200
    assert _guidance_copied_text(page.text, "kango_allergy_drug") == "セフェム系"
    source_values = store.get(chosen)["field_values"]
    for key in ("gezai_pico", "gezai_pico_drops", "fukuyaku", "vac_corona_date"):
        assert _guidance_copied_text(page.text, f"kango_{key}") == display(FORMS["kango"].all_fields[key], source_values[key])
    for other in ("卵", "ペニシリン", "そば"):
        assert other not in page.text
    rendered = _soup(page.text)
    # 写し元の看護サマリーの記載日が画面に出る（ほかの看護サマリーの記載日は出ない）。
    for hidden in rendered.select("script, style"):
        hidden.decompose()
    visible = rendered.get_text(" ")
    assert "2026/8/10" in visible
    assert "2026/7/1" not in visible

    summary_id = _create_guidance(client, ptid, cleanup, kango_allergy_drug="偽の値")
    saved = store.get(summary_id)
    assert saved["field_values"]["kango_allergy_drug"] == "セフェム系"
    for source_key in ("gezai_pico", "gezai_pico_drops", "gezai_senno_days", "fukuyaku", "vac_corona_date"):
        assert saved["field_values"][f"kango_{source_key}"] == store.get(chosen)["field_values"][source_key]
        assert type(saved["field_values"][f"kango_{source_key}"]) is type(store.get(chosen)["field_values"][source_key])
    assert saved["field_values"]["kango_gezai_senno_days"] == "3日"
    assert saved["field_values"]["医師名"] == "架空医師"
    assert saved["field_provenance"]["kango_allergy_drug"]["source_record_id"] == chosen
    assert saved["field_provenance"]["kango_allergy_drug"]["recorded_on"] == "2026-08-10"
    edit = client.get(summary_url("discharge_guidance", ptid, summary_id))
    printed = client.get(summary_url("discharge_guidance", ptid, summary_id, "print"))
    nursing_print = client.get(summary_url("kango", ptid, chosen, "print"))
    assert printed.status_code == nursing_print.status_code == 200
    nursing_soup = _soup(nursing_print.text)
    senno_days_cell = nursing_soup.select_one('[data-print-id="gezai_senno_days"]')
    assert senno_days_cell is not None
    assert senno_days_cell.select_one('[data-print-role="value"]').get_text(strip=True) == "3"
    assert senno_days_cell.select_one('[data-print-role="unit"]').get_text(strip=True) == "日"
    for key in ("gezai_pico_drops", "gezai_pico_days", "gezai_senno_days", "fukuyaku", "vac_corona_date"):
        assert _guidance_copied_text(edit.text, f"kango_{key}") == display(FORMS["kango"].all_fields[key], source_values[key])
        source_cell = nursing_soup.select_one(f'[data-print-id="{key}"]')
        target_cell = _soup(printed.text).select_one(f'[data-print-id="kango_{key}"]')
        assert source_cell is not None and target_cell is not None
        assert source_cell.get_text(strip=True)

        def values_and_units(cell):
            value = cell.select_one('[data-print-role="value"]')
            unit = cell.select_one('[data-print-role="unit"]')
            return value.get_text(strip=True), unit.get_text(strip=True) if unit else ""

        assert values_and_units(source_cell) == values_and_units(target_cell)
    invalid = {"kango_fukuyaku": "読めない選択肢", "kango_vac_corona_date": "20260304",
               "kango_gezai_pico": "読めないチェック", "kango_gezai_pico_drops": "読めない量"}
    legacy = store.create("discharge_guidance", ptid, invalid, {"basic": {}, "diseases": []})
    cleanup.append(legacy)
    legacy_edit = client.get(summary_url("discharge_guidance", ptid, legacy))
    legacy_print = client.get(summary_url("discharge_guidance", ptid, legacy, "print"))
    for key, value in invalid.items():
        assert _guidance_copied_text(legacy_edit.text, key) == value
        cell = _soup(legacy_print.text).select_one(f'[data-print-id="{key}"]')
        assert cell is not None and cell.select_one('[data-print-role="value"]').get_text(strip=True) == value


def test_new_guidance_save_uses_latest_nursing_values_including_false_and_zero(client, ptid, cleanup):
    _saved_kango(ptid, cleanup, written_on="2026-08-01", gezai_pico=True, gezai_pico_drops=10)
    assert client.get(summary_url("discharge_guidance", ptid)).status_code == 200
    source = _saved_kango(ptid, cleanup, written_on="2026-09-01", gezai_pico=False, gezai_pico_drops=0)
    summary_id = _create_guidance(client, ptid, cleanup)
    saved = store.get(summary_id)
    assert saved["field_values"]["kango_gezai_pico"] is False
    assert saved["field_values"]["kango_gezai_pico_drops"] == 0
    for key in ("kango_gezai_pico", "kango_gezai_pico_drops"):
        assert saved["field_provenance"][key]["status"] == "present"
        assert saved["field_provenance"][key]["source_record_id"] == source


def test_saved_discharge_guidance_keeps_copied_values_after_nursing_summary_changes(client, ptid, cleanup):
    source = _saved_kango(ptid, cleanup, written_on="2026-08-10", allergy_drug="セフェム系",
                          fukuyaku=["粉砕"], vac_corona_date="2026-03-04",
                          gezai_pico=False, gezai_pico_drops=0)
    summary_id = _create_guidance(client, ptid, cleanup)

    store.update(source, {"written_on": "2026-08-10", "allergy_drug": "変更後"}, {"basic": {}, "diseases": []},
                 expected_version=store.get(source)["version"])
    _saved_kango(ptid, cleanup, written_on="2026-11-01", allergy_drug="新しい値")

    edit = client.get(summary_url("discharge_guidance", ptid, summary_id))
    assert _guidance_copied_text(edit.text, "kango_allergy_drug") == "セフェム系"
    printed = client.get(summary_url("discharge_guidance", ptid, summary_id, "print"))
    assert printed.status_code == 200
    assert "セフェム系" in printed.text
    for later in ("変更後", "新しい値"):
        assert later not in edit.text
        assert later not in printed.text

    updated = client.post(
        summary_url("discharge_guidance", ptid, summary_id),
        data={"written_on": "2026-12-01", "writer": "架空記載者", "医師名": "直した医師名",
              "_save_version": _save_version(edit)},
        follow_redirects=False,
    )
    assert updated.status_code == 303, updated.text
    saved = store.get(summary_id)
    assert saved["field_values"]["医師名"] == "直した医師名"
    assert saved["field_values"]["kango_allergy_drug"] == "セフェム系"
    assert saved["field_values"]["kango_fukuyaku"] == ["粉砕"]
    assert saved["field_values"]["kango_vac_corona_date"] == "2026-03-04"
    assert saved["field_values"]["kango_gezai_pico"] is False
    assert saved["field_values"]["kango_gezai_pico_drops"] == 0
    assert saved["field_provenance"]["kango_allergy_drug"]["source_record_id"] == source

    fresh = client.get(summary_url("discharge_guidance", ptid))
    assert _guidance_copied_text(fresh.text, "kango_allergy_drug") == "新しい値"


def test_discharge_guidance_without_nursing_summary_leaves_copied_fields_empty(client, ptid, cleanup):
    assert store.latest(ptid, "kango") is None
    previous = store.create(
        "discharge_guidance", ptid,
        {"written_on": "2026-06-01", "kango_allergy_drug": "前回の値"}, {"basic": {}, "diseases": []},
    )
    cleanup.append(previous)

    page = client.get(summary_url("discharge_guidance", ptid))
    assert page.status_code == 200
    assert _guidance_copied_text(page.text, "kango_allergy_drug") == ""
    assert "前回の値" not in page.text

    summary_id = _create_guidance(client, ptid, cleanup)
    saved = store.get(summary_id)
    assert saved["field_values"].get("kango_allergy_drug") is None
    assert saved["field_provenance"]["kango_allergy_drug"]["status"] == "missing"


def _print_sections_by_heading(html_text: str) -> dict[str, str]:
    """印刷の区分ごとに、見出し → 区分の中の文字。"""
    sections: dict[str, str] = {}
    for section in _soup(html_text).select("section.report-section"):
        heading = section.select_one("h2.section-heading")
        if heading:
            sections[heading.get_text().strip()] = section.get_text(" ")
    return sections


def test_discharge_guidance_print_keeps_each_guidance_under_its_role_heading(client, ptid, cleanup):
    summary_id = _create_guidance(
        client, ptid, cleanup,
        指導内容_医師薬剤師="医師からの架空の指導",
        相談員名="架空相談員", 指導内容_相談員="相談員からの架空の指導",
        指導内容_介護支援専門員="ケアマネからの架空の指導",
    )

    printed = client.get(summary_url("discharge_guidance", ptid, summary_id, "print"))
    assert printed.status_code == 200
    sections = _print_sections_by_heading(printed.text)
    assert "医師からの架空の指導" in sections["医師・薬剤師"]
    assert "相談員からの架空の指導" in sections["相談員"]
    assert "ケアマネからの架空の指導" in sections["介護支援専門員"]
    assert "ケアマネからの架空の指導" not in sections["相談員"]


# ---- 看護師情報提供書: i-MEDIC からの取り込みと、受診予定から選んで写す項目 ----------------

def _radio_attrs(root, name: str, value: str) -> dict:
    radio = root.select_one(f'input[type="radio"][name="{name}"][value="{value}"]')
    assert radio is not None, f"{name}={value} の選択肢が無い"
    return radio.attrs


def _source_reference(html_text: str, key: str) -> str:
    """入力画面で、その項目に添えた出どころ（取り込み元・測定日）の文字。"""
    reference = _soup(html_text).select_one(f"#item-{key} .source-reference")
    return reference.get_text().strip() if reference else ""


def _dates_in(text: str) -> list[dt.date]:
    """表示の文字から、年・月・日の並んだ日付を読み取る（区切りの書式には依らない）。"""
    return [
        dt.date(int(year), int(month), int(day))
        for year, month, day in re.findall(r"(\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})", text)
    ]


# 取り込みの1行（summary_import.sql の返す列）。測定日は単位ごとに変え、各欄に自分の測定日が出ることを見分ける。
_NURSE_INFO_IMPORT_ROW = {
    "height_cm": 158.5, "height_date": "2026-08-03", "height_present": True,
    "weight_kg": 52.3, "weight_date": "2026-08-17", "weight_present": True,
    "bt": 36.7, "bt_date": "2026-09-02", "bt_time": "09:30", "bt_present": True,
    "bp_high": 132, "bp_high_date": "2026-09-04", "bp_high_present": True,
    "bp_low": 78, "bp_low_date": "2026-09-05", "bp_low_present": True,
    "pulse": 72, "pulse_date": "2026-09-06", "pulse_present": True,
    "spo2": 97, "spo2_date": "2026-09-07", "spo2_present": True,
    "reha_record_date": "2026-07-10", "reha_present": True,
}


@pytest.mark.parametrize(("speech_disorder", "presence"), [(1, "あり"), (0, "なし")])
def test_nurse_info_new_form_shows_imported_values_with_their_measured_dates(
    client, ptid, monkeypatch, speech_disorder, presence,
):
    basic_row = importer._fetch_basic_row(ptid)
    row = {**_NURSE_INFO_IMPORT_ROW, "speech_disorder": speech_disorder}
    monkeypatch.setattr(importer, "fetch", lambda requested, **_kw: importer.normalize_import(basic_row, row, []))

    page = client.get(summary_url("nurse_info", ptid) + "?blank=1")
    assert page.status_code == 200
    state = _soup(page.text)

    expected = {
        "height": (158.5, "height_date"), "weight": (52.3, "weight_date"), "vital_bt": (36.7, "bt_date"),
        "vital_bp_systolic": (132, "bp_high_date"), "vital_bp_diastolic": (78, "bp_low_date"),
        "vital_p": (72, "pulse_date"), "vital_spo2": (97, "spo2_date"),
    }
    for key, (value, date_column) in expected.items():
        assert float(field_value(state, key)) == value, key
        # 項目に添えた出どころに出る日付は、その単位に与えた測定日だけ（ほかの単位の測定日は出ない）。
        assert _dates_in(_source_reference(page.text, key)) == [
            dt.date.fromisoformat(row[date_column]),
        ], key
    assert field_value(state, "vital_date") == "2026-09-02"
    assert field_value(state, "vital_time") == "09:30"
    assert field_value(state, "gengo") == presence


def _saved_visit(ptid: int, cleanup: list[int], visit_date: str | None, hospital: str, department: str = "") -> int:
    values = {"visit_date": visit_date, "hospital": hospital, "department": department or None}
    summary_id = store.create("visit", ptid, values, {"basic": {}, "diseases": []})
    cleanup.append(summary_id)
    return summary_id


def _visits_around_today(ptid: int, cleanup: list[int]) -> dict[str, int]:
    today = dt.date.today()

    def day(offset: int) -> str:
        return (today + dt.timedelta(days=offset)).isoformat()

    visits = {
        "past": _saved_visit(ptid, cleanup, day(-5), "架空A病院", "眼科"),
        "far_past": _saved_visit(ptid, cleanup, day(-20), "架空D病院", "整形外科"),
        "later": _saved_visit(ptid, cleanup, day(10), "架空B病院", "外科"),
        "nearest": _saved_visit(ptid, cleanup, day(3), "架空C病院", "内科"),
    }
    _saved_visit(ptid + 1, cleanup, day(1), "他人の病院", "皮膚科")
    deleted = _saved_visit(ptid, cleanup, day(2), "削除した病院", "耳鼻科")
    assert store.delete(deleted, "visit", expected_version=store.get(deleted)["version"])
    return visits


def test_nurse_info_starts_with_the_nearest_upcoming_visit_copied(client, ptid, cleanup):
    visits = _visits_around_today(ptid, cleanup)
    page = client.get(summary_url("nurse_info", ptid))
    assert page.status_code == 200
    state = _soup(page.text)

    assert field_value(state, "_saved_record_choice") == str(visits["nearest"])
    assert field_value(state, "visit_date") == (dt.date.today() + dt.timedelta(days=3)).isoformat()
    assert field_value(state, "hospital") == "架空C病院"
    assert field_value(state, "department") == "内科"
    # 選べるのは、今日以降でいちばん近いものと、今日より前でいちばん近いものだけ。
    # 遠い受診予定（今日以降の2件目・今日より前の2件目）、他人の・削除した受診予定は出ない。
    assert set(_radio_values(state, "_saved_record_choice")) == {str(visits["nearest"]), str(visits["past"]), ""}
    for hidden in ("架空B病院", "架空D病院", "他人の病院", "削除した病院"):
        assert hidden not in page.text
    # 選ぶと写る値は、その受診予定の値。
    past = json.loads(_radio_attrs(state, "_saved_record_choice", str(visits["past"]))["data-copy-values"])
    assert past == {
        "visit_date": (dt.date.today() - dt.timedelta(days=5)).isoformat(),
        "hospital": "架空A病院", "department": "眼科",
    }
    none_choice = json.loads(_radio_attrs(state, "_saved_record_choice", "")["data-copy-values"])
    assert none_choice == {"visit_date": "", "hospital": "", "department": ""}


def test_nurse_info_starts_with_the_nearest_past_visit_when_none_is_upcoming(client, ptid, cleanup):
    today = dt.date.today()
    nearest = _saved_visit(ptid, cleanup, (today - dt.timedelta(days=1)).isoformat(), "架空E病院", "内科")
    _saved_visit(ptid, cleanup, (today - dt.timedelta(days=30)).isoformat(), "架空F病院", "外科")
    page = client.get(summary_url("nurse_info", ptid))
    state = _soup(page.text)
    assert field_value(state, "_saved_record_choice") == str(nearest)
    assert field_value(state, "hospital") == "架空E病院"
    assert _radio_values(state, "_saved_record_choice") == [str(nearest), ""]


def test_nurse_info_copies_the_same_visit_it_selects_even_if_visits_change_while_opening(
    client, ptid, cleanup, monkeypatch,
):
    today = dt.date.today()
    _saved_visit(ptid, cleanup, (today + dt.timedelta(days=7)).isoformat(), "架空G病院", "内科")
    real_list = store.list_for_resident
    reads = []

    def list_then_add_nearer_visit(requested):
        rows = real_list(requested)
        reads.append(requested)
        if len(reads) == 1:
            # 1回読んだ直後に、もっと近い受診予定が保存された。
            _saved_visit(ptid, cleanup, (today + dt.timedelta(days=1)).isoformat(), "架空H病院", "外科")
        return rows

    monkeypatch.setattr(store, "list_for_resident", list_then_add_nearer_visit)
    page = client.get(summary_url("nurse_info", ptid))
    assert page.status_code == 200
    state = _soup(page.text)
    selected = field_value(state, "_saved_record_choice")
    copied = json.loads(_radio_attrs(state, "_saved_record_choice", selected)["data-copy-values"])
    # 選ばれている受診予定と、入力欄に写した値が同じ記録のもの。
    assert {key: field_value(state, key) for key in copied} == copied
    assert copied["hospital"] == "架空G病院"


def test_nurse_info_keeps_corrected_copied_values_after_the_visit_changes(client, ptid, cleanup):
    visits = _visits_around_today(ptid, cleanup)
    # 送る記録は、選択肢に出ない遠い受診予定（今日以降の2件目）。絞り込みの外でも誤りにしない。
    later_date = (dt.date.today() + dt.timedelta(days=10)).isoformat()
    response = client.post(summary_url("nurse_info", ptid), data={
        "written_on": "2026-12-01", "writer": "架空看護師",
        "_saved_record_choice": str(visits["later"]),
        "visit_date": later_date, "hospital": "直した病院", "department": "外科",
    }, follow_redirects=False)
    assert response.status_code == 303, response.text
    summary_id = int(re.search(r"/(\d+)(?:#saved)?$", response.headers["location"]).group(1))
    cleanup.append(summary_id)

    saved = store.get(summary_id)
    assert saved["field_values"]["hospital"] == "直した病院"
    assert saved["field_values"]["visit_date"] == later_date
    assert saved["field_provenance"]["visit_date"]["source_record_id"] == visits["later"]
    assert saved["field_provenance"].get("hospital", {}).get("origin") != "saved_form"

    store.update(visits["later"], {"visit_date": "2027-01-20", "hospital": "変えた病院", "department": "外科"},
                 {"basic": {}, "diseases": []}, expected_version=store.get(visits["later"])["version"])
    edit = client.get(summary_url("nurse_info", ptid, summary_id))
    printed = client.get(summary_url("nurse_info", ptid, summary_id, "print"))
    assert edit.status_code == printed.status_code == 200
    assert field_value(_soup(edit.text), "hospital") == "直した病院"
    assert field_value(_soup(edit.text), "visit_date") == later_date
    assert "直した病院" in printed.text
    for changed in ("変えた病院", "2027/1/20"):
        assert changed not in edit.text
        assert changed not in printed.text


def test_nurse_info_print_excludes_internal_import_notes(client, ptid, cleanup):
    summary_id = store.create(
        "nurse_info", ptid,
        {"written_on": "2026-12-01", "weight": "53.4", "vital_date": "2026-11-29"},
        {"basic": {}, "diseases": []},
        {"weight": {
            "origin": "imedic", "source_label": "体重測定記録",
            "recorded_on": "2026-11-28", "date_kind": "測定日", "status": "present",
        }},
    )
    cleanup.append(summary_id)

    printed = client.get(summary_url("nurse_info", ptid, summary_id, "print"))
    assert printed.status_code == 200
    assert "53.4" in printed.text
    assert "2026/11/29" in printed.text
    assert "i-MEDIC（体重測定記録）" not in printed.text
    assert "2026/11/28" not in printed.text


def test_nurse_info_without_visits_can_be_entered_directly(client, ptid, cleanup):
    assert not [row for row in store.list_for_resident(ptid) if row["form_type"] == "visit"]
    page = client.get(summary_url("nurse_info", ptid))
    assert page.status_code == 200
    state = _soup(page.text)
    # 「選ばない」（値が空の選択肢）が実際に選ばれている。何も選ばれていない状態とは区別する。
    choices = _radio_values(state, "_saved_record_choice")
    checked = field_values(state, "_saved_record_choice")
    assert choices == [""]
    assert checked == [""]
    assert field_value(state, "hospital") == field_value(state, "department") == field_value(state, "visit_date") == ""

    response = client.post(summary_url("nurse_info", ptid), data={
        "written_on": "2026-12-01", "writer": "架空看護師", "_saved_record_choice": "",
        "hospital": "直接入れた病院",
    }, follow_redirects=False)
    assert response.status_code == 303, response.text
    summary_id = int(re.search(r"/(\d+)(?:#saved)?$", response.headers["location"]).group(1))
    cleanup.append(summary_id)
    assert store.get(summary_id)["field_values"]["hospital"] == "直接入れた病院"


def test_saved_record_choice_works_for_any_form_by_declaration(ptid, cleanup):
    from app.forms.saved_form_copy import (
        SavedFormCopy, SavedRecordChoice, copy_saved_values_for_new_form, validate_saved_form_copies,
    )

    probe = FormDefinition(
        schema=FormSchema("choice_probe", "選んで写す見本", "", (
            FieldDefinition("written_on", "記載日", "date"),
            FieldDefinition("memo", "メモ"),
        )),
        saved_form_copy=SavedFormCopy(
            source_form="kango", fields=(("memo", "allergy_drug"),),
            choice=SavedRecordChoice(date_field="written_on", candidates="nearest_before_and_after_today"),
        ),
    )
    forms = {**FORM_DEFINITIONS, "choice_probe": probe}
    validate_saved_form_copies(forms)
    today = dt.date(2026, 12, 10)
    _saved_kango(ptid, cleanup, written_on="2026-11-20", allergy_drug="値W")
    past = _saved_kango(ptid, cleanup, written_on="2026-12-09", allergy_drug="値X")
    nearest = _saved_kango(ptid, cleanup, written_on="2026-12-12", allergy_drug="値Y")
    newest = _saved_kango(ptid, cleanup, written_on="2026-12-15", allergy_drug="値Z")

    values: dict[str, Any] = {}
    provenance, view = copy_saved_values_for_new_form(probe, ptid, values, forms, today=today)
    assert provenance == {}
    assert values["memo"] == "値Y"
    # 遠い記録（値W・値Z）は選択肢に出ない。
    assert [option["value"] for option in view["options"]] == [str(nearest), str(past)]
    assert [option["value"] for option in view["options"] if option["checked"]] == [str(nearest)]
    assert not view["none_option"]["checked"]

    # 今日以降の記録が無い日には、今日より前でいちばん近い記録を最初に選ぶ。
    later_day = dt.date(2026, 12, 20)
    values = {}
    _provenance, view = copy_saved_values_for_new_form(probe, ptid, values, forms, today=later_day)
    assert values["memo"] == "値Z"
    assert [option["value"] for option in view["options"]] == [str(newest)]
    assert [option["value"] for option in view["options"] if option["checked"]] == [str(newest)]


def test_nursing_print_shows_unchecked_laxatives_with_unchecked_state_selector(client, ptid, cleanup):
    """看護サマリーの下剤4種は、未チェック(False)のとき data-print-state="unchecked" で「なし」と出る。"""
    summary_id = _saved_kango(
        ptid, cleanup, written_on="2026-11-19",
        gezai_pico=False, gezai_senno=False, gezai_mg=False, gezai_zayaku=False,
    )
    printed = client.get(summary_url("kango", ptid, summary_id, "print"))
    assert printed.status_code == 200
    soup = _soup(printed.text)
    for key in ("gezai_pico", "gezai_senno", "gezai_mg", "gezai_zayaku"):
        cells = soup.select(f'[data-print-id="{key}"][data-print-state="unchecked"]')
        assert len(cells) == 1, key
        assert cells[0]["data-print-part"] == "presence"
        assert cells[0].select_one('[data-print-role="value"]').get_text(strip=True) == "なし"


def test_specified_disease_print_shows_unchecked_items_with_unchecked_state_selector(client, ptid, cleanup):
    """特定疾患の書式関数で、未チェック(False)・チェック済み(True)・未入力(None)が CSS セレクタで区別できる。"""
    summary_id = store.create(
        "specified_disease", ptid,
        {
            "treatment_from": "2024-03-10",
            "treatment_to": "2024-03-12",
            "urine_test": False,
            "blood_test": True,
            "other_test": None,
            "lactec_d_used": False,
            "lactec_used": False,
            "ceftriaxone_used": False,
            "unasyn_used": False,
            "other_infusion_used": False,
            "oxygen_used": False,
            "nebulizer_used": False,
            "other_procedure_used": False,
        },
        {"basic": {}, "diseases": []},
    )
    cleanup.append(summary_id)
    printed = client.get(summary_url("specified_disease", ptid, summary_id, "print"))
    assert printed.status_code == 200
    soup = _soup(printed.text)

    for key in (
        "urine_test", "lactec_d_used", "lactec_used", "ceftriaxone_used",
        "unasyn_used", "other_infusion_used", "oxygen_used", "nebulizer_used", "other_procedure_used",
    ):
        cells = soup.select(f'[data-print-id="{key}"][data-print-state="unchecked"]')
        assert len(cells) == 1, key
        assert cells[0].select_one('[data-print-role="value"]').get_text(strip=True) == "なし"

    checked_cells = soup.select('[data-print-id="blood_test"][data-print-state="filled"]')
    assert len(checked_cells) == 1
    assert checked_cells[0].select_one('[data-print-role="value"]').get_text(strip=True) == "実施"
    assert soup.select_one('[data-print-id="other_test"]')["data-print-state"] == "empty"


def test_discharge_guidance_print_shows_unchecked_copied_laxatives_even_when_amounts_empty(client, ptid, cleanup):
    """退所時指導書で写した下剤4種が False で量・日数が空のときも、使用の欄が「なし」と出る。"""
    summary_id = store.create(
        "discharge_guidance", ptid,
        {
            "written_on": "2026-11-20",
            "kango_gezai_pico": False,
            "kango_gezai_senno": False,
            "kango_gezai_mg": False,
            "kango_gezai_zayaku": False,
        },
        {"basic": {}, "diseases": []},
    )
    cleanup.append(summary_id)
    printed = client.get(summary_url("discharge_guidance", ptid, summary_id, "print"))
    assert printed.status_code == 200
    soup = _soup(printed.text)
    for key in ("kango_gezai_pico", "kango_gezai_senno", "kango_gezai_mg", "kango_gezai_zayaku"):
        cells = soup.select(f'[data-print-id="{key}"][data-print-state="unchecked"]')
        assert len(cells) == 1, key
        assert cells[0].select_one('[data-print-role="value"]').get_text(strip=True) == "なし"


# ---- 退所連絡票 -------------------------------------------------------------

_DISCHARGE_WHERE = "r.syurui_cd = '52' AND r.del_flg = 0 AND r.date_e < DATE '3000-01-01'"


def test_discharge_contact_imports_the_selected_discharge_and_the_ward_of_that_day():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        # 同じ人に別の退所があり、後の利用で別の病棟に入った退所。今の病床や別の退所を読むと値が変わる。
        cur.execute(f"""
            SELECT r.ptid, r.rireki_id::text AS record_id, r.date_e, to_char(r.time_e, 'HH24:MI') AS time_e,
                   BTRIM(r.next_kkn_name) AS facility, m.byoutou_name
            FROM ktbl_riyorireki r
            JOIN tbl_bedj b ON b.ptid = r.ptid AND b.rec_sts = '0' AND b.byoutou_id > 0
             AND r.date_e BETWEEN b.ent_date AND b.out_date
            JOIN tbl_byoutou_m m ON m.byoutou_id = b.byoutou_id
            WHERE {_DISCHARGE_WHERE} AND r.next_kbn = 3 AND BTRIM(r.next_kkn_name) <> ''
              AND m.byoutou_name IN ('２Fフロア', '３Fフロア', '４Fフロア')
              AND EXISTS (SELECT 1 FROM ktbl_riyorireki o WHERE o.ptid = r.ptid AND o.syurui_cd = '52'
                          AND o.del_flg = 0 AND o.date_e < DATE '3000-01-01' AND o.date_e > r.date_e)
              AND EXISTS (SELECT 1 FROM tbl_bedj c WHERE c.ptid = r.ptid AND c.rec_sts = '0' AND c.byoutou_id > 0
                          AND c.ent_date > r.date_e AND c.byoutou_id <> b.byoutou_id)
            ORDER BY r.date_e DESC, r.ptid
            LIMIT 1
        """)
        expected = cur.fetchone()
        assert expected is not None, "条件に合う退所が imedic_dev に必要です"
        cur.execute("SELECT pt_name FROM tbl_ptinf WHERE ptid = %s", (expected["ptid"],))
        name = cur.fetchone()["pt_name"]

    actual = importer.fetch_discharge_contact_import(int(expected["ptid"]), expected["record_id"])

    values = {key: item.value for key, item in actual.items.items()}
    keys = importer.DischargeContactImportKey
    assert values[keys.RESIDENT_NAME] == name
    assert values[keys.FLOOR] == {"２Fフロア": "2F", "３Fフロア": "3F", "４Fフロア": "4F"}[expected["byoutou_name"]]
    assert values[keys.DISCHARGE_DATE] == expected["date_e"].isoformat()
    assert values[keys.DISCHARGE_TIME] == expected["time_e"]
    assert values[keys.DESTINATION_KIND] == "医療機関入院"
    assert values[keys.DESTINATION_NAME] == expected["facility"]


def test_discharge_contact_floor_is_empty_without_a_bed_on_the_discharge_day():
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        # 退所日を含む病床が無く、直前に終わった病床の病棟がフロアに変換できる退所。その病床を読むとフロアが出る。
        cur.execute(f"""
            SELECT r.ptid, r.rireki_id::text AS record_id
            FROM ktbl_riyorireki r
            JOIN LATERAL (SELECT b.byoutou_id FROM tbl_bedj b
                          WHERE b.ptid = r.ptid AND b.rec_sts = '0' AND b.byoutou_id > 0 AND b.ent_date <= r.date_e
                          ORDER BY b.ent_date DESC, b.bed_ymd DESC, b.ioid DESC, b.io_seq DESC
                          LIMIT 1) previous ON TRUE
            JOIN tbl_byoutou_m m ON m.byoutou_id = previous.byoutou_id
            WHERE {_DISCHARGE_WHERE}
              AND m.byoutou_name IN ('新館１Fフロア', '２Fフロア', '３Fフロア', '４Fフロア')
              AND NOT EXISTS (SELECT 1 FROM tbl_bedj c WHERE c.ptid = r.ptid AND c.rec_sts = '0'
                              AND c.byoutou_id > 0 AND r.date_e BETWEEN c.ent_date AND c.out_date)
            ORDER BY r.date_e DESC, r.ptid
            LIMIT 1
        """)
        row = cur.fetchone()
    assert row is not None, "条件に合う退所が imedic_dev に必要です"

    actual = importer.fetch_discharge_contact_import(int(row["ptid"]), row["record_id"])

    assert actual.items[importer.DischargeContactImportKey.FLOOR].value is None


@pytest.mark.parametrize("condition", [
    "r.syurui_cd = '52' AND r.del_flg = 1 AND r.date_e < DATE '3000-01-01'",
    "r.syurui_cd IN ('22', '25') AND r.del_flg = 0 AND r.date_e < DATE '3000-01-01'",
    "r.syurui_cd = '52' AND r.del_flg = 0 AND r.date_e = DATE '3000-01-01'",
], ids=["cancelled", "short-stay", "in-residence"])
def test_discharge_contact_refuses_records_that_are_not_a_valid_discharge(condition):
    assert db.config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:
        # rireki_id は利用者をまたいで重なることがあるので、同じ組に有効な退所が無い行を選ぶ。
        cur.execute(f"""
            SELECT r.ptid, r.rireki_id::text AS record_id FROM ktbl_riyorireki r
            WHERE {condition} AND NOT EXISTS (
                SELECT 1 FROM ktbl_riyorireki o WHERE o.ptid = r.ptid AND o.rireki_id = r.rireki_id
                AND o.syurui_cd = '52' AND o.del_flg = 0 AND o.date_e < DATE '3000-01-01')
            LIMIT 1
        """)
        row = cur.fetchone()
    assert row is not None
    with pytest.raises(LookupError):
        importer.fetch_discharge_contact_import(int(row["ptid"]), row["record_id"])


def _mock_discharge_queries(monkeypatch, *, address=None):
    """退所の予定と利用者の基本情報を架空の値に差し替える。返す dict を書き換えると i-MEDIC の値が変わる。"""
    ptid, record_id = 80999992, "99101"
    record = {
        "discharge_date": dt.date(2026, 8, 5), "discharge_time": "09:05", "next_kbn": 3,
        "next_facility": "架空病院", "byoutou_name": "２Fフロア",
    }
    basic = {
        "ptid": ptid, "resident_number": "722", "pt_name": "架空退所者", "pt_kana": "ｶｸｳ",
        "pt_birthday": dt.date(1940, 1, 2), "age": 86, "sex_code": "1", "address": address,
    }
    real_query = db.imedic_query

    def query(sql_file, **params):
        if sql_file == "discharge_record.sql":
            return [dict(record)] if (params["ptid"], params["record_id"]) == (ptid, record_id) else []
        if sql_file == "summary_basic_batch.sql" and params["ptids"] == [ptid]:
            return [{**basic, "key_ptid": ptid, "key_as_of_date": params["as_of_dates"][0]}]
        if sql_file == "calendar_discharges.sql":
            return [{"ptid": ptid, "rireki_id": record_id, "calendar_date": record["discharge_date"],
                     "discharge_time": dt.time(9, 5), "resident_name": basic["pt_name"]}]
        return real_query(sql_file, **params)

    monkeypatch.setattr(db, "imedic_query", query)
    return ptid, record_id, record


@pytest.mark.parametrize(("code", "expected"), [(0, None), (None, None), (99, "未確認（コード 99）")])
def test_discharge_contact_destination_kind_without_a_known_name(monkeypatch, code, expected):
    # imedic_dev の有効な退所には空欄のコードの行が無いため、問い合わせの結果を差し替える。
    ptid, record_id, record = _mock_discharge_queries(monkeypatch)
    record["next_kbn"] = code

    actual = importer.fetch_discharge_contact_import(ptid, record_id)

    assert actual.items[importer.DischargeContactImportKey.DESTINATION_KIND].value == expected


def _discharge_path(ptid, record_id) -> str:
    return f"/calendars/discharges/records/{ptid}/{record_id}?calendar_dialog=1"


def _create_discharge_contact(client, cleanup, ptid, record_id, answers_by_page) -> int:
    path = _discharge_path(ptid, record_id)
    url, _, wizard_id = _calendar_wizard_review(client, path, client.get(path), answers_by_page)
    summary_id = _calendar_wizard_confirm(client, url, wizard_id)["summary_id"]
    cleanup.append(summary_id)
    return summary_id


def _discharge_print(client, ptid, summary_id) -> BeautifulSoup:
    printed = client.get(summary_url("discharge_contact", ptid, summary_id, "print"))
    assert printed.status_code == 200, printed.text
    return _soup(printed.text)


def _print_values(soup, print_id: str) -> list[str]:
    return [value.get_text() for value in soup.select(f'[data-print-id="{print_id}"] .print-value')]


@pytest.mark.parametrize(("value", "expected"), [
    ("10:00", ("AM", "10:00")),
    ("14:00", ("PM", "2:00")),
    ("12:00", ("PM", "12:00")),
    ("00:30", ("AM", "12:30")),
    ("", ("", "")),
])
def test_format_12h_time_splits_meridiem_and_clock(value, expected):
    assert format_12h_time(value) == expected


def test_discharge_contact_is_created_from_the_calendar_and_keeps_the_saved_values(client, monkeypatch, cleanup):
    ptid, record_id, record = _mock_discharge_queries(monkeypatch)
    grid = _soup(client.get("/calendars/discharges/month?month=2026-08").text)
    path = grid.select_one("[data-calendar-edit]")["href"] + "?calendar_dialog=1"

    opened = client.get(path)
    assert opened.status_code == 200, opened.text
    assert store.by_external_key("discharge_contact", ptid, record_id) is None

    long_text = "長" * 1000
    url, review, wizard_id = _calendar_wizard_review(client, path, opened, {
        "discharge": {"discharge_transport": "家族", "discharge_transport_note": long_text,
                      "destination_name": "改ざん", "discharge_time": "23:59"},
        "repeat-notes": {"repeat_use": "あり", "notes": long_text},
    })
    shown = {key: _soup(review.text).select_one(f'[data-calculated="{key}"]').get_text() for key in (
        "resident_id", "resident_name", "resident_floor", "destination_kind", "destination_name")}
    assert shown == {"resident_id": "722", "resident_name": "架空退所者", "resident_floor": "2F",
                     "destination_kind": "医療機関入院", "destination_name": "架空病院"}

    # 画面を開いた後に i-MEDIC が変わっても、開いた時点の値を保存する。
    record.update(discharge_time="14:30", next_kbn=1, next_facility=None)
    summary_id = _calendar_wizard_confirm(client, url, wizard_id)["summary_id"]
    cleanup.append(summary_id)
    values = store.get(summary_id)["field_values"]
    assert values["discharge_time"] == "09:05"
    assert values["destination_name"] == "架空病院"
    assert values["discharge_transport_note"] == long_text
    assert values["notes"] == long_text

    reopened = client.get(path)
    url, _ = _calendar_wizard_advance(
        client, path, _wizard_session_id(reopened), summary_id=summary_id,
        _wizard_action="change:repeat-notes",
    )
    wizard_id = _wizard_session_id(reopened)
    url, _ = _calendar_wizard_advance(
        client, url, wizard_id, summary_id=summary_id, repeat_use="あり", notes="直した備考",
    )
    _calendar_wizard_confirm(client, url, wizard_id, summary_id=summary_id)

    saved = store.by_external_key("discharge_contact", ptid, record_id)
    assert saved["id"] == summary_id
    assert saved["field_values"]["notes"] == "直した備考"
    assert saved["field_values"]["discharge_time"] == "14:30"
    with db.app_cursor() as cur:
        cur.execute("SELECT field_values FROM summary_revision WHERE summary_id = %s", (summary_id,))
        assert [row["field_values"]["notes"] for row in cur.fetchall()] == [long_text]

    copied = _soup(client.get(path).text).select_one("[data-copy-text]").get_text()
    for value in ("722", "14:30", "居宅", "直した備考"):
        assert value in copied


def _print_document_rows(copy) -> list[list[str]]:
    """書類の表の、見出しを除く行ごとの欄の文字。"""
    rows = copy.select('[data-print-id="discharge-contact-documents"] > [data-print-role="row"]')[1:]
    return [[cell.get_text(strip=True) for cell in row.select('[data-print-role="cell"]')] for row in rows]


def test_discharge_contact_prints_only_the_requested_documents(client, monkeypatch, cleanup):
    ptid, record_id, _ = _mock_discharge_queries(monkeypatch)
    summary_id = _create_discharge_contact(client, cleanup, ptid, record_id, {
        "discharge": {"discharge_transport": "家族"},
        "documents": {"request_medicine": "1", "request_care_summary": "1"},
    })
    requested = {"request_medicine", "request_care_summary"}
    fields = FORM_DEFINITIONS["discharge_contact"].schema.fields
    documents = [f.key for f in fields if f.kind == "check"]
    names = [f.label for f in fields if f.key in requested]

    path = _discharge_path(ptid, record_id)
    reopened = client.get(path)
    url, page = _calendar_wizard_advance(
        client, path, _wizard_session_id(reopened), summary_id=summary_id, _wizard_action="change:documents",
    )
    soup = _soup(page.text)
    assert {key for key in documents if field_value(soup, key)} == requested

    printed = _discharge_print(client, ptid, summary_id)
    for copy in printed.select('[data-print-role="copy"]'):
        rows = _print_document_rows(copy)
        # 依頼した書類を上から詰め、手書きで足せるよう残りの行は空で出す。
        assert [row[2] for row in rows[:2]] == names
        assert all(row[0] and row[1] for row in rows[:2])
        assert rows[2:] and not any(text for row in rows[2:] for text in row)
    assert printed.select_one('[data-print-id="transport-sheet"]') is None


def test_discharge_contact_prints_blank_document_rows_without_requests(client, monkeypatch, cleanup):
    ptid, record_id, _ = _mock_discharge_queries(monkeypatch)
    path = _discharge_path(ptid, record_id)
    url, _, wizard_id, page_keys = _calendar_wizard_trace(client, path, client.get(path), {
        "discharge": {"discharge_transport": "家族"},
    })
    assert "document-notes" not in page_keys
    summary_id = _calendar_wizard_confirm(client, url, wizard_id)["summary_id"]
    cleanup.append(summary_id)

    printed = _discharge_print(client, ptid, summary_id)

    for copy in printed.select('[data-print-role="copy"]'):
        rows = _print_document_rows(copy)
        assert rows and not any(text for row in rows for text in row)
    review = _soup(client.get(path).text)
    assert review.select_one('[data-print-id="review-document-notes"]') is None
    assert printed.select_one('[data-print-id="discharge-contact-notes"]') is not None


def _change_discharge_page(client, path, summary_id, page_key):
    """保存済みの記録の見直しから page_key のページを開き、URL・ページ・ウィザードIDを返す。"""
    wizard_id = _wizard_session_id(client.get(path))
    url, page = _calendar_wizard_advance(
        client, path, wizard_id, summary_id=summary_id, _wizard_action=f"change:{page_key}",
    )
    return url, page, wizard_id


def _note_inputs(page) -> set[str]:
    return {node["name"] for node in _soup(page.text).select('[name$="_note"][name^="request_"]')}


def test_discharge_contact_asks_notes_only_for_requested_documents_and_prints_them(client, monkeypatch, cleanup):
    ptid, record_id, _ = _mock_discharge_queries(monkeypatch)
    path = _discharge_path(ptid, record_id)
    url, page, wizard_id = _calendar_wizard_page(client, path, client.get(path), "document-notes", {
        "documents": {"request_medicine": "1", "request_care_summary": "1"},
    })
    assert _note_inputs(page) == {"request_medicine_note", "request_care_summary_note"}
    url, page = _calendar_wizard_advance(client, url, wizard_id, request_medicine_note="架空の7日分")
    while "data-wizard-review" not in page.text:
        url, page = _calendar_wizard_advance(client, url, wizard_id)
    summary_id = _calendar_wizard_confirm(client, url, wizard_id)["summary_id"]
    cleanup.append(summary_id)

    printed = _discharge_print(client, ptid, summary_id)
    # 2部は同じ紙の区分の中にあり、それぞれの部で付記を読む。
    copies = printed.select('[data-print-id="discharge-contact-sheet"] > [data-print-role="copy"]')
    assert len(copies) == 2
    for copy in copies:
        assert [row[3] for row in _print_document_rows(copy)[:2]] == ["架空の7日分", ""]
    assert "架空の7日分" not in _soup(client.get(path).text).select_one("[data-copy-text]").get_text()

    # 選択を外すと印刷に出ず、付記の値は残る。選び直すと、残っていた付記が入ったページを尋ねる。
    url, page, wizard_id = _change_discharge_page(client, path, summary_id, "documents")
    url, page = _calendar_wizard_advance(
        client, url, wizard_id, summary_id=summary_id, request_care_summary="1",
    )
    assert "data-wizard-review" in page.text
    _calendar_wizard_confirm(client, url, wizard_id, summary_id=summary_id)
    assert "架空の7日分" not in _discharge_print(client, ptid, summary_id).get_text()
    assert store.get(summary_id)["field_values"]["request_medicine_note"] == "架空の7日分"

    url, page, wizard_id = _change_discharge_page(client, path, summary_id, "documents")
    url, page = _calendar_wizard_advance(
        client, url, wizard_id, summary_id=summary_id, request_care_summary="1", request_medicine="1",
    )
    assert 'data-wizard-page="document-notes"' in page.text
    assert field_value(_soup(page.text), "request_medicine_note") == "架空の7日分"


@pytest.mark.parametrize(("answers", "warned"), [
    ({"documents": {"request_medicine": "1"}}, True),
    ({"documents": {"request_medicine": "1"}, "document-notes": {"request_medicine_note": "架空の付記"}}, False),
    ({"documents": {"request_care_summary": "1"}}, False),
])
def test_discharge_contact_review_warns_of_an_empty_note_without_blocking_the_save(
    client, monkeypatch, cleanup, answers, warned,
):
    ptid, record_id, _ = _mock_discharge_queries(monkeypatch)
    path = _discharge_path(ptid, record_id)
    url, review, wizard_id = _calendar_wizard_review(client, path, client.get(path), answers)

    group = _soup(review.text).select_one('[data-print-id="review-document-notes"]')
    assert bool(group.select(".msg--warning")) == warned

    summary_id = _calendar_wizard_confirm(client, url, wizard_id)["summary_id"]
    cleanup.append(summary_id)
    assert store.get(summary_id) is not None


def test_discharge_contact_transport_ticket_starts_with_the_discharge_and_prints_on_its_own_sheet(
    client, monkeypatch, cleanup,
):
    ptid, record_id, _ = _mock_discharge_queries(monkeypatch)
    path = _discharge_path(ptid, record_id)
    answers = {"discharge": {"discharge_transport": "公用車"}}
    url, page, wizard_id = _calendar_wizard_page(client, path, client.get(path), "dropoff", answers)
    soup = _soup(page.text)
    assert field_value(soup, "dropoff_departure_date") == "2026-08-05"
    assert field_value(soup, "dropoff_departure_time") == "09:05"
    assert field_value(soup, "dropoff_destination") == "架空病院"

    ticket = {
        "dropoff_departure_date": "2026-08-06", "dropoff_departure_time": "09:05",
        "dropoff_destination": "架空病院", "dropoff_wheelchair": "リクライニング",
        "dropoff_companions": "架空同乗者", "dropoff_notes": "架空の送迎備考",
    }
    url, page = _calendar_wizard_advance(client, url, wizard_id, **ticket)
    while "data-wizard-review" not in page.text:
        url, page = _calendar_wizard_advance(client, url, wizard_id)
    summary_id = _calendar_wizard_confirm(client, url, wizard_id)["summary_id"]
    cleanup.append(summary_id)

    printed = _discharge_print(client, ptid, summary_id)
    sheet = printed.select_one('[data-print-id="transport-sheet"]')
    assert sheet is not None
    assert not sheet.find_parent(attrs={"data-print-id": "discharge-contact-sheet"})
    assert _print_values(printed, "dropoff-ticket-departure-date") == ["2026", "8", "6", "木"]
    assert _print_values(printed, "dropoff-ticket-departure-time") == ["9:05"]
    upper = printed.select_one('[data-print-id="discharge-contact-upper"]')
    assert [el.get_text() for el in upper.select('[data-print-id="discharge-contact-date"] .print-value')] == [
        "令和", "8", "8", "5", "水",
    ]
    assert [el.get_text() for el in upper.select('[data-print-id="discharge-contact-time"] .print-value')] == [
        "AM", "9:05",
    ]
    marks = {
        option.select_one(".print-choice-label").get_text(): option.select_one(".print-choice-mark").get_text()
        for option in printed.select('[data-print-id="dropoff-ticket-wheelchair"] .print-option')
    }
    # 選んだ車椅子の印だけが、ほかの選択肢の印と違う。
    assert [label for label, mark in marks.items() if list(marks.values()).count(mark) == 1] == ["リクライニング"]
    assert _print_values(printed, "dropoff-ticket-destination") == ["架空病院"]
    assert _print_values(printed, "dropoff-ticket-companions") == ["架空同乗者"]
    assert _print_values(printed, "dropoff-ticket-notes") == ["架空の送迎備考"]
    assert _print_values(printed, "dropoff-ticket-resident-name") == ["架空退所者"]
    assert _print_values(printed, "dropoff-ticket-floor") == ["2"]
    assert _print_values(printed, "dropoff-ticket-resident-id") == ["722"]
    assert not any(_print_values(printed, "dropoff-ticket-driver"))
    assert not any(_print_values(printed, "dropoff-ticket-recipient"))


def test_discharge_contact_destination_starts_empty_without_a_name_and_can_take_the_address(client, monkeypatch):
    ptid, record_id, record = _mock_discharge_queries(monkeypatch, address="架空県架空市1-2")
    record["next_facility"] = None
    path = _discharge_path(ptid, record_id)

    _, page, _ = _calendar_wizard_page(
        client, path, client.get(path), "dropoff", {"discharge": {"discharge_transport": "公用車"}},
    )

    soup = _soup(page.text)
    assert field_value(soup, "dropoff_destination") == ""
    button = soup.select_one("button[data-copy-values]")
    assert json.loads(button["data-copy-values"]) == {"dropoff_destination": "架空県架空市1-2"}


def test_discharge_contact_ticket_is_edited_directly_and_hidden_for_other_transport(
    client, monkeypatch, cleanup,
):
    ptid, record_id, _ = _mock_discharge_queries(monkeypatch)
    summary_id = _create_discharge_contact(client, cleanup, ptid, record_id, {
        "discharge": {"discharge_transport": "公用車"},
    })
    path = _discharge_path(ptid, record_id)

    def change(page_key, **answers):
        reopened = client.get(path)
        wizard_id = _wizard_session_id(reopened)
        url, page = _calendar_wizard_advance(
            client, path, wizard_id, summary_id=summary_id, _wizard_action=f"change:{page_key}",
        )
        assert f'data-wizard-page="{page_key}"' in page.text
        url, page = _calendar_wizard_advance(client, url, wizard_id, summary_id=summary_id, **answers)
        assert "data-wizard-review" in page.text
        _calendar_wizard_confirm(client, url, wizard_id, summary_id=summary_id)
        return page

    change("dropoff", dropoff_departure_date="2026-08-05", dropoff_departure_time="09:05",
           dropoff_destination="直した行き先")
    assert store.get(summary_id)["field_values"]["dropoff_destination"] == "直した行き先"

    review = change("discharge", discharge_transport="家族")

    assert _soup(review.text).select_one('[data-print-id="review-dropoff"]') is None
    assert _discharge_print(client, ptid, summary_id).select_one('[data-print-id="transport-sheet"]') is None
    assert store.get(summary_id)["field_values"]["dropoff_destination"] == "直した行き先"


_DISCHARGE_MESSAGE_VALUES = {
    "resident_id": "721", "resident_name": "架空利用者", "resident_floor": "2F",
    "discharge_date": "2026-08-05", "discharge_time": "09:05",
    "discharge_transport": "家族", "discharge_transport_note": "長男の車",
    "destination_kind": "医療機関入院", "destination_name": "架空病院",
    "pre_discharge_visit": "事前訪問の予定", "post_discharge_visit": "事後訪問の予定",
    "pre_discharge_liaison": "連携の予定", "care_conference": "会議の予定",
    "repeat_use": "あり", "notes": "架空の伝達事項",
}


def test_discharge_contact_message_contains_the_saved_values():
    message = FORM_DEFINITIONS["discharge_contact"].hooks.copy_message(_DISCHARGE_MESSAGE_VALUES)

    for key, value in _DISCHARGE_MESSAGE_VALUES.items():
        if key not in ("discharge_date", "discharge_time"):
            assert value in message, key
    assert "2026/8/5 9:05" in message
    assert "（架空病院）" in message


def test_discharge_contact_message_omits_empty_optional_lines_but_keeps_notes():
    form = FORM_DEFINITIONS["discharge_contact"]
    optional = ("pre_discharge_visit", "post_discharge_visit", "pre_discharge_liaison",
                "care_conference", "repeat_use")
    empty = {**_DISCHARGE_MESSAGE_VALUES, **{key: "" for key in (*optional, "destination_name", "notes")}}

    full_lines = form.hooks.copy_message(_DISCHARGE_MESSAGE_VALUES).splitlines()
    message = form.hooks.copy_message(empty)

    assert len(message.splitlines()) == len(full_lines) - len(optional)
    assert any(form.schema.all_fields["notes"].label in line for line in message.splitlines())
    assert "（" not in message


@pytest.mark.parametrize(("method", "note", "shown"), [
    ("家族", "長男の車", "家族(長男の車)"),
    ("その他", "友人の車", "友人の車"),
    ("その他", "", "その他"),
])
def test_discharge_contact_message_writes_the_transport_with_its_note(method, note, shown):
    message = FORM_DEFINITIONS["discharge_contact"].hooks.copy_message(
        {**_DISCHARGE_MESSAGE_VALUES, "discharge_transport": method, "discharge_transport_note": note},
    )

    line = next(line for line in message.splitlines() if shown in line)
    assert line.endswith(f"]{shown}")
