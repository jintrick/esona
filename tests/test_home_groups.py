"""ホームのグループ（タブ）と、グループごとに表示する項目の振る舞い。"""
from __future__ import annotations

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, home_groups, home_items
from app.calendars import CALENDARS
from app.db.migrations import _INITIAL_HOME_GROUPS
from app.doctype import FORM_DEFINITIONS
from app.main import app
from tests.html_query import field_value, field_values

CALENDAR = next(iter(CALENDARS.values()))
CALENDAR_KEY = f"calendar:{CALENDAR.key}"
FORM = next(f for f in FORM_DEFINITIONS.values() if f.show_in_dashboard and not f.created_from_calendar)
FORM_KEY = f"form:{FORM.key}"


def _reset():
    """グループの表が無い状態（この機能より前の DB）にしてから、起動処理を行う。"""
    with db.app_cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS home_group_item, home_group, home_group_settings")
    db.init_app_db()


@pytest.fixture(autouse=True)
def fresh_groups():
    _reset()
    yield
    _reset()


@pytest.fixture
def client():
    return TestClient(app)


def _soup(response):
    return BeautifulSoup(response.text, "html.parser")


def _tabs(page):
    return [(a.get_text(strip=True), a["href"]) for a in page.select('nav[data-ui="tabs"] a')]


def _entries(page):
    """ページにある入口（リンク先と、利用者を選ぶポップアップの読み込み先）。"""
    main = page.select_one("main")
    links = {a["href"] for a in main.select("a.btn[href]")}
    pickers = {button["data-picker-url"].strip('"') for button in main.select("button[data-picker-url]")}
    return links | pickers


def _form_data(client):
    """システム課のタブのフォームを、表示されている値のまま送る内容にする。"""
    form = _soup(client.get("/home/0")).select_one('form[action="/home/0"]')
    rows = []
    for row in form.select("ol > li"):
        hidden = row.select_one('input[type="hidden"]')
        number = hidden["name"].split("-")[1]
        rows.append({
            "id": hidden.get("value", ""),
            "name": field_value(row, f"groups-{number}-name"),
            "items": field_values(row, f"groups-{number}-items"),
        })
    return field_value(form, "_save_version"), rows


def _post(client, version, rows):
    data = {"_save_version": version}
    for number, row in enumerate(rows):
        data.update({f"groups-{number}-{key}": value for key, value in row.items()})
    return client.post("/home/0", data=data, follow_redirects=False)


def test_startup_does_not_restore_groups_that_staff_renamed_or_deleted(client):
    version, rows = _form_data(client)
    kept = {**rows[2], "name": "相談室"}
    assert _post(client, version, [kept]).status_code == 303

    db.init_app_db()

    assert _tabs(_soup(client.get("/home/0"))) == [
        ("相談室", f"/home/{kept['id']}"), ("システム課", "/home/0"),
    ]


def test_startup_does_not_restore_groups_when_every_group_was_deleted(client):
    version, _rows = _form_data(client)
    assert _post(client, version, []).status_code == 303

    db.init_app_db()

    assert _tabs(_soup(client.get("/home/0"))) == [("システム課", "/home/0")]


def test_initial_groups_only_use_registered_items():
    # 一覧に無いキーは画面で黙って表示されないので、書き誤りはここでしか分からない。
    registered = {item.key for item in home_items.home_items()}
    assert {key for _name, keys in _INITIAL_HOME_GROUPS for key in keys} <= registered


def test_root_moves_to_the_remembered_group_only_while_it_exists(client):
    version, rows = _form_data(client)
    group_id = rows[1]["id"]

    def visit(cookie):
        client.cookies.clear()
        if cookie is not None:
            client.cookies.set(home_groups.COOKIE, cookie)
        return client.get("/", follow_redirects=False)

    assert visit(None).status_code == 200
    assert visit("abc").status_code == 200
    moved = visit(group_id)
    assert (moved.status_code, moved.headers["location"]) == (303, f"/home/{group_id}")
    assert _post(client, version, [rows[0]]).status_code == 303
    assert visit(group_id).status_code == 200
    gone = client.get(f"/home/{group_id}", follow_redirects=False)
    assert (gone.status_code, gone.headers["location"]) == (303, "/")


def test_added_group_shows_only_the_chosen_items(client):
    version, rows = _form_data(client)
    added = {"id": "", "name": "相談室", "items": [CALENDAR_KEY, FORM_KEY]}
    assert _post(client, version, [*rows, added]).status_code == 303

    name, href = _tabs(_soup(client.get("/home/0")))[-2]
    page = _soup(client.get(href))

    assert name == "相談室"
    assert _entries(page) == {f"/calendars/{CALENDAR.key}", f"/{FORM.slug}/pick"}
    assert len(page.select('main section[data-ui="panel"]')) == 2


def test_renaming_and_reordering_keep_the_group_url(client):
    version, rows = _form_data(client)
    first, second = rows[0], rows[1]
    assert _post(client, version, [second, {**first, "name": "入所棟"}]).status_code == 303

    assert _tabs(_soup(client.get("/home/0")))[:2] == [
        (second["name"], f"/home/{second['id']}"), ("入所棟", f"/home/{first['id']}"),
    ]


def test_save_from_a_stale_screen_is_rejected_and_keeps_the_input(client):
    version, rows = _form_data(client)
    assert _post(client, version, [{**rows[0], "name": "先の保存"}, *rows[1:]]).status_code == 303

    late = _post(client, version, [{**rows[0], "name": "後の保存"}, *rows[1:]])

    assert late.status_code == 409
    assert field_value(_soup(late), "groups-0-name") == "後の保存"
    assert field_value(_soup(late), "_save_version") == version
    assert _form_data(client)[1][0]["name"] == "先の保存"


def test_group_without_a_name_is_not_saved(client):
    version, rows = _form_data(client)
    before = [row["name"] for row in rows]

    response = _post(client, version, [{**rows[0], "name": "  ", "items": [CALENDAR_KEY]}, *rows[1:]])

    assert response.status_code == 422
    assert field_values(_soup(response), "groups-0-items") == [CALENDAR_KEY]
    assert [row["name"] for row in _form_data(client)[1]] == before


def test_item_unknown_to_the_program_is_hidden_and_kept(client):
    version, rows = _form_data(client)
    group_id = int(rows[0]["id"])
    with db.app_cursor() as cur:
        cur.execute("INSERT INTO home_group_item (group_id, item_key) VALUES (%s, 'page:removed')", (group_id,))

    assert client.get(f"/home/{group_id}").status_code == 200
    assert _post(client, version, rows).status_code == 303

    with db.app_cursor() as cur:
        cur.execute("SELECT 1 FROM home_group_item WHERE group_id = %s AND item_key = 'page:removed'", (group_id,))
        assert cur.fetchone() is not None


def test_system_group_has_every_calendar_and_form_and_cannot_be_edited(client):
    page = _soup(client.get("/home/0"))
    expected = {f"/calendars/{key}" for key in CALENDARS}
    expected |= {
        f"/{form.slug}/pick" for form in FORM_DEFINITIONS.values()
        if form.show_in_dashboard and not form.created_from_calendar
    }

    assert expected <= _entries(page)
    assert "0" not in [row["id"] for row in _form_data(client)[1]]
