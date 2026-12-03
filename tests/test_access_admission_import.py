"""Access admission migration contracts using fictional records only."""
from __future__ import annotations

import builtins
import datetime as dt
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import access_admission_import as admission_import
from app import access_migration, access_reader, db, importer, store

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


def _result_lines(out: str) -> list[str]:
    """Keep only the migration result, without the stage and progress lines around it."""
    lines = out.splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith("入所:"))
    result = []
    for line in lines[start:]:
        if line.startswith("[") or line.strip() == "移行が完了しました":
            break
        result.append(line)
    return result


def test_mapped_duplicate_keeps_existing_winner_in_the_group_on_rerun(monkeypatch, capsys):
    older = _row(ID=701, last_update=dt.datetime(2026, 11, 24, 10))
    latest = _row(ID=702, last_update=dt.datetime(2026, 11, 24, 16))
    rows = [older, latest]
    rides = [_ride(ID=901, 入所ID=701), _ride(ID=902, 入所ID=702)]
    existing_source_ids = set()
    saved_rows = []
    test_form = replace(
        admission_import.FORM,
        fetch_external_import=lambda *_args: SimpleNamespace(
            basic={"ptid": INTERNAL_PTID}, diseases=[], items={}, external_state={"cancelled": True},
        ),
    )

    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [rows, rides])
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda numbers: {number: [INTERNAL_PTID] for number in numbers},
    )

    def fetch_candidates(records):
        return [
            {
                "ptid": record["ptid"],
                "admission_date": record["admission_date"],
                "is_cancelled": record["cancelled"],
                "match_status": "matched",
                "candidate_count": 1,
                "record_ids": ["history-latest"],
            }
            for record in records
        ]

    monkeypatch.setattr(importer, "fetch_admission_import_candidates", fetch_candidates)
    monkeypatch.setattr(
        store, "access_source_ids",
        lambda source_ids: existing_source_ids.intersection(source_ids),
    )
    monkeypatch.setattr(store, "existing_external_record_keys", lambda *_args: set())

    def save_rows(rows_to_save, _form_type, **_kwargs):
        saved_rows.extend(rows_to_save)
        existing_source_ids.update(row["source_id"] for row in rows_to_save)
        return len(rows_to_save)

    monkeypatch.setattr(store, "import_access_rows", save_rows)

    assert access_migration.run(Path("fictional.mdb"), forms=(test_form,)) == 0
    first_lines = _result_lines(capsys.readouterr().out)
    assert len(saved_rows) == 1
    assert saved_rows[0]["source_id"] == "legacy:入所:702"
    assert existing_source_ids == {"legacy:入所:702"}

    assert access_migration.run(Path("fictional.mdb"), forms=(test_form,)) == 0
    second_lines = _result_lines(capsys.readouterr().out)

    assert len(saved_rows) == 1
    assert "入所: 対象 2件 / 移した 1件 / 移行済みで飛ばした 0件 / 移さない 1件" == first_lines[0]
    assert "入所: 対象 2件 / 移した 0件 / 移行済みで飛ばした 1件 / 移さない 1件" == second_lines[0]
    assert first_lines[1:] == second_lines[1:] == ["  重複で古い方: 1件"]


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


def test_candidate_statuses_keep_specific_no_match_and_ambiguity_reasons():
    rows = [
        _row(ID=710, 入所日時=dt.datetime(2026, 11, 25)),
        _row(ID=711, 入所日時=dt.datetime(2026, 11, 26)),
        _row(ID=712, 入所日時=dt.datetime(2026, 11, 27)),
        _row(ID=713, 入所日時=dt.datetime(2026, 11, 28)),
    ]
    plan = admission_import._plan_access_rows(rows, [], PATIENT_MATCHES)
    statuses = [
        ("no_same_day_record", []),
        ("unsupported_record_type", []),
        ("cancellation_state_mismatch", []),
        ("multiple_candidates", ["history-a", "history-b"]),
    ]
    candidate_rows = [
        {
            "ptid": row["ptid"],
            "admission_date": row["admission_date"],
            "is_cancelled": row["cancelled"],
            "match_status": status,
            "record_ids": record_ids,
        }
        for row, (status, record_ids) in zip(plan["records"], statuses, strict=True)
    ]

    preview = admission_import.prepare_import(
        plan,
        admission_import._candidate_map(candidate_rows),
        set(),
        set(),
        admission_import._candidate_reasons(candidate_rows),
    )

    assert preview["rows"] == []
    assert preview["rejects"]["利用者はいるがその日の予定が無い"] == 1
    assert preview["rejects"]["予定の種類が対象外"] == 1
    assert preview["rejects"]["取消の状態が合わない"] == 1
    assert preview["rejects"]["候補が複数ある"] == 1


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
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[_row()], []])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: (_ for _ in ()).throw(PermissionError("permission denied")),
    )
    database_preparations = []
    monkeypatch.setattr(
        db, "init_app_db", lambda: database_preparations.append(True),
    )

    with pytest.raises(RuntimeError, match="tbl_ptcnv") as error:
        admission_import.run(Path("fictional.mdb"))

    assert "何も書き込みません" in str(error.value)
    assert database_preparations == []


def test_admission_import_runs_without_confirmation_initializes_db_and_skips_duplicates_on_rerun(
    monkeypatch, capsys,
):
    test_ptid = 9_000_000_705
    row = _row(ID=705, 利用者ID=705)
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[row], []])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: {705: [test_ptid]},
    )
    monkeypatch.setattr(
        importer,
        "fetch_admission_import_candidates",
        lambda _records: [{
            "ptid": test_ptid, "admission_date": dt.date(2026, 11, 25),
            "is_cancelled": True, "record_id": "history-705",
        }],
    )
    imported = SimpleNamespace(
        basic={"ptid": test_ptid}, diseases=[], items={}, external_state={"cancelled": True},
    )
    monkeypatch.setattr(
        admission_import,
        "FORM",
        replace(admission_import.FORM, fetch_external_import=lambda *_args: imported),
    )
    monkeypatch.setattr(builtins, "input", lambda *_args: pytest.fail("confirmation must not be requested"))
    init_calls = []
    real_init = db.init_app_db
    monkeypatch.setattr(db, "init_app_db", lambda: init_calls.append(True) or real_init())

    try:
        first = admission_import.run(Path("fictional.mdb"))
        first_out = capsys.readouterr().out
        second = admission_import.run(Path("fictional.mdb"))
        second_out = capsys.readouterr().out

        assert first == 0
        assert second == 0
        assert len(init_calls) == 2
        assert "入所: 対象 1件 / 移した 1件 / 移行済みで飛ばした 0件 / 移さない 0件" in first_out
        assert "入所: 対象 1件 / 移した 0件 / 移行済みで飛ばした 1件 / 移さない 0件" in second_out
        assert "705" not in first_out
        assert len(store.list_for_resident(test_ptid)) == 1
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE ptid = %s", (test_ptid,))


def test_run_resolves_access_number_to_imedic_ptid_before_saving(monkeypatch, capsys):
    row = _row(ID=706)
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[row], []])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: PATIENT_MATCHES,
    )
    candidate = {
        "ptid": INTERNAL_PTID, "admission_date": dt.date(2026, 11, 25),
        "is_cancelled": True, "record_id": "history-706",
    }
    monkeypatch.setattr(
        importer, "fetch_admission_import_candidates",
        lambda _records: [candidate],
    )
    monkeypatch.setattr(store, "access_source_ids", lambda _ids: set())
    monkeypatch.setattr(store, "existing_external_record_keys", lambda *_args: set())
    imported = SimpleNamespace(
        basic={"ptid": INTERNAL_PTID}, diseases=[], items={}, external_state={"cancelled": True},
    )
    monkeypatch.setattr(
        admission_import,
        "FORM",
        replace(admission_import.FORM, fetch_external_import=lambda *_args: imported),
    )
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    writes = []
    monkeypatch.setattr(
        store, "import_access_rows",
        lambda rows, *_args, **_kwargs: writes.extend(rows) or len(rows),
    )

    result = admission_import.run(Path("fictional.mdb"))

    assert result == 0
    assert len(writes) == 1
    assert writes[0]["ptid"] == INTERNAL_PTID
    assert writes[0]["ptid"] != row["利用者ID"]
    assert "入所: 対象 1件 / 移した 1件 / 移行済みで飛ばした 0件 / 移さない 0件" in capsys.readouterr().out


def test_admission_import_main_logs_results_errors_and_never_writes_pii_or_passwords(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PASSWORD", "SecretAdmAppPw")
    monkeypatch.setenv("IMEDIC_DB_PASSWORD", "SecretAdmImedicPw")
    mdb_path = tmp_path / "fictional.mdb"
    mdb_path.write_bytes(b"placeholder")
    log_path = tmp_path / "esona.log"

    row = _row(
        ID=8801,
        利用者ID=8802,
        キャンセル理由="個人情報を含む秘匿キャンセル理由",
        持参薬="個人情報を含む秘匿持参薬",
        備考="個人情報を含む秘匿備考",
    )
    ride = _ride(
        入所ID=8801,
        行き先_迎="個人情報を含む秘匿迎え先",
        同乗者_迎="個人情報を含む秘匿同乗者",
        備考_迎="個人情報を含む秘匿送迎備考",
    )
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[], [row], [ride]])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: {8802: [9_000_008_802]},
    )
    monkeypatch.setattr(
        importer, "fetch_admission_import_candidates",
        lambda _records: [],
    )
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "access_source_ids", lambda _ids: set())
    monkeypatch.setattr(store, "existing_external_record_keys", lambda *_args: set())

    monkeypatch.setattr(access_migration, "_prepare_access_runtime", lambda *_args: None)
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[], [row], [ride]])
    ok_code = access_migration.main(["--path", str(mdb_path)], log_path=log_path)

    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: (_ for _ in ()).throw(PermissionError("permission denied for tbl_ptcnv")),
    )
    err_code = access_migration.main(["--path", str(mdb_path)], log_path=log_path)
    missing_code = access_migration.main(["--path", str(tmp_path / "missing.mdb")], log_path=log_path)

    assert ok_code == 0
    assert err_code == 1
    assert missing_code == 2
    content = log_path.read_text(encoding="utf-8")
    assert content.count("Access帳票移行") == 3
    assert "i-MEDICに結び付かない: 1件" in content
    assert "入所: 対象 1件 / 移した 0件 / 移行済みで飛ばした 0件 / 移さない 1件" in content
    assert "失敗段階: i-MEDICの照合（利用者番号変換表）" in content
    assert "tbl_ptcnv" in content
    assert "スタックトレース:" in content
    assert "失敗段階: Accessファイルの確認" in content
    assert "エラー種別: FileNotFoundError" in content
    assert "FileNotFoundError: 選択したAccessファイルが見つかりません。" in content
    assert "選択したAccessファイルが見つかりません。" in content
    for forbidden in (
        "SecretAdmAppPw",
        "SecretAdmImedicPw",
        "8801",
        "8802",
        "9000008802",
        "個人情報を含む秘匿キャンセル理由",
        "個人情報を含む秘匿持参薬",
        "個人情報を含む秘匿備考",
        "個人情報を含む秘匿迎え先",
        "個人情報を含む秘匿同乗者",
        "個人情報を含む秘匿送迎備考",
    ):
        assert forbidden not in content
