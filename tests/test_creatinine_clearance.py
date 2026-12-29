"""クレアチニンクリアランスの計算（Issue #366、docs/adr/0031）。固定の URL のページ、ポップアップに入れる断片、ホームからの入口を確かめる。"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import home_items, importer, main

TODAY = dt.date(2026, 9, 10)
PTID = 1001


def _soup(response):
    return BeautifulSoup(response.text, "html.parser")


@pytest.fixture
def patient(monkeypatch):
    """i-MEDIC の値を差し替える。性別・生年月日・体重は、試験のたびに渡す。"""
    state = {
        "basic": {"ptid": PTID, "resident_number": "1001", "name": "架空 1", "sex": "男",
                  "birth_date": "1946-01-01", "age": 80},
        "weight": {"weight": Decimal("50.04"), "weight_date": "2026-08-01"},
    }

    def fetch_basic(ptid, **_kwargs):
        if ptid != PTID:
            raise LookupError("利用者が見つかりません。")
        return dict(state["basic"])

    def fetch_body_measurements(ptids):
        return {PTID: dict(state["weight"])} if PTID in ptids and state["weight"] else {}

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


def test_fragment_shows_identity_and_latest_weight_rounded_to_one_place(client, patient):
    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one('input[data-creatinine-input="weight"]')["value"] == "50.0"
    assert "1001" in soup.get_text() and "架空 1" in soup.get_text()
    assert soup.select_one("[data-creatinine-clearance]")["data-sex"] == "男"
    assert soup.select_one("[data-creatinine-clearance]")["data-age"] == "80"
    assert "2026/8/1" in soup.select_one("[data-weight-source]").get_text()


def test_weight_older_than_one_month_gets_the_stale_label(client, patient):
    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one("[data-weight-source] [data-ui='badge']") is not None


def test_recent_weight_has_no_stale_label(client, patient):
    patient["weight"] = {"weight": Decimal("50.0"), "weight_date": "2026-09-05"}

    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one("[data-weight-source] [data-ui='badge']") is None


def test_resident_without_weight_gets_an_empty_weight_and_no_date(client, patient):
    patient["weight"] = None

    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one('input[data-creatinine-input="weight"]')["value"] == ""
    assert soup.select_one("[data-weight-source]") is None


def test_missing_sex_is_passed_empty_so_the_form_can_say_why(client, patient):
    patient["basic"]["sex"] = None

    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one("[data-creatinine-clearance]")["data-sex"] == ""


def test_unknown_resident_is_not_found(client, patient):
    response = client.get("/tools/creatinine-clearance/9999")

    assert response.status_code == 404


def test_unreadable_imedic_gives_an_error_and_no_input(client, monkeypatch):
    def unreachable(ptid, **_kwargs):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_basic", unreachable)

    response = client.get(f"/tools/creatinine-clearance/{PTID}")

    assert response.status_code == 503
    assert "<input" not in response.text


def test_page_lists_residents_and_puts_the_cursor_in_the_search_field(client, directory):
    soup = _soup(client.get("/tools/creatinine-clearance/"))

    assert soup.select_one("[data-resident-choice]") is not None
    assert soup.select_one("[data-choice-query][autofocus]") is not None
    assert soup.select_one("[data-ptid]") is not None


def test_page_has_no_form_until_a_resident_is_chosen(client, directory):
    soup = _soup(client.get("/tools/creatinine-clearance/"))

    assert soup.select_one('[data-creatinine-input]') is None


def test_page_shows_a_notice_when_residents_cannot_be_read(client, monkeypatch):
    def unreachable():
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_resident_directory", unreachable)

    response = client.get("/tools/creatinine-clearance/")

    assert response.status_code == 503
    assert _soup(response).select_one("[data-resident-choice]") is None


def test_home_tool_item_opens_the_fixed_page(client, directory):
    item = next(i for i in home_items.home_items() if i.key == "tool:creatinine_clearance")

    response = client.get(item.href)

    assert response.status_code == 200
    assert _soup(response).select_one("[data-resident-choice]") is not None


def test_formula_is_shown_for_a_known_sex_with_the_factor_only_for_women(client, patient):
    formula = _soup(client.get(f"/tools/creatinine-clearance/{PTID}")).select_one("[data-creatinine-formula]")
    assert formula is not None
    assert "0.85" not in formula.get_text()

    patient["basic"]["sex"] = "女"
    formula = _soup(client.get(f"/tools/creatinine-clearance/{PTID}")).select_one("[data-creatinine-formula]")
    assert "0.85" in formula.get_text()


def test_formula_is_not_shown_without_a_sex(client, patient):
    patient["basic"]["sex"] = None

    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one("[data-creatinine-formula]") is None


def test_process_gets_the_resident_age_and_the_unit_comes_from_the_template(client, patient):
    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one('[data-calc-value="age"]').get_text() == "80"
    assert soup.select_one("[data-copy-value-unit]")["data-unit"] == "mL/min"
