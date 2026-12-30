"""体重推移表（一覧）。最新の体重・前回・身長が i-MEDIC の記録と一致すること、計算、画面、読めないときの表示を確かめる。"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
from decimal import Decimal
from pathlib import Path

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import config, db, importer, main, weight_list

ROOT = Path(__file__).resolve().parent.parent

WEIGHT_RANGE = (20, 150)
HEIGHT_RANGE = (100, 200)
NUMERIC = re.compile(r"^[0-9]+(\.[0-9]+)?$")
BEFORE_ANY_RECORD = dt.date(1900, 1, 1)
TODAY = dt.date(2026, 9, 10)


def _in_range(text, low, high) -> bool:
    return bool(NUMERIC.match(text or "")) and low <= Decimal(text) <= high


def _record_key(row) -> tuple:
    """測定日の新しい順、同じ日は測定時刻（無いものは後ろ）、seq の大きい順で並べるための鍵。"""
    time = row["jissitime"]
    return (row["jissiymd"] or dt.date.min, time is not None, time or dt.time.min, row["seq"] or 0)


def test_weight_list_matches_raw_records_in_imedic_dev():
    """取り込み関数の結果を、同じSQLではなく生の行からPythonで求めた期待値と比べる。

    確かめる規則: 削除済み（del_flg=1）を除く、数値で範囲内の体重のうち測定日の新しい方が最新、2番目が前回。
    身長は、栄養アセスメントより新しいバイタル入力があればそれ、無ければ栄養アセスメントの範囲内の値。
    栄養アセスメントの体重は使わない。
    開発用DBでは、同日に2件ある人と、最新行が数値でない・範囲外の人が含まれる（件数は時点で変わる）。
    """
    assert config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:  # noqa: TID251 — 期待値を生の行から作るため、取り込み関数を通さずに読む
        cur.execute(
            "SELECT ptid, result, jissiymd, jissitime, seq, del_flg, kensaid "
            "FROM tbl_result WHERE kensaid::text IN ('900000007', '900000008')"
        )
        results = cur.fetchall()
        cur.execute("SELECT kikan_cd FROM tbl_kikan_m")
        kikan = {row["kikan_cd"] for row in cur.fetchall()}
        cur.execute(
            "SELECT b.ptid, b.height, b.jishi_date, b.cre_date, b.rireki_id, b.kikan_cd "
            "FROM etbl3_eiyo_ass_d b WHERE b.height > 0"
        )
        assessed_rows = [row for row in cur.fetchall() if row["kikan_cd"] in kikan]

    weights_by_ptid: dict[int, list] = {}
    vitals_by_ptid: dict[int, list] = {}
    for row in results:
        ptid = int(row["ptid"])
        if row["del_flg"] == 1:
            continue
        if row["kensaid"] == "900000008":
            if _in_range(row["result"], *WEIGHT_RANGE):
                weights_by_ptid.setdefault(ptid, []).append(row)
        elif _in_range(row["result"], *HEIGHT_RANGE):
            vitals_by_ptid.setdefault(ptid, []).append(row)

    assessed_by_ptid: dict[int, dict] = {}
    for row in assessed_rows:
        ptid = int(row["ptid"])
        key = (row["jishi_date"] or dt.date.min, row["cre_date"] or dt.date.min, row["rireki_id"] or 0)
        current = assessed_by_ptid.get(ptid)
        if current is None or key > current["key"]:
            assessed_by_ptid[ptid] = {"key": key, "height": row["height"], "date": row["jishi_date"]}

    expected: dict[int, dict] = {}
    for ptid in set(weights_by_ptid) | set(vitals_by_ptid) | set(assessed_by_ptid):
        weights = sorted(weights_by_ptid.get(ptid, []), key=_record_key, reverse=True)
        assessed = assessed_by_ptid.get(ptid)
        threshold = (assessed or {}).get("date") or BEFORE_ANY_RECORD
        vitals = sorted(vitals_by_ptid.get(ptid, []), key=_record_key, reverse=True)
        newer_vitals = [row for row in vitals if row["jissiymd"] > threshold]
        height_date = None
        if newer_vitals:
            height = Decimal(newer_vitals[0]["result"])
            height_date = newer_vitals[0]["jissiymd"].isoformat()
        elif assessed and _in_range(str(assessed["height"]), *HEIGHT_RANGE):
            height = assessed["height"]
            height_date = assessed["date"].isoformat() if assessed["date"] else None
        else:
            height = None
        expected[ptid] = {
            "weight": Decimal(weights[0]["result"]) if weights else None,
            "weight_date": weights[0]["jissiymd"].isoformat() if weights else None,
            "previous_weight": Decimal(weights[1]["result"]) if len(weights) > 1 else None,
            "height": height,
            "height_date": height_date,
        }

    actual = importer.fetch_body_measurements(list(expected))
    assert set(actual) == set(expected)
    for ptid, want in expected.items():
        got = actual[ptid]
        assert got["weight"] == want["weight"], ptid
        assert got["weight_date"] == want["weight_date"], ptid
        assert got["previous_weight"] == want["previous_weight"], ptid
        assert got["height"] == want["height"], ptid
        assert got["height_date"] == want["height_date"], ptid


def test_fetch_body_measurements_skips_the_database_when_no_resident():
    assert importer.fetch_body_measurements([]) == {}


def _person(ptid, *, in_residence=True, ward="2Fフロア", room="201", bed="1"):
    return {
        "ptid": ptid, "resident_number": str(1000 + ptid), "name": f"架空 {ptid}", "kana": f"カクウ {ptid}",
        "sex": "女", "in_residence": in_residence, "ward_name": ward, "room": room, "bed": bed,
    }


def test_build_rows_computes_difference_bmi_and_change_marks():
    people = [_person(1), _person(2, room="202"), _person(3), _person(4, in_residence=False)]
    measurements = {
        1: {"weight": Decimal("50.0"), "weight_date": "2026-09-03", "previous_weight": Decimal("49.0"), "height": Decimal("160")},
        2: {"weight": Decimal("50.0"), "weight_date": "2026-09-03", "previous_weight": Decimal("51.0"), "height": None},
        3: {"weight": Decimal("50.4"), "weight_date": "2026-09-01", "previous_weight": Decimal("49.5"), "height": Decimal("150")},
    }
    rows = {row["ptid"]: row for row in weight_list.build_rows(people, measurements, today=TODAY)}

    assert set(rows) == {1, 2, 3, 4}, "退所した人も行に出る（体重は空）"
    assert rows[4]["in_residence"] is False and rows[4]["weight"] == "" and rows[4]["diff"] == ""
    assert rows[1]["weight"] == "50.0" and rows[1]["diff"] == "+1.0" and rows[1]["change"] == "rise"
    assert rows[1]["bmi"] == "19.53"
    assert rows[2]["diff"] == "-1.0" and rows[2]["change"] == "fall"
    assert rows[2]["bmi"] == "", "身長が無いと BMI は空"
    assert rows[3]["diff"] == "+0.9" and rows[3]["change"] == "rise", "1kg未満の差も、増加と減少を区別する"
    assert rows[3]["bmi"] == "22.40"


def test_build_rows_puts_residents_first_and_leaves_discharged_measurements_empty():
    people = [
        _person(7, in_residence=False, ward=None, room=None, bed=None),
        _person(8),
        _person(9, in_residence=False, ward=None, room=None, bed=None),
        _person(10),
    ]
    people[0]["discharge_date"] = "2026-05-01"
    people[2]["discharge_date"] = "2026-04-01"
    measurements = {
        8: {"weight": Decimal("50.0"), "weight_date": "2026-09-01", "previous_weight": Decimal("50.0"), "height": None},
        10: {"weight": Decimal("40.0"), "weight_date": "2026-09-01", "previous_weight": Decimal("42.0"), "height": None},
    }
    rows = weight_list.build_rows(people, measurements, today=TODAY)
    assert [r["ptid"] for r in rows] == [10, 8, 7, 9], "在所中が先（差の大きい順）、退所した人が後（受け取った順）"
    assert rows[1]["change"] == "", "差が0の場合は、増加にも減少にも含めない"
    gone = next(r for r in rows if r["ptid"] == 7)
    assert gone["discharge_date"] == "2026-05-01" and gone["weight"] == "" and gone["weight_date"] == ""
    assert gone["diff"] == "" and gone["bmi"] == "" and gone["stale"] is False


def test_build_rows_leaves_empty_cells_without_measurements_and_single_record():
    rows = weight_list.build_rows([_person(5)], {5: {"weight": Decimal("45.25"), "weight_date": "2026-08-01",
                                                      "previous_weight": None, "height": None}}, today=TODAY)
    assert rows[0]["weight"] == "45.3"
    assert rows[0]["diff"] == "" and rows[0]["change"] == ""
    assert rows[0]["bmi"] == ""

    no_id = weight_list.build_rows([{**_person(6), "resident_number": None}], {}, today=TODAY)[0]
    assert no_id["resident_number"] == "", "利用者IDが得られない人は、IDの欄を空にする"

    empty = weight_list.build_rows([_person(6)], {}, today=TODAY)[0]
    assert empty["weight"] == "" and empty["weight_date"] == "" and empty["diff"] == "" and empty["bmi"] == ""


def test_build_rows_sorts_by_size_of_change_with_blanks_last():
    people = [_person(i) for i in range(1, 7)]
    measurements = {
        1: {"weight": Decimal("50.0"), "weight_date": "2026-09-01", "previous_weight": Decimal("50.4"), "height": None},
        2: {"weight": Decimal("50.0"), "weight_date": "2026-09-01", "previous_weight": None, "height": None},
        3: {"weight": Decimal("50.0"), "weight_date": "2026-09-01", "previous_weight": Decimal("48.2"), "height": None},
        4: {"weight": Decimal("50.0"), "weight_date": "2026-09-01", "previous_weight": Decimal("52.3"), "height": None},
        5: {"weight": Decimal("50.4"), "weight_date": "2026-09-01", "previous_weight": Decimal("50.0"), "height": None},
    }
    rows = weight_list.build_rows(people, measurements, today=TODAY)
    assert [r["ptid"] for r in rows] == [4, 3, 1, 5, 2, 6], "差の大きさの大きい順。同じ大きさは受け取った順、差が出せない人は最後"
    by_ptid = {r["ptid"]: r for r in rows}
    assert by_ptid[4]["diff"] == "-2.3" and by_ptid[4]["diff_size"] == "2.3", "表示は符号付き、並べ替えの値は絶対値"
    assert by_ptid[3]["diff"] == "+1.8"
    assert by_ptid[2]["diff_size"] == "" and by_ptid[6]["diff_size"] == ""


@pytest.mark.parametrize(("today", "measured_on", "expected"), [
    (dt.date(2026, 3, 31), "2026-02-28", True),    # 1か月前の末日（同じ日が無い月）
    (dt.date(2026, 3, 31), "2026-03-01", False),   # 1か月前より後
    (dt.date(2028, 3, 31), "2028-02-29", True),    # うるう年の2月末
    (dt.date(2026, 1, 15), "2025-12-15", True),    # 年をまたぐ、1か月前の同じ日ちょうど
    (dt.date(2026, 1, 15), "2025-12-16", False),
    (dt.date(2026, 9, 10), "2026-08-10", True),
    (dt.date(2026, 9, 10), "2026-08-11", False),
    (dt.date(2026, 9, 10), None, False),           # 測定日が無い
])
def test_stale_label_is_on_from_one_month_before_the_same_day(today, measured_on, expected):
    measurement = {"weight": Decimal("50"), "weight_date": measured_on, "previous_weight": None, "height": None}
    row = weight_list.build_rows([_person(1)], {1: measurement}, today=today)[0]
    assert row["stale"] is expected


@pytest.fixture()
def fake_readings(monkeypatch):
    people = [_person(1, ward="2Fフロア"), _person(2, ward="3Fフロア"),
              {**_person(3, in_residence=False, ward="2Fフロア"), "discharge_date": "2026-05-01"}]
    # 退所した人（3）にも測定値を用意する。一覧が退所した人の体重を読んでいれば、ここから値が出て失敗する。
    measurements = {
        1: {"weight": Decimal("50.0"), "weight_date": "2026-09-03", "previous_weight": Decimal("49.0"), "height": Decimal("160")},
        2: {"weight": Decimal("45.25"), "weight_date": "2026-08-17", "previous_weight": None, "height": None},
        3: {"weight": Decimal("52.0"), "weight_date": "2026-04-01", "previous_weight": Decimal("53.0"), "height": Decimal("160")},
    }
    requested: list[list[int]] = []

    def read_measurements(ptids):
        requested.append(sorted(ptids))
        return {k: dict(v) for k, v in measurements.items() if k in ptids}

    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [dict(p) for p in people])
    monkeypatch.setattr(importer, "fetch_body_measurements", read_measurements)
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    return people, measurements, requested


def test_weight_list_page_shows_latest_values_for_the_chosen_floor(fake_readings):
    _, _, requested = fake_readings
    with TestClient(main.app) as client:
        response = client.get("/weights/", params={"ward": "2Fフロア"})
        assert response.status_code == 200
        page = BeautifulSoup(response.text, "html.parser")

        assert requested == [[1, 2]], "体重は在所中の人の分だけ読む（退所した人の体重は一覧では読まない）"

        rows = {row["data-id"]: row for row in page.select("#weight-list tbody tr")}
        assert set(rows) == {"1001", "1002", "1003"}, "在所中の方と、打って探すための退所した方が並ぶ"
        assert rows["1001"].get("hidden") is None, "選んだフロアの方は表示される"
        assert rows["1002"].get("hidden") is not None, "別のフロアの方は隠れる"
        assert rows["1003"].get("hidden") is not None, "退所した方は、打つまで最初は隠れる"
        assert rows["1003"].get("data-in") == "0" and rows["1003"].get("data-row-link") == "/weights/3"
        for name in ("weight", "diff", "weight-date", "bmi"):
            assert rows["1003"].select_one(f'[data-field="{name}"]').get_text(strip=True) == "", f"退所した人の{name}は空"
        assert rows["1001"].get("data-kana") == "カクウ 1"
        assert rows["1001"].get("data-ward") == "2Fフロア"

        def field(row, name):
            return row.select_one(f'[data-field="{name}"]')

        assert field(rows["1001"], "id").get_text() == "1001", "利用者IDは、その人の行に出る"
        assert field(rows["1001"], "weight").get_text() == "50.0"
        assert field(rows["1001"], "diff").get_text() == "+1.0"
        assert field(rows["1001"], "bmi").get_text() == "19.53"
        # 日付は書式に依らず、年・月・日の数字が入力した日付と一致することを確かめる
        date_text = field(rows["1001"], "weight-date").find(string=True)   # 札（1か月以上前）の文字を除いた日付の文字
        assert [int(n) for n in re.findall(r"\d+", date_text)] == [2026, 9, 3]
        assert field(rows["1001"], "diff").get("data-weight-change") == "rise"
        assert field(rows["1002"], "diff").get("data-weight-change") is None


def test_weight_list_page_orders_by_change_and_marks_old_measurements(monkeypatch):
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    recent = today.isoformat()
    old = (today - dt.timedelta(days=62)).isoformat()
    people = [_person(1, ward="2Fフロア", room="201"), _person(2, ward="2Fフロア", room="202"),
              _person(3, ward="2Fフロア", room="203")]
    measurements = {
        1: {"weight": Decimal("50.0"), "weight_date": recent, "previous_weight": Decimal("49.0"), "height": None},
        2: {"weight": Decimal("45.0"), "weight_date": old, "previous_weight": Decimal("47.5"), "height": None},
        3: {"weight": Decimal("40.0"), "weight_date": recent, "previous_weight": None, "height": None},
    }
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [dict(p) for p in people])
    monkeypatch.setattr(importer, "fetch_body_measurements", lambda ptids: {k: dict(v) for k, v in measurements.items()})
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    with TestClient(main.app) as client:
        response = client.get("/weights/", params={"ward": "2Fフロア"})
    page = BeautifulSoup(response.text, "html.parser")
    rows = list(page.select("#weight-list tbody tr"))

    assert [r["data-id"] for r in rows] == ["1002", "1001", "1003"], "差の大きさの大きい順。差が出せない人は最後"
    by_id = {r["data-id"]: r for r in rows}
    diff_2 = by_id["1002"].select_one('[data-field="diff"]')
    assert diff_2.get_text() == "-2.5" and diff_2.get("data-sort-value") == "2.5", "並べ替えの値は差の絶対値"
    assert by_id["1003"].select_one('[data-field="diff"]').get("data-sort-value") == ""
    assert by_id["1002"].select_one('[data-field="weight-date"] [data-ui="badge"]') is not None, "1か月以上前の測定に札を付ける"
    assert by_id["1001"].select_one('[data-field="weight-date"] [data-ui="badge"]') is None, "最近の測定には札を付けない"


def test_weight_list_page_says_when_i_medic_cannot_be_read(monkeypatch):
    def unreachable(*_args, **_kwargs):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [_person(1)])
    monkeypatch.setattr(importer, "fetch_body_measurements", unreachable)
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    with TestClient(main.app) as client:
        response = client.get("/weights/")
    assert response.status_code == 503
    page = BeautifulSoup(response.text, "html.parser")
    assert page.select_one("#weight-list") is None, "空の一覧を出さない"
    assert page.select_one('[data-ui="notice"]') is not None, "読めなかったことを、お知らせの部品で示す"


def _raw_weight_rows(ptid: int) -> list[dict]:
    """期待値の材料。取り込み関数を通さず、生の行を読む（同じSQLでは作らない）。"""
    with db.imedic_cursor() as cur:  # noqa: TID251 — 期待値を生の行から作るため、取り込み関数を通さずに読む
        cur.execute(
            "SELECT result, jissiymd, jissitime, seq, del_flg FROM tbl_result "
            "WHERE ptid = %s AND kensaid::text = '900000008'",
            (ptid,),
        )
        return list(cur.fetchall())


def _expected_history(ptid: int) -> list[tuple[str, Decimal]]:
    """削除済み・数値でない・範囲外を除き、測定日・測定時刻（無いものは先頭）・seq の古い順に並べる。"""
    rows = []
    for row in _raw_weight_rows(ptid):
        if row["del_flg"] == 1 or row["jissiymd"] is None or not _in_range(row["result"], *WEIGHT_RANGE):
            continue
        time = row["jissitime"]
        rows.append(((row["jissiymd"], time is not None, time or dt.time.min, row["seq"]), row))
    rows.sort(key=lambda pair: pair[0])
    return [(row["jissiymd"].isoformat(), Decimal(row["result"])) for _, row in rows]


def test_weight_history_matches_raw_records_in_imedic_dev():
    """取り込み関数の全記録を、生の行から作った期待値と比べる（削除・範囲外・測定日の無い行を除く）。"""
    assert config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:  # noqa: TID251
        cur.execute(
            "SELECT ptid, COUNT(*) AS n FROM tbl_result WHERE kensaid::text = '900000008' "
            "GROUP BY ptid ORDER BY n DESC LIMIT 1"
        )
        busiest = int(cur.fetchone()["ptid"])
    expected = _expected_history(busiest)
    actual = importer.fetch_weight_history(busiest)
    assert [(r["date"], r["weight"]) for r in actual] == expected, busiest
    assert importer.fetch_weight_history(-1) == [], "記録の無い人は空の並び"


def _history(*rows):
    return [{"date": date, "weight": Decimal(weight)} for date, weight in rows]


PERIOD_HISTORY = _history(
    ("2025-08-31", "48.0"), ("2025-10-01", "49.0"), ("2026-03-31", "49.5"),
    ("2026-04-01", "50.0"), ("2026-06-30", "50.0"), ("2026-07-01", "51.0"),
    ("2026-08-10", "51.0"), ("2026-08-11", "50.0"), ("2026-09-10", "50.0"),
)


def test_card_periods_start_from_the_latest_measurement():
    card = weight_list.build_card(PERIOD_HISTORY, Decimal("160"))
    dates = {p["key"]: sorted(r["date"] for r in p["rows"]) for p in card["periods"]}
    assert dates["1m"] == ["2026-08-11", "2026-09-10"]
    assert dates["3m"] == ["2026-07-01", "2026-08-10", "2026-08-11", "2026-09-10"]
    assert dates["6m"] == ["2026-04-01", "2026-06-30", "2026-07-01", "2026-08-10", "2026-08-11", "2026-09-10"]
    assert dates["1y"][0] == "2025-10-01" and len(dates["1y"]) == 8
    assert len(dates["all"]) == len(PERIOD_HISTORY)


def test_card_oldest_row_of_a_period_takes_the_previous_record_from_before_it():
    card = weight_list.build_card(PERIOD_HISTORY, Decimal("160"))
    first_1m = min(card["periods"][0]["rows"], key=lambda row: row["date"])
    assert first_1m["date"] == "2026-08-11"
    assert first_1m["previous_date"] == "2026-08-10"
    assert first_1m["previous_weight"] == "51.0"
    assert first_1m["diff"] == "-1.0" and first_1m["change"] == "fall"


def test_card_latest_and_bmi_use_the_latest_height_and_ignore_the_period():
    card = weight_list.build_card(PERIOD_HISTORY, Decimal("160"))
    assert card["latest"]["date"] == "2026-09-10"
    assert card["latest"]["weight"] == "50.0"
    assert card["latest"]["previous_weight"] == "50.0"
    assert card["latest"]["bmi"] == "19.53"
    earliest_bmi = min(card["periods"][4]["rows"], key=lambda row: row["date"])["bmi"]
    assert earliest_bmi == "18.75", "全期間の行の BMI も最新の身長で計算する"


def test_card_with_one_record_has_no_previous_and_one_point():
    card = weight_list.build_card(_history(("2026-09-03", "50.0")), None)
    row = card["periods"][0]["rows"][0]
    assert row["previous_date"] == "" and row["previous_weight"] == "" and row["diff"] == ""
    assert row["bmi"] == "", "身長が無いと BMI は空"
    chart = card["periods"][0]["chart"]
    assert len(chart["points"]) == 1
    axis_middle = (chart["axis_left"] + chart["axis_right"]) / 2
    assert chart["points"][0]["x"] == axis_middle, "1点は左右の軸の中点に出る"


def test_card_without_records_has_no_latest_and_no_chart():
    card = weight_list.build_card([], Decimal("160"))
    assert card["latest"] is None
    assert all(p["rows"] == [] and p["chart"] is None for p in card["periods"])


def test_card_vertical_scale_follows_the_last_weight_and_widens_for_outliers():
    simple = weight_list.build_card(_history(("2026-09-03", "55.0")), None)["periods"][0]["chart"]
    assert (simple["top_value"], simple["base_value"], simple["bottom_value"]) == ("60.0", "50.0", "40.0")

    outliers = weight_list.build_card(
        _history(("2026-09-03", "39.9"), ("2026-09-04", "72.0"), ("2026-09-05", "55.0")), None,
    )["periods"][0]["chart"]
    assert (outliers["top_value"], outliers["base_value"], outliers["bottom_value"]) == ("80.0", "50.0", "30.0")
    for point in outliers["points"]:
        assert outliers["axis_top"] <= point["y"] <= outliers["axis_bottom"], "全部の点が軸の上端と下端の間に入る"


def test_card_axis_labels_show_month_or_year_changes_only():
    one_month = weight_list.build_card(PERIOD_HISTORY, Decimal("160"))["periods"][0]["chart"]
    assert [p["label"] for p in one_month["points"]] == ["8/11", "9/10"]

    six_month = weight_list.build_card(PERIOD_HISTORY, Decimal("160"))["periods"][2]["chart"]
    labels = [p["label"] for p in six_month["points"]]
    assert labels[0] == "4月" and labels[1] == "6月" and labels[2] == "7月", "同じ月の2点目は空"
    assert labels[3] == "8月" and labels[4] == "" and labels[5] == "9月"

    all_chart = weight_list.build_card(PERIOD_HISTORY, Decimal("160"))["periods"][4]["chart"]
    labels = [p["label"] for p in all_chart["points"]]
    assert labels[0] == "2025/8" and labels[1] == "" and labels[2] == "2026/3", "年が変わる点に年月を出す"


@pytest.fixture()
def card_readings(monkeypatch):
    people = [_person(1, ward="2Fフロア"), _person(2, ward="3Fフロア"),
              {**_person(3, in_residence=False, ward="2Fフロア"), "discharge_date": "2026-05-01"}]
    readings = {
        1: [{"date": d, "weight": Decimal(w)} for d, w in (("2026-08-10", "51.0"), ("2026-08-11", "50.0"), ("2026-09-10", "50.0"))],
    }
    measurements = {1: {"weight": Decimal("50.0"), "weight_date": "2026-09-10", "previous_weight": Decimal("50.0"),
                        "height": Decimal("160")}}
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [dict(p) for p in people])
    monkeypatch.setattr(importer, "fetch_weight_history", lambda ptid: [dict(r) for r in readings.get(ptid, [])])
    monkeypatch.setattr(importer, "fetch_body_measurements", lambda ptids: {k: dict(v) for k, v in measurements.items() if k in ptids})
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    return readings, measurements


@pytest.mark.parametrize("ptid, today, expected", [
    (1, dt.date(2026, 10, 9), False),
    (1, dt.date(2026, 10, 10), True),
    (3, dt.date(2026, 10, 10), False),   # 退所した人には付けない
])
def test_weight_card_marks_only_the_stale_latest_date(card_readings, monkeypatch, ptid, today, expected):
    readings, _ = card_readings
    readings[3] = readings[1]
    monkeypatch.setattr(main, "japan_today", lambda: today)
    with TestClient(main.app) as client:
        card = BeautifulSoup(client.get(f"/weights/{ptid}").text, "html.parser")

    latest, previous = card.select(".weight-facts__date")
    assert ("1か月以上前" in latest.get_text()) is expected
    assert "1か月以上前" not in previous.get_text()


def test_weight_card_matches_the_list_row_and_shows_selected_period_only(card_readings):
    with TestClient(main.app) as client:
        listing = BeautifulSoup(client.get("/weights/", params={"ward": "2Fフロア"}).text, "html.parser")
        row = next(r for r in listing.select("#weight-list tbody tr") if r["data-id"] == "1001")
        card_response = client.get("/weights/1")
        assert card_response.status_code == 200
        card = BeautifulSoup(card_response.text, "html.parser")

        assert "1001" in card.select_one(".dialog__title").get_text(), "利用者IDを出す"
        assert "架空 1" in card.select_one(".dialog__title").get_text(), "氏名を出す"
        facts = card.select_one(".weight-facts").get_text(" ", strip=True)
        assert row.select_one('[data-field="weight"]').get_text() == "50.0"
        assert row.select_one('[data-field="bmi"]').get_text() == "19.53"
        assert "50.0" in facts and "19.53" in facts, "一覧の最新の体重・BMI と一致する"
        copy_value = card.select_one('[data-ui="copy_button"] [data-copy-text]')
        assert copy_value.get_text(strip=True) == row.select_one('[data-field="weight"]').get_text(strip=True)
        assert "kg" not in copy_value.get_text(strip=True)

        visible = [s["data-weight-period"] for s in card.select("[data-weight-period]") if s.get("hidden") is None]
        assert visible == ["1m"], "最初は1か月だけ見える"
        for section in card.select("[data-weight-period]"):
            points = section.select("circle")
            rows = section.select("tbody tr")
            if section["data-weight-period"] == "1m":
                assert len(rows) == 2 and len(points) == 2
                assert ["2026", "9", "10"] in [_digits(r.select_one('[data-print-id$="-date"]').get_text()) for r in rows]
                assert all(circle.select_one("title") is not None for circle in points)


def test_discharged_row_shows_discharge_date_and_no_weight_and_opens_the_card(card_readings):
    readings, _ = card_readings
    readings[3] = [{"date": "2026-03-01", "weight": Decimal("52.0")}, {"date": "2026-04-01", "weight": Decimal("50.0")}]
    with TestClient(main.app) as client:
        listing = BeautifulSoup(client.get("/weights/", params={"ward": "2Fフロア"}).text, "html.parser")
        row = next(r for r in listing.select("#weight-list tbody tr") if r["data-id"] == "1003")
        assert re.findall(r"\d+", row.select_one('[data-field="room"]').get_text()) == ["2026", "5", "1"], "退所日を出す"
        assert row.select_one('[data-field="weight"]').get_text() == ""
        assert row.select_one('[data-field="diff"]').get_text() == ""
        assert row.select_one('[data-field="bmi"]').get_text() == ""

        card = BeautifulSoup(client.get("/weights/3").text, "html.parser")
        assert "架空 3" in card.select_one(".dialog__title").get_text(), "退所した人のカードも開く"
        assert card.select_one(".weight-facts") is not None


def test_weight_card_says_when_there_is_no_record_and_when_the_resident_is_unknown(card_readings):
    readings, _ = card_readings
    readings.clear()
    with TestClient(main.app) as client:
        empty = BeautifulSoup(client.get("/weights/1").text, "html.parser")
        assert empty.select_one(".weight-facts") is None
        note = empty.select_one("p")
        assert note is not None and note.get_text(strip=True), "案内の要素が空でない"
        assert empty.select_one("svg") is None and empty.select_one("table") is None, "グラフと表は出ない"
        assert client.get("/weights/999").status_code == 404


def test_weight_card_says_when_i_medic_cannot_be_read(monkeypatch):
    def unreachable(*_args, **_kwargs):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [_person(1)])
    monkeypatch.setattr(importer, "fetch_weight_history", unreachable)
    with TestClient(main.app) as client:
        response = client.get("/weights/1")
    assert response.status_code == 503
    assert response.text.strip(), "失敗を伝える本文が空でない"


def test_weight_histories_read_several_residents_at_once_and_match_raw_records_in_imedic_dev():
    """複数の利用者の全記録を1回の問い合わせで読み、利用者ごとに生の行から作った期待値と比べる。記録の無い利用者はキーを持たない。"""
    assert config.imedic_db().name == "imedic_dev"
    with db.imedic_cursor() as cur:  # noqa: TID251
        cur.execute(
            "SELECT ptid FROM tbl_result WHERE kensaid::text = '900000008' "
            "GROUP BY ptid ORDER BY COUNT(*) DESC, ptid LIMIT 3"
        )
        busiest = [int(row["ptid"]) for row in cur.fetchall()]
    assert len(busiest) == 3
    absent = -1
    histories = importer.fetch_weight_histories([*busiest, absent])
    assert set(histories) == set(busiest), "記録の無い利用者はキーを持たない"
    for ptid in busiest:
        assert [(r["date"], r["weight"]) for r in histories[ptid]] == _expected_history(ptid), ptid
    assert importer.fetch_weight_histories([]) == {}


@pytest.fixture()
def print_readings(card_readings, monkeypatch):
    """印刷の読み取りを、架空の値にそろえる。利用者1の体重は card_readings と同じ（利用者1だけ記録がある）。"""
    readings, _ = card_readings
    calls: list[list[int]] = []

    def histories(ptids):
        calls.append(list(ptids))
        return {p: [dict(r) for r in readings[p]] for p in ptids if readings.get(p)}

    monkeypatch.setattr(importer, "fetch_weight_histories", histories)
    monkeypatch.setattr(main, "japan_today", lambda: dt.date(2026, 9, 12))
    return readings, calls


def _print_page(client, **params):
    response = client.get("/weights/print", params=params)
    return response, BeautifulSoup(response.text, "html.parser")


def test_print_individual_shows_selected_period_for_one_resident_and_reads_once(print_readings):
    _, calls = print_readings
    with TestClient(main.app) as client:
        response, page = _print_page(client, kind="individual", ptids="1")
        assert response.status_code == 200
        assert calls == [[1]], "体重は1回の問い合わせで読む"
        sections = page.select("section.weight-print-card")
        assert [s["data-weight-print-card"] for s in sections] == ["1"]
        section = sections[0]
        assert "1001" in section.get_text() and "架空 1" in section.get_text(), "利用者IDと氏名を表示する"
        assert section.select_one(".weight-facts") is not None and section.select_one("svg") is not None
        assert len(section.select("table.weight-history tbody tr")) == 2, "既定の期間（1か月）の行"
        assert len(section.select("table.weight-history")) == 1
        checked = page.select_one('input[name="period"][checked]')
        assert checked is not None and checked["value"] == "1m", "既定の期間の切り替えは1か月"


def test_print_period_changes_the_rows_and_the_selected_range(print_readings):
    with TestClient(main.app) as client:
        _, page = _print_page(client, kind="individual", ptids="1", period="all")
        rows = page.select_one("section.weight-print-card table.weight-history tbody").select("tr")
        assert len(rows) == 3, "全期間は記録の3件すべて"
        checked = page.select_one('input[name="period"][checked]')
        assert checked is not None and checked["value"] == "all", "切り替えの選択も期間と一致する"


def test_print_all_lists_every_history_row_once_in_one_table(print_readings):
    readings, _ = print_readings
    days = [f"2026-08-{day:02d}" for day in range(1, 10)]
    readings[1] = [{"date": day, "weight": Decimal("50.0")} for day in days]
    with TestClient(main.app) as client:
        _, page = _print_page(client, kind="all", ptids="1,2", period="all")
        sections = page.select("section.weight-print-card")
        assert [s["data-weight-print-card"] for s in sections] == ["1", "2"], "渡された順に並ぶ"
        tables = sections[0].select("table.weight-history")
        assert len(tables) == 1, "全体印刷の履歴も、個別印刷と同じ1つの表"
        shown = [re.findall(r"\d+", row.select_one("td").get_text()) for row in tables[0].select("tbody tr")]
        assert shown == [["2026", "8", str(day)] for day in range(9, 0, -1)], "全件が1回ずつ、日付の新しい順に並ぶ"
        assert sections[1].select_one("p.text-note") is not None, "記録の無い利用者は、その旨を示す"
        assert sections[1].select_one("table") is None and sections[1].select_one("svg") is None


def test_print_summary_has_no_chart_no_history_and_no_period_switch(print_readings):
    with TestClient(main.app) as client:
        _, page = _print_page(client, kind="summary", ptids="1,2")
        assert page.select("section.weight-print-card") and page.select("svg") == []
        assert page.select("table") == []
        assert page.select_one('input[name="period"]') is None, "期間の切り替えを出さない"
        assert page.select_one('form[data-switch-submit]') is None


def test_print_removes_duplicate_residents_keeping_the_first(print_readings):
    with TestClient(main.app) as client:
        _, page = _print_page(client, kind="summary", ptids="1,2,1")
        assert [s["data-weight-print-card"] for s in page.select("section.weight-print-card")] == ["1", "2"]


def test_print_marks_stale_in_residence_residents_for_all_kinds(print_readings, monkeypatch):
    readings, _ = print_readings
    monkeypatch.setattr(main, "japan_today", lambda: dt.date(2026, 10, 20))
    readings[2] = [{"date": "2026-10-15", "weight": Decimal("45.0")}]   # 新しい測定 → ラベルは表示しない
    readings[3] = [{"date": "2026-03-01", "weight": Decimal("52.0")}]   # 退所した利用者の古い測定 → ラベルは表示しない
    with TestClient(main.app) as client:
        for kind in ("individual", "all", "summary"):
            params = {"kind": kind, "ptids": "1,2,3"}
            _, page = _print_page(client, **params)
            cards = {s["data-weight-print-card"]: s for s in page.select("section.weight-print-card")}
            assert cards["1"].select_one(".badge") is not None and "1か月以上前" in cards["1"].get_text(), kind
            assert "1か月以上前" not in cards["2"].get_text(), kind
            assert "1か月以上前" not in cards["3"].get_text(), kind


def test_print_says_when_i_medic_cannot_be_read(monkeypatch):
    def unreachable(*_args, **_kwargs):
        raise psycopg2.OperationalError("接続できません")

    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [_person(1)])
    monkeypatch.setattr(importer, "fetch_weight_histories", unreachable)
    with TestClient(main.app) as client:
        response, page = _print_page(client, kind="all", ptids="1")
    assert response.status_code == 503
    assert page.select_one('[data-ui="notice"]') is not None
    assert page.select("section.weight-print-card") == [], "読めないときは印刷用のページのカードを出さない"


def test_print_rejects_bad_requests_and_unknown_residents(print_readings):
    with TestClient(main.app) as client:
        assert client.get("/weights/print", params={"kind": "x", "ptids": "1"}).status_code == 400
        assert client.get("/weights/print", params={"kind": "all", "ptids": "1", "period": "2w"}).status_code == 400
        assert client.get("/weights/print", params={"kind": "all", "ptids": "a"}).status_code == 400
        assert client.get("/weights/print", params={"kind": "all", "ptids": ""}).status_code == 400
        assert client.get("/weights/print", params={"kind": "all", "ptids": "999"}).status_code == 404


def _digits(text: str) -> list[str]:
    return re.findall(r"\d+", text)


def test_one_month_shows_only_the_records_inside_it_with_their_values(print_readings):
    """1か月の期間には、期間内の記録だけを、体重と差つきで表示する。最も古い行の差は、期間より前の記録との差とする。"""
    readings, _ = print_readings
    readings[1] = [
        {"date": "2026-08-10", "weight": Decimal("51.0")},   # 1か月より前（表示しない）
        {"date": "2026-08-12", "weight": Decimal("52.5")},   # 期間内で最も古い記録。前回は期間より前の 2026-08-10
        {"date": "2026-09-10", "weight": Decimal("50.0")},
    ]

    def rows(page):
        def text(row, name):
            return row.select_one(f'[data-print-id$="-{name}"]').get_text(strip=True)
        return sorted(
            (_digits(text(row, "date")), text(row, "weight"), text(row, "diff"))
            for row in page.select("section.weight-print-card table.weight-history tbody tr")
        )

    with TestClient(main.app) as client:
        _, one_month = _print_page(client, kind="individual", ptids="1", period="1m")
        _, everything = _print_page(client, kind="individual", ptids="1", period="all")
    assert rows(one_month) == [
        (["2026", "8", "12"], "52.5", "+1.5"),
        (["2026", "9", "10"], "50.0", "-2.5"),
    ]
    assert rows(everything)[0] == (["2026", "8", "10"], "51.0", ""), "全期間には最初の記録も表示する"
    assert len(rows(everything)) == 3


def test_print_buttons_open_the_print_pages_with_the_right_residents(print_readings):
    """一覧とカードの印刷のボタンを押すと、移動先の URL をアプリで開き、対象の利用者が正しい順で表示される。"""
    with TestClient(main.app) as client:
        payload = {
            "list": client.get("/weights/").text,
            "cards": {str(ptid): client.get(f"/weights/{ptid}").text for ptid in (1, 2)},
        }
        result = subprocess.run(
            ["node", "tests/js/run-weight-print-buttons.js"], cwd=ROOT, input=json.dumps(payload),
            text=True, encoding="utf-8", capture_output=True, check=False, timeout=60,
        )
        assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
        opened = {item["label"]: item["href"] for item in json.loads(result.stdout)["opened"]}
        assert list(opened) == ["全体印刷", "簡易全体印刷", "架空 1のカードの印刷", "架空 2のカードの印刷"]

        pages = {}
        for label, href in opened.items():
            response = client.get(href)
            assert response.status_code == 200, f"{label} の移動先が開けない: {href}"
            pages[label] = BeautifulSoup(response.text, "html.parser")

    def names(page):
        return [re.findall(r"架空 \d+", title.get_text())[0] for title in page.select("h2.weight-print-card__title")]

    assert names(pages["全体印刷"]) == ["架空 1", "架空 2"], "在所中の利用者全員が、一覧の順に並ぶ"
    assert len(pages["全体印刷"].select("table.weight-history")) == 1
    assert names(pages["簡易全体印刷"]) == ["架空 1", "架空 2"]
    assert pages["簡易全体印刷"].select("table") == [] and pages["簡易全体印刷"].select("svg") == []
    one = pages["架空 1のカードの印刷"]
    assert names(one) == ["架空 1"], "カードの利用者だけが並ぶ"
    assert sorted(_digits(r.select("td")[0].get_text()) for r in one.select("table.weight-history tbody tr")) == [
        ["2026", "8", "11"], ["2026", "9", "10"],
    ], "既定の期間（1か月）の記録"
    two = pages["架空 2のカードの印刷"]
    assert names(two) == ["架空 2"]
    assert two.select_one("p.text-note") is not None, "記録の無い利用者は、その旨が表示される"
