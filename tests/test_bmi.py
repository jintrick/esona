"""BMI の計算（docs/adr/0031）。固定の URL のページ、ポップアップに読み込む断片、ホームからの入口を確かめる。"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import home_items, importer, main
from tests.html_query import field_value

TODAY = dt.date(2026, 9, 10)
PTID = 1001


def _soup(response):
    return BeautifulSoup(response.text, "html.parser")


@pytest.fixture
def patient(monkeypatch):
    """i-MEDIC の値を差し替える。体重・身長は試験のたびに渡す。"""
    state = {
        "basic": {"ptid": PTID, "resident_number": "1001", "name": "架空 1", "sex": "男",
                  "birth_date": "1946-01-01", "age": 80},
        "measured": {
            "weight": Decimal("50.04"), "weight_date": "2026-09-05",
            "height": Decimal("150.0"), "height_date": "2025-04-02",
        },
    }

    def fetch_basic(ptid, **_kwargs):
        if ptid != PTID:
            raise LookupError("利用者が見つかりません。")
        return dict(state["basic"])

    def fetch_body_measurements(ptids):
        return {PTID: dict(state["measured"])} if PTID in ptids else {}

    monkeypatch.setattr(main, "japan_today", lambda: TODAY)
    monkeypatch.setattr(importer, "fetch_basic", fetch_basic)
    monkeypatch.setattr(importer, "fetch_body_measurements", fetch_body_measurements)
    return state


@pytest.fixture
def directory(monkeypatch):
    """利用者の名簿を差し替える。ページの利用者選択はこの名簿を使う。"""
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    people = [{
        "ptid": PTID, "resident_number": "1001", "name": "架空 1", "kana": "ｶｸｳ",
        "age": 80, "sex": "男", "in_residence": True, "ward_name": "2Fフロア", "room": "201", "bed": "1",
        "admission_date": None, "discharge_date": None, "registration_date": None,
    }]
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: people)
    return people


@pytest.fixture
def client():
    return TestClient(main.app)


def test_fragment_shows_the_latest_weight_and_height_with_their_own_dates(client, patient):
    soup = _soup(client.get(f"/tools/bmi/{PTID}"))

    assert field_value(soup, "weight") == "50.0"
    assert field_value(soup, "height") == "150.0"
    assert "2026/9/5" in soup.select_one("[data-weight-source]").get_text()
    assert "2025/4/2" in soup.select_one("[data-height-source]").get_text()


def test_weight_older_than_one_month_gets_the_stale_label_and_the_height_does_not(client, patient):
    patient["measured"]["weight_date"] = "2026-07-01"

    soup = _soup(client.get(f"/tools/bmi/{PTID}"))

    assert soup.select_one("[data-weight-source] [data-ui='badge']") is not None
    assert soup.select_one("[data-height-source] [data-ui='badge']") is None


def test_resident_without_measurements_gets_empty_fields_and_no_dates(client, patient):
    patient["measured"] = {}

    soup = _soup(client.get(f"/tools/bmi/{PTID}"))

    assert field_value(soup, "weight") == ""
    assert field_value(soup, "height") == ""
    assert soup.select_one("[data-weight-source]") is None
    assert soup.select_one("[data-height-source]") is None


def test_unknown_resident_is_not_found(client, patient):
    assert client.get("/tools/bmi/9999").status_code == 404


def test_unreadable_imedic_gives_an_error_and_no_input(client, monkeypatch):
    def unreachable(ptid, **_kwargs):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_basic", unreachable)

    response = client.get(f"/tools/bmi/{PTID}")

    assert response.status_code == 503
    assert _soup(response).select_one("[data-calc-input]") is None


def test_page_lists_residents_and_has_no_form_until_one_is_chosen(client, directory):
    soup = _soup(client.get("/tools/bmi/"))

    assert soup.select_one("[data-resident-choice]") is not None
    assert soup.select_one("[data-choice-query][autofocus]") is not None
    assert soup.select_one("[data-calc-input]") is None


def test_page_shows_a_notice_when_residents_cannot_be_read(client, monkeypatch):
    def unreachable():
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_resident_directory", unreachable)

    response = client.get("/tools/bmi/")

    assert response.status_code == 503
    assert _soup(response).select_one("[data-resident-choice]") is None


def test_home_item_opens_the_fixed_page(client, directory):
    item = next(i for i in home_items.home_items() if i.key == "tool:bmi")

    response = client.get(item.href)

    assert response.status_code == 200
    assert _soup(response).select_one("[data-resident-choice]") is not None
