"""通所連絡票（終了）とデイケアカレンダーの開始・終了分離の振る舞いテスト。"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import replace

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import access_migration, db, importer, main as app_main, store
from app.doctype import FORM_DEFINITIONS
from app.doctype.daycare_end.daycare_end import build_bbs_message
from app.importer import DaycareEndImportKey, DaycareStartImportKey, Imported, ImportedValue
from app.main import app

client = TestClient(app)


def _create_temp_imedic_tables(cur) -> None:
    cur.execute(
        """
        CREATE TEMP TABLE tbl_ptinf (
            ptid bigint,
            pt_name text
        ) ON COMMIT DROP;
        CREATE TEMP TABLE ktbl_riyorireki (
            ptid bigint,
            rireki_id bigint,
            syurui_cd text,
            jigyosyo_no text,
            date_s date,
            date_e date,
            end_reson integer,
            del_flg integer
        ) ON COMMIT DROP;
        """
    )


def _fake_end_imported(
    *,
    ptid: int = 9501,
    end_date: str = "2026-08-20",
    end_reason: str | None = "介護老人保健施設入所",
) -> Imported:
    values = {
        DaycareEndImportKey.RESIDENT_ID: str(ptid),
        DaycareEndImportKey.RESIDENT_NAME: "見本 終了",
        DaycareEndImportKey.RESIDENT_KANA: "ﾐﾎﾝ ｼｭｳﾘｮｳ",
        DaycareEndImportKey.END_DATE: end_date,
        DaycareEndImportKey.END_REASON: end_reason,
    }
    return Imported(
        basic={
            "ptid": ptid,
            "resident_number": str(ptid),
            "name": "見本 終了",
            "kana": "ﾐﾎﾝ ｼｭｳﾘｮｳ",
        },
        diseases=[],
        items={
            key: ImportedValue(
                value=val,
                recorded_on=end_date,
                source_label="デイケアの終了予定",
                date_kind="利用終了日",
                status="present" if val not in (None, "") else "empty",
            )
            for key, val in values.items()
        },
    )


def _fake_start_imported(*, ptid: int = 9501, start_date: str = "2026-08-03") -> Imported:
    values = {
        DaycareStartImportKey.RESIDENT_ID: str(ptid),
        DaycareStartImportKey.RESIDENT_NAME: "見本 開始",
        DaycareStartImportKey.RESIDENT_KANA: "ﾐﾎﾝ ｶｲｼ",
        DaycareStartImportKey.START_DATE: start_date,
        DaycareStartImportKey.SYURUI_CD: "16",
        DaycareStartImportKey.SERVICE_CATEGORY: "通所リハ",
        DaycareStartImportKey.CARE_LEVEL: "要介護2",
        DaycareStartImportKey.CARE_LEVEL_RANK: 2,
        DaycareStartImportKey.USE_WEEKDAYS: "月",
        DaycareStartImportKey.IMEDIC_BATHING_WEEKDAYS: "",
    }
    return Imported(
        basic={
            "ptid": ptid,
            "resident_number": str(ptid),
            "name": "見本 開始",
            "kana": "ﾐﾎﾝ ｶｲｼ",
        },
        diseases=[],
        items={
            key: ImportedValue(
                value=val,
                recorded_on=start_date,
                source_label="デイケアの予定",
                date_kind="利用開始日",
                status="present" if val not in (None, "") else "empty",
            )
            for key, val in values.items()
        },
        external_state={"cancelled": False},
    )


def _extract_wizard_id(html: str) -> str:
    match = re.search(r'name="_wizard_id"\s+value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _patch_end_form(monkeypatch, fetch_import):
    form = FORM_DEFINITIONS["daycare_end"]
    patched = replace(
        form,
        fetch_external_import=fetch_import,
        fetch_external_imports=lambda keys: {k: fetch_import(*k) for k in keys},
    )
    monkeypatch.setitem(app_main.FORM_DEFINITIONS, "daycare_end", patched)
    return patched


def test_daycare_end_imports_sql_excludes_deleted_3000_and_continuity():
    with db.app_cursor() as cur:
        _create_temp_imedic_tables(cur)
        cur.execute(
            """
            INSERT INTO ktbl_riyorireki (ptid, rireki_id, syurui_cd, jigyosyo_no, date_s, date_e, end_reson, del_flg)
            VALUES
                (1001, 1, '16', 'J001', '2026-07-01', '2026-08-20', 7, 0),    -- 有効な終了
                (1001, 2, '16', 'J001', '2026-07-01', '2026-08-21', 1, 1),    -- 削除済み（除外）
                (1001, 3, '16', 'J001', '2026-07-01', '3000-01-01', 0, 0),    -- 在所中（除外）
                (1002, 4, '66', 'J001', '2026-07-01', '2026-08-10', 5, 0),    -- 切り替わり終了（除外）
                (1002, 5, '16', 'J001', '2026-08-11', '3000-01-01', 0, 0);    -- 切り替わり後の開始
            """
        )
        rows = db.run_sql(
            cur,
            "daycare_end_imports.sql",
            ptids=["1001", "1001", "1001", "1002"],
            record_ids=["1", "2", "3", "4"],
        )

    assert [(r["ptid"], r["record_id"], r["end_reson"]) for r in rows] == [
        (1001, "1", 7),
    ]


def test_daycare_end_reason_label_and_unavailable_url_returns_404(monkeypatch):
    assert importer._discharge_destination_label(7) == "介護老人保健施設入所"
    assert importer._discharge_destination_label(99) == "未確認（コード 99）"
    assert importer._discharge_destination_label(0) is None
    assert importer._discharge_destination_label(None) is None

    def missing_import(_ptid: int, _rid: str):
        raise LookupError("デイケアの終了予定が i-MEDIC に見つかりません。")

    _patch_end_form(monkeypatch, missing_import)
    resp = client.get("/calendars/daycare/records/9501/999?event_type=end&calendar_dialog=1")
    assert resp.status_code == 404


def test_daycare_end_wizard_save_reload_bbs_print_and_cancelled_404(monkeypatch):
    _patch_end_form(
        monkeypatch,
        lambda p, _r: _fake_end_imported(ptid=p, end_date="2026-08-20", end_reason="介護老人保健施設入所"),
    )

    url = "/calendars/daycare/records/9501/801?event_type=end&calendar_dialog=1"
    r0 = client.get(url)
    assert r0.status_code == 200
    wid = _extract_wizard_id(r0.text)

    r1 = client.post(url, data={"_wizard_id": wid, "_wizard_action": "next", "notes": "他施設入所のため"})
    assert r1.status_code == 200
    r2 = client.post(url, data={
        "_wizard_id": wid, "_wizard_action": "next", "written_on": "2026-08-20", "writer": "相談員A",
    })
    assert r2.status_code == 200
    r_save = client.post(url, data={"_wizard_id": wid, "_wizard_action": "confirm"})
    assert r_save.status_code in (200, 303)

    saved = store.by_external_key("daycare_end", 9501, "801")
    assert saved is not None

    reopened = client.get(url)
    assert reopened.status_code == 200
    rsoup = BeautifulSoup(reopened.text, "html.parser")
    assert "他施設入所のため" in rsoup.select_one('[data-print-id="notes"]').get_text()
    assert rsoup.select_one("[data-calendar-print]") is not None
    copy_text = rsoup.select_one("textarea[data-copy-text]").get_text()
    assert "8月20日(木)" in copy_text
    assert "介護老人保健施設入所" in copy_text
    assert "他施設入所のため" in copy_text

    # 印刷 HTML に更新日・終了理由が出力される
    with db.app_cursor() as cur:
        cur.execute(
            "UPDATE summary SET updated_at = %s WHERE id = %s",
            (dt.datetime(2026, 8, 21, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=9))), saved["id"]),
        )
    print_resp = client.get(f"/daycare_end/9501/{saved['id']}/print")
    assert print_resp.status_code == 200
    psoup = BeautifulSoup(print_resp.text, "html.parser")
    copies = psoup.select('[data-print-role="copy"]')
    assert copies[0].select_one('[data-print-id="daycare-contact-updated"] .print-value').get_text(strip=True) == "2026年8月21日"
    assert copies[0].select_one('[data-print-id="daycare-contact-end-reason"] .print-value').get_text(strip=True) == "介護老人保健施設入所"

    # 連絡文ヘルパーに終了日・終了理由・備考が出る
    bbs = build_bbs_message({
        "resident_id": "9501",
        "resident_name": "見本 終了",
        "end_date": "2026-08-20",
        "end_reason": "死亡",
        "notes": "備考テキスト",
    })
    assert "9501" in bbs
    assert "見本 終了" in bbs
    assert "8月20日(木)" in bbs
    assert "死亡" in bbs
    assert "備考テキスト" in bbs

    # i-MEDIC で終了が取り消された後は全画面・印刷とも 404
    def cancelled(_ptid: int, _rid: str):
        raise LookupError("デイケアの終了予定が i-MEDIC に見つかりません。")

    _patch_end_form(monkeypatch, cancelled)
    assert client.get(f"/daycare_end/9501/{saved['id']}").status_code == 404
    assert client.get(f"/daycare_end/9501/{saved['id']}/print").status_code == 404


def test_daycare_calendar_separates_start_and_end_for_same_rireki_id(monkeypatch):
    start_form = replace(
        FORM_DEFINITIONS["daycare_start"],
        fetch_external_import=lambda p, _r: _fake_start_imported(ptid=p),
        fetch_external_imports=lambda keys: {k: _fake_start_imported(ptid=k[0]) for k in keys},
        fetch_external_state=lambda _p, _r: {"cancelled": False},
    )
    monkeypatch.setitem(app_main.FORM_DEFINITIONS, "daycare_start", start_form)
    _patch_end_form(monkeypatch, lambda p, _r: _fake_end_imported(ptid=p))

    # 同じ ptid=9502, rireki_id="901" に開始と終了を別々に保存
    r_start = client.get("/calendars/daycare/records/9502/901?event_type=start&calendar_dialog=1")
    wid_s = _extract_wizard_id(r_start.text)
    for payload in (
        {"_wizard_id": wid_s, "_wizard_action": "next", "contact_category": "新規", "exam_time": "10:30"},
        {"_wizard_id": wid_s, "_wizard_action": "next", "pickup_weekdays": ["月"], "dropoff_weekdays": ["月"]},
        {"_wizard_id": wid_s, "_wizard_action": "next"},
        {"_wizard_id": wid_s, "_wizard_action": "next"},
        {"_wizard_id": wid_s, "_wizard_action": "next", "notes": "開始メモ"},
        {"_wizard_id": wid_s, "_wizard_action": "next", "written_on": "2026-08-03", "writer": "担当S"},
        {"_wizard_id": wid_s, "_wizard_action": "confirm"},
    ):
        resp = client.post("/calendars/daycare/records/9502/901?event_type=start&calendar_dialog=1", data=payload)
        assert resp.status_code in (200, 303)

    # カレンダー月表示で start のみ保存済み・end は未保存であること
    monkeypatch.setattr(
        importer,
        "fetch_daycare_calendar",
        lambda _s, _e: [
            {
                "ptid": 9502, "rireki_id": 901, "event_type": "start",
                "calendar_date": dt.date(2026, 8, 3), "is_cancelled": False, "resident_name": "見本 両方",
            },
            {
                "ptid": 9502, "rireki_id": 901, "event_type": "end",
                "calendar_date": dt.date(2026, 8, 20), "is_cancelled": False, "resident_name": "見本 両方",
            },
        ],
    )
    month_resp = client.get("/calendars/daycare/month?month=2026-08")
    assert month_resp.status_code == 200
    msoup = BeautifulSoup(month_resp.text, "html.parser")
    start_link = msoup.select_one('a[href*="/calendars/daycare/records/9502/901?event_type=start"]')
    end_link = msoup.select_one('a[href*="/calendars/daycare/records/9502/901?event_type=end"]')
    assert start_link is not None
    start_li = start_link.find_parent("li")
    assert start_li is not None and "calendar-entry--unsaved" not in (start_li.get("class") or [])
    assert end_link is not None
    end_li = end_link.find_parent("li")
    assert end_li is not None and "calendar-entry--unsaved" in (end_li.get("class") or [])

    # 終了も保存し、開始・終了が別々に開き直せること
    r_end = client.get("/calendars/daycare/records/9502/901?event_type=end&calendar_dialog=1")
    wid_e = _extract_wizard_id(r_end.text)
    for payload in (
        {"_wizard_id": wid_e, "_wizard_action": "next", "notes": "終了メモ"},
        {"_wizard_id": wid_e, "_wizard_action": "next", "written_on": "2026-08-20", "writer": "担当E"},
        {"_wizard_id": wid_e, "_wizard_action": "confirm"},
    ):
        resp = client.post("/calendars/daycare/records/9502/901?event_type=end&calendar_dialog=1", data=payload)
        assert resp.status_code in (200, 303)

    assert "開始メモ" in client.get("/calendars/daycare/records/9502/901?event_type=start&calendar_dialog=1").text
    assert "終了メモ" in client.get("/calendars/daycare/records/9502/901?event_type=end&calendar_dialog=1").text


def test_daycare_end_access_migration_shared_table_and_candidates():
    start_form = FORM_DEFINITIONS["daycare_start"]
    end_form = FORM_DEFINITIONS["daycare_end"]
    assert start_form.access_migration is not None
    assert end_form.access_migration is not None

    rows = [
        {
            "ID": 20, "last_update": dt.datetime(2026, 8, 20, 10, 0),
            "新規": True, "利用者ID": 201,
            "診察日": dt.datetime(2026, 8, 1, 10, 30), "利用開始日": dt.datetime(2026, 8, 1),
            "利用終了日": dt.datetime(2026, 8, 20),
            "入浴種別": None, "月": 16, "火": 0, "水": 0, "木": 0, "金": 0, "土": 0,
            "備考": "開始・終了両方テスト", "キャンセル": False, "キャンセル理由": None,
        },
        {
            "ID": 21, "last_update": dt.datetime(2026, 8, 21, 10, 0),
            "新規": True, "利用者ID": 202,
            "診察日": None, "利用開始日": None, "利用終了日": dt.datetime(2026, 8, 21),
            "入浴種別": None, "月": 0, "火": 0, "水": 0, "木": 0, "金": 0, "土": 0,
            "備考": "キャンセル行", "キャンセル": True, "キャンセル理由": None,
        },
        {
            "ID": 22, "last_update": dt.datetime(2026, 8, 22, 10, 0),
            "新規": True, "利用者ID": 203,
            "診察日": None, "利用開始日": None, "利用終了日": dt.datetime(2026, 8, 22),
            "入浴種別": None, "月": 0, "火": 0, "水": 0, "木": 0, "金": 0, "土": 0,
            "備考": "候補なし", "キャンセル": False, "キャンセル理由": None,
        },
    ]
    matches = {201: [9601], 202: [9602], 203: [9603]}

    # 同じ Access 行（ID=20）から開始の記録が移行される
    start_plan = access_migration.plan_migration(
        start_form, start_form.access_migration, rows, {}, matches, set(),
    )
    start_preview = access_migration._prepare_preview(
        start_form.access_migration,
        start_plan,
        {"candidates": {(9601, dt.date(2026, 8, 1), False): ["1001"]}, "reasons": {}},
        set(),
        set(),
        form_title=start_form.title,
    )
    patched_start = replace(
        start_form,
        fetch_external_imports=lambda _keys: {(9601, "1001"): _fake_start_imported(ptid=9601, start_date="2026-08-01")},
    )
    start_saved = access_migration._build_saved_rows(patched_start, patched_start.access_migration, start_preview)
    assert [r["source_id"] for r in start_saved] == ["legacy:通所:start:20"]

    # 開始記録 ID=20 は既移行でも、同じ行から終了記録 ID=20 が移行される
    plan = access_migration.plan_migration(
        end_form, end_form.access_migration, rows, {}, matches, {"legacy:通所:start:20"},
    )
    assert plan["waiting"] == 1
    assert len(plan["records"]) == 2

    preview = access_migration._prepare_preview(
        end_form.access_migration,
        plan,
        {
            "candidates": {(9601, dt.date(2026, 8, 20), False): ["1001"]},
            "reasons": {(9603, dt.date(2026, 8, 22), False): "利用者はいるがその日の予定が無い"},
        },
        {"legacy:通所:start:20"},
        set(),
        form_title=end_form.title,
    )
    assert preview["rejects"]["利用者はいるがその日の予定が無い"] == 1
    assert len(preview["rows"]) == 1

    patched_end = replace(
        end_form,
        fetch_external_imports=lambda _keys: {(9601, "1001"): _fake_end_imported(ptid=9601, end_date="2026-08-20")},
    )
    saved_rows = access_migration._build_saved_rows(patched_end, patched_end.access_migration, preview)
    assert len(saved_rows) == 1
    assert saved_rows[0]["source_id"] == "legacy:通所:end:20"
    assert saved_rows[0]["values"]["notes"] == "開始・終了両方テスト"
    assert saved_rows[0]["values"]["end_reason"] == "介護老人保健施設入所"
