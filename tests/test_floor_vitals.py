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


def test_floor_vitals_page_renders_five_wards_and_controls(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)

    index = client.get("/floor-tools/")
    assert index.status_code == 200
    index_soup = BeautifulSoup(index.text, "html.parser")
    assert index_soup.select_one('a[href="/floor-tools/vitals/"]') is not None

    page = client.get("/floor-tools/vitals/")
    assert page.status_code == 200
    soup = BeautifulSoup(page.text, "html.parser")
    ward_values = [el.get("value") for el in soup.select('input[type="radio"][name="ward"]')]
    assert ward_values == ["新館１Fフロア", "新館２Fフロア", "２Fフロア", "３Fフロア", "４Fフロア"]
    assert soup.select_one('input[type="date"][name="start"]') is not None
    assert len(soup.select('input[type="checkbox"][name="weekdays"]')) == 7
    assert soup.select_one('input[type="checkbox"][name="spo2"]') is not None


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


@pytest.mark.parametrize(
    ("fmt", "extra_params", "expected_measures"),
    [
        ("bath", [("weekdays", "2"), ("weekdays", "5")], ["体温"]),
        ("daily", [], ["体温"]),
        ("daily", [("spo2", "1")], ["体温", "SpO2"]),
        ("bp", [("weekdays", "1")], ["血圧", "脈拍"]),
        ("bp", [("weekdays", "1"), ("spo2", "1")], ["血圧", "脈拍", "SpO2"]),
        ("vital", [], ["体温", "脈拍", "血圧", "SpO2"]),
    ],
)
def test_floor_vitals_print_all_four_formats(client, monkeypatch, fmt, extra_params, expected_measures):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    monkeypatch.setattr(importer, "fetch_resident_directory", _sample_people)

    params = [("ward", "新館１Fフロア"), ("format", fmt), ("start", "2026-11-21"), *extra_params]
    res = client.get("/floor-tools/vitals/print", params=params)
    assert res.status_code == 200
    soup = BeautifulSoup(res.text, "html.parser")
    first_day_measures = [
        el.get_text(strip=True)
        for el in soup.select('th[data-print-id^="vitals-head-measure-1-"]')
    ]
    assert first_day_measures == expected_measures


def test_bath_format_picks_seven_matching_weekdays_from_start_date(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    monkeypatch.setattr(importer, "fetch_resident_directory", _sample_people)

    # 2026-11-23 は月曜。火曜(2)と金曜(5)を選ぶと 11/24, 11/27, 12/1, 12/4, 12/8, 12/11, 12/15 の7回分
    res = client.get(
        "/floor-tools/vitals/print",
        params=[
            ("ward", "新館１Fフロア"),
            ("format", "bath"),
            ("start", "2026-11-23"),
            ("weekdays", "2"),
            ("weekdays", "5"),
        ],
    )
    assert res.status_code == 200
    soup = BeautifulSoup(res.text, "html.parser")
    days = [
        el.select_one('[data-print-role="value"]').get_text(strip=True)
        for el in soup.select('th[data-print-id^="vitals-head-day-"]')
    ]
    assert days == ["11/24", "11/27", "12/1", "12/4", "12/8", "12/11", "12/15"]


def test_bp_format_counts_five_with_spo2_and_seven_consecutive_for_all_weekdays(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    monkeypatch.setattr(importer, "fetch_resident_directory", _sample_people)

    # 火曜(2)のみ + SpO2あり -> 5週分（2026-11-24 から毎週火曜5回）
    res_spo2 = client.get(
        "/floor-tools/vitals/print",
        params=[
            ("ward", "新館１Fフロア"),
            ("format", "bp"),
            ("start", "2026-11-23"),
            ("weekdays", "2"),
            ("spo2", "1"),
        ],
    )
    assert res_spo2.status_code == 200
    soup_spo2 = BeautifulSoup(res_spo2.text, "html.parser")
    days_spo2 = [
        el.select_one('[data-print-role="value"]').get_text(strip=True)
        for el in soup_spo2.select('th[data-print-id^="vitals-head-day-"]')
    ]
    assert days_spo2 == ["11/24", "12/1", "12/8", "12/15", "12/22"]

    # 全曜日 + SpO2なし -> 連続7日分
    res_all = client.get(
        "/floor-tools/vitals/print",
        params=[
            ("ward", "新館１Fフロア"),
            ("format", "bp"),
            ("start", "2026-11-23"),
            *[("weekdays", str(w)) for w in range(1, 8)],
        ],
    )
    assert res_all.status_code == 200
    soup_all = BeautifulSoup(res_all.text, "html.parser")
    days_all = [
        el.select_one('[data-print-role="value"]').get_text(strip=True)
        for el in soup_all.select('th[data-print-id^="vitals-head-day-"]')
    ]
    expected = [(dt.date(2026, 11, 23) + dt.timedelta(days=i)) for i in range(7)]
    assert days_all == [f"{d.month}/{d.day}" for d in expected]


def test_floor_vitals_print_rejects_empty_weekdays_when_required(client, monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FIVE_FLOORS_JSON)
    res = client.get(
        "/floor-tools/vitals/print",
        params={"ward": "新館１Fフロア", "format": "bath", "start": "2026-11-23"},
    )
    assert res.status_code == 400
