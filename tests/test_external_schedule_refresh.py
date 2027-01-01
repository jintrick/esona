"""Tests for refreshing i-MEDIC schedule-backed forms when reopening or saving."""

from __future__ import annotations

from dataclasses import replace
import re

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
import psycopg2
import pytest

from app import db, main as app_main, store
from app.doctype import FORM_DEFINITIONS
from app.importer import (
    DaycareStartImportKey,
    DischargeContactImportKey,
    Imported,
    ImportedValue,
)
from tests.html_query import field_values

@pytest.fixture
def client():
    with TestClient(app_main.app) as test_client:
        yield test_client


def _wizard_id(html_text: str) -> str:
    el = BeautifulSoup(html_text, "html.parser").select_one('input[name="_wizard_id"]')
    assert el is not None
    return str(el["value"])


def _step(client: TestClient, url: str, data: dict[str, object]):
    resp = client.post(url, data=data, follow_redirects=False)
    assert resp.status_code in (200, 303), (resp.status_code, resp.text)
    if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("application/json"):
        payload = resp.json()
        if "next_url" in payload:
            return client.get(payload["next_url"])
    return resp


def _daycare_imported(
    *,
    ptid: int = 9201,
    start_date: str = "2026-08-03",
    syurui_cd: str = "66",
    use_days: list[str] | None = None,
) -> Imported:
    use_days = use_days if use_days is not None else ["月", "水", "金"]
    category = "介護予防通所リハ" if syurui_cd == "66" else "通所リハ"
    values = {
        DaycareStartImportKey.RESIDENT_ID: "809201",
        DaycareStartImportKey.RESIDENT_NAME: "架空通所太郎",
        DaycareStartImportKey.RESIDENT_KANA: "ｶｸｳﾂｳｼｮﾀﾛｳ",
        DaycareStartImportKey.START_DATE: start_date,
        DaycareStartImportKey.SYURUI_CD: syurui_cd,
        DaycareStartImportKey.SERVICE_CATEGORY: category,
        DaycareStartImportKey.CARE_LEVEL: "要支援2" if syurui_cd == "66" else "要介護3",
        DaycareStartImportKey.CARE_LEVEL_RANK: 2 if syurui_cd == "66" else 3,
        DaycareStartImportKey.USE_WEEKDAYS: "・".join(use_days),
        DaycareStartImportKey.IMEDIC_BATHING_WEEKDAYS: "",
    }
    items = {
        key: ImportedValue(
            value=val,
            recorded_on=start_date,
            source_label="デイケア開始予定",
            date_kind="利用開始日",
            status="present" if val not in (None, "") else "empty",
        )
        for key, val in values.items()
    }
    return Imported(basic={"ptid": ptid, "resident_number": "809201", "name": "架空通所太郎"}, diseases=[], items=items)


def _discharge_imported(
    *,
    ptid: int = 9202,
    discharge_date: str = "2026-12-10",
    discharge_time: str = "10:30",
    destination_name: str = "架空病院",
) -> Imported:
    values = {
        DischargeContactImportKey.RESIDENT_ID: "809202",
        DischargeContactImportKey.RESIDENT_NAME: "架空退所花子",
        DischargeContactImportKey.FLOOR: "2F",
        DischargeContactImportKey.DISCHARGE_DATE: discharge_date,
        DischargeContactImportKey.DISCHARGE_TIME: discharge_time,
        DischargeContactImportKey.DESTINATION_KIND: "医療機関入院",
        DischargeContactImportKey.DESTINATION_NAME: destination_name,
        DischargeContactImportKey.ADDRESS: "架空市1-2-3",
    }
    items = {
        key: ImportedValue(
            value=val,
            recorded_on=discharge_date,
            source_label="退所の予定",
            date_kind="退所日",
            status="present" if val not in (None, "") else "empty",
        )
        for key, val in values.items()
    }
    return Imported(
        basic={"ptid": ptid, "resident_number": "809202", "name": "架空退所花子", "address": "架空市1-2-3"},
        diseases=[],
        items=items,
    )


def _patch_form(monkeypatch, form_key: str, fetch_import, fetch_state=None):
    form = FORM_DEFINITIONS[form_key]
    patched = replace(
        form,
        fetch_external_import=fetch_import,
        fetch_external_imports=lambda keys: {k: fetch_import(*k) for k in keys},
        fetch_external_state=fetch_state,
    )
    monkeypatch.setitem(app_main.FORM_DEFINITIONS, form_key, patched)
    if fetch_state is not None:
        monkeypatch.setattr(app_main, "_read_external_record_state", lambda _f, p, r: fetch_state(p, r))
    return patched


@pytest.fixture
def cleanup():
    created: list[int] = []
    yield created
    if created:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary_revision WHERE summary_id = ANY(%s)", (created,))
            cur.execute("DELETE FROM summary WHERE id = ANY(%s)", (created,))


def test_daycare_start_refresh_clears_removed_weekdays_and_preserves_other_inputs(client, monkeypatch, cleanup):
    state = {"start_date": "2026-08-03", "use_days": ["月", "水", "金"], "cancelled": False}
    _patch_form(
        monkeypatch,
        "daycare_start",
        lambda p, _r: _daycare_imported(ptid=p, start_date=state["start_date"], use_days=state["use_days"]),
        lambda _p, _r: {"cancelled": state["cancelled"]},
    )

    url = "/calendars/daycare/records/9401/801?calendar_dialog=1"
    r0 = client.get(url)
    wid = _wizard_id(r0.text)
    _step(client, url, {"_wizard_id": wid, "_wizard_action": "next", "contact_category": "新規", "exam_time": "10:30"})
    _step(client, url, {"_wizard_id": wid, "_wizard_action": "next", "pickup_weekdays": ["月", "水"], "dropoff_weekdays": ["月", "金"]})
    _step(client, url, {"_wizard_id": wid, "_wizard_action": "next", "support_bathing_weekdays": ["月"], "bathing_type": "機械浴"})
    _step(client, url, {"_wizard_id": wid, "_wizard_action": "next"})
    _step(client, url, {"_wizard_id": wid, "_wizard_action": "next", "notes": "変更されない備考"})
    _step(client, url, {"_wizard_id": wid, "_wizard_action": "next", "written_on": "2026-08-01", "writer": "担当"})
    saved_resp = client.post(url, data={"_wizard_id": wid, "_wizard_action": "confirm"})
    assert saved_resp.status_code == 200, saved_resp.text
    saved = store.by_external_key("daycare_start", 9401, "801")
    assert saved is not None
    cleanup.append(saved["id"])

    # i-MEDIC 側で利用開始日を変更し、利用曜日から「月」を削除する。
    state["start_date"] = "2026-08-10"
    state["use_days"] = ["水", "金"]

    reopened = client.get(url)
    assert reopened.status_code == 200
    soup = BeautifulSoup(reopened.text, "html.parser")
    assert "2026-08-10" in soup.select_one('[data-wizard-imported] [data-print-id="start_date"]').text
    notice = soup.select_one("[data-external-changes-notice]")
    assert notice is not None
    assert "2026-08-03" in notice.text and "2026-08-10" in notice.text
    assert soup.select_one("textarea[data-copy-text]") is None
    assert soup.select_one("form[data-wizard-persisted-dirty]") is not None
    assert "変更されない備考" in reopened.text
    assert client.get(f"/daycare_start/9401/{saved['id']}/print").status_code == 409

    # 送迎ページを開いても「月」は外れ、「水」「金」の選択は保たれている。
    reopened_wid = _wizard_id(reopened.text)
    transport_page = _step(client, url, {
        "_wizard_id": reopened_wid, "_wizard_action": "change:transport",
        "_external_summary_id": str(saved["id"]),
    })
    tsoup = BeautifulSoup(transport_page.text, "html.parser")
    assert field_values(tsoup, "pickup_weekdays") == ["水"]
    assert field_values(tsoup, "dropoff_weekdays") == ["金"]

    # 見直す画面へ戻り、確定保存するとエラーなく保存され、連絡文と印刷が最新日付になる。
    _step(client, url, {
        "_wizard_id": reopened_wid, "_wizard_action": "next",
        "_external_summary_id": str(saved["id"]),
        "pickup_weekdays": ["水"], "dropoff_weekdays": ["金"],
    })
    resave = client.post(url, data={
        "_wizard_id": reopened_wid, "_wizard_action": "confirm", "_external_summary_id": str(saved["id"]),
    })
    assert resave.status_code == 200
    assert resave.json().get("summary_id") == saved["id"], resave.json()

    after = client.get(url)
    asoup = BeautifulSoup(after.text, "html.parser")
    assert asoup.select_one("[data-external-changes-notice]") is None
    copy_el = asoup.select_one("textarea[data-copy-text]")
    assert copy_el is not None
    assert "8月10日" in copy_el.text
    assert "8月3日" not in copy_el.text
    assert client.get(f"/daycare_start/9401/{saved['id']}/print").status_code == 200


def test_daycare_start_cancelled_schedule_keeps_saved_date_for_cancel_message(client, monkeypatch, cleanup):
    state = {"start_date": "2026-08-03", "cancelled": False}
    _patch_form(
        monkeypatch,
        "daycare_start",
        lambda p, _r: _daycare_imported(ptid=p, start_date=state["start_date"]),
        lambda _p, _r: {"cancelled": state["cancelled"]},
    )

    url = "/calendars/daycare/records/9401/802?calendar_dialog=1"
    wid = _wizard_id(client.get(url).text)
    for step_data in (
        {"contact_category": "新規", "exam_time": "10:30"},
        {"pickup_weekdays": ["月"], "dropoff_weekdays": ["月"]},
        {"bathing_type": "一般浴"},
        {},
        {"notes": "取消確認用"},
        {"written_on": "2026-08-01", "writer": "担当"},
    ):
        _step(client, url, {"_wizard_id": wid, "_wizard_action": "next", **step_data})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "confirm"})
    saved = store.by_external_key("daycare_start", 9401, "802")
    assert saved is not None
    cleanup.append(saved["id"])

    # i-MEDIC で日付が変わった後に取り消されても、保存時の日付を保持する。
    state["start_date"] = "2026-08-20"
    state["cancelled"] = True

    reopened = client.get(url)
    assert reopened.status_code == 200
    soup = BeautifulSoup(reopened.text, "html.parser")
    assert soup.select_one("[data-external-changes-notice]") is None
    assert "2026-08-03" in soup.select_one('[data-wizard-imported] [data-print-id="start_date"]').text

    reopened_wid = _wizard_id(reopened.text)
    _step(client, url, {
        "_wizard_id": reopened_wid, "_wizard_action": "change:cancellation",
        "_external_summary_id": str(saved["id"]),
    })
    _step(client, url, {
        "_wizard_id": reopened_wid, "_wizard_action": "next",
        "_external_summary_id": str(saved["id"]),
        "cancel_reason": "本人希望",
    })
    client.post(url, data={
        "_wizard_id": reopened_wid, "_wizard_action": "confirm", "_external_summary_id": str(saved["id"]),
    })
    cancelled_view = client.get(url)
    copy_el = BeautifulSoup(cancelled_view.text, "html.parser").select_one("textarea[data-copy-text]")
    assert copy_el is not None
    assert "本人希望" in copy_el.text
    assert "8月3日" in copy_el.text
    assert "8月20日" not in copy_el.text


def test_discharge_contact_fullscreen_mid_wizard_recheck_and_unreadable_errors(client, monkeypatch, cleanup):
    state = {"date": "2026-12-10", "error": None}

    def fetch_discharge(ptid: int, _record_id: str) -> Imported:
        if state["error"] is not None:
            raise state["error"]
        return _discharge_imported(ptid=ptid, discharge_date=state["date"])

    _patch_form(monkeypatch, "discharge_contact", fetch_discharge)

    url = "/calendars/discharges/records/9402/803?calendar_dialog=1"
    wid = _wizard_id(client.get(url).text)
    for step_data in (
        {"discharge_transport": "家族"},
        {"pre_discharge_visit": "無", "post_discharge_visit": "無", "pre_discharge_liaison": "無", "care_conference": "無"},
        {},
        {"repeat_use": "なし", "notes": "退所備考"},
        {"written_on": "2026-12-01", "writer": "担当"},
    ):
        _step(client, url, {"_wizard_id": wid, "_wizard_action": "next", **step_data})
    client.post(url, data={"_wizard_id": wid, "_wizard_action": "confirm"})
    saved = store.by_external_key("discharge_contact", 9402, "803")
    assert saved is not None
    cleanup.append(saved["id"])

    # 未変更時は全画面から開いても変更通知は出ず、連絡文と印刷がすぐ使える。
    full_url = f"/discharge_contact/9402/{saved['id']}"
    unchanged = client.get(full_url)
    assert unchanged.status_code == 200
    usoup = BeautifulSoup(unchanged.text, "html.parser")
    assert usoup.select_one("[data-external-changes-notice]") is None
    assert usoup.select_one("textarea[data-copy-text]") is not None
    assert client.get(f"{full_url}/print").status_code == 200

    # i-MEDIC の退所日を変更して全画面から開く。
    state["date"] = "2026-12-12"
    changed_full = client.get(full_url)
    assert changed_full.status_code == 200
    csoup = BeautifulSoup(changed_full.text, "html.parser")
    notice = csoup.select_one("[data-external-changes-notice]")
    assert notice is not None
    assert "2026-12-10" in notice.text and "2026-12-12" in notice.text
    assert csoup.select_one("textarea[data-copy-text]") is None
    assert csoup.select_one("form[data-wizard-persisted-dirty]") is not None
    assert client.get(f"{full_url}/print").status_code == 409

    # 備考を変更してから確定する直前に、i-MEDIC がさらに 2026-12-15 へ変わった場合、保存されず再確認になる。
    full_wid = _wizard_id(changed_full.text)
    change_resp = _step(client, full_url, {"_wizard_id": full_wid, "_wizard_action": "change:repeat-notes"})
    assert change_resp.status_code in (200, 303)
    next_resp = _step(client, full_url, {
        "_wizard_id": full_wid, "_wizard_action": "next",
        "repeat_use": "なし", "notes": "さらに変更後の備考",
    })
    assert next_resp.status_code in (200, 303)

    state["date"] = "2026-12-15"
    blocked_confirm = client.post(
        full_url, data={"_wizard_id": full_wid, "_wizard_action": "confirm"}, follow_redirects=False,
    )
    assert blocked_confirm.status_code == 303
    recheck = client.get(blocked_confirm.headers["location"])
    rsoup = BeautifulSoup(recheck.text, "html.parser")
    assert "2026-12-15" in rsoup.select_one('[data-wizard-imported] [data-print-id="discharge_date"]').text
    assert "2026-12-10" in rsoup.select_one("[data-external-changes-notice]").text
    assert "2026-12-15" in rsoup.select_one("[data-external-changes-notice]").text
    assert store.get(saved["id"])["field_values"]["discharge_date"] == "2026-12-10"

    # 接続不可（503）や予定消失（404）では保存されず、ウィザードセッションの編集内容も失われない。
    state["error"] = psycopg2.OperationalError("connection refused")
    assert client.get(full_url).status_code == 503
    assert client.get(f"{full_url}/print").status_code == 503
    assert client.post(full_url, data={"_wizard_id": full_wid, "_wizard_action": "confirm"}).status_code == 503

    state["error"] = LookupError("退所の予定が i-MEDIC に見つかりません。")
    assert client.get(full_url).status_code == 404
    assert client.get(f"{full_url}/print").status_code == 404
    assert client.post(full_url, data={"_wizard_id": full_wid, "_wizard_action": "confirm"}).status_code == 404

    # 復旧後に確定保存すると、先の備考編集も最新日付も保存される。
    state["error"] = None
    final_confirm = client.post(
        full_url, data={"_wizard_id": full_wid, "_wizard_action": "confirm"}, follow_redirects=False,
    )
    assert final_confirm.status_code == 303
    updated = store.get(saved["id"])
    assert updated["field_values"]["discharge_date"] == "2026-12-15"
    assert updated["field_values"]["notes"] == "さらに変更後の備考"
    printed = client.get(f"{full_url}/print")
    assert printed.status_code == 200
    date_cell = BeautifulSoup(printed.text, "html.parser").select_one('[data-print-id="discharge-contact-date"]')
    assert date_cell is not None
    assert re.search(r"12\s*月\s*15\s*日", date_cell.get_text())


def test_no_false_positive_for_format_differences_or_missing_legacy_keys(client, monkeypatch, cleanup):
    state = {"destination_name": ""}
    _patch_form(
        monkeypatch,
        "discharge_contact",
        lambda p, _r: _discharge_imported(
            ptid=p, discharge_date="2026-12-10", discharge_time="10:30",
            destination_name=state["destination_name"],
        ),
    )
    # 書式差（resident_id が int、時刻が HH:MM:SS）と欠落キー（destination_name 無し）を持つ記録を保存する。
    summary_id = store.create(
        "discharge_contact",
        9403,
        {
            "resident_id": 809202,
            "resident_name": "架空退所花子",
            "resident_floor": "2F",
            "discharge_date": "2026-12-10",
            "discharge_time": "10:30:00",
            "destination_kind": "医療機関入院",
            "discharge_transport": "家族",
            "written_on": "2026-12-01",
            "writer": "担当",
        },
        {"basic": {"ptid": 9403, "resident_number": "809202"}, "diseases": []},
        external_record_id="804",
    )
    cleanup.append(summary_id)

    # 最新値も空であれば、欠落キーと書式差は変更なしと判定され、コピー・印刷ができる。
    reopened = client.get(f"/discharge_contact/9403/{summary_id}")
    assert reopened.status_code == 200
    soup = BeautifulSoup(reopened.text, "html.parser")
    assert soup.select_one("[data-external-changes-notice]") is None
    assert soup.select_one("textarea[data-copy-text]") is not None
    assert client.get(f"/discharge_contact/9403/{summary_id}/print").status_code == 200

    # 保存記録に無い項目でも i-MEDIC に値があれば変更ありと判定し、再保存までコピー・印刷を抑止する。
    state["destination_name"] = "架空病院"
    changed = client.get(f"/discharge_contact/9403/{summary_id}")
    assert changed.status_code == 200
    csoup = BeautifulSoup(changed.text, "html.parser")
    notice = csoup.select_one("[data-external-changes-notice]")
    assert notice is not None
    assert "架空病院" in notice.text
    assert csoup.select_one("textarea[data-copy-text]") is None
    assert client.get(f"/discharge_contact/9403/{summary_id}/print").status_code == 409


def test_resident_id_with_ptid_is_excluded_from_change_detection(client, monkeypatch, cleanup):
    state = {"discharge_date": "2026-12-10"}
    _patch_form(
        monkeypatch,
        "discharge_contact",
        lambda p, _r: _discharge_imported(
            ptid=p, discharge_date=state["discharge_date"], discharge_time="10:30", destination_name="架空病院",
        ),
    )
    # Access 移行記録のように resident_id に内部キー ptid が保存されている記録を作成する。
    summary_id = store.create(
        "discharge_contact",
        9404,
        {
            "resident_id": "9404",
            "resident_name": "架空退所花子",
            "resident_floor": "2F",
            "discharge_date": "2026-12-10",
            "discharge_time": "10:30",
            "destination_kind": "医療機関入院",
            "destination_name": "架空病院",
            "discharge_transport": "家族",
            "written_on": "2026-12-01",
            "writer": "担当",
        },
        {"basic": {"ptid": 9404, "resident_number": "9404"}, "diseases": []},
        external_record_id="805",
    )
    cleanup.append(summary_id)

    # ほかの項目が同じなら変更通知は出ず、コピー・印刷ができる。
    reopened = client.get(f"/discharge_contact/9404/{summary_id}")
    assert reopened.status_code == 200
    soup = BeautifulSoup(reopened.text, "html.parser")
    assert soup.select_one("[data-external-changes-notice]") is None
    assert soup.select_one("textarea[data-copy-text]") is not None
    assert client.get(f"/discharge_contact/9404/{summary_id}/print").status_code == 200

    # ほかの項目が変わった場合も、変更通知に ptid は表示されない。
    state["discharge_date"] = "2026-12-12"
    changed = client.get(f"/discharge_contact/9404/{summary_id}")
    assert changed.status_code == 200
    csoup = BeautifulSoup(changed.text, "html.parser")
    notice = csoup.select_one("[data-external-changes-notice]")
    assert notice is not None
    assert "2026-12-10" in notice.text and "2026-12-12" in notice.text
    assert "9404" not in notice.text
