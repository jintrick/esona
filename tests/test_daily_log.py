"""施設業務日誌（フロアと日付ごとの帳票）。i-MEDIC は imedic_dev、独自データは実行ごとのテスト用 DB。"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import access_migration, access_reader, config, db, importer, store
from app.doctype import FORM_DEFINITIONS
from app.doctype.daily_log import daily_log
from app.doctype.daily_log.access_mapping import _SOURCE_COLUMNS
from app.forms.printing import format_print_date
from app.main import app
from tests.html_query import field_value

FORM_KEY = "daily_log"
DAY = dt.date(2026, 9, 1)
FLOORS = '{"２Fフロア": ["２Fフロア"], "新館フロア": ["新館１Fフロア", "新館２Fフロア"], "３Fフロア": ["３Fフロア"]}'


@pytest.fixture(autouse=True)
def floors_and_cleanup(monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FLOORS)
    yield
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM summary_revision WHERE summary_id IN (SELECT id FROM summary WHERE form_type = %s)", (FORM_KEY,))
        cur.execute("DELETE FROM summary WHERE form_type = %s", (FORM_KEY,))


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _input_value(page: str, name: str) -> str | None:
    """描画した HTML の、その名前の入力欄そのものの値。"""
    return field_value(BeautifulSoup(page, "html.parser"), name)


def _create(client, floor="２Fフロア", day=DAY, data=None) -> int:
    response = client.post("/daily_log/new", params={"floor": floor, "date": day.isoformat()},
                           data=data or {}, follow_redirects=False)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("#", 1)[0].rsplit("/", 1)[-1])


# --- 設定 -------------------------------------------------------------------

def test_floors_keep_configured_order_and_unset_means_empty(monkeypatch):
    assert list(config.daily_log_floors()) == ["２Fフロア", "新館フロア", "３Fフロア"]
    assert config.daily_log_floors()["新館フロア"] == ("新館１Fフロア", "新館２Fフロア")
    monkeypatch.delenv("DAILY_LOG_FLOORS")
    assert config.daily_log_floors() == {}


@pytest.mark.parametrize("raw", ["not json", '["a"]', '{"a": []}', '{"a": ["w"], "b": ["w"]}'])
def test_invalid_floor_settings_are_rejected(monkeypatch, raw):
    monkeypatch.setenv("DAILY_LOG_FLOORS", raw)
    with pytest.raises(RuntimeError):
        config.daily_log_floors()


# --- 計算 -------------------------------------------------------------------

def test_care_weighted_total_and_per_staff_round_half_up():
    values = {"care_level1": 9, "care_level2": 15, "care_level3": 7, "care_level4": 12, "care_level5": 2,
              "nurse_staff": 3, "care_staff": 0}
    result = daily_log.calculate(values)
    # 9*1 + 15*4 + 7*9 + 12*16 + 2*25 = 374。374/3 = 124.666…
    assert result["care_weighted_total"] == 374
    assert result["nurse_per_staff"] == 124.7
    assert result["care_per_staff"] is None
    assert daily_log.calculate({"care_level1": 1, "nurse_staff": 8})["nurse_per_staff"] == 0.1


def test_visit_and_outing_counts_come_from_the_kind_columns():
    result = daily_log.calculate({"visit": [{"kind": "定期"}, {"kind": "臨時"}, {"kind": "臨時"}],
                                  "outing": [{"kind": "外泊"}]})
    assert (result["visit_regular_count"], result["visit_temporary_count"]) == (1, 2)
    assert (result["outing_count"], result["overnight_count"]) == (0, 1)


def test_zero_counts_are_printed_as_a_value():
    extras = daily_log.print_extras({"log_date": DAY, "care_level1": 0, "care_level2": None})
    assert extras["care_level1"] == "0"
    assert extras["care_level2"] == ""


def test_print_date_uses_the_era_in_force_on_that_day():
    assert format_print_date(dt.date(2019, 4, 30), "era_year") == "平成31年"
    assert format_print_date(dt.date(2019, 5, 1), "era_year") == "令和1年"
    assert format_print_date(dt.date(2026, 9, 1), "weekday_name") == "火"


# --- i-MEDIC からの取り込み ---------------------------------------------------

def test_counts_follow_the_floor_setting():
    one = importer.fetch_daily_log_counts("２Fフロア", ("２Fフロア",), DAY)
    assert one.items["daily_log_total"].value == 47
    assert [one.items[f"daily_log_care_level{n}"].value for n in range(1, 6)] == [9, 15, 7, 12, 2]
    both = importer.fetch_daily_log_counts("x", ("２Fフロア", "３Fフロア"), DAY)
    assert both.items["daily_log_total"].value == 47 + 52
    annex = importer.fetch_daily_log_counts("新館フロア", ("新館１Fフロア", "新館２Fフロア"), DAY)
    assert annex.items["daily_log_total"].value == 45
    assert (annex.items["daily_log_admit_male"].value, annex.items["daily_log_admit_female"].value) == (16, 29)
    assert (one.items["daily_log_admit_male"].value, one.items["daily_log_admit_female"].value) == (22, 25)


# --- 画面と保存 ---------------------------------------------------------------

def test_open_reports_whether_a_record_exists_and_where_to_go(client):
    first = client.get("/daily_log/open", params={"floor": "２Fフロア", "date": DAY.isoformat()})
    assert first.status_code == 200
    assert first.json()["exists"] is False
    page = client.get(first.json()["url"])
    assert _input_value(page.text, "total") == "47"

    summary_id = _create(client, data={"total": "47", "nurse_staff": "3", "care_level3": "7"})
    record = store.by_floor_day(FORM_KEY, "２Fフロア", DAY)
    assert record["id"] == summary_id and record["ptid"] is None
    assert record["field_values"]["care_level3"] == 7
    assert record["field_values"]["written_on"] == DAY.isoformat()

    again = client.get("/daily_log/open", params={"floor": "２Fフロア", "date": DAY.isoformat()})
    assert again.json() == {"exists": True, "url": f"/daily_log/{summary_id}"}
    assert client.get(f"/daily_log/{summary_id}/print").status_code == 200


def test_empty_month_still_offers_create_with_the_configured_floors(client):
    page = BeautifulSoup(client.get("/daily_log/", params={"month": "2026-09"}).text, "html.parser")
    button = page.select_one("[data-daily-log-create]")
    assert button is not None and not button.has_attr("disabled")
    assert json.loads(button["data-floors"]) == list(config.daily_log_floors())
    assert page.select_one("#daily-log-rows") is not None


def test_create_button_is_shown_without_floor_setting(client, monkeypatch):
    monkeypatch.delenv("DAILY_LOG_FLOORS")
    page = BeautifulSoup(client.get("/daily_log/").text, "html.parser")
    button = page.select_one("[data-daily-log-create]")
    assert button is not None
    assert json.loads(button["data-floors"]) == []


def test_saved_values_are_not_read_again_from_imedic(client, monkeypatch):
    summary_id = _create(client)
    monkeypatch.setattr(importer, "fetch_daily_log_counts", lambda *_: pytest.fail("保存済みの日誌で i-MEDIC を読んだ"))
    assert client.get(f"/daily_log/{summary_id}").status_code == 200
    assert client.get(f"/daily_log/{summary_id}/print").status_code == 200


def test_second_create_for_the_same_floor_and_day_is_refused(client):
    _create(client)
    first_id = store.by_floor_day(FORM_KEY, "２Fフロア", DAY)["id"]
    again = client.post("/daily_log/new", params={"floor": "２Fフロア", "date": DAY.isoformat()},
                        data={"care_level3": "5"})
    assert again.status_code == 409
    assert _input_value(again.text, "care_level3") == "5"          # 送った入力は消えない
    assert f'href="/daily_log/{first_id}"' in again.text           # 先にできた記録を開く案内
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM summary WHERE form_type = %s", (FORM_KEY,))
        assert cur.fetchone()["n"] == 1


def test_edit_keeps_history_and_refuses_a_stale_version(client):
    summary_id = _create(client)
    version = store.get(summary_id)["version"]
    ok = client.post(f"/daily_log/{summary_id}", data={"_save_version": str(version), "care_staff": "5"},
                     follow_redirects=False)
    assert ok.status_code == 303
    stale = client.post(f"/daily_log/{summary_id}", data={"_save_version": str(version), "care_staff": "9"})
    assert stale.status_code == 409
    assert store.get(summary_id)["field_values"]["care_staff"] == 5
    with db.app_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM summary_revision WHERE summary_id = %s", (summary_id,))
        assert cur.fetchone()["n"] == 1


def test_negative_count_is_refused_without_saving(client):
    response = client.post("/daily_log/new", params={"floor": "２Fフロア", "date": DAY.isoformat()},
                           data={"care_level1": "-1"})
    assert response.status_code == 422
    assert store.by_floor_day(FORM_KEY, "２Fフロア", DAY) is None


def test_list_shows_only_the_month_asked_for(client):
    september = _create(client)
    october = _create(client, day=dt.date(2026, 10, 1))
    in_september = client.get("/daily_log/", params={"month": "2026-09"}).text
    assert f"/daily_log/{september}/print" in in_september
    assert f"/daily_log/{october}/print" not in in_september


def test_unknown_floor_bad_date_and_bad_month_are_refused(client):
    assert client.get("/daily_log/new", params={"floor": "無いフロア", "date": "2026-09-01"}).status_code == 404
    assert client.get("/daily_log/new", params={"floor": "２Fフロア", "date": "2026-13-01"}).status_code == 404
    assert client.get("/daily_log/", params={"month": "2026-13"}).status_code == 400


def test_daily_log_has_no_resident_form_urls(client):
    unknown = client.get("/daily_log/900000000", follow_redirects=False)     # 利用者IDとして開かれず、一覧へ戻る
    assert (unknown.status_code, unknown.headers["location"]) == (303, "/daily_log/")
    assert client.get("/residents/900000000/daily_log").status_code == 404


# --- Access からの移行 -------------------------------------------------------

def _access_row(report_id, floor, day, **values):
    row = dict.fromkeys(_SOURCE_COLUMNS)
    row.update({"レポートID": report_id, "フロア": floor, "日付": day, **values})
    return row


def test_migration_moves_valid_rows_once_and_rejects_the_rest(monkeypatch):
    app_only = store.create_floor_day(FORM_KEY, "３Fフロア", dt.date(2026, 9, 5), {"total": 1}, {})
    rows = [
        _access_row(1, "２Fフロア", dt.datetime(2026, 9, 1), **{"入所者総数": 47, "入所者数_要介護3": 7,
                                                              "負担度_看護スタッフ数": 1.5,
                                                              "受診状況_1_定期臨時": "定期通院"}),
        _access_row(2, "３Fフロア", dt.datetime(2026, 9, 1), **{"入所者総数": 52}),
        _access_row(3, "", dt.datetime(2026, 9, 1)),
        _access_row(4, "新館１Fフロア", dt.datetime(2026, 9, 1)),          # 設定に無いフロア名も Access の名前のまま移す
        _access_row(5, "２Fフロア", None),
        _access_row(6, "２Fフロア", dt.datetime(2026, 9, 2)),
        _access_row(7, "２Fフロア", dt.datetime(2026, 9, 2)),              # 同じフロア・日付が2行
        _access_row(8, "３Fフロア", dt.datetime(2026, 9, 5), **{"入所者総数": 99}),   # アプリに既にある
    ]
    monkeypatch.setattr(access_reader, "read_tables", lambda _p, specs, **_k: [rows for _ in specs])
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda *_: pytest.fail("利用者の照合は不要"))
    form = FORM_DEFINITIONS[FORM_KEY]

    assert access_migration.run(Path("fictional.mdb"), forms=[form]) == 0
    assert access_migration.run(Path("fictional.mdb"), forms=[form]) == 0       # 再実行しても増えない

    moved = store.list_floor_day(FORM_KEY, dt.date(2026, 9, 1), dt.date(2026, 10, 1))
    assert sorted((r["subject_floor"], r["subject_date"].day) for r in moved) == [
        ("新館１Fフロア", 1), ("２Fフロア", 1), ("３Fフロア", 1), ("３Fフロア", 5)]
    first = store.by_floor_day(FORM_KEY, "２Fフロア", DAY)
    assert first["field_values"]["total"] == 47
    assert first["field_values"]["visit"][0]["kind"] == "定期"
    assert first["field_values"]["nurse_staff"] == 1.5                           # 小数のスタッフ数も残る
    assert first["field_values"]["nurse_per_staff"] == 42                        # 7×9=63 を 1.5 で割る
    assert first["field_values"]["written_on"] == DAY.isoformat()
    assert store.get(app_only)["field_values"]["total"] == 1                    # アプリ側の記録は上書きされない


def test_migrated_record_opens_and_prints(client, monkeypatch):
    monkeypatch.setattr(access_reader, "read_tables",
                        lambda _p, specs, **_k: [[_access_row(1, "２Fフロア", dt.datetime(2026, 9, 1), **{"入所者総数": 47})] for _ in specs])
    assert access_migration.run(Path("fictional.mdb"), forms=[FORM_DEFINITIONS[FORM_KEY]]) == 0
    record = store.by_floor_day(FORM_KEY, "２Fフロア", DAY)
    edit = client.get(f"/daily_log/{record['id']}")
    assert edit.status_code == 200
    assert _input_value(edit.text, "total") == "47"
    printed = client.get(f"/daily_log/{record['id']}/print")
    assert printed.status_code == 200
    assert ">47<" in printed.text.replace(" ", "").replace("\n", "")


# --- 印刷の区分・行・欄 ---------------------------------------------------------

def _print_document(client, data=None):
    summary_id = _create(client, data=data)
    page = client.get(f"/daily_log/{summary_id}/print")
    return BeautifulSoup(page.text, "html.parser").select_one('article[data-print-form="daily-log"]')


def _cell_with_text(document, text: str):
    """欄の文字全体が text と一致する、ただ1つの欄。"""
    [cell] = [c for c in document.select('[data-print-role="cell"]') if c.get_text(strip=True) == text]
    return cell


def _nearest(element, role: str):
    return element.find_parent(attrs={"data-print-role": role})


def _role(element) -> str | None:
    return element.get("data-print-role")


def test_print_nests_every_part_as_section_row_cell(client):
    document = _print_document(client)
    containers = {"section", "header", "group"}
    cells = document.select('[data-print-role="cell"], [data-print-role="heading"]')
    assert cells
    assert all(_role(cell.parent) == "row" for cell in cells)
    assert all(_role(row.parent) in containers for row in document.select('[data-print-role="row"]'))
    for container in document.select(", ".join(f'[data-print-role="{role}"]' for role in containers)):
        assert {_role(child) for child in container.find_all(recursive=False)} <= {"row", "group"}
    for text in document.select(".print-label, .print-value"):
        assert text.find_parent(attrs={"data-print-role": ["cell", "heading"]}) is not None
    assert not document.select("h2")


def test_print_date_parts_are_separate_cells(client):
    document = _print_document(client, {"manager_care": "架空介護者", "manager_nursing": "架空看護者"})
    row = _nearest(_cell_with_text(document, format_print_date(DAY, "era_year")), "row")
    texts = [cell.get_text(strip=True) for cell in row.find_all(recursive=False)]
    parts = [format_print_date(DAY, part) for part in ("era_year", "month", "day", "weekday_name")]
    positions = [texts.index(part) for part in parts]
    assert positions == sorted(positions)
    assert {"架空介護者", "架空看護者"} <= set(texts)


def test_population_heading_and_value_rows_have_the_same_cells(client):
    document = _print_document(client, {"total": "47", "admit_male": "22"})
    values_row = document.select_one('[data-print-id="population-total"]').parent
    headings_row = values_row.find_previous_sibling(attrs={"data-print-role": "row"})
    values = values_row.find_all(recursive=False)
    assert len(headings_row.find_all(recursive=False)) == len(values)
    assert values[0].select_one(".print-value").get_text() == "47"
    assert values[1].select_one(".print-value").get_text() == "22"


def test_side_by_side_parts_are_separate_groups_in_one_section(client):
    document = _print_document(client, {
        "recreation": "架空の行事", "dementia_none": "37", "nurse_staff": "3",
        "outing-0-room": "201", "transfer-0-room": "305",
    })

    def group_of(text):
        [value] = [v for v in document.select(".print-value") if v.get_text(strip=True) == text]
        return _nearest(value, "group")

    recreation, dementia, burden = group_of("架空の行事"), group_of("37"), group_of("3")
    assert dementia is burden
    for left, right in ((recreation, dementia), (group_of("201"), group_of("305"))):
        assert left is not right
        assert left.parent is right.parent
        assert _role(left.parent) == "section"


def test_counts_are_not_printed(client):
    data = {f"visit-{n}-kind": "臨時" for n in range(4)}
    data |= {f"outing-{n}-kind": "外泊" for n in range(3)}
    document = _print_document(client, data)
    values = [v.get_text(strip=True) for v in document.select(".print-value")]
    assert "臨時" in values and "外泊" in values
    assert "4" not in values and "3" not in values


def test_footer_prints_the_configured_facility_name(client, monkeypatch):
    monkeypatch.setenv("FACILITY_NAME", "架空施設")
    footer = _print_document(client).select_one('[data-print-id="document-footer"]')
    value = footer.select_one(".print-value")
    assert value.get_text(strip=True) == "架空施設"
    assert value.find_previous_sibling(class_="print-label") is not None


def test_saved_record_on_a_floor_outside_the_setting_is_not_changed_from_the_screen(client, monkeypatch):
    summary_id = _create(client, data={"manager_care": "変更前"})
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"３Fフロア": ["３Fフロア"]}')
    client.post(f"/daily_log/{summary_id}", data={"manager_care": "変更後"}, follow_redirects=False)
    assert store.get(summary_id)["field_values"]["manager_care"] == "変更前"


# --- 看護処置等の初期値（看護処置状況の割り当てから数える。ADR 0020） ------------

NEW_ANNEX = "新館フロア"
ANNEX_WARD_1, ANNEX_WARD_2, FLOOR_2 = "新館１Fフロア", "新館２Fフロア", "２Fフロア"
TUESDAY, WEDNESDAY = 2, 3  # 2026-09-01 は火曜、2026-09-02 は水曜


def _save_schedule(weekday, floor, residents, selected):
    """看護処置状況の保存と同じく、読んだ版番号を付けて、フロア（DAILY_LOG_FLOORS の名前）単位で保存する。"""
    from app import nursing_care_schedule
    version, _ = nursing_care_schedule.read_assignments(weekday, floor, residents)
    nursing_care_schedule.save_assignments(weekday, floor, residents, selected, expected_version=version)


@pytest.fixture
def nursing_roster(monkeypatch):
    people = [
        {"ptid": 9101, "name": "架空 一", "ward_name": ANNEX_WARD_1, "in_residence": True},
        {"ptid": 9102, "name": "架空 二", "ward_name": ANNEX_WARD_2, "in_residence": True},
        {"ptid": 9103, "name": "架空 三", "ward_name": ANNEX_WARD_1, "in_residence": False},  # 退所済み
        {"ptid": 9104, "name": "架空 四", "ward_name": FLOOR_2, "in_residence": True},
    ]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    ptids = [person["ptid"] for person in people]
    # 退所済みの 9103 にも割り当てを置き、在所者だけが数えられることを確かめる。
    _save_schedule(TUESDAY, NEW_ANNEX, {9101, 9103}, {(9101, 1), (9101, 10), (9103, 10)})
    _save_schedule(TUESDAY, NEW_ANNEX, {9102}, {(9102, 10)})
    _save_schedule(TUESDAY, FLOOR_2, {9104}, {(9104, 10)})
    _save_schedule(WEDNESDAY, NEW_ANNEX, {9101}, {(9101, 2)})
    yield
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM nursing_care_assignment WHERE ptid = ANY(%s)", (ptids,))
        cur.execute("DELETE FROM nursing_care_schedule_save WHERE weekday IN (2, 3)")
        cur.execute("DELETE FROM nursing_care_schedule_version WHERE ward IN (%s, %s)", (NEW_ANNEX, FLOOR_2))


def test_new_record_starts_with_the_nursing_care_counts_of_its_weekday_and_floor(client, nursing_roster):
    page = client.get("/daily_log/new", params={"floor": NEW_ANNEX, "date": DAY.isoformat()})
    assert page.status_code == 200
    assert _input_value(page.text, "procedure_1") == "1"
    assert _input_value(page.text, "procedure_10") == "2"   # 9101 と 9102。退所済みの 9103 は数えない
    assert _input_value(page.text, "procedure_2") == "0"


def test_new_record_counts_the_weekday_of_the_date_asked_for(client, nursing_roster):
    page = client.get("/daily_log/new", params={"floor": NEW_ANNEX, "date": "2026-09-02"})
    assert _input_value(page.text, "procedure_2") == "1"
    assert _input_value(page.text, "procedure_10") == "0"


def test_new_record_counts_only_the_floor_it_is_made_for(client, nursing_roster):
    page = client.get("/daily_log/new", params={"floor": FLOOR_2, "date": DAY.isoformat()})
    assert _input_value(page.text, "procedure_10") == "1"
    assert _input_value(page.text, "procedure_1") == "0"


def test_saved_procedure_counts_are_kept_as_entered_and_not_counted_again(client, nursing_roster, monkeypatch):
    summary_id = _create(client, floor=NEW_ANNEX, data={"procedure_10": "5"})
    assert store.get(summary_id)["field_values"]["procedure_10"] == 5
    _save_schedule(TUESDAY, ANNEX_WARD_1, {9101, 9103}, set())
    page = client.get(f"/daily_log/{summary_id}")
    assert _input_value(page.text, "procedure_10") == "5"


def test_new_record_shows_a_retry_message_when_imedic_cannot_be_read(client, nursing_roster, monkeypatch):
    def unavailable(*_):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_daily_log_counts", unavailable)
    response = client.get("/daily_log/new", params={"floor": NEW_ANNEX, "date": DAY.isoformat()})
    assert response.status_code == 503
    assert "もう一度開いてください" in response.text


# --- 「看護処置状況を開く」（ポップアップ。日誌と同じ曜日・フロアの看護処置状況の断片） ----------

def _nursing_care_url(page: str) -> str:
    [button] = BeautifulSoup(page, "html.parser").select("[data-nursing-care-url]")
    return json.loads(button["data-nursing-care-url"])


def _nursing_care_popup(client, floor=NEW_ANNEX):
    """新規作成の画面が出すボタンの URL で、断片を取る。ボタンの URL は JSON の文字列。"""
    page = client.get("/daily_log/new", params={"floor": floor, "date": DAY.isoformat()}).text
    url = _nursing_care_url(page)
    response = client.get(url)
    assert response.status_code == 200, response.text
    return url, response.text


def _fragment_save_version(fragment: str) -> str:
    return BeautifulSoup(fragment, "html.parser").select_one('input[name="_save_version"]')["value"]


def test_daily_log_opens_the_nursing_care_schedule_of_its_weekday_and_floor(client, nursing_roster):
    url, fragment = _nursing_care_popup(client)
    assert "weekday=2" in url                                # 2026-09-01 は火曜
    assert "<html" not in fragment
    form = BeautifulSoup(fragment, "html.parser").select_one("form[data-nursing-care-form]")
    assert form is not None
    # 新館フロアの在所者だけ。退所済みの 9103 と、ほかのフロアの 9104 は無い
    assert {box["value"] for box in form.select('input[name="resident"]')} == {"9101", "9102"}
    created = _create(client, floor=NEW_ANNEX)
    assert _nursing_care_url(client.get(f"/daily_log/{created}").text) == url   # 修正の画面も同じ行き先


def test_saving_from_the_popup_returns_the_counts_of_the_whole_floor(client, nursing_roster):
    from app import nursing_care_schedule
    url, fragment = _nursing_care_popup(client)
    created = _create(client, floor=NEW_ANNEX)
    before = store.get(created)["field_values"]["procedure_10"]
    response = client.post(
        url.split("?")[0] + "?dialog=1",
        data={"weekday": "2", "floor": NEW_ANNEX, "_save_version": _fragment_save_version(fragment),
              "resident": ["9101"], "selected": ["9101:1"]},
        follow_redirects=False,
    )
    assert response.status_code == 200, response.text
    counts = response.json()["counts"]
    assert set(counts) == {str(number) for number in nursing_care_schedule.PROCEDURES}
    assert counts["1"] == 1
    assert counts["10"] == 1                                 # 送られなかった 9102 の割り当ては、保存せず数える
    # 送られなかった在所者の割り当ては消えない。日誌の保存済みの人数も変わらない
    _, assignments = nursing_care_schedule.read_assignments(TUESDAY, NEW_ANNEX, {9102})
    assert (9102, 10) in assignments
    assert store.get(created)["field_values"]["procedure_10"] == before


def test_popup_save_after_another_save_is_refused_and_keeps_the_entered_checks(client, nursing_roster):
    from app import nursing_care_schedule
    url, fragment = _nursing_care_popup(client)
    _save_schedule(TUESDAY, NEW_ANNEX, {9101}, {(9101, 2)})   # 別の職員が先に保存する
    response = client.post(
        url.split("?")[0] + "?dialog=1",
        data={"weekday": "2", "floor": NEW_ANNEX, "_save_version": _fragment_save_version(fragment),
              "resident": ["9101"], "selected": ["9101:1"]},
        follow_redirects=False,
    )
    assert response.status_code == 409
    assert response.headers.get("X-Save-Conflict") == "1"
    checked = BeautifulSoup(response.text, "html.parser").select_one('input[value="9101:1"]')
    assert checked.has_attr("checked")                       # 入力したチェックが残る
    _, assignments = nursing_care_schedule.read_assignments(TUESDAY, NEW_ANNEX, {9101})
    assert assignments == {(9101, 2)}                        # 先の保存のまま


def test_popup_is_not_offered_for_a_floor_outside_the_setting(client, nursing_roster, monkeypatch):
    url, _ = _nursing_care_popup(client)
    created = _create(client, floor=NEW_ANNEX)
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"２Fフロア": ["２Fフロア"]}')
    assert "data-nursing-care-url" not in client.get(f"/daily_log/{created}").text
    assert client.get(url).status_code == 422


def test_broken_floor_setting_does_not_stop_a_saved_record_from_opening(client, nursing_roster, monkeypatch):
    created = _create(client, floor=NEW_ANNEX)
    monkeypatch.setenv("DAILY_LOG_FLOORS", "{")
    assert client.get(f"/daily_log/{created}").status_code == 200
    assert client.get(f"/daily_log/{created}/print").status_code == 200


# --- 可変行 -------------------------------------------------------------------

def _page(response):
    return BeautifulSoup(response.text, "html.parser")


def test_new_log_starts_with_one_blank_row_in_each_part(client):
    page = _page(client.get("/daily_log/new", params={"floor": "２Fフロア", "date": DAY.isoformat()}))
    for name in ("visit", "outing", "transfer"):
        assert len(page.select(f'[data-form-rows="{name}"] > ol > li')) == 1


def test_rows_beyond_five_are_saved_in_order_and_counted(client):
    data = {}
    for number, name in enumerate(["一", "二", "三", "空", "四", "五", "六", "七"]):
        if name != "空":
            data[f"visit-{number}-resident"] = name
    data["visit-7-kind"] = "定期"
    summary_id = _create(client, data=data)
    values = store.get(summary_id)["field_values"]
    assert [row["resident"] for row in values["visit"]] == ["一", "二", "三", "四", "五", "六", "七"]
    assert values["visit_regular_count"] == 1
    page = _page(client.get(f"/daily_log/{summary_id}"))
    assert _input_value(str(page), "visit-6-resident") == "七"
    printed = client.get(f"/daily_log/{summary_id}/print").text
    assert all(f">{name}<" in printed for name in ("一", "五", "六", "七"))


def test_print_keeps_five_frames_for_a_short_part(client):
    document = _print_document(client, {"visit-0-resident": "架空利用者"})
    assert len(document.select('[data-print-id^="visit-row-"]')) == 5


def _directory(*people):
    return [{"ptid": ptid, "resident_number": str(ptid), "name": name, "kana": "", "age": 80, "sex": "女",
             "in_residence": in_residence, "ward_name": ward, "room": room, "bed": "1",
             "admission_date": None, "discharge_date": None, "registration_date": None}
            for ptid, name, ward, room, in_residence in people]


PEOPLE = _directory(
    (1, "新館一", "新館１Fフロア", "101", True), (2, "新館二", "新館２Fフロア", "201", True),
    (3, "二階", "２Fフロア", "205", True), (4, "退所者", None, "", False),
)


def test_resident_picker_starts_on_the_first_ward_of_the_log_floor(client, monkeypatch):
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: PEOPLE)
    page = _page(client.get("/daily_log/residents", params={"floor": "新館フロア"}))
    checked = page.select_one('[role="radiogroup"] input[checked]')
    assert checked["value"] == "新館１Fフロア"
    assert {radio["value"] for radio in page.select('[role="radiogroup"] input')} >= {"新館２Fフロア", "２Fフロア"}
    assert {row["data-ptid"] for row in page.select("tbody tr")} == {"1", "2", "3", "4"}


def test_resident_lookup_gives_the_room_only_while_in_residence(client, monkeypatch):
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: PEOPLE)
    assert client.get("/daily_log/residents/2").json() == {"name": "新館二", "room": "201"}
    assert client.get("/daily_log/residents/4").json() == {"name": "退所者", "room": ""}
    assert client.get("/daily_log/residents/99").status_code == 404


def test_migrated_rows_can_be_edited_and_printed(client, monkeypatch):
    row = _access_row(1, "２Fフロア", dt.datetime(2026, 9, 1), **{
        "受診状況_1_利用者": "移行一", "受診状況_3_利用者": "移行三", "受診状況_3_定期臨時": "臨時"})
    monkeypatch.setattr(access_reader, "read_tables", lambda _p, specs, **_k: [[row] for _ in specs])
    assert access_migration.run(Path("fictional.mdb"), forms=[FORM_DEFINITIONS[FORM_KEY]]) == 0
    record = store.by_floor_day(FORM_KEY, "２Fフロア", DAY)
    assert [item["resident"] for item in record["field_values"]["visit"]] == ["移行一", "移行三"]
    edit = client.get(f"/daily_log/{record['id']}")
    assert _input_value(edit.text, "visit-1-resident") == "移行三"
    saved = client.post(f"/daily_log/{record['id']}", follow_redirects=False, data={
        "_save_version": str(record["version"]), "visit-0-resident": "移行一", "visit-1-resident": "直した人",
        "visit-1-kind": "臨時"})
    assert saved.status_code == 303, saved.text
    printed = client.get(f"/daily_log/{record['id']}/print").text
    assert ">移行一<" in printed and ">直した人<" in printed
