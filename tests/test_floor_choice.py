"""選んだフロアの初期表示（docs/ui-guidelines.md 6・app/floor_choice.py）。

最初に選ばれているフロアは、URL の指定 → 覚えたフロア（Cookie）→ 職員の初期表示フロアの順で決まる。
ここでは描いた HTML で、チェックされているフロアの値を見る。
"""
from __future__ import annotations

import datetime as dt
import json
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import config, importer, nursing_care_schedule
from app.main import app

OPERATOR_FLOOR = "３Fフロア"
PEOPLE = [
    {"ptid": 901, "resident_number": "901", "name": "見本 一", "kana": "ミホン イチ", "age": 80, "sex": "男",
     "in_residence": True, "ward_name": "２Fフロア", "room": "201", "bed": "1",
     "admission_date": "2026-02-23", "discharge_date": None},
    {"ptid": 902, "resident_number": "902", "name": "見本 二", "kana": "ミホン ニ", "age": 81, "sex": "女",
     "in_residence": True, "ward_name": "新館１Fフロア", "room": "101", "bed": "1",
     "admission_date": "2026-02-23", "discharge_date": None},
    {"ptid": 903, "resident_number": "903", "name": "見本 三", "kana": "ミホン サン", "age": 82, "sex": "男",
     "in_residence": True, "ward_name": "新館２Fフロア", "room": "201", "bed": "2",
     "admission_date": "2026-02-23", "discharge_date": None},
    {"ptid": 904, "resident_number": "904", "name": "見本 四", "kana": "ミホン ヨン", "age": 83, "sex": "女",
     "in_residence": True, "ward_name": OPERATOR_FLOOR, "room": "301", "bed": "1",
     "admission_date": "2026-02-23", "discharge_date": None},
]
FLOORS = '{"２Fフロア": ["２Fフロア"], "新館フロア": ["新館１Fフロア", "新館２Fフロア"], "３Fフロア": ["３Fフロア"]}'
EMPTY_MONTH = "2031-01"          # 記録が無い月（職員の初期表示フロアの退避を確かめる）
SHINKAN_2F = "新館２Fフロア"


@pytest.fixture(autouse=True)
def roster(monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", FLOORS)
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: PEOPLE)
    monkeypatch.setattr(importer, "current_operator", lambda *_: {
        "display_name": "見本 職員", "terminal_name": "端末", "occurred_at": None,
        "default_ward": OPERATOR_FLOOR,
    })
    monkeypatch.setattr(nursing_care_schedule, "read_assignments", lambda *_: (0, {}))


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _checked(html: str, name: str) -> str | None:
    """その名前の切り替えで、チェックされている値。"""
    radio = BeautifulSoup(html, "html.parser").select_one(f'input[type="radio"][name="{name}"]:checked')
    return None if radio is None else radio["value"]


def _cookie(value: str | None) -> dict[str, str]:
    """覚えたフロアの Cookie を付けるヘッダー。None なら何も付けない（まだ何も覚えていない）。"""
    return {} if value is None else {"Cookie": f"esona_floor={quote(value)}"}


# --- 利用者選択のページ（/residents/?ward=）と、ポップアップ -------------------------------

@pytest.mark.parametrize("cookie, url_ward, expected", [
    (None, None, OPERATOR_FLOOR),                     # 何も覚えていない → 職員の初期表示フロア
    (SHINKAN_2F, None, SHINKAN_2F),                   # 覚えた病棟（まとめたフロアの2つ目）
    ("", None, ""),                                   # 「すべて」を覚えている
    ("どこにも無い病棟", None, OPERATOR_FLOOR),         # 選択肢に無い → 職員の初期表示フロア
    (SHINKAN_2F, "２Fフロア", "２Fフロア"),            # URL の指定が覚えたフロアより優先
    (SHINKAN_2F, "どこにも無い", SHINKAN_2F),          # URL の指定が選択肢に無い → 覚えたフロア
    (SHINKAN_2F, "", ""),                             # URL の「すべて」も指定
])
def test_residents_page_starts_on_url_then_remembered_then_operator_floor(client, cookie, url_ward, expected):
    params = {} if url_ward is None else {"ward": url_ward}
    headers = _cookie(cookie)
    response = client.get("/residents/", params=params, headers=headers)
    assert response.status_code == 200
    assert _checked(response.text, "ward") == expected


def test_opening_a_url_with_a_floor_does_not_remember_it(client):
    response = client.get("/residents/", params={"ward": "２Fフロア"})
    assert "set-cookie" not in {name.lower() for name in response.headers}


def test_popup_pickers_use_the_remembered_floor_and_ignore_the_url(client):
    for path in ("/ns_summary/pick", "/calendars/admissions/new"):
        response = client.get(path, params={"ward": "２Fフロア"}, headers=_cookie(SHINKAN_2F))
        assert response.status_code == 200, path
        assert _checked(response.text, "ward") == SHINKAN_2F, path


# --- 看護処置状況（フロアは日誌と同じ。「すべて」は無い） ----------------------------------

@pytest.mark.parametrize("cookie, url_floor, expected", [
    (None, None, OPERATOR_FLOOR),
    (SHINKAN_2F, None, "新館フロア"),                  # 覚えた病棟を含むフロア
    ("新館１Fフロア", None, "新館フロア"),
    ("", None, OPERATOR_FLOOR),                       # 「すべて」は看護処置状況に無いので、初期値から始まる
    ("どこにも無い病棟", None, OPERATOR_FLOOR),
    (SHINKAN_2F, "２Fフロア", "２Fフロア"),            # URL の指定が覚えたフロアより優先
    (SHINKAN_2F, "どこにも無い", "新館フロア"),        # URL の指定が選択肢に無い → 覚えたフロアへ
    (SHINKAN_2F, "", "新館フロア"),                    # 「すべて」の URL は選択肢に無いので、覚えたフロアへ
])
def test_nursing_care_starts_on_url_then_remembered_then_operator_floor(client, cookie, url_floor, expected):
    params = {"weekday": 1} | ({} if url_floor is None else {"floor": url_floor})
    headers = _cookie(cookie)
    response = client.get("/nursing-care-schedule/", params=params, headers=headers)
    assert response.status_code == 200
    assert _checked(response.text, "floor") == expected


def test_nursing_care_falls_back_to_the_floor_that_contains_the_operator_ward(client, monkeypatch):
    monkeypatch.setattr(importer, "current_operator", lambda *_: {
        "display_name": "見本 職員", "terminal_name": "端末", "occurred_at": None, "default_ward": SHINKAN_2F,
    })
    response = client.get("/nursing-care-schedule/", params={"weekday": 1})
    assert _checked(response.text, "floor") == "新館フロア"


def test_nursing_care_switcher_remembers_the_ward_of_the_chosen_floor(client):
    html = client.get("/nursing-care-schedule/", params={"weekday": 1}).text
    switcher = BeautifulSoup(html, "html.parser").select_one('[data-floor-memory][data-floor-wards]')
    assert json.loads(switcher["data-floor-wards"]) == {
        name: list(wards) for name, wards in config.daily_log_floors().items()
    }


# --- 施設業務日誌の記録一覧（フロアは病棟をまとめることがある） ----------------------------------

@pytest.mark.parametrize("cookie, url_floor, expected", [
    (None, None, OPERATOR_FLOOR),
    (SHINKAN_2F, None, "新館フロア"),                  # 覚えた病棟を含むフロアを選ぶ
    ("新館１Fフロア", None, "新館フロア"),
    ("", None, ""),                                   # 「すべて」を覚えている
    ("どこにも無い病棟", None, OPERATOR_FLOOR),
    (SHINKAN_2F, "２Fフロア", "２Fフロア"),            # URL の指定が優先
    (SHINKAN_2F, "", ""),
])
def test_daily_log_starts_on_url_then_remembered_then_operator_floor(client, cookie, url_floor, expected):
    params = {"month": EMPTY_MONTH} | ({} if url_floor is None else {"floor": url_floor})
    headers = _cookie(cookie)
    response = client.get("/daily_log/", params=params, headers=headers)
    assert response.status_code == 200
    assert _checked(response.text, "floor") == expected


def test_daily_log_month_links_keep_the_chosen_floor_and_month(client):
    html = client.get("/daily_log/", params={"month": EMPTY_MONTH, "floor": "新館フロア"}).text
    links = BeautifulSoup(html, "html.parser").select("a[data-floor-link]")
    assert len(links) == 2
    for link in links:
        query = parse_qs(urlsplit(link["href"]).query)
        assert query["floor"] == ["新館フロア"]
    assert parse_qs(urlsplit(links[0]["href"]).query)["month"] == ["2030-12"]
    assert parse_qs(urlsplit(links[1]["href"]).query)["month"] == ["2031-02"]


def test_daily_log_fallback_is_kept_only_for_a_month_with_records_or_an_empty_month(client, monkeypatch):
    """職員の初期表示フロアは、従来どおり、その月に記録があるか、月が空のときだけ選ぶ。"""
    monkeypatch.setattr(
        "app.main.store.list_floor_day",
        lambda *_: [{"subject_floor": "２Fフロア", "subject_date": dt.date(2031, 1, 5), "updated_at": dt.datetime(2031, 1, 5, 9),
                     "revisions": 0, "id": 1}],
    )
    html = client.get("/daily_log/", params={"month": EMPTY_MONTH}).text
    assert _checked(html, "floor") == ""              # 初期表示フロアに記録が無いので「すべて」
