from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, main
from tests.html_query import field_value


def _page(response):
    return BeautifulSoup(response.text, "html.parser")


def test_description_is_saved_and_shown_on_home_and_group_picker():
    client = TestClient(main.app)
    settings = _page(client.get("/settings/home-intro"))
    form = settings.select_one('form[action="/settings/home-intro"]')
    version = field_value(form, "_save_version")
    value = "第一行\n<b>二行目</b>"

    saved = client.post("/settings/home-intro", data={"_save_version": version, "description": value}, follow_redirects=False)

    assert saved.status_code == 303
    dashboard = _page(client.get("/home/0"))
    description = dashboard.select_one(".home-intro__description")
    assert description.get_text() == value
    assert description.select("b") == []
    client.cookies.clear()
    picker = _page(client.get("/"))
    assert picker.select_one(".home-intro__description").get_text() == value
    assert field_value(_page(client.get("/settings/home-intro")), "description") == value


def test_empty_description_stays_empty_and_stale_save_preserves_winner():
    client = TestClient(main.app)
    first = _page(client.get("/settings/home-intro"))
    version = field_value(first, "_save_version")
    assert client.post("/settings/home-intro", data={"_save_version": version, "description": "先の値"}, follow_redirects=False).status_code == 303
    stale = client.post("/settings/home-intro", data={"_save_version": version, "description": "後の入力"})
    assert stale.status_code == 409
    assert field_value(_page(stale), "description") == "後の入力"
    assert _page(client.get("/home/0")).select_one(".home-intro__description").get_text() == "先の値"
    current = _page(client.get("/settings/home-intro"))
    assert client.post("/settings/home-intro", data={
        "_save_version": field_value(current, "_save_version"), "description": "",
    }, follow_redirects=False).status_code == 303
    assert _page(client.get("/home/0")).select_one(".home-intro__description") is None
    assert field_value(_page(client.get("/settings/home-intro")), "description") == ""


def test_missing_table_initializes_default_and_reinitialization_keeps_empty_value():
    with db.app_cursor() as cur:
        cur.execute("DROP TABLE home_intro_settings")
    db.init_app_db()
    client = TestClient(main.app)
    initial = _page(client.get("/settings/home-intro"))
    assert field_value(initial, "description")
    assert _page(client.get("/home/0")).select_one(".home-intro__description").get_text() == field_value(initial, "description")
    assert client.post("/settings/home-intro", data={
        "_save_version": field_value(initial, "_save_version"), "description": "",
    }, follow_redirects=False).status_code == 303
    db.init_app_db()
    db.init_app_db()
    assert field_value(_page(client.get("/settings/home-intro")), "description") == ""
