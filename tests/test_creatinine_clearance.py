"""クレアチニンクリアランスの計算（Issue #366）。画面の値・注意の出し方、読めないときの表示、ホームからの入口を確かめる。"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import importer, main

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
def client():
    return TestClient(main.app)


def test_page_shows_identity_and_latest_weight_rounded_to_one_place(client, patient):
    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one('input[data-creatinine-input="weight"]')["value"] == "50.0"
    assert "1001" in soup.get_text() and "架空 1" in soup.get_text()
    assert soup.select_one('[data-creatinine-clearance]')["data-sex"] == "男"
    assert soup.select_one('[data-creatinine-clearance]')["data-age"] == "80"
    assert "2026/8/1" in soup.select_one("[data-weight-source]").get_text()


def test_weight_older_than_one_month_gets_the_stale_label(client, patient):
    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert "1か月以上前" in soup.select_one("[data-weight-source]").get_text()


def test_recent_weight_has_no_stale_label(client, patient):
    patient["weight"] = {"weight": Decimal("50.0"), "weight_date": "2026-09-05"}

    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert "1か月以上前" not in soup.get_text()


def test_resident_without_weight_gets_an_empty_weight_and_no_date(client, patient):
    patient["weight"] = None

    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one('input[data-creatinine-input="weight"]')["value"] == ""
    assert soup.select_one("[data-weight-source]") is None


def test_missing_sex_is_passed_empty_so_the_page_can_say_why(client, patient):
    patient["basic"]["sex"] = None

    soup = _soup(client.get(f"/tools/creatinine-clearance/{PTID}"))

    assert soup.select_one("[data-creatinine-clearance]")["data-sex"] == ""


def test_unknown_resident_is_not_found(client, patient):
    assert client.get("/tools/creatinine-clearance/9999").status_code == 404


def test_unreadable_imedic_shows_no_input(client, monkeypatch):
    def unreachable(ptid, **_kwargs):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_basic", unreachable)

    response = client.get(f"/tools/creatinine-clearance/{PTID}")

    assert response.status_code == 503
    assert _soup(response).select_one("input") is None
    assert "読み込めませんでした" in response.text


def test_picker_fragment_moves_to_this_screen_for_the_chosen_resident(client, monkeypatch):
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [{
        "ptid": PTID, "resident_number": "1001", "name": "架空 1", "kana": "ｶｸｳ",
        "age": 80, "sex": "男", "in_residence": True, "ward_name": "2Fフロア", "room": "201", "bed": "1",
        "admission_date": None, "discharge_date": None, "registration_date": None,
    }])

    soup = _soup(client.get("/tools/creatinine-clearance/pick"))

    assert soup.select_one("[data-resident-url-prefix]")["data-resident-url-prefix"] == "/tools/creatinine-clearance/"
    assert soup.select_one("[data-resident-choice]") is not None


def test_picker_returns_503_when_residents_cannot_be_read(client, monkeypatch):
    def unreachable():
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_resident_directory", unreachable)

    assert client.get("/tools/creatinine-clearance/pick").status_code == 503


def test_home_system_group_has_the_tool_under_its_own_section(client):
    soup = _soup(client.get("/home/0"))
    buttons = {json.loads(b["data-picker-url"]): b.get_text(strip=True) for b in soup.select("main button[data-picker-url]")}

    assert buttons.get("/tools/creatinine-clearance/pick") == "クレアチニンクリアランスの計算"
    titles = [h.get_text(strip=True) for h in soup.select("main h2.panel__title")]
    assert "ツール" in titles
