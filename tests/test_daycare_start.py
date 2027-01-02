"""通所連絡票（開始）とデイケアカレンダーの振る舞いテスト。"""
from __future__ import annotations

import datetime as dt
from dataclasses import replace

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import access_migration, db, importer, main as app_main, store
from app.doctype import FORM_DEFINITIONS
from app.doctype.daycare_start.daycare_start import build_bbs_message
from app.main import app
from tests.html_query import field_values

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
            del_flg integer
        ) ON COMMIT DROP;
        CREATE TEMP TABLE ktbl_riyo_head (
            kikan_cd text,
            data_id bigint,
            ptid bigint,
            syurui_cd text,
            service_cd text,
            do_jigyosyo_no text,
            service_day date,
            del_flg integer
        ) ON COMMIT DROP;
        CREATE TEMP TABLE ktbl_riyo_data (
            kikan_cd text,
            data_id bigint,
            ptid bigint,
            service_day date,
            service_cd text,
            del_flg integer
        ) ON COMMIT DROP;
        """
    )


def test_daycare_start_schedule_sql_filters_window_daily_code_and_bathing_join():
    start_date = dt.date(2026, 8, 3)  # 月曜
    with db.app_cursor() as cur:
        _create_temp_imedic_tables(cur)
        cur.execute(
            """
            INSERT INTO ktbl_riyorireki (ptid, rireki_id, syurui_cd, jigyosyo_no, date_s, date_e, del_flg)
            VALUES (1001, 1, '16', 'J001', '2026-08-03', '3000-01-01', 0);

            INSERT INTO ktbl_riyo_head (kikan_cd, data_id, ptid, syurui_cd, service_cd, do_jigyosyo_no, service_day, del_flg)
            VALUES
                ('K1', 10, 1001, '16', '161111', 'J001', '2026-08-03', 0), -- 月: 入浴あり
                ('K1', 11, 1001, '16', '161111', 'J001', '2026-08-05', 0), -- 水: 入浴なし
                ('K1', 12, 1001, '16', '161111', 'J001', '2026-08-07', 1), -- 金: del_flg=1 除外
                ('K1', 13, 1001, '66', '662112', 'J001', '2026-08-04', 0), -- 火: 日割りコード除外
                ('K1', 14, 1001, '16', '161111', 'OTHER', '2026-08-06', 0), -- 木: 他事業所除外
                ('K1', 15, 1001, '16', '161111', 'J001', '2026-08-09', 0), -- 日: 日曜除外
                ('K1', 16, 1001, '16', '161111', 'J001', '2026-08-31', 0); -- 28日目: 4週間超除外

            INSERT INTO ktbl_riyo_data (kikan_cd, data_id, ptid, service_day, service_cd, del_flg)
            VALUES
                ('K1', 10, 1001, '2026-08-03', '165301', 0), -- 一致
                ('K1', 11, 1001, '2026-08-05', '165302', 1), -- del_flg=1 無効
                ('K1', 11, 1001, '2026-08-04', '165303', 0), -- service_day 不一致
                ('K2', 11, 1001, '2026-08-05', '165301', 0), -- kikan_cd 不一致
                ('K1', 99, 1001, '2026-08-05', '165301', 0), -- data_id 不一致
                ('K1', 11, 9999, '2026-08-05', '165301', 0); -- ptid 不一致
            """
        )
        rows = db.run_sql(cur, "daycare_start_schedule.sql", ptids=[1001], start_dates=[start_date])

    assert [(r["weekday"], r["has_bathing"]) for r in rows] == [
        (1, True),
        (3, False),
    ]


def test_calendar_daycare_sql_includes_deleted_starts_and_excludes_continuity():
    with db.app_cursor() as cur:
        _create_temp_imedic_tables(cur)
        cur.execute(
            """
            INSERT INTO tbl_ptinf (ptid, pt_name) VALUES (1001, '見本 太郎'), (1002, '見本 花子');
            INSERT INTO ktbl_riyorireki (ptid, rireki_id, syurui_cd, jigyosyo_no, date_s, date_e, del_flg)
            VALUES
                (1001, 1, '16', 'J001', '2026-08-03', '2026-08-20', 0),
                (1001, 2, '66', 'J001', '2026-08-04', '2026-08-25', 1), -- 削除された開始は出す、削除された終了は出さない
                (1002, 3, '66', 'J001', '2026-07-01', '2026-08-10', 0), -- 切り替え前の終了（除外）
                (1002, 4, '16', 'J001', '2026-08-11', '3000-01-01', 0); -- 切り替え後の開始（除外）
            """
        )
        rows = db.run_sql(cur, "calendar_daycare.sql", start_date=dt.date(2026, 8, 1), end_date=dt.date(2026, 9, 1))

    assert [(r["rireki_id"], r["event_type"], r["is_cancelled"]) for r in rows] == [
        (1, "start", False),
        (2, "start", True),
        (1, "end", False),
    ]


def test_imedic_dev_daycare_calendar_and_start_import_run():
    rows = importer.fetch_daycare_calendar(dt.date(2026, 8, 1), dt.date(2026, 9, 1))
    starts = [r for r in rows if r["event_type"] == "start"]
    assert len(starts) > 0
    sample = starts[0]
    imp = importer.fetch_daycare_start_import(int(sample["ptid"]), str(sample["rireki_id"]))
    assert imp.items[importer.DaycareStartImportKey.START_DATE].value == sample["calendar_date"].isoformat()


def test_daycare_calendar_links_only_starts_and_hides_deleted_until_switched(monkeypatch):
    monkeypatch.setattr(
        importer,
        "fetch_daycare_calendar",
        lambda _s, _e: [
            {
                "ptid": 9001, "rireki_id": 101, "event_type": "start",
                "calendar_date": dt.date(2026, 8, 3), "is_cancelled": False, "resident_name": "開始 太郎",
            },
            {
                "ptid": 9001, "rireki_id": 102, "event_type": "start",
                "calendar_date": dt.date(2026, 8, 4), "is_cancelled": True, "resident_name": "削除 花子",
            },
            {
                "ptid": 9002, "rireki_id": 103, "event_type": "end",
                "calendar_date": dt.date(2026, 8, 5), "is_cancelled": False, "resident_name": "終了 次郎",
            },
        ],
    )
    page_resp = client.get("/calendars/daycare")
    assert page_resp.status_code == 200
    assert BeautifulSoup(page_resp.text, "html.parser").select_one('input[data-calendar-show-deleted]') is not None

    resp = client.get("/calendars/daycare/month?month=2026-08")
    assert resp.status_code == 200
    soup = BeautifulSoup(resp.text, "html.parser")
    start_link = soup.select_one('a[href*="/calendars/daycare/records/9001/101"]')
    assert start_link is not None
    deleted_entry = soup.select_one("li[data-calendar-deleted][hidden]")
    assert deleted_entry is not None
    assert deleted_entry.select_one('a[href*="/calendars/daycare/records/9001/102"]') is not None

    # 終了予定にも編集リンク（event_type=end）と未保存クラスが付く
    end_link = soup.select_one('a[href*="/calendars/daycare/records/9002/103?event_type=end"]')
    assert end_link is not None
    end_li = end_link.find_parent("li")
    assert end_li is not None and "calendar-entry--unsaved" in (end_li.get("class") or [])


def _fake_daycare_imported(
    *,
    ptid: int = 9001,
    syurui_cd: str = "66",
    care_level: str = "要支援2",
    care_level_rank: int = 0,
    use_days: list[str] = ("月", "水", "金"),
    bath_days: list[str] = (),
    cancelled: bool = False,
) -> importer.Imported:
    service_category = "介護予防通所リハ" if syurui_cd == "66" else "通所リハ"
    use_text = "・".join(use_days)
    bath_text = "・".join(bath_days) if syurui_cd == "16" else ""
    basic = {
        "ptid": ptid, "resident_number": str(ptid), "name": "見本 太郎", "kana": "ﾐﾎﾝ ﾀﾛｳ",
        "care_level": care_level, "care_level_rank": care_level_rank, "care_level_in_effect": True,
    }
    values = {
        importer.DaycareStartImportKey.RESIDENT_ID: str(ptid),
        importer.DaycareStartImportKey.RESIDENT_NAME: "見本 太郎",
        importer.DaycareStartImportKey.RESIDENT_KANA: "ﾐﾎﾝ ﾀﾛｳ",
        importer.DaycareStartImportKey.START_DATE: "2026-08-03",
        importer.DaycareStartImportKey.SYURUI_CD: syurui_cd,
        importer.DaycareStartImportKey.SERVICE_CATEGORY: service_category,
        importer.DaycareStartImportKey.CARE_LEVEL: care_level,
        importer.DaycareStartImportKey.CARE_LEVEL_RANK: care_level_rank,
        importer.DaycareStartImportKey.USE_WEEKDAYS: use_text,
        importer.DaycareStartImportKey.IMEDIC_BATHING_WEEKDAYS: bath_text,
    }
    items = {
        k: importer.ImportedValue(value=v, recorded_on="2026-08-03", source_label="デイケアの予定", date_kind="利用開始日", status="present" if v else "empty")
        for k, v in values.items()
    }
    warnings = {}
    if not use_days:
        warnings[importer.DaycareStartImportKey.USE_WEEKDAYS] = "利用開始日から4週間以内の予定が i-MEDIC に登録されていません。"
    return importer.Imported(basic=basic, diseases=[], items=items, warnings=warnings, external_state={"cancelled": cancelled})


def _wizard_step(url: str, data: dict):
    resp = client.post(url, data=data, follow_redirects=False)
    if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("application/json"):
        payload = resp.json()
        if "next_url" in payload:
            return client.get(payload["next_url"])
    return resp


def _extract_wizard_id(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    el = soup.select_one('input[name="_wizard_id"]')
    assert el is not None
    return str(el["value"])


def _patch_daycare_form(monkeypatch, fetch_import, fetch_state):
    form = FORM_DEFINITIONS["daycare_start"]
    patched = replace(
        form,
        fetch_external_import=fetch_import,
        fetch_external_imports=lambda keys: {k: fetch_import(*k) for k in keys},
        fetch_external_state=fetch_state,
    )
    monkeypatch.setitem(app_main.FORM_DEFINITIONS, "daycare_start", patched)
    monkeypatch.setattr(app_main, "_read_external_record_state", lambda _f, p, r: fetch_state(p, r))
    return patched


def test_daycare_start_wizard_save_reload_bbs_and_print_for_support_and_care(monkeypatch):
    # 1) 要支援（syurui_cd=66）: support_bathing_weekdays 入力可、連絡文・印刷へ反映
    _patch_daycare_form(
        monkeypatch,
        lambda p, r: _fake_daycare_imported(ptid=p, syurui_cd="66", use_days=["月", "水", "金"]),
        lambda p, r: {"cancelled": False},
    )

    url = "/calendars/daycare/records/9101/501?calendar_dialog=1"
    r0 = client.get(url)
    assert r0.status_code == 200
    wid = _extract_wizard_id(r0.text)

    # ページ1: 種別・診察
    r1 = _wizard_step(url, {"_wizard_id": wid, "_wizard_action": "next", "contact_category": "再利用", "exam_time": "11:00"})
    assert r1.status_code == 200
    # ページ2: 送迎（初期値で月水金）
    soup1 = BeautifulSoup(r1.text, "html.parser")
    assert set(field_values(soup1, "pickup_weekdays")) == {"月", "水", "金"}
    r2 = _wizard_step(url, {"_wizard_id": wid, "_wizard_action": "next", "pickup_weekdays": ["月", "水"], "dropoff_weekdays": ["月", "金"]})
    assert r2.status_code == 200
    # ページ3: 入浴（要支援のため support_bathing_weekdays が表示される）
    soup2 = BeautifulSoup(r2.text, "html.parser")
    assert soup2.select_one('input[name="support_bathing_weekdays"]') is not None
    r3 = _wizard_step(url, {"_wizard_id": wid, "_wizard_action": "next", "support_bathing_weekdays": ["月"], "bathing_type": "機械浴"})
    assert r3.status_code == 200
    # ページ4: 重度療養加算（要支援のため全て disabled）
    soup3 = BeautifulSoup(r3.text, "html.parser")
    assert soup3.select_one('input[name="heavy_stoma"][disabled]') is not None
    r4 = _wizard_step(url, {"_wizard_id": wid, "_wizard_action": "next"})
    # ページ5: 備考
    r5 = _wizard_step(url, {"_wizard_id": wid, "_wizard_action": "next", "notes": "テスト備考"})
    # ページ6: 記載 -> レビュー
    r6 = _wizard_step(url, {"_wizard_id": wid, "_wizard_action": "next", "written_on": "2026-08-01", "writer": "担当"})
    assert r6.status_code == 200
    # 確定保存
    r_save = _wizard_step(url, {"_wizard_id": wid, "_wizard_action": "confirm"})
    assert r_save.status_code in (200, 303)

    saved = store.by_external_key("daycare_start", 9101, "501")
    assert saved is not None
    # 開き直して保存値が復元される（カレンダーダイアログでは見直し画面、変更ボタンで入力欄）
    reopened = client.get(url)
    assert reopened.status_code == 200
    rsoup = BeautifulSoup(reopened.text, "html.parser")
    assert "再利用" in rsoup.select_one('[data-print-id="contact_category"]').get_text()
    assert "機械浴" in rsoup.select_one('[data-print-id="bathing_type"]').get_text()

    reopened_wid = _extract_wizard_id(reopened.text)
    change_resp = _wizard_step(url, {
        "_wizard_id": reopened_wid, "_wizard_action": "change:category-exam",
        "_external_summary_id": str(saved["id"]),
    })
    assert change_resp.status_code == 200
    assert field_values(BeautifulSoup(change_resp.text, "html.parser"), "contact_category") == ["再利用"]

    # 連絡文の確認
    assert "[ 通所連絡 ] 再利用" in reopened.text
    assert "[ 利用 ] 月(入浴), 水, 金 ※機械浴" in reopened.text

    # 印刷画面: 2つの copy と ■/★/□、迎/送、および記載日ではなく最終更新日が出力される
    with db.app_cursor() as cur:
        cur.execute(
            "UPDATE summary SET updated_at = %s WHERE id = %s",
            (dt.datetime(2026, 8, 15, 14, 0, tzinfo=dt.timezone(dt.timedelta(hours=9))), saved["id"]),
        )
    print_resp = client.get(f"/daycare_start/9101/{saved['id']}/print")
    assert print_resp.status_code == 200
    psoup = BeautifulSoup(print_resp.text, "html.parser")
    copies = psoup.select('[data-print-role="copy"]')
    assert len(copies) == 2
    assert copies[0].select_one('[data-print-id="daycare-contact-updated"] .print-value').get_text(strip=True) == "2026年8月15日"
    assert copies[0].select_one('[data-print-id="daycare-weekday-mon"] .print-value').get_text(strip=True) == "★"
    assert copies[0].select_one('[data-print-id="daycare-weekday-wed"] .print-value').get_text(strip=True) == "■"
    assert copies[0].select_one('[data-print-id="daycare-weekday-tue"] .print-value').get_text(strip=True) == "□"
    assert copies[0].select_one('[data-print-id="daycare-transport-pickup-mon"] .print-value').get_text(strip=True) == "迎"
    assert copies[0].select_one('[data-print-id="daycare-transport-dropoff-mon"] .print-value').get_text(strip=True) == "送"
    assert copies[0].select_one('[data-print-id="daycare-transport-pickup-wed"] .print-value').get_text(strip=True) == "迎"
    assert copies[0].select_one('[data-print-id="daycare-transport-dropoff-wed"] .print-value').get_text(strip=True) == ""
    assert copies[0].select_one('[data-print-id="daycare-transport-pickup-fri"] .print-value').get_text(strip=True) == ""
    assert copies[0].select_one('[data-print-id="daycare-transport-dropoff-fri"] .print-value').get_text(strip=True) == "送"
    assert copies[0].select_one('[data-print-id="daycare-transport-pickup-tue"] .print-value').get_text(strip=True) == ""
    assert copies[0].select_one('[data-print-id="daycare-transport-dropoff-tue"] .print-value').get_text(strip=True) == ""

    # 2) 要介護（syurui_cd=16）: support_bathing_weekdays は非表示、予定0件時は警告表示
    _patch_daycare_form(
        monkeypatch,
        lambda p, r: _fake_daycare_imported(ptid=p, syurui_cd="16", care_level="要介護3", care_level_rank=3, use_days=[], bath_days=[]),
        lambda p, r: {"cancelled": False},
    )
    r_care = client.get("/calendars/daycare/records/9102/502?calendar_dialog=1")
    assert r_care.status_code == 200
    wid_care = _extract_wizard_id(r_care.text)
    r_care_transport = _wizard_step(url_care := "/calendars/daycare/records/9102/502?calendar_dialog=1", {
        "_wizard_id": wid_care, "_wizard_action": "next", "contact_category": "新規", "exam_time": "10:30",
    })
    care_transport_soup = BeautifulSoup(r_care_transport.text, "html.parser")
    use_weekdays_group = care_transport_soup.select_one("#item-use_weekdays").find_parent(class_="field-group")
    assert use_weekdays_group is not None
    assert use_weekdays_group.select_one(".field-group__messages .msg--warning") is not None
    r_care_bathing = _wizard_step(url_care, {"_wizard_id": wid_care, "_wizard_action": "next"})
    assert BeautifulSoup(r_care_bathing.text, "html.parser").select_one('input[name="support_bathing_weekdays"]') is None


def test_daycare_start_deleted_record_cancellation_and_print_hidden(monkeypatch):
    _patch_daycare_form(
        monkeypatch,
        lambda p, r: _fake_daycare_imported(ptid=p, syurui_cd="16", use_days=["月"], cancelled=True),
        lambda p, r: {"cancelled": True},
    )

    url = "/calendars/daycare/records/9201/601?calendar_dialog=1"
    r0 = client.get(url)
    assert r0.status_code == 200
    assert BeautifulSoup(r0.text, "html.parser").select_one(".badge--danger") is not None
    wid = _extract_wizard_id(r0.text)

    # 最後まで進めてキャンセル理由を入力・保存
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "next", "contact_category": "新規", "exam_time": "10:30"})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "next", "pickup_weekdays": ["月"], "dropoff_weekdays": ["月"]})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "next"})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "next"})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "next"})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "next", "written_on": "2026-08-01", "writer": "担当"})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "next", "cancel_reason": "本人希望"})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "confirm"})

    reopened = client.get(url)
    assert reopened.status_code == 200
    reopened_soup = BeautifulSoup(reopened.text, "html.parser")
    assert "本人希望" in reopened_soup.select_one('[data-print-id="cancel_reason"]').get_text()
    copy_text = reopened_soup.select_one("textarea[data-copy-text]").get_text()
    assert "下記予定は利用キャンセルとなります（本人希望）" in copy_text
    assert reopened_soup.select_one("[data-calendar-print]") is None


def test_daycare_start_access_migration_bitmasks_and_candidate_matching(monkeypatch):
    form = FORM_DEFINITIONS["daycare_start"]
    migration = form.access_migration
    assert migration is not None

    rows = [
        {
            "ID": 10, "last_update": dt.datetime(2026, 8, 1, 10, 0), "新規": True,
            "利用者ID": 101, "診察日": dt.datetime(2026, 8, 3, 10, 30), "利用開始日": dt.datetime(2026, 8, 3, 0, 0),
            "入浴種別": None, "月": 16 + 32 + 8, "火": 0, "水": 16, "木": 0, "金": 32 + 8, "土": 0,
            "備考": "要支援テスト", "キャンセル": False, "キャンセル理由": None,
        },
        {
            "ID": 11, "last_update": dt.datetime(2026, 8, 1, 10, 0), "新規": False,
            "利用者ID": 102, "診察日": dt.datetime(2026, 8, 4, 11, 0), "利用開始日": dt.datetime(2026, 8, 4, 0, 0),
            "入浴種別": "一般浴", "月": 0, "火": 16 + 32 + 8, "水": 0, "木": 0, "金": 0, "土": 0,
            "備考": "要介護テスト", "キャンセル": False, "キャンセル理由": None,
        },
        {
            "ID": 12, "last_update": dt.datetime(2026, 8, 1, 10, 0), "新規": True,
            "利用者ID": 103, "診察日": dt.datetime(2026, 8, 5, 10, 30), "利用開始日": dt.datetime(2026, 8, 5, 0, 0),
            "入浴種別": None, "月": 0, "火": 0, "水": 0, "木": 0, "金": 0, "土": 0,
            "備考": "一致なし", "キャンセル": False, "キャンセル理由": None,
        },
    ]
    matches = {101: [9301], 102: [9302], 103: [9303]}
    plan = access_migration.plan_migration(form, migration, rows, {}, matches, set())

    candidates = {
        (9301, dt.date(2026, 8, 3), False): ["701"],
        (9302, dt.date(2026, 8, 4), False): ["702"],
    }
    reasons = {
        (9303, dt.date(2026, 8, 5), False): "利用者はいるがその日の予定が無い",
    }
    preview = access_migration._prepare_preview(
        migration, plan, {"candidates": candidates, "reasons": reasons}, set(), set(), form_title=form.title,
    )
    assert preview["rejects"]["利用者はいるがその日の予定が無い"] == 1
    assert len(preview["rows"]) == 2

    form = replace(
        form,
        fetch_external_imports=lambda _keys: {
            (9301, "701"): _fake_daycare_imported(ptid=9301, syurui_cd="66", use_days=["月", "水", "金"]),
            (9302, "702"): _fake_daycare_imported(ptid=9302, syurui_cd="16", use_days=["火"], bath_days=["火"]),
        },
    )
    saved_rows = access_migration._build_saved_rows(form, migration, preview)
    by_id = {r["source_id"]: r for r in saved_rows}
    assert "legacy:通所:start:10" in by_id
    assert by_id["legacy:通所:start:10"]["values"]["pickup_weekdays"] == ["月", "水"]
    assert by_id["legacy:通所:start:10"]["values"]["dropoff_weekdays"] == ["月", "金"]
    assert by_id["legacy:通所:start:10"]["values"]["support_bathing_weekdays"] == ["月", "金"]
    # 要介護ではビット8（support_bathing_weekdays）を移行しない
    assert by_id["legacy:通所:start:11"]["values"]["support_bathing_weekdays"] is None
    assert by_id["legacy:通所:start:11"]["values"]["contact_category"] == "再利用"
