"""フロアツールと検温表・血圧測定表の印刷のテスト。"""
from __future__ import annotations

import datetime as dt

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import importer
from app.main import app

FIVE_FLOORS_JSON = (
    '{"新館フロア": ["新館１Fフロア", "新館２Fフロア"], '
    '"２Fフロア": ["２Fフロア"], "３Fフロア": ["３Fフロア"], "４Fフロア": ["４Fフロア"]}'
)


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def _sample_people() -> list[dict]:
    return [
        {
            "ptid": 101,
            "resident_number": "000101",
            "name": "新館一階 太郎",
            "kana": "ｼﾝｶﾝｲｯｶｲ ﾀﾛｳ",
            "in_residence": True,
            "ward_name": "新館１Fフロア",
            "room": "101",
            "bed": "1",
        },
        {
            "ptid": 102,
            "resident_number": "000102",
            "name": "新館一階 次郎",
            "kana": "ｼﾝｶﾝｲｯｶｲ ｼﾞﾛｳ",
            "in_residence": True,
            "ward_name": "新館１Fフロア",
            "room": "101",
            "bed": "2",
        },
        {
            "ptid": 103,
            "resident_number": "000103",
            "name": "新館一階 退所",
            "kana": "ｼﾝｶﾝｲｯｶｲ ﾀｲｼｮ",
            "in_residence": False,
            "ward_name": "新館１Fフロア",
            "room": "102",
            "bed": "1",
        },
        {
            "ptid": 201,
            "resident_number": "000201",
            "name": "新館二階 花子",
            "kana": "ｼﾝｶﾝﾆｶｲ ﾊﾅｺ",
            "in_residence": True,
            "ward_name": "新館２Fフロア",
            "room": "201",
            "bed": "1",
        },
    ]


def _printed_dates(html: str) -> list[dt.date]:
    soup = BeautifulSoup(html, "html.parser")
    return [
        dt.date.fromisoformat(el["datetime"])
        for el in soup.select('th[data-print-id^="vitals-head-day-"] time[datetime]')
    ]


def test_home_shows_floor_tool_section_and_group_settings(client):
    home = client.get("/home/0")
    assert home.status_code == 200
    soup = BeautifulSoup(home.text, "html.parser")
    links = [a.get("href") for a in soup.select("a[href]")]
    assert "/floor-tools/vitals/" in links
    assert "/tools/bmi/" in links

    settings = client.get("/settings/home-groups")
    assert settings.status_code == 200
    settings_soup = BeautifulSoup(settings.text, "html.parser")
    item_values = {el.get("value") for el in settings_soup.select('input[type="checkbox"][value]')}
    assert "floor_tool:vitals" in item_values


def test_floor_vitals_page_expands_grouped_wards_from_config(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)

    index = client.get("/floor-tools/")
    assert index.status_code == 200
    index_soup = BeautifulSoup(index.text, "html.parser")
    assert index_soup.select_one('a[href="/floor-tools/vitals/"]') is not None

    page = client.get("/floor-tools/vitals/")
    assert page.status_code == 200
    soup = BeautifulSoup(page.text, "html.parser")
    ward_values = [el.get("value") for el in soup.select('input[type="radio"][name="ward"]')]
    # 1つのフロアにまとめた病棟（新館1F/2F）も、それぞれ独立した選択肢になる
    assert "新館１Fフロア" in ward_values
    assert "新館２Fフロア" in ward_values
    assert len(ward_values) == 5


def test_floor_vitals_print_filters_by_ward_and_orders_active_residents_only(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    monkeypatch.setattr(importer, "fetch_resident_directory", _sample_people)

    res_1f = client.get(
        "/floor-tools/vitals/print",
        params={"ward": "新館１Fフロア", "format": "vital", "start": "2026-11-21"},
    )
    assert res_1f.status_code == 200
    soup_1f = BeautifulSoup(res_1f.text, "html.parser")
    names_1f = [el.get_text(strip=True) for el in soup_1f.select('td[data-print-id^="vitals-name-"]')]
    assert names_1f == ["新館一階 太郎", "新館一階 次郎"]

    res_2f = client.get(
        "/floor-tools/vitals/print",
        params={"ward": "新館２Fフロア", "format": "vital", "start": "2026-11-21"},
    )
    assert res_2f.status_code == 200
    soup_2f = BeautifulSoup(res_2f.text, "html.parser")
    names_2f = [el.get_text(strip=True) for el in soup_2f.select('td[data-print-id^="vitals-name-"]')]
    assert names_2f == ["新館二階 花子"]


def test_spo2_option_adds_measure_column_per_day(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    monkeypatch.setattr(importer, "fetch_resident_directory", _sample_people)

    without_spo2 = client.get(
        "/floor-tools/vitals/print",
        params={"ward": "新館１Fフロア", "format": "daily", "start": "2026-11-21"},
    )
    with_spo2 = client.get(
        "/floor-tools/vitals/print",
        params={"ward": "新館１Fフロア", "format": "daily", "start": "2026-11-21", "spo2": "1"},
    )
    assert without_spo2.status_code == 200
    assert with_spo2.status_code == 200

    soup_without = BeautifulSoup(without_spo2.text, "html.parser")
    soup_with = BeautifulSoup(with_spo2.text, "html.parser")
    cols_without = len(soup_without.select('th[data-print-id^="vitals-head-measure-1-"]'))
    cols_with = len(soup_with.select('th[data-print-id^="vitals-head-measure-1-"]'))
    assert cols_with == cols_without + 1


def test_bath_format_picks_seven_matching_weekdays_from_start_date(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    monkeypatch.setattr(importer, "fetch_resident_directory", _sample_people)

    start = dt.date(2026, 11, 23)  # 月曜
    res = client.get(
        "/floor-tools/vitals/print",
        params=[
            ("ward", "新館１Fフロア"),
            ("format", "bath"),
            ("start", start.isoformat()),
            ("weekdays", "2"),
            ("weekdays", "5"),
        ],
    )
    assert res.status_code == 200
    dates = _printed_dates(res.text)
    assert len(dates) == 7
    assert dates[0] >= start
    assert dates == sorted(dates)
    assert len(set(dates)) == 7
    assert all(d.isoweekday() in {2, 5} for d in dates)


def test_bp_format_counts_five_with_spo2_and_seven_consecutive_for_all_weekdays(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    monkeypatch.setattr(importer, "fetch_resident_directory", _sample_people)

    start = dt.date(2026, 11, 23)
    res_spo2 = client.get(
        "/floor-tools/vitals/print",
        params=[
            ("ward", "新館１Fフロア"),
            ("format", "bp"),
            ("start", start.isoformat()),
            ("weekdays", "2"),
            ("spo2", "1"),
        ],
    )
    assert res_spo2.status_code == 200
    dates_spo2 = _printed_dates(res_spo2.text)
    assert len(dates_spo2) == 5
    assert dates_spo2[0] >= start
    assert dates_spo2 == sorted(dates_spo2)
    assert all(d.isoweekday() == 2 for d in dates_spo2)

    res_all = client.get(
        "/floor-tools/vitals/print",
        params=[
            ("ward", "新館１Fフロア"),
            ("format", "bp"),
            ("start", start.isoformat()),
            *[("weekdays", str(w)) for w in range(1, 8)],
        ],
    )
    assert res_all.status_code == 200
    dates_all = _printed_dates(res_all.text)
    assert dates_all == [start + dt.timedelta(days=i) for i in range(7)]


def test_floor_vitals_print_rejects_empty_weekdays_when_required(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    res = client.get(
        "/floor-tools/vitals/print",
        params={"ward": "新館１Fフロア", "format": "bath", "start": "2026-11-23"},
    )
    assert res.status_code == 400
