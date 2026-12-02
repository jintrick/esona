"""Access admission migration contracts using fictional records only."""
from __future__ import annotations

import datetime as dt
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import access_admission_import as admission_import

INTERNAL_PTID = 9_000_000_421
PATIENT_MATCHES = {421: [INTERNAL_PTID]}


def _row(**changes):
    row = {
        "ID": 701,
        "last_update": dt.datetime(2026, 11, 24, 16, 30),
        "利用者ID": 421,
        "入所日時": dt.datetime(2026, 11, 25, 10),
        "待機": False,
        "キャンセル": True,
        "キャンセル理由": "架空の理由",
        "到着時刻": "10:20",
        "抗原検査": "10:25",
        "入所時送迎": "公用車",
        "退所時送迎": "独自の送迎値",
        "持参薬": "架空の薬",
        "備考": "架空の備考",
        "加算_常時喀痰吸引": False,
        "加算_人工呼吸器": True,
        "加算_中心静脈注射": False,
        "加算_人工腎臓": False,
        "加算_常時モニター": False,
        "加算_ストーマ処置": False,
        "加算_胃ろう等": False,
        "加算_褥そう治療": False,
        "加算_気管切開": False,
    }
    return row | changes


def _ride(**changes):
    row = {
        "ID": 901,
        "入所ID": 701,
        "last_update": dt.datetime(2026, 11, 24, 16, 35),
        "出発日時_迎": dt.datetime(2026, 11, 25, 9, 10),
        "出発日時_送": dt.datetime(2026, 12, 2, 9, 20),
        "車椅子_迎": "普通",
        "車椅子_送": "リクライニング",
        "行き先_迎": "架空迎え先",
        "行き先_送": "架空送り先",
        "同乗者_迎": "架空迎え同乗者",
        "同乗者_送": "架空送り同乗者",
        "備考_迎": "架空迎え備考",
        "備考_送": "架空送り備考",
    }
    return row | changes


def test_admission_fields_map_without_access_identity_and_keep_unknown_transport_text():
    row = admission_import.normalize_access_row(_row(退所時送迎="公用車", 到着時刻="9:30"), _ride())
    values = row["values"]

    assert row["source_id"] == "legacy:入所:701"
    assert row["access_patient_number"] == 421
    assert "ptid" not in row
    assert values["arrival_time"] == "09:30"
    assert values["antigen_test_time"] == "10:25"
    assert values["admission_transport"] == "公用車"
    assert values["discharge_transport"] == "公用車"
    assert values["pickup_departure_date"] == "2026-11-25"
    assert values["pickup_departure_time"] == "09:10"
    assert values["pickup_wheelchair"] == "普通"
    assert values["pickup_destination"] == "架空迎え先"
    assert values["pickup_companions"] == "架空迎え同乗者"
    assert values["pickup_notes"] == "架空迎え備考"
    assert values["dropoff_departure_date"] == "2026-12-02"
    assert values["dropoff_departure_time"] == "09:20"
    assert values["dropoff_wheelchair"] == "リクライニング"
    assert values["dropoff_destination"] == "架空送り先"
    assert values["dropoff_companions"] == "架空送り同乗者"
    assert values["dropoff_notes"] == "架空送り備考"
    assert values["medication"] == "架空の薬"
    assert values["notes"] == "架空の備考"
    assert values["cancel_reason"] == "架空の理由"
    assert values["ventilator"] is True
    assert values["written_on"] == "2026-11-24"
    assert row["created_at"].isoformat() == "2026-11-24T16:30:00+09:00"
    assert row["updated_at"] == row["created_at"]
    assert values["resident_name"] is None

    unknown = admission_import.normalize_access_row(_row(退所時送迎="独自の送迎値"))["values"]
    assert unknown["discharge_transport"] == "その他"
    assert unknown["discharge_transport_note"] == "独自の送迎値"


def test_non_cancelled_rows_clear_cancel_reason_and_unreadable_times_are_counted():
    normalized = admission_import.normalize_access_row(
        _row(キャンセル=False, キャンセル理由="保存しない", 到着時刻="不明", 抗原検査=""),
    )
    plan = admission_import._plan_access_rows(
        [_row(キャンセル=False, 到着時刻="不明")], [], PATIENT_MATCHES,
    )
    candidates = {plan["records"][0]["record_key"]: ["history-701"]}
    preview = admission_import.prepare_import(plan, candidates, set(), set())

    assert normalized["values"]["cancel_reason"] is None
    assert preview["invalid_times"] == {"到着時刻": 1}
    assert preview["rows"][0]["values"]["arrival_time"] is None


def test_latest_access_row_wins_duplicate_resident_and_admission_day():
    earlier = _row(ID=701, last_update=dt.datetime(2026, 11, 24, 10))
    later = _row(ID=702, last_update=dt.datetime(2026, 11, 24, 16))

    plan = admission_import._plan_access_rows([earlier, later], [], PATIENT_MATCHES)

    assert len(plan["records"]) == 1
    assert plan["records"][0]["source_id"] == "legacy:入所:702"
    assert plan["rejects"]["重複で古い方"] == 1


def test_preview_classifies_unmatched_ambiguous_existing_and_already_imported_rows():
    rows = [
        _row(ID=701, 入所日時=dt.datetime(2026, 11, 25)),
        _row(ID=702, 入所日時=dt.datetime(2026, 11, 26)),
        _row(ID=703, 入所日時=dt.datetime(2026, 11, 27)),
        _row(ID=704, 入所日時=dt.datetime(2026, 11, 28)),
    ]
    plan = admission_import._plan_access_rows(rows, [], PATIENT_MATCHES)
    by_id = {row["access_id"]: row["record_key"] for row in plan["records"]}
    candidates = {
        by_id[701]: [],
        by_id[702]: ["history-1", "history-2"],
        by_id[703]: ["history-3"],
        by_id[704]: ["history-4"],
    }

    preview = admission_import.prepare_import(
        plan,
        candidates,
        {"legacy:入所:704"},
        {(INTERNAL_PTID, "history-3")},
    )

    assert preview["rows"] == []
    assert preview["rejects"]["i-MEDICに結び付かない"] == 1
    assert preview["rejects"]["i-MEDICの候補が1件に決まらない"] == 1
    assert preview["rejects"]["アプリに既に入所連絡票がある"] == 1
    assert preview["already_imported"] == 1


def test_plan_counts_unmatched_and_ambiguous_patient_numbers_separately():
    rows = [
        _row(ID=701, 利用者ID=421),
        _row(ID=702, 利用者ID=422),
        _row(ID=703, 利用者ID=423),
    ]

    plan = admission_import._plan_access_rows(
        rows, [], {421: [INTERNAL_PTID], 422: [], 423: [7001, 7002]},
    )

    assert len(plan["records"]) == 1
    assert plan["records"][0]["ptid"] == INTERNAL_PTID
    assert plan["rejects"][admission_import.access_import.UNMATCHED_PATIENT_NUMBER] == 1
    assert plan["rejects"][admission_import.access_import.AMBIGUOUS_PATIENT_NUMBER] == 1


def test_unreadable_patient_number_table_stops_admission_import_before_app_database_write(monkeypatch):
    monkeypatch.setattr(
        admission_import, "_read_access_tables", lambda _path: ([_row()], []),
    )
    monkeypatch.setattr(
        admission_import.importer, "fetch_access_patient_matches",
        lambda _ids: (_ for _ in ()).throw(PermissionError("permission denied")),
    )
    database_preparations = []
    monkeypatch.setattr(
        admission_import.db, "init_app_db", lambda: database_preparations.append(True),
    )

    with pytest.raises(RuntimeError, match="tbl_ptcnv") as error:
        admission_import.run(
            Path("fictional.mdb"),
            input_fn=lambda _prompt: pytest.fail("must stop before confirmation"),
        )

    assert "何も書き込みません" in str(error.value)
    assert database_preparations == []


@pytest.mark.parametrize("answers", [("確認しない",), ("内容確認済み", "中止")])
def test_run_needs_both_confirmations_before_app_database_write(monkeypatch, capsys, answers):
    row = _row(ID=705)
    monkeypatch.setattr(admission_import, "_read_access_tables", lambda _path: ([row], []))
    monkeypatch.setattr(
        admission_import.importer, "fetch_access_patient_matches",
        lambda _ids: PATIENT_MATCHES,
    )
    monkeypatch.setattr(
        admission_import.importer,
        "fetch_admission_import_candidates",
        lambda _records: [{
            "ptid": INTERNAL_PTID, "admission_date": dt.date(2026, 11, 25),
            "is_cancelled": True, "record_id": "history-705",
        }],
    )
    monkeypatch.setattr(admission_import.store, "access_source_ids", lambda _ids: set())
    monkeypatch.setattr(admission_import.store, "existing_external_record_keys", lambda *_args: set())
    database_preparations = []
    writes = []
    imported = SimpleNamespace(basic={}, diseases=[], items={}, external_state={"cancelled": True})
    monkeypatch.setattr(
        admission_import, "FORM",
        replace(admission_import.FORM, fetch_external_import=lambda *_args: imported),
    )
    monkeypatch.setattr(admission_import.db, "init_app_db", lambda: database_preparations.append(True))
    monkeypatch.setattr(
        admission_import.store,
        "import_access_rows",
        lambda *args, **kwargs: writes.append((args, kwargs)) or 1,
    )
    answers_iter = iter(answers)

    result = admission_import.run(
        Path("fictional.mdb"), input_fn=lambda _prompt: next(answers_iter),
    )

    assert result == 2
    assert database_preparations == []
    assert writes == []
    output = capsys.readouterr().out
    assert "移行候補: 1件" in output
    assert "705" not in output
    assert "421" not in output


def test_run_resolves_access_number_to_imedic_ptid_before_saving(monkeypatch, capsys):
    row = _row(ID=706)
    monkeypatch.setattr(admission_import, "_read_access_tables", lambda _path: ([row], []))
    monkeypatch.setattr(
        admission_import.importer, "fetch_access_patient_matches",
        lambda _ids: PATIENT_MATCHES,
    )
    candidate = {
        "ptid": INTERNAL_PTID, "admission_date": dt.date(2026, 11, 25),
        "is_cancelled": True, "record_id": "history-706",
    }
    monkeypatch.setattr(
        admission_import.importer, "fetch_admission_import_candidates",
        lambda _records: [candidate],
    )
    monkeypatch.setattr(admission_import.store, "access_source_ids", lambda _ids: set())
    monkeypatch.setattr(admission_import.store, "existing_external_record_keys", lambda *_args: set())
    imported = SimpleNamespace(
        basic={"ptid": INTERNAL_PTID}, diseases=[], items={}, external_state={"cancelled": True},
    )
    monkeypatch.setattr(
        admission_import, "FORM",
        replace(admission_import.FORM, fetch_external_import=lambda *_args: imported),
    )
    monkeypatch.setattr(admission_import.db, "init_app_db", lambda: None)
    writes = []
    monkeypatch.setattr(
        admission_import.store, "import_access_rows",
        lambda rows, *_args, **_kwargs: writes.extend(rows) or len(rows),
    )
    answers = iter(("内容確認済み", "移行実行"))

    result = admission_import.run(
        Path("fictional.mdb"), input_fn=lambda _prompt: next(answers),
    )

    assert result == 0
    assert len(writes) == 1
    assert writes[0]["ptid"] == INTERNAL_PTID
    assert writes[0]["ptid"] != row["利用者ID"]
    assert "移行完了: 新規1件" in capsys.readouterr().out
