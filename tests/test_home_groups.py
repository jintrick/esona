"""ホームのグループ（タブ）と、グループごとに表示する項目の振る舞い。"""
from __future__ import annotations

from urllib.parse import quote

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, home_groups, importer
from app.calendars import CALENDARS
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
        cur.execute("DROP TABLE IF EXISTS home_group_resident_target, home_group_item, home_group, home_group_settings")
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
    """グループの設定のフォームを、表示されている値のまま送る内容にする。"""
    form = _soup(client.get("/settings/home-groups")).select_one('form[action="/settings/home-groups"]')
    rows = []
    for row in form.select("ol > li"):
        hidden = row.select_one('input[type="hidden"]')
        number = hidden["name"].split("-")[1]
        rows.append({
            "id": hidden.get("value", ""),
            "name": field_value(row, f"groups-{number}-name"),
            "items": field_values(row, f"groups-{number}-items"),
            "resident_targets": field_values(row, f"groups-{number}-resident_targets"),
        })
    return field_value(form, "_save_version"), rows


def _post(client, version, rows):
    data = {"_save_version": version}
    for number, row in enumerate(rows):
        data.update({f"groups-{number}-{key}": value for key, value in row.items()})
    return client.post("/settings/home-groups", data=data, follow_redirects=False)


def _resident(ptid: int, *, ward: str, in_residence: bool = True) -> dict:
    return {
        "ptid": ptid, "resident_number": str(ptid), "name": f"架空{ptid}", "kana": f"カクウ{ptid}",
        "age": 80, "sex": "女", "in_residence": in_residence,
        "ward_name": ward if in_residence else None, "room": "101" if in_residence else None, "bed": None,
        "admission_date": None, "discharge_date": None, "registration_date": None,
    }


def _set_targets(client, targets, *, name="対象確認"):
    version, rows = _form_data(client)
    configured = {**rows[0], "name": name, "resident_targets": list(targets)}
    assert _post(client, version, [configured, *rows[1:]]).status_code == 303
    return int(configured["id"])


def _visible_links(response):
    return [row["data-row-link"] for row in _soup(response).select("tr[data-row-link]") if not row.has_attr("hidden")]


def _selected_ward(response):
    return field_values(_soup(response), "ward")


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


def test_residents_page_reads_only_the_selected_target_and_lists_its_people(client, monkeypatch):
    group_id = _set_targets(client, ["daycare"])
    client.cookies.set(home_groups.COOKIE, str(group_id))
    people = [
        _resident(7201, ward="１F"), _resident(7202, ward="２F"), _resident(7203, ward="３F", in_residence=False),
    ]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    calls = []

    def fetch_weekdays(_month, service_codes):
        calls.append(service_codes)
        if service_codes == importer.HOME_VISIT_SERVICE_CODES:
            raise AssertionError("非表示の訪問予定を読み取りました")
        assert service_codes == importer.DAYCARE_SERVICE_CODES
        return {(7202, 2), (7203, None)}

    monkeypatch.setattr(importer, "fetch_service_weekdays", fetch_weekdays)

    response = client.get("/residents/")
    page = _soup(response)

    assert response.status_code == 200
    assert _selected_ward(response) == ["daycare"]
    assert _visible_links(response) == ["/residents/7202", "/residents/7203"]
    assert len(calls) == 1
    assert not page.select('input[name="ward"][value=""]')


def test_residents_target_uses_remembered_floor_without_reading_service_schedules(client, monkeypatch):
    group_id = _set_targets(client, ["residents"])
    client.cookies.set(home_groups.COOKIE, str(group_id))
    client.cookies.set("esona_floor", quote("２F", safe=""))
    people = [_resident(7301, ward="１F"), _resident(7302, ward="２F")]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    monkeypatch.setattr(
        importer, "fetch_service_weekdays",
        lambda *_args: (_ for _ in ()).throw(AssertionError("非表示の予定を読み取りました")),
    )

    response = client.get("/residents/")

    assert response.status_code == 200
    assert _selected_ward(response) == ["２F"]
    assert _visible_links(response) == ["/residents/7302"]
    assert not _soup(response).select('input[name="ward"][value="daycare"]')
    assert not _soup(response).select('input[name="ward"][value="visit"]')


def test_unset_or_unavailable_group_uses_all_targets_and_the_existing_default(client, monkeypatch):
    group_id = _set_targets(client, [])
    people = [_resident(7401, ward="１F"), _resident(7402, ward="２F")]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    calls = []

    def fetch_weekdays(_month, service_codes):
        calls.append(service_codes)
        return {(7402, 1)}

    monkeypatch.setattr(importer, "fetch_service_weekdays", fetch_weekdays)
    cases = [None, "0", str(group_id), "999999999999"]

    for remembered in cases:
        client.cookies.clear()
        if remembered is not None:
            client.cookies.set(home_groups.COOKIE, remembered)
        response = client.get("/residents/")
        page = _soup(response)
        values = {node.get("value", "") for node in page.select('input[name="ward"]')}
        assert response.status_code == 200
        assert {"", "１F", "２F", "daycare", "visit"} <= values
        assert _selected_ward(response) == [""]
        assert _visible_links(response) == ["/residents/7401", "/residents/7402"]

    assert calls.count(importer.DAYCARE_SERVICE_CODES) == len(cases)
    assert calls.count(importer.HOME_VISIT_SERVICE_CODES) == len(cases)


def test_unavailable_url_and_floor_cookie_fall_back_to_the_first_visible_target(client, monkeypatch):
    group_id = _set_targets(client, ["daycare"])
    client.cookies.set(home_groups.COOKIE, str(group_id))
    client.cookies.set("esona_floor", quote("１F", safe=""))
    people = [_resident(7501, ward="１F"), _resident(7502, ward="２F")]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    monkeypatch.setattr(importer, "fetch_service_weekdays", lambda *_args: {(7502, 2)})

    fallback = client.get(f"/residents/?ward={quote('１F', safe='')}")
    explicit = client.get("/residents/?ward=daycare-2")

    assert _selected_ward(fallback) == ["daycare"]
    assert _visible_links(fallback) == ["/residents/7502"]
    assert _selected_ward(explicit) == ["daycare-2"]
    assert _visible_links(explicit) == ["/residents/7502"]


def test_switching_remembered_groups_changes_the_residents_target(client, monkeypatch):
    version, rows = _form_data(client)
    daycare = {"id": "", "name": "通所", "items": [], "resident_targets": ["daycare"]}
    visit = {"id": "", "name": "訪問", "items": [], "resident_targets": ["visit"]}
    assert _post(client, version, [*rows, daycare, visit]).status_code == 303
    saved = {row["name"]: int(row["id"]) for row in _form_data(client)[1]}
    people = [_resident(7601, ward="１F"), _resident(7602, ward="２F", in_residence=False)]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    monkeypatch.setattr(importer, "fetch_service_weekdays", lambda _month, codes: {
        (7601, 1) if codes == importer.DAYCARE_SERVICE_CODES else (7602, 2),
    })

    client.cookies.set(home_groups.COOKIE, str(saved["通所"]))
    daycare_response = client.get("/residents/")
    client.cookies.set(home_groups.COOKIE, str(saved["訪問"]))
    visit_response = client.get("/residents/")

    assert _selected_ward(daycare_response) == ["daycare"]
    assert _visible_links(daycare_response) == ["/residents/7601"]
    assert _selected_ward(visit_response) == ["visit"]
    assert _visible_links(visit_response) == ["/residents/7602"]


def test_resident_target_settings_persist_clear_and_keep_invalid_input(client):
    group_id = _set_targets(client, ["daycare"])
    with db.app_cursor() as cur:
        cur.execute(
            "INSERT INTO home_group_resident_target (group_id, target_key) VALUES (%s, 'legacy-target')",
            (group_id,),
        )
    version, rows = _form_data(client)
    saved = next(row for row in rows if int(row["id"]) == group_id)
    assert saved["resident_targets"] == ["daycare"]

    saved["resident_targets"] = []
    assert _post(client, version, rows).status_code == 303
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT 1 FROM home_group_resident_target WHERE group_id = %s AND target_key = 'legacy-target'",
            (group_id,),
        )
        assert cur.fetchone() is not None
    version, rows = _form_data(client)
    saved = next(row for row in rows if int(row["id"]) == group_id)
    assert saved["resident_targets"] == []

    invalid = {**saved, "name": " ", "resident_targets": ["visit"]}
    response = _post(client, version, [invalid, *[row for row in rows if row["id"] != saved["id"]]])

    assert response.status_code == 422
    error_page = _soup(response)
    assert field_values(error_page, "groups-0-resident_targets") == ["visit"]
    persisted = next(row for row in _form_data(client)[1] if int(row["id"]) == group_id)
    assert persisted["resident_targets"] == []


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
    settings_link = page.select_one('main a.btn[href="/settings/home-groups"]')
    assert client.get(settings_link["href"]).status_code == 200
    assert "0" not in [row["id"] for row in _form_data(client)[1]]
