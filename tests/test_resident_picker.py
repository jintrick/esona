"""利用者選択のコンポーネント（app/resident_picker.py）の、一覧の中身と並び・選んだ人の行き先。"""
from __future__ import annotations

import datetime as dt
import json
from functools import partial

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import importer, resident_picker
from app.main import app


def _person(ptid: int, *, in_residence: bool = False, number: str | None = None,
            registered: str | None = None, ward: str | None = None) -> dict:
    return {
        "ptid": ptid, "resident_number": number or str(ptid), "name": f"架空{ptid}", "kana": "カクウ",
        "age": 80, "sex": "女", "in_residence": in_residence, "ward_name": ward, "room": None, "bed": None,
        "admission_date": None, "discharge_date": None, "registration_date": registered,
    }


def _rows(people: list[dict], choice: resident_picker.Choice) -> list[dict]:
    return resident_picker.build_rows(people, choice, lambda ptid: f"/to/{ptid}")


def test_by_floor_lists_residents_in_the_given_order_and_searches_everyone():
    people = [
        _person(2, in_residence=True, ward="２F"),
        _person(1, in_residence=True, ward="３F"),
        _person(3),
    ]

    rows = _rows(people, resident_picker.by_floor)

    assert [row["ptid"] for row in rows] == [2, 1, 3]
    assert [row["ptid"] for row in rows if row["listed"]] == [2, 1]


def test_by_registration_lists_newest_first_and_searches_residents_too():
    people = [
        _person(1, number="5"),
        _person(2, registered="2025-04-01"),
        _person(3, number="99", registered="2026-01-10"),
        _person(4, number="100", registered="2026-01-10"),
        _person(5, registered="2026-03-01"),
        _person(6, number="40"),
        _person(7, in_residence=True, registered="2026-02-01"),
    ]

    rows = _rows(people, resident_picker.by_registration)

    assert [row["ptid"] for row in rows] == [5, 7, 4, 3, 2, 6, 1]
    assert [row["ptid"] for row in rows if row["listed"]] == [5, 4, 3, 2, 6, 1]


def _destination(base: str):
    """同じ関数の中で作った行き先（名前では区別できない）。"""
    def url_for(ptid: int) -> str:
        return f"/{base}/{ptid}"
    return url_for


def _new_schedule(ptid: int, *, on: dt.date | None = None) -> str:
    return f"/schedule/new/{ptid}" + (f"?on={on.isoformat()}" if on else "")


def _button(after):
    """ラベル・見出し・選び方が同じで、行き先だけが違うボタン。"""
    return resident_picker.button(
        label="行き先の確認", heading="利用者を選ぶ", choice=resident_picker.by_registration, after=after,
    )


def _fetch_url(button_html: str) -> str:
    """ボタンが持つ取得先（属性の名前は固定しない）。"""
    for value in BeautifulSoup(button_html, "html.parser").button.attrs.values():
        if isinstance(value, str) and value.startswith('"/'):
            return json.loads(value)
    raise AssertionError("取得先がありません")


def _links(html: str) -> dict[str, str]:
    return {a.get_text(): a["href"] for a in BeautifulSoup(html, "html.parser").select("table a")}


def test_each_name_leads_to_the_destination_for_that_person(monkeypatch):
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [_person(11), _person(12)])
    records = _button(resident_picker.NavigateTo(_destination("records")))
    memos = _button(resident_picker.NavigateTo(_destination("memos")))
    schedule = _button(resident_picker.ContinueInDialog(_new_schedule))
    fixed = _button(resident_picker.ContinueInDialog(partial(_new_schedule, on=dt.date(2026, 11, 2))))
    client = TestClient(app)

    def links(url: str) -> dict[str, str]:
        return _links(client.get(url).text)

    continued_url = _fetch_url(schedule(on=dt.date(2026, 10, 1)))
    fixed_url = _fetch_url(fixed())

    assert links(_fetch_url(records())) == {"架空11": "/records/11", "架空12": "/records/12"}
    assert links(_fetch_url(memos())) == {"架空11": "/memos/11", "架空12": "/memos/12"}
    assert links(continued_url) == {
        "架空11": "/schedule/new/11?on=2026-10-01", "架空12": "/schedule/new/12?on=2026-10-01",
    }
    assert links(fixed_url) == {
        "架空11": "/schedule/new/11?on=2026-11-02", "架空12": "/schedule/new/12?on=2026-11-02",
    }
    assert client.get(continued_url.replace("2026-10-01", "tomorrow")).status_code == 400
    assert client.get(fixed_url + "?on=2026-12-01").status_code == 400
