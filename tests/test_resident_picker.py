"""利用者選択の候補と追加列。"""
from __future__ import annotations

from bs4 import BeautifulSoup
from starlette.requests import Request

from fastapi.testclient import TestClient

from app import db, importer, resident_picker
from app.main import app, render_resident_choice


def _person(ptid: int, *, in_residence: bool = False, number: str | None = None,
            registered: str | None = None, ward: str | None = None) -> dict:
    return {
        "ptid": ptid, "resident_number": number or str(ptid), "name": f"架空{ptid}", "kana": "カクウ",
        "age": 80, "sex": "女", "in_residence": in_residence, "ward_name": ward, "room": None, "bed": None,
        "admission_date": None, "discharge_date": None, "registration_date": registered,
    }


def _rows(people: list[dict], choice: resident_picker.Choice) -> list[dict]:
    return resident_picker.build_rows(people, choice)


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


def test_extra_column_uses_internal_id_and_escapes_values(monkeypatch):
    people = [_person(4102, number="102"), _person(4103, number="103")]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})

    html = render_resident_choice(
        request,
        resident_picker.by_registration,
        extra_columns=(resident_picker.ExtraColumn("追加", {4102: "<2026/01/02>"}),),
    )

    soup = BeautifulSoup(html, "html.parser")
    first = soup.select_one('tr[data-id="102"]').select("td")[-1]
    second = soup.select_one('tr[data-id="103"]').select("td")[-1]
    assert first.get_text() == "<2026/01/02>"
    assert first.find() is None
    assert second.get_text() == ""


def test_styleguide_resident_picker_is_drawn_without_reading_the_database(monkeypatch):
    """見本ページは架空の方を渡して描く。i-MEDIC（開発用DBを含む）にも独自DBにも接続しない。"""
    connections: list[tuple] = []

    def refuse_connection(*args, **kwargs):
        connections.append(args)
        raise AssertionError("見本ページがデータベースに接続しました")

    monkeypatch.setattr(db, "_pool", refuse_connection)
    monkeypatch.setenv("DEV_CLIENT_IP", "203.0.113.250")          # 職員の初期表示フロアを読む経路も確かめる

    response = TestClient(app).get("/styleguide/resident-picker")

    assert response.status_code == 200
    assert connections == []
    wrappers = BeautifulSoup(response.text, "html.parser").select("[data-sg-resident-choice]")
    assert len(wrappers) == 2                                      # フロアから選ぶ・登録の新しい順
    for wrapper in wrappers:
        assert wrapper.select("tr[data-ptid]")                     # 見本には利用者の行が1件以上ある
