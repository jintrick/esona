"""リハ送迎の設定と、送迎予定表への表示。帳票は架空の値でテスト用 DB に作る。"""
from __future__ import annotations

import datetime as dt

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, main, store
from tests.html_query import field_value

_TUESDAY = dt.date(2026, 12, 1)
_WEDNESDAY = dt.date(2026, 12, 2)
_PATH = "/settings/rehab-transport"


def _reset():
    """リハ送迎の表が無い状態（この機能より前の DB）にしてから、起動処理を行う。"""
    with db.app_cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS rehab_transport, rehab_transport_settings")
    db.init_app_db()


@pytest.fixture(autouse=True)
def fresh_settings(monkeypatch):
    monkeypatch.setattr(main, "japan_today", lambda: _TUESDAY)
    _reset()
    yield
    _reset()


@pytest.fixture
def client():
    return TestClient(main.app)


def _soup(response):
    return BeautifulSoup(response.text, "html.parser")


def _days(client, start: str = ""):
    """日付ごとの行。各行は (時刻, 目的, 利用者の欄, 階, リンクの有無)。"""
    response = client.get("/calendars/transport/days", params={"start": start})
    assert response.status_code == 200
    return {
        dt.date.fromisoformat(section.select_one("h2 time")["datetime"]): [
            (*(cell.get_text(strip=True) for cell in row.select("td")), row.select_one("a") is not None)
            for row in section.select("tbody tr")
        ]
        for section in _soup(response).select("[data-view-value] section")
    }


def _form_data(client):
    """設定のフォームを、表示されている値のまま送る内容にする。"""
    form = _soup(client.get(_PATH)).select_one(f'form[action="{_PATH}"]')
    rows = []
    for row in form.select("ol > li"):
        number = row.select_one('input[type="hidden"]')["name"].split("-")[1]
        rows.append({
            key: field_value(row, f"transports-{number}-{key}")
            for key in ("saved", "weekday", "departure_time", "purpose", "resident_text")
        })
    return field_value(form, "_save_version"), rows


def _post(client, version, rows):
    data = {"_save_version": version}
    for number, row in enumerate(rows):
        data.update({f"transports-{number}-{key}": value for key, value in row.items()})
    return client.post(_PATH, data=data, follow_redirects=False)


def test_initial_transports_are_shown_on_wednesday_in_time_order(client):
    summary_id = store.create(
        "visit", 900001,
        {"resident_name": "架空利用者", "resident_floor": "1F", "visit_date": _WEDNESDAY.isoformat(),
         "departure_time": "13:00", "transport": "公用車あり"},
        {"basic": {}, "diseases": []},
    )
    try:
        days = _days(client)
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary_revision WHERE summary_id = %s", (summary_id,))
            cur.execute("DELETE FROM summary WHERE id = %s", (summary_id,))

    assert days[_WEDNESDAY] == [
        ("12:20", "リハ迎え", "(複数名・要確認)", "", False),
        ("13:00", "受診", "架空利用者", "1F", True),
        ("15:00", "リハ送り", "(複数名・要確認)", "", False),
    ]
    assert days[_TUESDAY] == days[_WEDNESDAY + dt.timedelta(days=1)] == []


def test_later_start_shows_the_transports_on_that_wednesday(client):
    days = _days(client, "2026-12-08")

    assert [day for day, rows in days.items() for _ in rows] == [dt.date(2026, 12, 9)] * 2


def test_changes_additions_and_removals_are_reflected(client):
    version, rows = _form_data(client)
    changed = {**rows[0], "weekday": "5", "departure_time": "09:05", "purpose": "リハ送り", "resident_text": "架空の文"}
    added = {"saved": "", "weekday": "4", "departure_time": "10:00", "purpose": "リハ迎え", "resident_text": ""}
    blank = dict.fromkeys(added, "")

    assert _post(client, version, [changed, added, blank]).status_code == 303

    assert _days(client, _WEDNESDAY.isoformat()) == {
        _WEDNESDAY: [],
        _WEDNESDAY + dt.timedelta(days=1): [("10:00", "リハ迎え", "", "", False)],
        _WEDNESDAY + dt.timedelta(days=2): [("9:05", "リハ送り", "架空の文", "", False)],
    }


@pytest.mark.parametrize("emptied", [
    ("weekday",), ("departure_time",), ("purpose",),
    ("weekday", "departure_time", "purpose", "resident_text"),
])
def test_setting_without_a_required_value_is_not_saved(client, emptied):
    version, rows = _form_data(client)
    edited = {**rows[0], "resident_text": "架空の文", **dict.fromkeys(emptied, "")}
    before = _days(client)

    response = _post(client, version, [edited, rows[1]])

    assert response.status_code == 422
    page = _soup(response)
    for key in ("weekday", "departure_time", "purpose", "resident_text"):
        assert field_value(page, f"transports-0-{key}") == edited[key]
    for key in ("weekday", "departure_time", "purpose"):
        assert bool(page.select(f'[id="item-transports-0-{key}"].has-error')) == (key in emptied)
    assert _days(client) == before


def test_save_from_a_stale_screen_is_rejected_and_keeps_the_input(client):
    version, rows = _form_data(client)
    assert _post(client, version, [{**rows[0], "resident_text": "先の保存"}, rows[1]]).status_code == 303

    late = _post(client, version, [{**rows[0], "resident_text": "後の保存"}, rows[1]])

    assert late.status_code == 409
    assert field_value(_soup(late), "transports-0-resident_text") == "後の保存"
    assert field_value(_soup(late), "_save_version") == version
    assert _form_data(client)[1][0]["resident_text"] == "先の保存"


def test_startup_does_not_restore_deleted_settings(client):
    version, _rows = _form_data(client)
    assert _post(client, version, []).status_code == 303

    db.init_app_db()

    assert _form_data(client)[1] == []


def test_startup_does_not_add_to_the_remaining_settings(client):
    version, rows = _form_data(client)
    assert _post(client, version, [{**rows[0], "resident_text": "残す文"}]).status_code == 303

    db.init_app_db()

    assert [row["resident_text"] for row in _form_data(client)[1]] == ["残す文"]
