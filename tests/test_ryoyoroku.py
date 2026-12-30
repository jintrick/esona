"""療養録（完全版）の印刷（Issue #379）。SQL の読み方、値の組み立て、画面を確かめる。氏名や病名は架空。"""
from __future__ import annotations

import contextlib
import datetime as dt
import re

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, home_items, importer, main

TODAY = dt.date(2026, 9, 10)
PTID = 1001


# ---- SQL の読み方（一時テーブルに架空の行を入れる） ----

_TABLES = """
CREATE TEMP TABLE mtbl_byoreki (
    ptid numeric DEFAULT 1001, pt_seq numeric, direct_name text, byomei_cd1 text, syubyou numeric DEFAULT 0,
    kaisi_ymd date, tenki_ymd date, del_flg numeric DEFAULT 0) ON COMMIT DROP;
CREATE TEMP TABLE mtbl_byomei_all (byomei_cd text, byomei text) ON COMMIT DROP;
CREATE TEMP TABLE ktbl_ptbyoreki (
    ptid numeric DEFAULT 1001, seq numeric, byomei text, hasho_ymd text) ON COMMIT DROP;
CREATE TEMP TABLE ktbl_pthkninf (
    ptid numeric DEFAULT 1001, hkn_no numeric, kaigodo text, nintei_date date, st_date date, end_date date,
    hokenja text, hihokenja text, bikou text, todoke date, sakjokbn char(1)) ON COMMIT DROP;
CREATE TEMP TABLE ktbl_kbngendo_m (kaigodo_cd text, kaigodo_name text) ON COMMIT DROP;
CREATE TEMP TABLE ktbl_ptkohinf (
    ptid numeric DEFAULT 1001, dataflg numeric DEFAULT 1, koh_rno numeric, hutansya text, jukyuusya text,
    kst_date date, kend_date date, sakjokbn char(1)) ON COMMIT DROP;
CREATE TEMP TABLE ktbl_ptprofile (
    ptid numeric DEFAULT 1001,
    kg1_name text, kg1_zoku numeric, kg1_flg char(1), kg1_zip text, kg1_adrs1 text, kg1_adrs2 text,
    kg1_tel1 text, kg1_tel2 text, kg1_tel3 text, kg1_bikou text,
    kg2_name text, kg2_zoku numeric, kg2_flg char(1), kg2_zip text, kg2_adrs1 text, kg2_adrs2 text,
    kg2_tel1 text, kg2_tel2 text, kg2_tel3 text, kg2_bikou text,
    kg3_name text, kg3_zoku numeric, kg3_flg char(1), kg3_zip text, kg3_adrs1 text, kg3_adrs2 text,
    kg3_tel1 text, kg3_tel2 text, kg3_tel3 text, kg3_bikou text) ON COMMIT DROP;
CREATE TEMP TABLE ktbl_zokugara_m (zokugara_id numeric, zokugara_nm text) ON COMMIT DROP;
INSERT INTO ktbl_kbngendo_m VALUES ('23', '要介護３'), ('21', '要介護１');
INSERT INTO ktbl_zokugara_m VALUES (1, '長女');
"""

# summary_basic.sql が読む表。ほかのテストが接続に残した同じ名前の一時テーブルは、先に消す。
_BASIC_TABLES = """
DROP TABLE IF EXISTS pg_temp.tbl_ptinf, pg_temp.tbl_inout, pg_temp.tbl_ptcnv;
CREATE TEMP TABLE tbl_ptinf (ptid numeric, pt_name text, pt_kana text, pt_birthday date, pt_sex text,
    pt_adrs1 text, pt_zip1 text, pt_tel1 text, pt_memo1 text) ON COMMIT DROP;
CREATE TEMP TABLE tbl_inout (ptid numeric, io_nyuin_ymd date, io_ymd2 date, ioid numeric,
    io_ymd1 date, io_seq numeric, rec_sts text, io_kbn text) ON COMMIT DROP;
CREATE TEMP TABLE tbl_ptcnv (ptid numeric, pt_num text) ON COMMIT DROP;
"""


def _insert(cur, table, **values):
    columns = ", ".join(values)
    cur.execute(f"INSERT INTO {table} ({columns}) VALUES ({', '.join(['%s'] * len(values))})", list(values.values()))


def _disease(cur, seq, name, started, *, main_flag=0, **changes):
    _insert(cur, "mtbl_byoreki", pt_seq=seq, direct_name=name, syubyou=main_flag, kaisi_ymd=started, **changes)


def _diseases(cur):
    _disease(cur, 1, "架空病2024", dt.date(2024, 6, 19))
    _disease(cur, 2, "架空病2014", dt.date(2014, 6, 15))
    _disease(cur, 3, "架空病不詳", dt.date(1900, 1, 1))
    _disease(cur, 4, "架空主病", dt.date(2025, 1, 7), main_flag=1)
    _disease(cur, 5, "架空治癒", dt.date(2020, 1, 1), tenki_ymd=dt.date(2020, 2, 1))
    _disease(cur, 6, "架空削除", dt.date(2020, 1, 1), del_flg=1)


@pytest.fixture
def imedic(monkeypatch):
    """i-MEDIC の代わりに、一時テーブルを読む。setup(cur) で架空の行を入れてから fetch する。"""
    state = {"basic": {"ptid": PTID, "resident_number": "1001", "pt_name": "架空 1"}}

    def fetch(setup):
        with db.app_cursor() as cur:
            cur.execute(_TABLES)
            setup(cur)

            @contextlib.contextmanager
            def cursor():
                yield cur

            monkeypatch.setattr(db, "imedic_cursor", cursor)
            monkeypatch.setattr(importer, "_fetch_basic_row", lambda ptid, **_kwargs: state["basic"])
            return importer.fetch_ryoyoroku(PTID, TODAY)

    return fetch


def test_diseases_are_main_first_then_oldest_and_unknown_dates_are_blank(imedic):
    diseases = imedic(_diseases)["diseases"]

    assert [(d["name"], d["primary"], d["started_on"]) for d in diseases] == [
        ("架空主病", True, "2025-01-07"), ("架空病不詳", False, None),
        ("架空病2014", False, "2014-06-15"), ("架空病2024", False, "2024-06-19"),
    ]


def test_past_disease_placeholder_years_are_unknown_and_other_texts_are_kept(imedic):
    unknown = ["1901/2/1", "1901/02/01", "1901年2月1日", "1901.2.1", "1900"]
    kept = ["2019/03/09", "1945年頃", "H21.6", "19歳", "不明"]

    def setup(cur):
        for seq, text in enumerate([*unknown, *kept, None], start=1):
            _insert(cur, "ktbl_ptbyoreki", seq=seq, byomei=f"架空既往{seq}", hasho_ymd=text)

    whens = [item["when"] for item in imedic(setup)["past_diseases"]]

    assert whens == [None] * len(unknown) + kept + [""]


def test_existing_forms_keep_the_newest_first_order():
    with db.app_cursor() as cur:
        cur.execute(_TABLES)
        _diseases(cur)
        rows = db.run_sql(cur, "summary_diseases.sql", ptid=PTID, as_of_date=TODAY)

    assert [r["disease_name"] for r in rows] == ["架空主病", "架空病2024", "架空病2014", "架空病不詳"]


def test_certifications_are_newest_first_without_cancelled_ones(imedic):
    def setup(cur):
        for number, started, cancelled in ((1, 2023, " "), (2, 2025, None), (3, 2024, None), (4, 2022, "1")):
            _insert(cur, "ktbl_pthkninf", hkn_no=number, kaigodo="23", st_date=dt.date(started, 1, 1),
                    sakjokbn=cancelled)

    certifications = imedic(setup)["certifications"]

    assert [c["starts_on"] for c in certifications] == ["2025-01-01", "2024-01-01", "2023-01-01"]


def test_insurance_numbers_belong_to_the_same_certification_as_the_care_level():
    with db.app_cursor() as cur:
        cur.execute(_TABLES + _BASIC_TABLES)
        _insert(cur, "tbl_ptinf", ptid=PTID, pt_name="架空 1")
        _insert(cur, "ktbl_pthkninf", hkn_no=1, kaigodo="21", st_date=dt.date(2023, 1, 1),
                hokenja="111111", hihokenja="0000000001")
        _insert(cur, "ktbl_pthkninf", hkn_no=2, kaigodo="23", st_date=dt.date(2025, 1, 1),
                hokenja="222222", hihokenja="0000000002")
        [row] = db.run_sql(cur, "summary_basic.sql", ptid=PTID, as_of_date=None, as_of_strict=False,
                           age_as_of_date=None)

    assert (row["kaigodo_name"], row["insurer_number"], row["insured_number"]) == (
        "要介護３", "222222", "0000000002")


def test_public_expenses_valid_on_the_print_date_are_all_read(imedic):
    far = dt.date(3000, 1, 1)
    periods = {
        "有効A": (dt.date(2025, 1, 1), dt.date(2027, 1, 1)), "有効B": (dt.date(2026, 1, 1), far),
        "今日まで": (dt.date(2025, 1, 1), TODAY), "昨日まで": (dt.date(2025, 1, 1), TODAY - dt.timedelta(days=1)),
        "明日から": (TODAY + dt.timedelta(days=1), far),
    }

    def setup(cur):
        for number, (name, (start, end)) in enumerate(periods.items()):
            _insert(cur, "ktbl_ptkohinf", koh_rno=number, hutansya=name, jukyuusya="1", kst_date=start, kend_date=end)
        _insert(cur, "ktbl_ptkohinf", koh_rno=9, hutansya="", jukyuusya="", kst_date=TODAY, kend_date=far)

    payers = {item["payer"] for item in imedic(setup)["public_expenses"]}

    assert payers == {"有効A", "有効B", "今日まで"}


def test_contacts_stay_at_their_positions(imedic):
    def setup(cur):
        _insert(cur, "ktbl_ptprofile", kg1_name="", kg1_tel1="000-0000-0000", kg2_name="架空 花子", kg2_zoku=1,
                kg2_zip="000-0000", kg2_adrs1="架空県", kg2_adrs2="架空町", kg2_tel1="011", kg2_tel2="022")

    contacts = imedic(setup)["contacts"]

    assert [c["name"] for c in contacts] == ["", "架空 花子", ""]
    assert not any(contacts[0].values())
    second = contacts[1]
    assert (second["relationship"], second["zip"], second["address1"], second["address2"]) == (
        "長女", "000-0000", "架空県", "架空町")
    assert (second["phone1"], second["phone2"]) == ("011", "022")


def test_memo_is_passed_through_unchanged(monkeypatch):
    memo = "  緊急時: 架空病院\n第2行  "
    monkeypatch.setattr(importer, "_fetch_basic_row", lambda ptid, **_kwargs: {"ptid": PTID, "ledger_memo": memo})
    monkeypatch.setattr(db, "imedic_cursor", lambda: contextlib.nullcontext())
    monkeypatch.setattr(db, "run_sql", lambda cur, sql_file, **params: [])

    assert importer.fetch_ryoyoroku(PTID, TODAY)["memo"] == memo


# ---- 画面 ----

def _record(diseases=0, past=0, certifications=0, *, expenses=0, **changes):
    record = {
        "basic": {"ptid": PTID, "resident_number": "1001", "name": "架空 1", "birth_date": "1940-01-02", "age": 86},
        "zip": "000-0000", "phone": "000-000-0000", "insurer_number": "", "insured_number": "", "memo": "",
        "certifications": [
            {"care_level": f"認定{i}", "certified_on": None, "starts_on": None, "ends_on": None, "note": ""}
            for i in range(certifications)
        ],
        "public_expenses": [{"payer": f"負担{i}", "recipient": f"受給{i}"} for i in range(expenses)],
        "diseases": [{"primary": i == 0, "name": f"病名{i}", "started_on": None} for i in range(diseases)],
        "past_diseases": [{"name": f"既往{i}", "when": "H21.6"} for i in range(past)],
        "contacts": [{key: "" for key in (
            "name", "relationship", "zip", "address1", "address2", "phone1", "phone2", "note")} for _ in range(3)],
    }
    return {**record, **changes}


@pytest.fixture
def screen(monkeypatch):
    state = {"record": _record()}

    def fetch(ptid, today):
        if ptid != PTID:
            raise LookupError("利用者が見つかりません。")
        return state["record"]

    monkeypatch.setattr(main, "japan_today", lambda: TODAY)
    monkeypatch.setattr(importer, "fetch_ryoyoroku", fetch)
    return state


@pytest.fixture
def client():
    return TestClient(main.app)


def _document(client, url=f"/tools/ryoyoroku/{PTID}"):
    response = client.get(url)
    assert response.status_code == 200
    return BeautifulSoup(response.text, "html.parser").select_one("[data-print-form='ryoyoroku']")


def _rows(document, part):
    return document.select(f"tr[data-print-part='{part}']")


@pytest.mark.parametrize("counts, expected_rows", [((12, 21, 6), (12, 21, 6)), ((3, 0, 1), (10, 10, 5))])
def test_every_row_is_printed_and_short_lists_keep_blank_rows(client, screen, counts, expected_rows):
    diseases, past, certifications = counts
    screen["record"] = _record(diseases, past, certifications)

    document = _document(client)

    for part, prefix, count, total in zip(
        ("disease", "past-disease", "certification"), ("病名", "既往", "認定"), counts, expected_rows,
    ):
        rows = _rows(document, part)
        assert len(rows) == total
        texts = [row.get_text() for row in rows]
        for i in range(count):
            assert f"{prefix}{i}" in texts[i]
        assert not any(prefix in text for text in texts[count:])
    last_name = _rows(document, "disease")[-1].select_one("[data-print-part='disease-name']").get_text()
    assert last_name == ("" if diseases < 10 else "副病名11")


def test_unknown_onsets_are_printed_as_unknown_but_blank_rows_stay_blank(client, screen):
    record = _record(diseases=2, past=3)
    record["diseases"][1]["started_on"] = "2024-06-19"
    record["past_diseases"][0]["when"] = None
    record["past_diseases"][1]["when"] = ""
    screen["record"] = record

    document = _document(client)

    started = [row.select_one("[data-print-part='started-on']").get_text() for row in _rows(document, "disease")]
    when = [row.select_one("[data-print-part='when']").get_text() for row in _rows(document, "past-disease")]
    assert started == ["不明", "2024/6/19"] + [""] * 8
    assert when == ["不明", "", "H21.6"] + [""] * 7


def test_date_public_expenses_contacts_and_memo_are_printed(client, screen):
    record = _record(expenses=2, memo="  緊急時: <架空病院>\n第2行  ")
    record["contacts"][1].update(
        name="架空 花子", relationship="長女", zip="000-0000", address1="架空県", address2="架空町",
        phone1="011", phone2="022")
    screen["record"] = record

    document = _document(client)

    printed_on = document.select_one("[data-print-id='ryoyoroku-printed-on']").get_text()
    assert [int(number) for number in re.findall(r"\d+", printed_on)] == [TODAY.year, TODAY.month, TODAY.day]
    text = document.get_text()
    assert all(value in text for value in ("負担0", "負担1", "受給0", "受給1"))
    second = _rows(document, "contact")[1].get_text()
    assert all(value in second for value in ("架空 花子", "長女", "架空県", "架空町", "011", "022"))
    assert document.select_one("[data-print-id='ryoyoroku-memo-value'] .print-value").get_text() == record["memo"]


@pytest.mark.parametrize("expenses", [0, 2])
def test_public_expense_section_appears_only_when_there_is_data(client, screen, expenses):
    screen["record"] = _record(expenses=expenses, insurer_number="保険者999", insured_number="被保険者888")

    for url in (f"/tools/ryoyoroku/{PTID}", f"/tools/ryoyoroku/print?ptid={PTID}"):
        text = _document(client, url).get_text()

        assert "保険者999" in text and "被保険者888" in text
        assert "老人保健" not in text and "健康保険" not in text
        for label in ("公費", "負担者番号", "受給者番号"):
            assert (label in text) == bool(expenses)
        for i in range(expenses):
            assert f"負担{i}" in text and f"受給{i}" in text


def test_contact_without_a_name_keeps_only_its_number(client, screen):
    record = _record()
    record["contacts"][1].update(name="架空 花子", phone1="011")
    screen["record"] = record

    first, second, _third = _rows(_document(client), "contact")

    assert "".join(first.stripped_strings) == "①"
    assert all(value in second.get_text() for value in ("架空 花子", "様", "〒", "電話1", "011", "電話2"))


def test_period_mark_stands_between_the_two_dates(client, screen):
    record = _record(certifications=3)
    record["certifications"][0].update(starts_on="2025-04-01", ends_on="2026-03-31")
    record["certifications"][1].update(starts_on="2024-04-01")
    screen["record"] = record

    periods = [row.select_one("[data-print-part='period']") for row in _rows(_document(client), "certification")]
    parts = [[child.get_text() for child in period.find_all(recursive=False) if child.get_text()]
             for period in periods]

    assert parts[0][1] == "～" and len(parts[0]) == 3
    assert parts[1][1] == "～" and len(parts[1]) == 2
    assert parts[2:] == [[], [], []]


def test_print_url_of_an_open_document_returns_the_values_at_that_time(client, screen):
    screen["record"] = _record(memo="以前のメモ")
    fragment = BeautifulSoup(client.get(f"/tools/ryoyoroku/{PTID}").text, "html.parser")
    url = fragment.select_one("button[data-ryoyoroku-print]")["data-ryoyoroku-print"]
    screen["record"] = _record(memo="直したメモ")

    text = _document(client, url).get_text()

    assert "直したメモ" in text and "以前のメモ" not in text


def test_discharged_resident_is_shown_and_printed(client, monkeypatch):
    with db.app_cursor() as cur:
        cur.execute(_TABLES + _BASIC_TABLES)
        _insert(cur, "tbl_ptinf", ptid=PTID, pt_name="架空 退所")
        _insert(cur, "tbl_inout", ptid=PTID, ioid=1, io_seq=1, io_ymd1=dt.date(2025, 1, 1),
                io_ymd2=dt.date(2026, 8, 1), rec_sts="0", io_kbn="0")
        _disease(cur, 1, "架空退所者の病名", dt.date(2020, 1, 1))

        monkeypatch.setattr(db, "imedic_cursor", lambda: contextlib.nullcontext(cur))
        monkeypatch.setattr(main, "japan_today", lambda: TODAY)

        for url in (f"/tools/ryoyoroku/{PTID}", f"/tools/ryoyoroku/print?ptid={PTID}"):
            text = _document(client, url).get_text()
            assert "架空 退所" in text and "架空退所者の病名" in text


def test_reopening_reads_the_new_values(client, screen):
    screen["record"] = _record(memo="以前のメモ")
    _document(client)
    screen["record"] = _record(memo="直したメモ")

    text = _document(client).get_text()

    assert "直したメモ" in text and "以前のメモ" not in text


@pytest.mark.parametrize("url", [f"/tools/ryoyoroku/{PTID}", f"/tools/ryoyoroku/print?ptid={PTID}"])
def test_failure_shows_an_error_instead_of_an_empty_document(client, screen, monkeypatch, url):
    assert client.get(url.replace(str(PTID), "9999")).status_code == 404

    def unreachable(ptid, today):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_ryoyoroku", unreachable)
    response = client.get(url)

    assert response.status_code == 503
    assert BeautifulSoup(response.text, "html.parser").select_one("[data-print-form]") is None


def test_home_item_and_resident_page_open_the_same_document(client, screen, monkeypatch):
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [])
    monkeypatch.setattr(importer, "fetch_basic", lambda ptid, **_kwargs: {"ptid": ptid, "name": "架空 1"})
    monkeypatch.setattr(importer, "fetch_family_contacts", lambda ptid: [])
    item = next(i for i in home_items.home_items() if i.key == "tool:ryoyoroku")

    assert BeautifulSoup(client.get(item.href).text, "html.parser").select_one("[data-resident-choice]") is not None
    resident = BeautifulSoup(client.get(f"/residents/{PTID}").text, "html.parser")
    assert resident.select_one(f"[data-ryoyoroku-open='{PTID}']") is not None
    assert resident.select_one("#ryoyoroku-dialog") is not None
    fragment = BeautifulSoup(client.get(f"/tools/ryoyoroku/{PTID}").text, "html.parser")
    button = fragment.select_one("button[data-ryoyoroku-print]")
    assert fragment.select_one("a[href^='/tools/ryoyoroku/print']") is None
    assert "架空 1" in _document(client, button["data-ryoyoroku-print"]).get_text()
