"""処方薬の時系列の表（Issue #368）。SQL の読み方、表の規則、断片の画面を確かめる。薬品名は架空。"""
from __future__ import annotations

import datetime as dt
import logging
import re

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import config, db, home_items, importer, main, prescription_timeline
from app.importer import Prescription, UnreadablePrescription

TODAY = dt.date(2026, 9, 10)
PTID = 1001


def D(month: int, day: int) -> dt.date:
    return dt.date(2026, month, day)


def rx(name, start, end, **changes) -> Prescription:
    values = dict(
        ptid=PTID, drug_name=name, category="regular", amount_text="1", amount_unit="錠", amount_kind="daily",
        use_count=None, usage_text="1日1回 朝食後", dose_breakdown=None, order_date=start, start_date=start,
        end_date=end, days_supplied=14, is_brought_in=False, is_eye_drops=False, is_oral=True,
    )
    return Prescription(**{**values, **changes})


# ---- SQL の読み方（一時テーブルに架空の行を入れる） ----

_TABLES = """
CREATE TEMP TABLE tbl_order_head (
    kikan_cd text DEFAULT 'k', ptid numeric DEFAULT 1001, sinsatuymd date DEFAULT '2026-09-01',
    sinsatuid numeric DEFAULT 1, orderid numeric, orderkbn numeric DEFAULT 8, ordered char(1) DEFAULT '1',
    shoho_kbn numeric DEFAULT 1) ON COMMIT DROP;
CREATE TEMP TABLE tbl_order_rp (
    kikan_cd text DEFAULT 'k', ptid numeric DEFAULT 1001, sinsatuymd date DEFAULT '2026-09-01',
    sinsatuid numeric DEFAULT 1, orderid numeric, orderkbn numeric DEFAULT 8, bunpou text DEFAULT '1',
    stdkbn char(1) DEFAULT '1', kaisuu numeric DEFAULT 14, youname text DEFAULT '朝食後',
    start_datetime timestamp DEFAULT '2026-09-01', end_datetime timestamp DEFAULT '2026-09-14',
    you23_hukuyoutype numeric, you23_kisyou numeric, you23_asa numeric, you23_hiru numeric, you23_yu numeric,
    you23_minmae numeric, you5_hms1 text, you5_hms2 text, you5_hms3 text, you5_hms4 text, you5_hms5 text,
    you5_hms6 text) ON COMMIT DROP;
CREATE TEMP TABLE tbl_order_data (
    kikan_cd text DEFAULT 'k', ptid numeric DEFAULT 1001, sinsatuymd date DEFAULT '2026-09-01',
    sinsatuid numeric DEFAULT 1, orderid numeric, orderkbn numeric DEFAULT 8, bunpou text DEFAULT '1',
    lno numeric DEFAULT 1, odcode text DEFAULT 'oral', odname text, suryo numeric DEFAULT 1,
    suryo_unit text DEFAULT '錠', kaisuu numeric DEFAULT 0) ON COMMIT DROP;
CREATE TEMP TABLE tbl_yakuzai_wk (
    kikan_cd text DEFAULT 'k', ptid numeric DEFAULT 1001, sinsatuymd date DEFAULT '2026-09-01',
    sinsatuid numeric DEFAULT 1, orderid numeric, orderkbn numeric DEFAULT 8, bunpou text DEFAULT '1',
    teiki_rinji numeric) ON COMMIT DROP;
CREATE TEMP TABLE v_yaku_m (rece_cd text, yaku_kijun text, zaikei_kbn numeric) ON COMMIT DROP;
INSERT INTO v_yaku_m VALUES ('oral', '2171', 1), ('eye', '1319', 6), ('other', '2649', 6);
"""


def _insert(cur, table, values):
    columns = ", ".join(values)
    cur.execute(f"INSERT INTO {table} ({columns}) VALUES ({', '.join(['%s'] * len(values))})", list(values.values()))


def _order(cur, orderid, name, *, head=None, rp=None, data=None):
    _insert(cur, "tbl_order_head", {"orderid": orderid, **(head or {})})
    _insert(cur, "tbl_order_rp", {"orderid": orderid, **(rp or {})})
    _insert(cur, "tbl_order_data", {"orderid": orderid, "odname": name, **(data or {})})


def _read(setup, since_date=D(1, 1)):
    with db.app_cursor() as cur:
        cur.execute(_TABLES)
        setup(cur)
        return db.run_sql(cur, "patient_prescriptions.sql", ptid=PTID, since_date=since_date)


def test_drugs_in_one_order_keep_their_own_usage():
    def setup(cur):
        _order(cur, 1, "架空薬A")
        _insert(cur, "tbl_order_rp", {"orderid": 1, "bunpou": "2", "youname": "夕食後"})
        _insert(cur, "tbl_order_data", {"orderid": 1, "bunpou": "2", "odname": "架空薬B"})

    assert [(r["drug_name"], r["usage_text"]) for r in _read(setup)] == [("架空薬A", "朝食後"), ("架空薬B", "夕食後")]


def test_cancelled_prescriptions_and_other_orders_are_not_read():
    def setup(cur):
        _order(cur, 1, "架空薬A")
        _order(cur, 2, "架空取消薬", head={"ordered": "2"})
        _order(cur, 3, "架空注文", head={"orderkbn": 1, "sinsatuymd": "2026-09-09"},
               rp={"orderkbn": 1, "sinsatuymd": "2026-09-09"}, data={"orderkbn": 1, "sinsatuymd": "2026-09-09"})

    assert [r["drug_name"] for r in _read(setup)] == ["架空薬A"]


def test_prescriptions_without_a_decided_date_are_not_read():
    undecided = {"start_datetime": "4000-01-01", "end_datetime": "4000-01-01"}

    def setup(cur):
        _order(cur, 1, "架空内服薬", rp=undecided)
        _order(cur, 2, "架空頓服薬", rp={**undecided, "stdkbn": "3"})
        _order(cur, 3, "架空点眼薬", rp={**undecided, "stdkbn": "2"}, data={"odcode": "eye"})

    assert _read(setup) == []


@pytest.mark.parametrize("amount, timings, expected", [
    (4, (1, 2, 1), "朝食後 1、昼食後 2、夕食後 1"),
    (3, (1, 0, 2), "朝食後 1、夕食後 2"),
    (6, (1, 0, 2), "朝食後 2、夕食後 4"),
])
def test_free_split_usage_shows_the_amount_at_each_time(amount, timings, expected):
    def setup(cur):
        asa, hiru, yu = timings
        _order(cur, 1, "架空薬A", data={"suryo": amount}, rp={
            "youname": "任意１回量分配用法", "you23_hukuyoutype": 3,
            "you23_asa": asa, "you23_hiru": hiru, "you23_yu": yu,
        })

    [row] = _read(setup)

    assert row["usage_text"] == f"1日{sum(1 for v in timings if v)}回 食後"
    assert row["dose_breakdown"] == expected


def test_category_is_as_needed_temporary_or_regular():
    def setup(cur):
        _order(cur, 1, "架空頓服", rp={"stdkbn": "3"})
        _order(cur, 2, "架空臨時")
        _insert(cur, "tbl_yakuzai_wk", {"orderid": 2, "teiki_rinji": 1})
        _order(cur, 3, "架空定期")
        _insert(cur, "tbl_yakuzai_wk", {"orderid": 3, "teiki_rinji": 0})
        _order(cur, 4, "架空記録なし")

    assert {r["drug_name"]: r["category"] for r in _read(setup)} == {
        "架空頓服": "as_needed", "架空臨時": "temporary", "架空定期": "regular", "架空記録なし": "regular",
    }


def test_total_amount_prescription_has_no_end_date_only_when_start_and_end_are_the_same_day():
    def setup(cur):
        _order(cur, 1, "架空外用A", rp={"stdkbn": "2", "end_datetime": "2026-09-01"})
        _order(cur, 2, "架空外用B", rp={"stdkbn": "2", "end_datetime": "2026-09-03"})

    assert {r["drug_name"]: r["end_date"] for r in _read(setup)} == {"架空外用A": None, "架空外用B": D(9, 3)}


def test_amounts_lose_trailing_zeros_only_after_the_decimal_point():
    def setup(cur):
        _order(cur, 1, "架空薬A", data={"suryo": "10.000"})
        _order(cur, 2, "架空薬B", data={"suryo": "0.500"})

    assert {r["drug_name"]: r["amount_text"] for r in _read(setup)} == {"架空薬A": "10", "架空薬B": "0.5"}


def test_amounts_are_read_correctly_when_the_imedic_server_treats_backslashes_as_escapes(monkeypatch):
    app_db = config.app_db()
    with db.app_cursor() as cur:
        cur.execute(f'ALTER DATABASE "{app_db.name}" SET standard_conforming_strings = off')
    try:
        # i-MEDIC の接続方法で、設定が off のテスト用 DB につなぐ
        monkeypatch.setattr(config, "imedic_db", lambda: app_db)
        with db.imedic_cursor() as cur:
            cur.connection.set_session(readonly=False, autocommit=False)   # 一時テーブルを作るため
            try:
                cur.execute(_TABLES)
                for orderid, amount in enumerate(("7.500", "1.250", "10"), start=1):
                    _order(cur, orderid, f"架空薬{orderid}", data={"suryo": amount})
                rows = db.run_sql(cur, "patient_prescriptions.sql", ptid=PTID, since_date=D(1, 1))
            finally:
                cur.connection.rollback()
    finally:
        monkeypatch.undo()
        with db.app_cursor() as cur:
            cur.execute(f'ALTER DATABASE "{app_db.name}" RESET standard_conforming_strings')

    assert [r["amount_text"] for r in rows] == ["7.5", "1.25", "10"]


def test_since_date_drops_only_prescriptions_that_ended_before_it():
    def setup(cur):
        _order(cur, 1, "架空前日終了", rp={"end_datetime": "2026-09-09"})
        _order(cur, 2, "架空当日終了", rp={"end_datetime": "2026-09-10"})
        _order(cur, 3, "架空日付なし", rp={"start_datetime": None, "end_datetime": None})

    assert {r["drug_name"] for r in _read(setup, since_date=D(9, 10))} == {"架空当日終了", "架空日付なし"}


def test_brought_in_and_eye_drops_are_identified():
    def setup(cur):
        _order(cur, 1, "架空持参薬", head={"shoho_kbn": 6})
        _order(cur, 2, "架空点眼薬", data={"odcode": "eye"})
        _order(cur, 3, "架空外用薬", data={"odcode": "other"})

    assert {r["drug_name"]: (r["is_brought_in"], r["is_eye_drops"]) for r in _read(setup)} == {
        "架空持参薬": (True, False), "架空点眼薬": (False, True), "架空外用薬": (False, False),
    }


# ---- 読み取れない値 ----

def test_unreadable_values_are_reported_with_the_raw_value(monkeypatch, caplog):
    base = dict(
        ptid=1001, category="regular", amount_text="1", amount_unit="錠", amount_kind="daily", use_count=None,
        usage_text="朝食後", dose_breakdown=None, sinsatuymd=D(9, 1), start_date=D(9, 1), end_date=D(9, 14),
        start_raw="2026-09-01 00:00:00", end_raw="2026-09-14 00:00:00", stdkbn_raw="1", meal_raw=None,
        days_supplied=14, is_brought_in=False, is_eye_drops=False, is_oral=True,
    )
    rows = [
        {**base, "drug_name": "架空開始日なし", "start_date": None, "start_raw": None},
        {**base, "drug_name": "架空食事不明", "meal_raw": "5"},
        {**base, "drug_name": "架空正常"},
    ]
    monkeypatch.setattr(db, "imedic_query", lambda *_args, **_kwargs: rows)

    with caplog.at_level(logging.WARNING):
        prescriptions, unreadable = importer.fetch_prescriptions(PTID, D(9, 1))

    assert [p.drug_name for p in prescriptions] == ["架空食事不明", "架空正常"]
    assert [u.drug_name for u in unreadable] == ["架空開始日なし", "架空食事不明"]
    assert "None" in unreadable[0].message and "'5'" in unreadable[1].message
    logged = [record.getMessage() for record in caplog.records]
    for key, raw in (("prescriptions.start_date", "None"), ("prescriptions.meal_relation", "'5'")):
        assert any(key in message and raw in message for message in logged)


# ---- 表の規則 ----

def _table(prescriptions, page=0):
    timeline = prescription_timeline.build(prescriptions, TODAY, page)
    first = timeline.days[0].date
    rows = {}
    for row in timeline.rows:
        marks = {timeline.days[i].date: mark for i, mark in enumerate(row.marks) if mark}
        rows.setdefault(row.prescription.drug_name, []).append((marks, row.start_date_before_table))
    return first, rows


def _marks(start, end):
    days = [start + dt.timedelta(days=n) for n in range((end - start).days + 1)]
    return {d: "start" if d == start else "end" if d == end else "continuing" for d in days}


def test_left_edge_is_the_oldest_current_start_and_each_drug_has_its_own_marks():
    first, rows = _table([rx("架空薬A", D(9, 1), D(9, 14)), rx("架空薬B", D(9, 5), D(9, 18))])

    assert first == D(9, 1)
    assert rows["架空薬A"] == [(_marks(D(9, 1), D(9, 14)), None)]
    assert rows["架空薬B"] == [(_marks(D(9, 5), D(9, 18)), None)]


def test_current_and_next_prescriptions_of_the_same_drug_are_separate_rows():
    _, rows = _table([
        rx("架空薬A", D(9, 1), D(9, 14)), rx("架空薬A", D(9, 15), D(9, 28)),
        rx("架空追加薬", D(9, 15), D(9, 28)), rx("架空終了薬", D(9, 1), D(9, 14)),
    ])

    assert [marks for marks, _ in rows["架空薬A"]] == [_marks(D(9, 1), D(9, 14)), _marks(D(9, 15), D(9, 28))]
    assert rows["架空追加薬"][0][0] == _marks(D(9, 15), D(9, 28))
    assert rows["架空終了薬"][0][0] == _marks(D(9, 1), D(9, 14))


def test_brought_in_and_long_prescriptions_are_continuing_and_do_not_move_the_left_edge():
    first, rows = _table([
        rx("架空持参薬", D(8, 1), D(9, 30), is_brought_in=True),
        rx("架空長期薬", D(8, 20), D(9, 16), days_supplied=28),
        rx("架空定期薬", D(9, 5), D(9, 18)),
    ])

    assert first == D(9, 5)
    for name in ("架空持参薬", "架空長期薬"):
        assert list(rows[name][0][0].values()) == ["continuing"] * 28


def test_long_prescription_not_yet_started_shows_its_start():
    _, rows = _table([rx("架空長期薬", D(9, 15), D(10, 12), days_supplied=28)])

    assert rows["架空長期薬"][0][0][D(9, 15)] == "start"
    assert min(rows["架空長期薬"][0][0]) == D(9, 15)


def test_fourteen_day_supply_spanning_fifteen_calendar_days_keeps_its_start_and_end():
    first, rows = _table([rx("架空薬A", D(8, 27), D(9, 10))])

    assert first == D(8, 27)
    assert rows["架空薬A"][0][0][D(9, 10)] == "end"


def test_weekly_prescription_longer_than_the_period_is_continuing_and_today_stays_visible():
    first, rows = _table([rx("架空週1回薬", D(7, 1), D(9, 20), days_supplied=12)])

    assert first == TODAY
    assert list(rows["架空週1回薬"][0][0].values()) == ["continuing"] * 28


def test_open_ended_drugs_stay_for_their_days_and_show_the_start_date_when_it_is_left_of_the_table():
    ago = lambda days: TODAY - dt.timedelta(days=days)
    _, rows = _table([
        rx("架空頓服13", ago(13), None, category="as_needed"),
        rx("架空頓服14", ago(14), None, category="as_needed"),
        rx("架空点眼27", ago(27), None, is_eye_drops=True),
        rx("架空点眼28", ago(28), None, is_eye_drops=True),
    ])

    assert rows == {"架空頓服13": [({}, ago(13))], "架空点眼27": [({}, ago(27))]}


def test_open_ended_drug_inside_the_table_is_marked_only_on_its_date():
    _, rows = _table([rx("架空薬A", D(9, 1), D(9, 14)), rx("架空頓服", D(9, 3), None, category="as_needed")])

    assert rows["架空頓服"] == [({D(9, 3): "start"}, None)]


def test_prescription_after_the_period_appears_on_the_next_page():
    items = [rx("架空薬A", D(9, 10), D(9, 23)), rx("架空末日", D(10, 7), D(10, 20)),
             rx("架空翌日", D(10, 8), D(10, 21))]

    _, rows = _table(items)
    assert "架空末日" in rows and "架空翌日" not in rows
    _, next_rows = _table(items, page=1)
    assert next_rows["架空翌日"][0][0][D(10, 8)] == "start"


def test_left_edge_is_today_without_current_drugs():
    first, _ = _table([rx("架空次回薬", D(9, 15), D(9, 28))])

    assert first == TODAY


# ---- 画面 ----

@pytest.fixture
def screen(monkeypatch):
    state = {"prescriptions": [rx("架空薬A", D(9, 1), D(9, 14))], "unreadable": []}

    def fetch_basic(ptid, **_kwargs):
        if ptid != PTID:
            raise LookupError("利用者が見つかりません。")
        return {"ptid": PTID, "resident_number": "1001", "name": "架空 1"}

    monkeypatch.setattr(main, "japan_today", lambda: TODAY)
    monkeypatch.setattr(importer, "fetch_basic", fetch_basic)
    monkeypatch.setattr(importer, "fetch_prescriptions",
                        lambda ptid, since_date: (state["prescriptions"], state["unreadable"]))
    return state


@pytest.fixture
def client():
    return TestClient(main.app)


def _soup(response):
    return BeautifulSoup(response.text, "html.parser")


def test_fragment_shows_28_days_with_today_marked_and_the_drug_amount_and_usage(client, screen):
    soup = _soup(client.get(f"/tools/prescriptions/{PTID}"))

    headers = soup.select("table thead th")[2:]
    assert len(headers) == 28
    assert [h.select_one(".prescriptions__date").get_text() for h in headers if h.get("aria-current")] == ["9/10"]
    drug = soup.select_one("tbody td:nth-of-type(2)").get_text()
    assert "架空薬A" in drug and "1日1回 朝食後" in drug
    assert soup.select_one("tbody [data-ui='with_unit']").get_text() == "1錠"


def test_fragment_without_drugs_has_no_table(client, screen):
    screen["prescriptions"] = []

    response = client.get(f"/tools/prescriptions/{PTID}")

    assert response.status_code == 200
    assert _soup(response).select_one("table") is None


def test_unreadable_imedic_is_an_error_not_an_empty_table(client, screen, monkeypatch):
    def unreachable(ptid, since_date):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_prescriptions", unreachable)

    response = client.get(f"/tools/prescriptions/{PTID}")

    assert response.status_code == 503
    assert _soup(response).select_one("table") is None
    assert client.get("/tools/prescriptions/9999").status_code == 404


def test_unreadable_drug_is_named_with_the_raw_value_beside_the_others(client, screen):
    screen["unreadable"] = [UnreadablePrescription("架空不明薬", "受け取った値: 'xyz'")]

    soup = _soup(client.get(f"/tools/prescriptions/{PTID}"))

    text = soup.get_text()
    assert "架空不明薬" in text and "'xyz'" in text
    assert "架空薬A" in soup.select_one("table").get_text()


def test_base_date_is_announced_only_when_given_and_bad_parameters_are_rejected(client, screen):
    url = f"/tools/prescriptions/{PTID}"

    given = _soup(client.get(url, params={"as_of": "2026-09-01"}))
    assert [e["datetime"] for e in given.select("time")] == ["2026-09-01"]
    assert _soup(client.get(url)).select("time") == []
    assert client.get(url, params={"as_of": "abc"}).status_code == 422
    assert client.get(url, params={"page": -1}).status_code == 422


def test_home_item_opens_the_picker_and_the_resident_page_opens_that_resident(client, monkeypatch):
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [])
    monkeypatch.setattr(importer, "fetch_basic", lambda ptid, **_kwargs: {"ptid": ptid, "name": "架空 1"})
    item = next(i for i in home_items.home_items() if i.key == "tool:prescriptions")

    assert _soup(client.get(item.href)).select_one("[data-resident-choice]") is not None
    resident = _soup(client.get(f"/residents/{PTID}"))
    assert resident.select_one(f"[data-prescriptions-open='{PTID}']") is not None
    assert resident.select_one("#prescriptions-dialog") is not None


# ---- 印刷 ----

def _dates(soup):
    return [e.get_text() for e in soup.select("table thead .prescriptions__date")]


def test_print_link_opens_the_same_period_and_base_date(client, screen):
    screen["prescriptions"] = [
        rx("架空前期薬", D(9, 1), D(9, 14)), rx("架空後期薬", D(10, 1), D(10, 14)),
    ]
    fragment = _soup(client.get(f"/tools/prescriptions/{PTID}", params={"page": 1, "as_of": "2026-09-01"}))
    [link] = fragment.select("a[href^='/tools/prescriptions/print']")

    response = client.get(link["href"])

    assert response.status_code == 200
    printed = _soup(response)
    assert len(_dates(printed)) == 28 and _dates(printed) == _dates(fragment)
    table = printed.select_one("table").get_text()
    assert "架空後期薬" in table and "架空前期薬" not in table
    text = printed.select_one("main").get_text()
    assert "架空 1" in text and "1001" in text
    assert [e["datetime"] for e in printed.select("main time")] == ["2026-09-01"]
    period = printed.select_one("main .page-title small").get_text()
    assert [int(n) for n in re.findall(r"\d+", period)] == [2026, 9, 29, 2026, 10, 26]


def test_print_page_tells_failure_from_no_drugs(client, screen, monkeypatch):
    url = "/tools/prescriptions/print"
    screen["prescriptions"] = []
    empty = client.get(url, params={"ptid": PTID})
    assert empty.status_code == 200
    assert _soup(empty).select_one("table") is None
    assert _soup(empty).select_one("main .notice--info") is not None
    assert client.get(url, params={"ptid": 9999}).status_code == 404

    def unreachable(ptid, since_date):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_prescriptions", unreachable)
    failed = client.get(url, params={"ptid": PTID})

    assert failed.status_code == 503
    soup = _soup(failed)
    assert soup.select_one("table") is None
    assert soup.select_one("main button") is None
    assert soup.select_one("main .notice--info") is None


def test_print_page_includes_the_unreadable_drug(client, screen):
    screen["unreadable"] = [UnreadablePrescription("架空不明薬", "受け取った値: 'xyz'")]

    soup = _soup(client.get("/tools/prescriptions/print", params={"ptid": PTID}))

    for hidden in soup.select(".no-print"):
        hidden.decompose()
    text = soup.select_one("main").get_text()
    assert "架空不明薬" in text and "'xyz'" in text
    assert "架空薬A" in soup.select_one("table").get_text()


# ---- フェイスシート ----

def test_facesheet_lists_the_same_current_oral_drugs_as_the_table():
    assert config.imedic_db().name == "imedic_dev"
    as_of = dt.date(2026, 9, 1)
    prescriptions, _ = importer.fetch_prescriptions(None, as_of)
    expected: dict[int, list[str]] = {}
    for p in prescriptions:
        if p.is_oral and p.end_date is not None and p.start_date <= as_of <= p.end_date:
            breakdown = f"（{p.dose_breakdown}）" if p.dose_breakdown else ""
            expected.setdefault(p.ptid, []).append(
                f"{p.drug_name} {p.amount_text or ''}{p.amount_unit or ''} ({p.usage_text or '用法指示'}{breakdown})")
    assert expected, "比較する利用者がいません"

    for ptid in sorted(expected)[:10]:
        [sheet] = db.imedic_query("facesheet_complete.sql", ptid=ptid, as_of_date=as_of)
        assert sorted(sheet["prescription_summary"].split(" / ")) == sorted(expected[ptid])
