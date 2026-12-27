"""体重推移表（一覧）。最新の体重・前回・身長が i-MEDIC の記録と一致すること、計算、画面、読めないときの表示を確かめる。"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

import psycopg2
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import config, db, importer, main, weight_list

WEIGHT_RANGE = (20, 150)
HEIGHT_RANGE = (100, 200)
NUMERIC = re.compile(r"^[0-9]+(\.[0-9]+)?$")
BEFORE_ANY_RECORD = dt.date(1900, 1, 1)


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
        if newer_vitals:
            height = Decimal(newer_vitals[0]["result"])
        elif assessed and _in_range(str(assessed["height"]), *HEIGHT_RANGE):
            height = assessed["height"]
        else:
            height = None
        expected[ptid] = {
            "weight": Decimal(weights[0]["result"]) if weights else None,
            "weight_date": weights[0]["jissiymd"].isoformat() if weights else None,
            "previous_weight": Decimal(weights[1]["result"]) if len(weights) > 1 else None,
            "height": height,
        }

    actual = importer.fetch_body_measurements(list(expected))
    assert set(actual) == set(expected)
    for ptid, want in expected.items():
        got = actual[ptid]
        assert got["weight"] == want["weight"], ptid
        assert got["weight_date"] == want["weight_date"], ptid
        assert got["previous_weight"] == want["previous_weight"], ptid
        assert got["height"] == want["height"], ptid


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
    rows = {row["ptid"]: row for row in weight_list.build_rows(people, measurements)}

    assert set(rows) == {1, 2, 3}, "在所中でない人は出ない"
    assert rows[1]["weight"] == "50.0" and rows[1]["diff"] == "+1.0" and rows[1]["change"] == "rise"
    assert rows[1]["bmi"] == "19.53"
    assert rows[2]["diff"] == "-1.0" and rows[2]["change"] == "fall"
    assert rows[2]["bmi"] == "", "身長が無いと BMI は空"
    assert rows[3]["diff"] == "+0.9" and rows[3]["change"] == "", "差が1kg未満は色を付けない"
    assert rows[3]["bmi"] == "22.40"


def test_build_rows_leaves_empty_cells_without_measurements_and_single_record():
    rows = weight_list.build_rows([_person(5)], {5: {"weight": Decimal("45.25"), "weight_date": "2026-08-01",
                                                      "previous_weight": None, "height": None}})
    assert rows[0]["weight"] == "45.3"
    assert rows[0]["diff"] == "" and rows[0]["change"] == ""
    assert rows[0]["bmi"] == ""

    no_id = weight_list.build_rows([{**_person(6), "resident_number": None}], {})[0]
    assert no_id["resident_number"] == "", "利用者IDが得られない人は、IDの欄を空にする"

    empty = weight_list.build_rows([_person(6)], {})[0]
    assert empty["weight"] == "" and empty["weight_date"] == "" and empty["diff"] == "" and empty["bmi"] == ""


@pytest.fixture()
def fake_readings(monkeypatch):
    people = [_person(1, ward="2Fフロア"), _person(2, ward="3Fフロア"), _person(3, in_residence=False, ward="2Fフロア")]
    measurements = {
        1: {"weight": Decimal("50.0"), "weight_date": "2026-09-03", "previous_weight": Decimal("49.0"), "height": Decimal("160")},
        2: {"weight": Decimal("45.25"), "weight_date": "2026-08-17", "previous_weight": None, "height": None},
    }
    monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [dict(p) for p in people])
    monkeypatch.setattr(importer, "fetch_body_measurements", lambda ptids: {k: dict(v) for k, v in measurements.items()})
    monkeypatch.setattr(main, "_operator_ward_match", lambda request, names: None)
    return people, measurements


def test_weight_list_page_shows_latest_values_for_the_chosen_floor(fake_readings):
    with TestClient(main.app) as client:
        response = client.get("/weights/", params={"ward": "2Fフロア"})
        assert response.status_code == 200
        page = BeautifulSoup(response.text, "html.parser")

        rows = {row["data-id"]: row for row in page.select("#weight-list tbody tr")}
        assert set(rows) == {"1001", "1002"}, "在所中の方だけが1人1行で並ぶ"
        assert rows["1001"].get("hidden") is None, "選んだフロアの方は表示される"
        assert rows["1002"].get("hidden") is not None, "別のフロアの方は隠れる"
        assert rows["1001"].get("data-kana") == "カクウ 1"
        assert rows["1001"].get("data-ward") == "2Fフロア"

        def field(row, name):
            return row.select_one(f'[data-field="{name}"]')

        assert field(rows["1001"], "id").get_text() == "1001", "利用者IDは、その人の行に出る"
        assert field(rows["1001"], "weight").get_text() == "50.0"
        assert field(rows["1001"], "diff").get_text() == "+1.0"
        assert field(rows["1001"], "bmi").get_text() == "19.53"
        # 日付は書式に依らず、年・月・日の数字が入力した日付と一致することを確かめる
        assert [int(n) for n in re.findall(r"\d+", field(rows["1001"], "weight-date").get_text())] == [2026, 9, 3]
        assert field(rows["1001"], "diff").get("data-weight-change") == "rise"
        assert field(rows["1002"], "diff").get("data-weight-change") is None

        dashboard = BeautifulSoup(client.get("/").text, "html.parser")
        assert dashboard.select_one('a[href="/weights/"]') is not None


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
