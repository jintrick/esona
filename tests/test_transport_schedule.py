"""送迎予定表。i-MEDIC は imedic_dev の実際の予定を読み、帳票は架空の値でテスト用 DB に作る。

比較には ID・日付・架空の値だけを使う（失敗時の表示に i-MEDIC の行の中身を出さないため）。
"""
from __future__ import annotations

import datetime as dt
import itertools

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, importer, main, rehab_transport, store

DAY = dt.timedelta(days=1)
_VISIT_DAY = dt.date(2026, 12, 1)

_SCHEDULE_CONDITIONS = {
    "short_stay": "syurui_cd IN ('22', '25') AND del_flg = 0 AND date_e < DATE '3000-01-01' "
                  "AND date_e - date_s BETWEEN 1 AND 2",
    "cancelled": "syurui_cd IN ('22', '25') AND del_flg = 1 AND date_e < DATE '3000-01-01'",
    "discharged": "syurui_cd = '52' AND del_flg = 0 AND date_e < DATE '3000-01-01' AND date_e - date_s > 20",
    "in_stay": "syurui_cd = '52' AND del_flg = 0 AND date_e >= DATE '3000-01-01'",
}


@pytest.fixture(scope="module")
def schedules() -> dict[str, dict]:
    assert db.config.imedic_db().name == "imedic_dev"
    found = {}
    with db.imedic_cursor() as cur:
        for name, condition in _SCHEDULE_CONDITIONS.items():
            cur.execute(
                "SELECT ptid, rireki_id::text AS record_id, date_s, date_e FROM ktbl_riyorireki "
                f"WHERE {condition} ORDER BY date_s DESC, ptid, rireki_id LIMIT 1"
            )
            row = cur.fetchone()
            assert row, f"imedic_dev に条件 {name} の予定がない"
            found[name] = {**row, "ptid": int(row["ptid"])}
    return found


@pytest.fixture(scope="module", autouse=True)
def no_rehab_transports():
    """ここでは帳票の予定だけを確かめるので、リハ送迎の設定を0件にする。"""
    version, saved = rehab_transport.read_settings()
    rehab_transport.save_settings([], expected_version=version)
    yield
    rehab_transport.save_settings(saved, expected_version=rehab_transport.read_settings()[0])


@pytest.fixture()
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture()
def make():
    """帳票を作る。テストの終了時に削除する。"""
    created: list[int] = []

    def create(form_type: str, schedule: dict, **values) -> int:
        record_id = None if form_type == "visit" else schedule["record_id"]
        values = {key: value.isoformat() if isinstance(value, dt.date) else value for key, value in values.items()}
        summary_id = store.create(
            form_type, schedule["ptid"], {"resident_name": "架空利用者", **values},
            {"basic": {}, "diseases": []}, external_record_id=record_id,
        )
        created.append(summary_id)
        return summary_id

    yield create
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM summary_revision WHERE summary_id = ANY(%s)", (created,))
        cur.execute("DELETE FROM summary WHERE id = ANY(%s)", (created,))


@pytest.fixture()
def today(monkeypatch):
    def set_today(day: dt.date) -> None:
        monkeypatch.setattr(main, "japan_today", lambda: day)

    set_today(_VISIT_DAY)
    return set_today


def _visit(make, schedule: dict, day: dt.date = _VISIT_DAY, time: str | None = "10:00",
           transport: str = "公用車あり", **values) -> str:
    summary_id = make("visit", schedule, visit_date=day, departure_time=time, transport=transport, **values)
    return f"/visit/{schedule['ptid']}/{summary_id}"


def _external(calendar: str, schedule: dict) -> str:
    return f"/calendars/{calendar}/records/{schedule['ptid']}/{schedule['record_id']}"


def _days(html: str) -> dict[dt.date, list]:
    """日付ごとの、予定の行。表示の順。"""
    days = {}
    for section in BeautifulSoup(html, "html.parser").select("[data-view-value] section"):
        day = dt.date.fromisoformat(section.select_one("h2 time")["datetime"])
        days[day] = section.select("tbody tr")
    return days


def _hrefs(client, start: str = "") -> dict[dt.date, list[str]]:
    response = client.get("/calendars/transport/days", params={"start": start})
    assert response.status_code == 200
    return {day: [row.select_one("a")["href"] for row in rows] for day, rows in _days(response.text).items()}


def _shown(client) -> list[tuple[dt.date, str]]:
    return [(day, href) for day, hrefs in _hrefs(client).items() for href in hrefs]


def test_page_shows_each_day_from_today_and_ignores_a_start_in_the_url(client, make, today, schedules):
    schedule = schedules["short_stay"]
    later = _visit(make, schedule, _VISIT_DAY + 2 * DAY)
    first = _visit(make, schedule, _VISIT_DAY)
    second = _visit(make, schedule, _VISIT_DAY + DAY)
    _visit(make, schedule, _VISIT_DAY + 3 * DAY)

    response = client.get("/calendars/transport", params={"start": (_VISIT_DAY + DAY).isoformat()})

    assert response.status_code == 200
    days = _days(response.text)
    assert list(days) == [_VISIT_DAY, _VISIT_DAY + DAY, _VISIT_DAY + 2 * DAY]
    assert [[row.select_one("a")["href"] for row in rows] for rows in days.values()] == [[first], [second], [later]]


def _four_kinds(make, schedules, *, method: str | None = None) -> list[str]:
    """4種類の帳票を作る。method を渡すと、出発日・時刻を残したまま送迎方法をその値にする。"""
    short, long = schedules["short_stay"], schedules["discharged"]
    visit = _visit(make, short, short["date_s"], transport=method or "公用車あり",
                   resident_name="架空受診者", resident_floor="1F")
    make("admission", short, resident_name="架空入所者", room_name="201", admission_transport=method or "公用車", discharge_transport=method or "公用車",
         pickup_departure_date=short["date_s"], pickup_departure_time="09:00",
         dropoff_departure_date=short["date_e"], dropoff_departure_time="14:00")
    make("discharge_contact", long, resident_name="架空退所者", resident_floor="3F",
         discharge_transport=method or "公用車",
         dropoff_departure_date=short["date_s"], dropoff_departure_time="15:00")
    return [visit, _external("admissions", short), _external("discharges", long)]


def test_shows_the_four_kinds_of_public_car_transport(client, make, today, schedules):
    short = schedules["short_stay"]
    today(short["date_s"])
    visit, admission, contact = _four_kinds(make, schedules)

    days = _days(client.get("/calendars/transport/days").text)

    def row_values(row) -> tuple[str, ...]:
        time, purpose, resident, floor = row.select("td")
        link = resident.select_one("a")
        return (link["href"], time.get_text(strip=True), purpose.get_text(strip=True),
                link.get_text(strip=True), floor.get_text(strip=True))

    assert [row_values(row) for row in days[short["date_s"]]] == [
        (admission, "9:00", "迎え", "架空入所者", "2F"),
        (visit, "10:00", "受診", "架空受診者", "1F"),
        (contact, "15:00", "送り", "架空退所者", "3F"),
    ]
    assert [row_values(row) for row in days[short["date_e"]] if row.select_one("a")["href"] == admission] == [
        (admission, "14:00", "送り", "架空入所者", "2F"),
    ]


@pytest.mark.parametrize("method", ["家族", "タクシー"])
def test_other_transport_methods_are_not_shown_even_with_departure_values(client, make, today, schedules, method):
    today(schedules["short_stay"]["date_s"])
    _four_kinds(make, schedules, method=method)

    assert _shown(client) == []


def test_saving_another_transport_method_removes_the_entry(client, make, today, schedules):
    path = _visit(make, schedules["short_stay"])
    assert _shown(client) == [(_VISIT_DAY, path)]

    saved = client.post(f"{path}?calendar_dialog=1", data={
        "visit_date": _VISIT_DAY.isoformat(), "transport": "自家用車", "departure_time": "10:00",
        "_save_version": "1",
    })

    assert saved.status_code == 200
    assert _shown(client) == []


def test_entries_are_ordered_by_departure_time_with_undecided_last(client, make, today, schedules):
    schedule = schedules["short_stay"]
    afternoon = _visit(make, schedule, time="13:00")
    undecided = _visit(make, schedule, time=None)
    morning = _visit(make, schedule, time="09:05")

    response = client.get("/calendars/transport/days")

    rows = _days(response.text)[_VISIT_DAY]
    assert [row.select_one("a")["href"] for row in rows] == [morning, afternoon, undecided]
    assert rows[-1].select_one("td").get_text(strip=True) == "時刻未定"


def test_admission_without_departure_date_uses_imedic_dates(client, make, today, schedules):
    short = schedules["short_stay"]
    today(short["date_s"])
    make("admission", short, admission_transport="公用車", discharge_transport="公用車")

    response = client.get("/calendars/transport/days")

    path = _external("admissions", short)
    assert _shown(client) == [(short["date_s"], path), (short["date_e"], path)]
    assert BeautifulSoup(response.text, "html.parser").select('[data-ui="badge"].badge--caution') == []


def test_long_stay_admission_dropoff_without_departure_date_is_not_shown(client, make, today, schedules):
    long = schedules["discharged"]
    today(long["date_e"])
    make("admission", long, discharge_transport="公用車")

    assert _shown(client) == []


def test_cancelled_admission_is_not_shown(client, make, today, schedules):
    cancelled = schedules["cancelled"]
    today(cancelled["date_s"])
    make("admission", cancelled, admission_transport="公用車", pickup_departure_date=cancelled["date_s"],
         pickup_departure_time="09:00")

    assert _shown(client) == []


def test_long_stay_dropoff_is_not_shown_while_the_discharge_date_is_undecided(client, make, today, schedules):
    stay = schedules["in_stay"]
    make("discharge_contact", stay, discharge_transport="公用車", dropoff_departure_date=_VISIT_DAY,
         dropoff_departure_time="09:00")
    make("admission", stay, discharge_transport="公用車", dropoff_departure_date=_VISIT_DAY,
         dropoff_departure_time="09:00")

    assert _shown(client) == []


def test_long_stay_admission_dropoff_is_not_shown_while_the_discharge_date_is_undecided(
    client, make, today, schedules,
):
    make("admission", schedules["in_stay"], discharge_transport="公用車", dropoff_departure_date=_VISIT_DAY,
         dropoff_departure_time="09:00")

    assert _shown(client) == []


def test_changed_imedic_date_is_shown_on_both_days_with_both_dates(client, make, today, schedules):
    short = schedules["short_stay"]
    admission_date, departure = short["date_s"], short["date_s"] + DAY
    today(admission_date)
    make("admission", short, admission_transport="公用車", pickup_departure_date=departure,
         pickup_departure_time="09:00")

    response = client.get("/calendars/transport/days")

    days = _days(response.text)
    assert [day for day, rows in days.items() if rows] == [admission_date, departure]
    for day in (admission_date, departure):
        [row] = days[day]
        text = row.get_text()
        assert row.select_one('[data-ui="badge"].badge--caution') is not None
        assert f"{admission_date.month}/{admission_date.day}" in text
        assert f"{departure.month}/{departure.day}" in text


@pytest.mark.parametrize("shown_date", ["departure", "imedic"])
def test_changed_date_is_found_when_only_one_date_is_in_range(client, make, today, schedules, shown_date):
    short = schedules["short_stay"]
    departure = short["date_s"] + 10 * DAY
    day = departure if shown_date == "departure" else short["date_s"]
    today(day)
    make("admission", short, admission_transport="公用車", pickup_departure_date=departure,
         pickup_departure_time="09:00")

    response = client.get("/calendars/transport/days")

    assert _shown(client) == [(day, _external("admissions", short))]
    assert BeautifulSoup(response.text, "html.parser").select_one('[data-ui="badge"].badge--caution') is not None


def test_discharge_contact_replaces_the_admission_dropoff_even_on_another_day(client, make, today, schedules):
    long = schedules["discharged"]
    discharge = long["date_e"]
    today(discharge - DAY)
    make("admission", long, discharge_transport="公用車", dropoff_departure_date=discharge - DAY,
         dropoff_departure_time="09:00")
    make("discharge_contact", long, discharge_transport="公用車", dropoff_departure_date=discharge,
         dropoff_departure_time="10:00")

    assert _shown(client) == [(discharge, _external("discharges", long))]


def test_each_entry_opens_its_own_form(client, make, today, schedules):
    today(schedules["short_stay"]["date_s"])
    visit, admission, contact = _four_kinds(make, schedules)

    for path, form_key in ((visit, "visit"), (admission, "admission"), (contact, "discharge_contact")):
        opened = client.get(f"{path}?calendar_dialog=1")
        assert opened.status_code == 200
        assert BeautifulSoup(opened.text, "html.parser").select_one(f'[data-print-form="{form_key}"]') is not None


def test_saved_departure_time_changes_the_order(client, make, today, schedules):
    schedule = schedules["short_stay"]
    first = _visit(make, schedule, time="09:00")
    second = _visit(make, schedule, time="10:00")

    saved = client.post(f"{first}?calendar_dialog=1", data={
        "visit_date": _VISIT_DAY.isoformat(), "transport": "公用車あり", "departure_time": "11:00",
        "_save_version": "1",
    })

    assert saved.status_code == 200
    assert _hrefs(client)[_VISIT_DAY] == [second, first]


def test_later_start_moves_the_three_days(client, make, today, schedules):
    path = _visit(make, schedules["short_stay"], _VISIT_DAY + 3 * DAY)

    shown = _hrefs(client, (_VISIT_DAY + DAY).isoformat())

    assert list(shown) == [_VISIT_DAY + DAY, _VISIT_DAY + 2 * DAY, _VISIT_DAY + 3 * DAY]
    assert shown[_VISIT_DAY + 3 * DAY] == [path]


@pytest.mark.parametrize("start", [(_VISIT_DAY - DAY).isoformat(), "20261202", "2026-02-30", "9999-12-31"])
def test_past_or_invalid_start_is_rejected(client, make, today, schedules, start):
    _visit(make, schedules["short_stay"], _VISIT_DAY - DAY)

    response = client.get("/calendars/transport/days", params={"start": start})

    assert response.status_code == 400
    assert "<a " not in response.text


def test_shows_more_than_sixteen_entries_on_one_day(client, make, today, schedules):
    times = (f"{hour:02d}:{minute:02d}" for hour, minute in itertools.product(range(9, 15), (0, 15, 30)))
    paths = [_visit(make, schedules["short_stay"], time=next(times)) for _ in range(17)]

    assert _hrefs(client)[_VISIT_DAY] == paths


@pytest.mark.parametrize("target", [
    (importer, "fetch_transport_schedules"), (store, "list_by_external_keys"), (rehab_transport, "read_settings"),
])
def test_unreadable_source_fails_instead_of_showing_a_partial_table(make, today, schedules, monkeypatch, target):
    path = _visit(make, schedules["short_stay"])

    def unreadable(*args, **kwargs):
        raise psycopg2.OperationalError("unreadable")

    monkeypatch.setattr(*target, unreadable)
    with TestClient(main.app, raise_server_exceptions=False) as client:
        response = client.get("/calendars/transport/days")

    assert response.status_code == 500
    assert path not in response.text
