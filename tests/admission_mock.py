"""入所連絡票テストで共通利用する i-MEDIC 参照クエリの差し替えヘルパー。"""
from __future__ import annotations

import datetime as dt


def mock_admission_import_queries(
    monkeypatch,
    *,
    care_level_code: str = "25",
    admission_category: str = "S",
    care_level_in_effect: bool = True,
    care_level_from: dt.date = dt.date(2026, 1, 1),
    care_level_until: dt.date = dt.date(2027, 12, 31),
):
    """admission 予定の取り込みクエリをテスト用の予定・基本情報へ差し替える。"""
    from app import db

    ptid = 80999991
    record_id = "99001"
    basic = {
        "ptid": ptid,
        "resident_number": "721",
        "pt_name": "架空利用者",
        "pt_kana": "ｶｸｳﾘﾖｳｼｬ",
        "pt_birthday": dt.date(1980, 1, 2),
        "age": 46,
        "sex_code": "1",
        "address": "架空住所1-2",
        "kaigodo_name": "要介護5" if care_level_code == "25" else "要介護4" if care_level_code == "24" else "要介護3",
        "kaigodo_cd": care_level_code,
        "kaigodo_from": care_level_from,
        "kaigodo_until": care_level_until,
        "kaigodo_in_effect": care_level_in_effect,
        "keyperson_name": None,
        "keyperson_relationship": None,
        "keyperson_tel1": None,
        "keyperson_tel2": None,
        "admission_date": dt.date(2026, 12, 1),
        "discharge_date": None,
    }
    record = {
        "ptid": ptid,
        "rireki_id": record_id,
        "admission_category": admission_category,
        "date_s": dt.date(2026, 12, 1),
        "admission_time": "10:15",
        "discharge_date": dt.date(2026, 12, 7),
        "discharge_time": "10:00",
        "room_name": "架空居室1-2",
        "before_kbn": "2",
        "before_kkn_name": "架空医療機関",
        "is_cancelled": False,
    }

    def query(sql_file, **params):
        if sql_file == "summary_basic_batch.sql":
            assert params["as_of_dates"] == [record["date_s"]]
            return [{**basic, "key_ptid": params["ptids"][0], "key_as_of_date": params["as_of_dates"][0]}]
        if sql_file == "admission_record.sql":
            if (str(ptid), str(record["rireki_id"])) in zip(params["ptids"], params["record_ids"]):
                return [{**record, "record_id": str(record["rireki_id"])}]
            return []
        if sql_file == "current_operator.sql":
            return []
        if sql_file == "resident_display_number.sql":
            return [{"resident_number": "721"}] if params["ptid"] == ptid else []
        raise AssertionError(f"予期しない i-MEDIC クエリ: {sql_file}")

    monkeypatch.setattr(db, "imedic_query", query)
    return ptid, record_id, basic, record, query
