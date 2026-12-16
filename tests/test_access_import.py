"""Access migration contracts; only fictional rows are used here."""
from __future__ import annotations

import builtins
import datetime as dt
import re
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

from app import access_import, access_migration, access_reader, db, importer, main, store
from app.calendars import CalendarDefinition, ImedicCalendarDefinition, calendar_month, month_dates
from app.doctype import FORM_DEFINITIONS
from app.doctype.visit.visit import FORM
from app.forms import print_layout
from app.importer import Imported, ImportedValue, VisitImportKey


def test_access_picker_uses_configured_legacy_filename(monkeypatch):
    options = {}

    class Root:
        def withdraw(self):
            pass

        def destroy(self):
            pass

    tkinter = ModuleType("tkinter")
    tkinter.Tk = Root
    filedialog = ModuleType("tkinter.filedialog")
    filedialog.askopenfilename = lambda **kwargs: options.update(kwargs) or ""
    tkinter.filedialog = filedialog
    monkeypatch.setitem(sys.modules, "tkinter", tkinter)
    monkeypatch.setitem(sys.modules, "tkinter.filedialog", filedialog)
    monkeypatch.setattr(access_import.config, "access_database_name", lambda: "sample-access.mdb")

    assert access_import.choose_access_file() is None
    assert options["initialfile"] == "sample-access.mdb"


def _access_row(**changes):
    row = {
        "ID": "FICTIONAL-01", "last_update": dt.datetime(2026, 11, 24, 16, 30),
        "利用者ID": 421, "フロア": "Access floor must not be used", "氏名": "Access name must not be used",
        "定期か緊急": "緊急", "病院名": "見本病院", "科": "内科",
        "受診日": dt.datetime(2026, 12, 3), "予定月": None, "受診内容": "架空の検査",
        "診療情報提供書": True, "予約時間": dt.datetime(2026, 12, 3, 10, 30),
        "出発時間": dt.datetime(2026, 12, 3, 9, 45), "送迎方法": "家族送迎",
        "車椅子": "車椅子", "公用車手配": False, "家族待合せ場所": "病院",
        "備考": "架空の備考", "入力者名": "架空職員", "create_date": dt.datetime(2026, 10, 9, 8, 15),
    }
    return row | changes


def _resident(ptid=421):
    return Imported(
        basic={"ptid": ptid}, diseases=[], items={
            VisitImportKey.RESIDENT_ID: ImportedValue(ptid, "2026-11-20", "利用者台帳", status="present"),
            VisitImportKey.RESIDENT_NAME: ImportedValue("開発用花子", "2026-11-20", "利用者台帳", status="present"),
            VisitImportKey.RESIDENT_FLOOR: ImportedValue("2階", "2026-11-22", "病床配置", status="present"),
        },
    )


def test_access_row_maps_values_and_local_timestamps_without_using_access_identity():
    row = access_import.normalize_access_row(_access_row())

    assert row["source_id"] == "legacy:受診予定:FICTIONAL-01"
    assert row["access_patient_number"] == 421
    assert "ptid" not in row
    assert row["values"]["visit_date"] == "2026-12-03"
    assert row["values"]["planned_month"] is None
    assert row["values"]["departure_time"] == "09:45"
    assert row["values"]["appointment_time"] == "10:30"
    assert row["values"]["transport"] == "家族送迎"
    assert "information_letter" not in row["values"]                 # 診療情報提供書は取り込まない（レガシー項目）
    assert row["values"]["public_car_arranged"] is False
    assert row["values"]["resident_name"] is None
    assert row["values"]["resident_floor"] is None
    assert row["created_at"].isoformat() == "2026-10-09T08:15:00+09:00"
    assert row["updated_at"].isoformat() == "2026-11-24T16:30:00+09:00"


def test_unmapped_transport_values_are_rejected_without_echoing_source_text():
    with pytest.raises(access_import.RowRejected) as error:
        access_import.normalize_access_row(_access_row(送迎方法="架空の送迎手段"))

    assert "架空の送迎手段" not in str(error.value)


def test_current_and_retired_transport_values_are_imported_as_they_are():
    for value in ("公用車あり", "自家用車", "介護タクシー", "救急車", "家族送迎"):
        row = access_import.normalize_access_row(_access_row(送迎方法=value))
        assert row["values"]["transport"] == value


def test_missing_visit_date_requires_planned_month_and_month_is_normalized():
    row = access_import.normalize_access_row(_access_row(受診日=None, 予定月=dt.datetime(2027, 2, 18)))
    assert row["values"]["planned_month"] == "2027-02"

    with pytest.raises(access_import.RowRejected):
        access_import.normalize_access_row(_access_row(受診日=None, 予定月=None))


def test_preview_uses_imedic_identity_without_printing_access_identifiers(capsys):
    rows = [
        _access_row(),
        _access_row(ID="UNKNOWN-ID", 利用者ID=999999),
        _access_row(ID="DUPLICATE"),
        _access_row(ID="DUPLICATE"),
    ]
    internal_ptid = 9_000_000_421
    patient_matches = {421: [internal_ptid], 999999: []}
    result = access_import.prepare_import(
        rows, patient_matches, {internal_ptid: _resident(internal_ptid)},
    )

    assert result["total"] == 4
    assert len(result["rows"]) == 1
    imported = result["rows"][0]
    assert imported["values"]["resident_id"] == internal_ptid
    assert imported["values"]["resident_name"] == "開発用花子"
    assert imported["values"]["resident_floor"] == "2階"
    assert imported["values"]["resident_name"] != rows[0]["氏名"]
    assert imported["values"]["resident_floor"] != rows[0]["フロア"]
    assert imported["provenance"]["resident_name"]["recorded_on"] == "2026-11-20"
    assert imported["provenance"]["resident_floor"]["recorded_on"] == "2026-11-22"
    assert result["rejects"][access_import.UNMATCHED_PATIENT_NUMBER] == 1
    assert result["rejects"]["Access ID重複"] == 2

    access_migration._format_result(
        FORM_DEFINITIONS["visit"].access_migration, result, 1, 0, None,
    )
    output = capsys.readouterr().out
    assert "UNKNOWN-ID" not in output
    assert "DUPLICATE" not in output
    assert "999999" not in output


def test_preview_rejects_missing_and_ambiguous_imedic_patient_numbers():
    rows = [
        _access_row(ID="MISSING", 利用者ID=422),
        _access_row(ID="AMBIGUOUS", 利用者ID=423),
    ]

    result = access_import.prepare_import(rows, {422: [], 423: [7001, 7002]}, {})

    assert result["rows"] == []
    assert result["rejects"][access_import.UNMATCHED_PATIENT_NUMBER] == 1
    assert result["rejects"][access_import.AMBIGUOUS_PATIENT_NUMBER] == 1


def test_unreadable_patient_number_table_stops_visit_import_before_app_database_write(monkeypatch):
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[_access_row()]])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: (_ for _ in ()).throw(PermissionError("permission denied")),
    )
    database_preparations = []
    monkeypatch.setattr(
        db, "init_app_db", lambda: database_preparations.append(True),
    )

    with pytest.raises(RuntimeError, match="tbl_ptcnv"):
        access_import.run(Path("fictional.mdb"))

    assert database_preparations == []


def test_access_query_validates_schema_but_never_selects_name_or_floor():
    class Cursor:
        description = [(column,) for column in access_import.SELECT_COLUMNS]

        def __init__(self):
            self.statement = ""

        def columns(self, table):
            assert table == access_import.TABLE
            return [SimpleNamespace(column_name=column) for column in access_import.SCHEMA_COLUMNS]

        def execute(self, statement):
            self.statement = statement

        def fetchall(self):
            return [tuple(None for _ in access_import.SELECT_COLUMNS)]

    class Connection:
        def __init__(self):
            self.cursor_value = Cursor()

        def cursor(self):
            return self.cursor_value

    connection = Connection()
    spec = {
        "table": access_import.TABLE,
        "schema_columns": list(access_import.SCHEMA_COLUMNS),
        "select_columns": list(access_import.SELECT_COLUMNS),
    }
    rows = access_reader._read_table(connection, spec)

    assert len(rows) == 1
    assert "\"氏名\"" not in connection.cursor_value.statement
    assert "\"フロア\"" not in connection.cursor_value.statement
    assert set(rows[0]) == set(access_import.SELECT_COLUMNS)


def test_source_duplicates_are_counted_once_when_the_source_id_was_already_imported(
    monkeypatch, capsys,
):
    existing_source_ids = {"legacy:受診予定:DUPLICATE"}
    rows = [
        _access_row(ID="DUPLICATE"),
        _access_row(ID="DUPLICATE"),
        _access_row(ID="VISIT-OK"),
    ]
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [rows])
    monkeypatch.setattr(access_migration, "FORM_DEFINITIONS", {"visit": FORM})
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
    monkeypatch.setattr(importer, "fetch_visit_residents", lambda _ptids: {9001: _resident(9001)})
    monkeypatch.setattr(
        store, "access_source_ids",
        lambda source_ids: existing_source_ids.intersection(source_ids),
    )

    def save_rows(rows_to_save, _form_type, **_kwargs):
        existing_source_ids.update(row["source_id"] for row in rows_to_save)
        return len(rows_to_save)

    monkeypatch.setattr(store, "import_access_rows", save_rows)

    assert access_migration.run(Path("fictional.mdb"), forms=(FORM,)) == 0
    first_output = capsys.readouterr().out
    assert access_migration.run(Path("fictional.mdb"), forms=(FORM,)) == 0
    second_output = capsys.readouterr().out

    duplicate_count = "  Access ID重複: 2件"
    assert duplicate_count in first_output
    assert duplicate_count in second_output


def test_visit_import_runs_without_confirmation_initializes_db_and_skips_duplicates_on_rerun(
    monkeypatch, capsys,
):
    test_ptid = 9_000_000_421
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[_access_row()]])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: {421: [test_ptid]},
    )
    monkeypatch.setattr(
        importer, "fetch_visit_residents",
        lambda _ptids: {test_ptid: _resident(test_ptid)},
    )
    monkeypatch.setattr(builtins, "input", lambda *_args: pytest.fail("confirmation must not be requested"))
    init_calls = []
    real_init = db.init_app_db
    monkeypatch.setattr(db, "init_app_db", lambda: init_calls.append(True) or real_init())

    try:
        first = access_import.run(Path("fictional.mdb"))
        first_out = capsys.readouterr().out
        second = access_import.run(Path("fictional.mdb"))
        capsys.readouterr()

        assert first == 0
        assert second == 0
        assert len(init_calls) == 2
        assert "421" not in first_out
        assert "Access name must not be used" not in first_out
        assert len(store.list_for_resident(test_ptid)) == 1
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE ptid = %s", (test_ptid,))


def test_visit_import_main_logs_results_errors_and_never_writes_pii_or_passwords(monkeypatch, tmp_path):
    monkeypatch.setattr(access_migration, "FORM_DEFINITIONS", {key: FORM_DEFINITIONS[key] for key in ("visit", "admission")})
    monkeypatch.setenv("APP_DB_PASSWORD", "SecretVisitAppPw")
    monkeypatch.setenv("IMEDIC_DB_PASSWORD", "SecretVisitImedicPw")
    mdb_path = tmp_path / "visit.mdb"
    mdb_path.write_bytes(b"placeholder")
    log_path = tmp_path / "esona.log"
    test_ptid = 9_000_008_803

    bad_row = _access_row(
        ID="SECRET-VISIT-ID-01",
        利用者ID=8803,
        氏名="秘匿受診氏名",
        フロア="秘匿フロア",
        病院名="秘匿病院名",
        受診内容="秘匿受診内容",
        備考="秘匿備考欄",
        入力者名="秘匿入力職員",
        送迎方法="未対応の送迎値",
    )
    valid_row = _access_row(
        ID="SECRET-VISIT-ID-02",
        利用者ID=8803,
        氏名="秘匿受診氏名",
        フロア="秘匿フロア",
        病院名="秘匿病院名",
        受診内容="秘匿受診内容",
        備考="秘匿備考欄",
        入力者名="秘匿入力職員",
    )
    resident = Imported(
        basic={"ptid": test_ptid, "name": "秘匿iMedic氏名"},
        diseases=[],
        items={
            VisitImportKey.RESIDENT_ID: ImportedValue(test_ptid, "2026-11-20", "利用者台帳", status="present"),
            VisitImportKey.RESIDENT_NAME: ImportedValue("秘匿iMedic氏名", "2026-11-20", "利用者台帳", status="present"),
            VisitImportKey.RESIDENT_FLOOR: ImportedValue("秘匿iMedicフロア", "2026-11-22", "病床配置", status="present"),
        },
    )
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[bad_row, valid_row], [], []])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: {8803: [test_ptid]},
    )
    monkeypatch.setattr(
        importer, "fetch_visit_residents",
        lambda _ptids: {test_ptid: resident},
    )
    monkeypatch.setattr(access_migration, "_choose_forms", lambda: tuple(access_migration.FORM_DEFINITIONS.values()))
    monkeypatch.setattr(access_migration, "_prepare_access_runtime", lambda *_args: None)
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "access_source_ids", lambda _ids: set())
    monkeypatch.setattr(store, "existing_external_record_keys", lambda *_args: set())
    monkeypatch.setattr(store, "import_access_rows", lambda rows, *_args, **_kwargs: len(rows))

    ok_code = access_migration.main(["--path", str(mdb_path)], log_path=log_path)

    class FakeDbError(Exception):
        __module__ = "psycopg2.errors"
        pgcode = "42501"

    secret_name = "秘匿iMedic" + "氏名"
    secret_pw = "SecretVisit" + "AppPw"
    payload = f'permission denied; DETAIL: ("{secret_name}") {secret_pw}'

    def fail_save(_rows):
        raise FakeDbError(payload)

    monkeypatch.setattr(store, "import_access_rows", lambda rows, *_args, **_kwargs: fail_save(rows))
    err_code = access_migration.main(["--path", str(mdb_path)], log_path=log_path)

    assert ok_code == 0
    assert err_code == 1
    content = log_path.read_text(encoding="utf-8")
    assert content.count("Access帳票移行") == 2
    assert "SQLSTATE=42501" in content
    for forbidden in (
        "SecretVisitAppPw",
        "SecretVisitImedicPw",
        "SECRET-VISIT-ID-01",
        "SECRET-VISIT-ID-02",
        "8803",
        "9000008803",
        "秘匿受診氏名",
        "秘匿フロア",
        "秘匿病院名",
        "秘匿受診内容",
        "秘匿備考欄",
        "秘匿入力職員",
        "未対応の送迎値",
        "秘匿iMedic氏名",
        "秘匿iMedicフロア",
    ):
        assert forbidden not in content


def test_access_import_imports_out_of_hours_official_car_without_date_rejection(monkeypatch, capsys):
    test_ptid = 9_000_000_100
    resident = Imported(
        basic={"ptid": test_ptid}, diseases=[], items={
            VisitImportKey.RESIDENT_ID: ImportedValue(test_ptid, "2026-11-20", "利用者台帳", status="present"),
            VisitImportKey.RESIDENT_NAME: ImportedValue("開発用花子", "2026-11-20", "利用者台帳", status="present"),
            VisitImportKey.RESIDENT_FLOOR: ImportedValue("2階", "2026-11-22", "病床配置", status="present"),
        },
    )
    rows = [
        _access_row(
            ID="FICTIONAL-EARLY", 利用者ID=100, 送迎方法="公用車あり",
            受診日=dt.datetime(2026, 12, 3), 予定月=None,
            出発時間=dt.datetime(2026, 12, 3, 7, 45),
        ),
        _access_row(
            ID="FICTIONAL-LATE", 利用者ID=100, 送迎方法="公用車あり",
            受診日=dt.datetime(2026, 12, 4), 予定月=None,
            出発時間=dt.datetime(2026, 12, 4, 17, 30),
        ),
    ]
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [rows])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: {100: [test_ptid]},
    )
    monkeypatch.setattr(importer, "fetch_visit_residents", lambda _ptids: {test_ptid: resident})
    try:
        result = access_import.run(Path("fictional.mdb"))
        capsys.readouterr()
        saved = store.list_for_resident(test_ptid)

        assert result == 0
        by_date = {item["field_values"]["visit_date"]: item["field_values"] for item in saved}
        assert set(by_date) == {"2026-12-03", "2026-12-04"}
        assert by_date["2026-12-03"]["transport"] == "公用車あり"
        assert by_date["2026-12-03"]["departure_time"] == "07:45"
        assert by_date["2026-12-04"]["transport"] == "公用車あり"
        assert by_date["2026-12-04"]["departure_time"] == "17:30"
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE ptid = %s", (test_ptid,))


def test_access_import_rejects_invalid_date_rows_without_saving(monkeypatch, capsys):
    test_ptid = 9_000_000_101
    resident = Imported(
        basic={"ptid": test_ptid}, diseases=[], items={
            VisitImportKey.RESIDENT_ID: ImportedValue(test_ptid, "2026-11-20", "利用者台帳", status="present"),
            VisitImportKey.RESIDENT_NAME: ImportedValue("開発用花子", "2026-11-20", "利用者台帳", status="present"),
            VisitImportKey.RESIDENT_FLOOR: ImportedValue("2階", "2026-11-22", "病床配置", status="present"),
        },
    )
    rows = [
        _access_row(
            ID="FICTIONAL-NO-DATE", 利用者ID=101, 送迎方法="公用車あり",
            受診日=None, 予定月=None,
            出発時間=dt.datetime(2026, 12, 5, 9, 0),
        ),
        _access_row(
            ID="FICTIONAL-BAD-DATE", 利用者ID=101, 送迎方法="公用車あり",
            受診日="2026-12-06", 予定月=None,
            出発時間=dt.datetime(2026, 12, 6, 9, 0),
        ),
    ]
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [rows])
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _ids: {101: [test_ptid]},
    )
    monkeypatch.setattr(importer, "fetch_visit_residents", lambda _ptids: {test_ptid: resident})
    db.init_app_db()

    try:
        result = access_import.run(Path("fictional.mdb"))
        capsys.readouterr()

        assert result == 0
        assert store.list_for_resident(test_ptid) == []
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE ptid = %s", (test_ptid,))


def test_calendar_registry_entry_uses_shared_route_and_declared_display_fields(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    declaration = CalendarDefinition(
        "probe", "宣言だけのカレンダー", "visit", "written_on", "planned_month", "hospital", ("hospital",),
    )
    monkeypatch.setitem(main.CALENDARS, declaration.key, declaration)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: _resident())
    monkeypatch.setattr(main, "_prefill_writer", lambda *args, **kwargs: {})
    monkeypatch.setattr(main.store, "latest", lambda *_: None)
    db.init_app_db()
    summary_id = store.create(
        "visit", 9_000_000_057,
        {"written_on": "2026-11-25", "planned_month": None, "hospital": "宣言から表示"},
        {"basic": {"ptid": 9_000_000_057}, "diseases": []},
    )

    from fastapi.testclient import TestClient
    try:
        with TestClient(main.app) as client:
            response = client.get("/calendars/probe?month=2001-01")
            month_response = client.get("/calendars/probe/month?month=2026-11")
            form_response = client.get("/calendars/probe/new/7341?calendar_dialog=1&on=2026-11-25")

        assert response.status_code == 200
        assert month_response.status_code == 200
        assert form_response.status_code == 200
        assert 'name="written_on" value="2026-11-25"' in form_response.text
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE id = %s", (summary_id,))


def test_calendar_month_starts_on_sunday_groups_dates_and_shows_undated_items():
    definition = CalendarDefinition(
        "probe", "試験カレンダー", "visit", "visit_date", "planned_month", "departure_time", (),
    )
    rows = [
        {"id": 1, "field_values": {"visit_date": "2026-11-25"}},
        {"id": 2, "field_values": {"visit_date": None, "planned_month": "2026-11"}},
        {"id": 3, "field_values": {"visit_date": None, "planned_month": "2026-10"}},
    ]

    month = calendar_month(rows, definition, 2026, 11, dt.date(2026, 11, 25))
    dates = month_dates(2026, 11)

    assert len(dates) == 42
    assert dates[0] == dt.date(2026, 11, 1)
    assert dates[-1] == dt.date(2026, 12, 12)
    assert len(month["weeks"]) == 6 and month["weeks"][0][0]["date"] == dt.date(2026, 11, 1)
    today = next(cell for week in month["weeks"] for cell in week if cell["date"] == dt.date(2026, 11, 25))
    assert today["is_today"] and [row["id"] for row in today["summaries"]] == [1]
    assert [row["id"] for row in month["undated"]] == [2]


def test_imedic_calendar_month_keeps_all_entries_inside_the_selected_month():
    definition = ImedicCalendarDefinition("ss", "入所SSカレンダー")
    rows = [
        {"id": index, "calendar_date": "2026-09-30", "calendar_parts": [f"[S] 居室{index} 架空利用者"]}
        for index in range(1, 7)
    ] + [
        {"id": 7, "calendar_date": "2026-08-31", "calendar_parts": ["[新] 前月"]},
        {"id": 8, "calendar_date": "2026-10-01", "calendar_parts": ["[再] 翌月"]},
    ]

    month = calendar_month(rows, definition, 2026, 9, dt.date(2026, 9, 30))
    day = next(
        cell for week in month["weeks"] for cell in week
        if cell["date"] == dt.date(2026, 9, 30)
    )

    assert [row["id"] for row in day["summaries"]] == list(range(1, 7))
    assert all(cell["summaries"] == [] for week in month["weeks"] for cell in week if not cell["in_month"])
    assert month["undated"] == []


def test_calendar_keeps_all_same_day_appointments_in_the_printable_grid(monkeypatch):
    rows = [{
        "id": index, "ptid": 421,
        "field_values": {
            "visit_date": "2026-11-25", "resident_floor": "2階",
            "resident_name": f"架空利用者{index:02d}", "departure_time": f"{index:02d}:00",
        },
    } for index in range(1, 13)]
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main.store, "list_for_calendar", lambda *args: rows)

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        response = client.get("/calendars/visits/month?month=2026-11")

    assert response.status_code == 200
    for index in range(1, 13):
        assert f"架空利用者{index:02d}" in response.text
    assert response.text.count('class="calendar-entry"') == 12


def test_calendar_dialog_uses_shared_form_save_edit_and_delete_routes(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    imported = _resident()
    imported.basic["name"] = "開発用花子"
    saved = {
        "id": 501, "ptid": 421, "form_type": "visit", "version": 1,
        "field_values": {
            "resident_id": 421, "resident_name": "開発用花子", "resident_floor": "2階",
            "visit_date": "2026-12-03", "planned_month": None, "written_on": "2026-10-09",
            "writer": "架空職員", "writer_floor": None,
        },
        "field_provenance": {
            "resident_id": {"origin": "imedic", "recorded_on": "2026-11-20", "status": "present"},
            "resident_name": {"origin": "imedic", "recorded_on": "2026-11-20", "status": "present"},
            "resident_floor": {"origin": "imedic", "recorded_on": "2026-11-22", "status": "present"},
        },
        "imedic_snapshot": {"basic": {"ptid": 421, "name": "開発用花子"}, "diseases": []},
    }
    created = {}
    updated = {}
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: imported)
    monkeypatch.setattr(main, "_prefill_writer", lambda *args, **kwargs: {})
    monkeypatch.setattr(main.store, "latest", lambda *_: None)
    hospitals, _ = main.importer.fetch_visit_catalog()
    monkeypatch.setattr(main.store, "create", lambda *args: created.update({"args": args}) or saved["id"])
    monkeypatch.setattr(main.store, "get", lambda *_: saved)
    def update(*args, expected_version, cursor=None):
        updated["args"] = args
        saved["version"] = expected_version + 1

    monkeypatch.setattr(main.store, "update", update)
    monkeypatch.setattr(main.store, "delete", lambda *_, expected_version: True)

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        form_page = client.get("/calendars/visits/new/7341?calendar_dialog=1&on=2026-12-03")
        assert form_page.status_code == 200
        assert 'name="visit_date" value="2026-12-03"' in form_page.text
        assert "開発用花子" in form_page.text
        assert hospitals and hospitals[0] in form_page.text

        invalid = client.post("/visit/7341?calendar_dialog=1", data={
            "visit_date": "", "planned_month": "", "_provenance_state": "{}",
        })
        assert invalid.status_code == 422
        assert "args" not in created

        invalid_departure = client.post("/visit/7341?calendar_dialog=1", data={
            "visit_date": "2026-12-03", "transport": "公用車あり", "departure_time": "07:45",
            "_provenance_state": "{}",
        })
        assert invalid_departure.status_code == 422
        assert "args" not in created

        payload = {
            "visit_date": "2026-12-03", "planned_month": "2027-01", "written_on": "2026-10-09",
            "writer": "架空職員", "resident_id": "999999", "resident_name": "改ざん値", "resident_floor": "改ざん値",
            "_provenance_state": "{}",
        }
        saved_response = client.post("/visit/7341?calendar_dialog=1", data=payload)
        assert saved_response.status_code == 200
        assert saved_response.json()["print_url"] == "/visit/7341/501/print"
        assert saved_response.json()["edit_url"] == "/visit/7341/501"
        created_values = created["args"][2]
        created_provenance = created["args"][4]
        assert created_values["resident_id"] == "7341"
        assert created_values["resident_name"] == "開発用花子"
        assert created_values["resident_floor"] == "2階"
        assert created_values["planned_month"] is None
        assert created_provenance["resident_name"]["recorded_on"] == "2026-11-20"

        edit_page = client.get("/visit/7341/501?calendar_dialog=1")
        assert edit_page.status_code == 200
        payload["resident_name"] = "別の改ざん値"
        payload["_save_version"] = re.search(r'name="_save_version" value="(\d+)"', edit_page.text).group(1)
        update_response = client.post("/visit/7341/501?calendar_dialog=1", data=payload)
        assert update_response.status_code == 200
        assert updated["args"][1]["resident_name"] == "開発用花子"
        reopened = client.get("/visit/7341/501?calendar_dialog=1")
        version = re.search(r'name="_save_version" value="(\d+)"', reopened.text).group(1)
        removed = client.post("/calendars/visits/documents/501/delete", data={"_save_version": version})
        assert removed.status_code == 200 and removed.json() == {"deleted": True}


def _visit_nodes(nodes):
    for node in nodes:
        yield node
        yield from _visit_nodes(node.children)


def _visit_texts(document):
    texts = []
    for node in _visit_nodes(document.structure):
        if node.label:
            texts.append(node.label)
        if node.text:
            texts.append(node.text)
        if node.value_key and not node.choices:
            value = document.values.get(node.value_key)
            if value not in (None, ""):
                texts.append(str(value))
        for choice in node.choices:
            selected = bool(node.value_key) and document.values.get(node.value_key) == choice.value
            texts.extend(("■" if selected else "□", choice.label))
    return texts


def _visit_document(values, provenance=None):
    printable = print_layout.resolve(FORM.schema, FORM.print_sections, print_title=FORM.print_title)
    return FORM.build_print_document(printable, values, provenance)


def test_visit_print_writes_values_and_units_separately(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    values = {
        "visit_date": "2026-12-03", "departure_time": "09:45", "appointment_time": "10:30",
        "resident_id": 421, "resident_name": "開発用花子", "resident_floor": "2F",
        "transport": "自家用車", "wheelchair": "リクライニング車椅子",
        "hospital": "見本病院", "department": "内科", "written_on": "2026-11-26", "writer": "架空看護師",
    }
    saved = {
        "id": 501, "ptid": 421, "form_type": "visit", "version": 1, "written_on": None, "created_at": None,
        "field_values": values, "field_provenance": {},
        "imedic_snapshot": {"basic": {"ptid": 421}, "diseases": []},
    }
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main.store, "get", lambda *_: saved)

    from bs4 import BeautifulSoup
    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        response = client.get("/visit/7341/501/print")

    assert response.status_code == 200
    soup = BeautifulSoup(response.text, "html.parser")
    for prefix in ("transport", "appointment"):
        date_cell = soup.select_one(f'[data-print-id="{prefix}-visit-date"]')
        assert date_cell is not None
        assert [el.get_text() for el in date_cell.select('[data-print-role="value"]')] == ["2026", "12", "3", "木"]
        assert [el.get_text() for el in date_cell.select('[data-print-role="unit"]')] == ["年", "月", "日"]

        dep_cell = soup.select_one(f'[data-print-id="{prefix}-departure-time"]')
        assert dep_cell is not None
        assert [el.get_text() for el in dep_cell.select('[data-print-role="value"]')] == ["9", "45"]
        assert [el.get_text() for el in dep_cell.select('[data-print-role="unit"]')] == ["時", "分"]

        app_cell = soup.select_one(f'[data-print-id="{prefix}-appointment-time"]')
        assert app_cell is not None
        assert [el.get_text() for el in app_cell.select('[data-print-role="value"]')] == ["10", "30"]
        assert [el.get_text() for el in app_cell.select('[data-print-role="unit"]')] == ["時", "分"]

        floor_cell = soup.select_one(f'[data-print-id="{prefix}-resident-floor"]')
        assert floor_cell is not None
        assert floor_cell.select_one('[data-print-role="value"]').get_text() == "2"
        assert floor_cell.select_one('[data-print-role="unit"]').get_text() == "階"

        assert soup.select_one(f'[data-print-id="{prefix}-resident-id"] .print-value').get_text() == "7341"
        assert soup.select_one(f'[data-print-id="{prefix}-resident-name"] .print-value').get_text() == "開発用花子"
        assert soup.select_one(f'[data-print-id="{prefix}-hospital-name"] .print-value').get_text() == "見本病院"
        assert soup.select_one(f'[data-print-id="{prefix}-department-name"] .print-value').get_text() == "内科"

        transport_selected = [
            opt.select_one(".print-choice-label").get_text()
            for opt in soup.select(f'[data-print-id="{prefix}-transport-options"] .print-option')
            if opt.select_one(".print-choice-mark").get_text() == "■"
        ]
        assert transport_selected == ["自家用車"]
        wheelchair_selected = [
            opt.select_one(".print-choice-label").get_text()
            for opt in soup.select(f'[data-print-id="{prefix}-wheelchair-options"] .print-option')
            if opt.select_one(".print-choice-mark").get_text() == "■"
        ]
        assert wheelchair_selected == ["リクライニング車椅子"]

    assert soup.select_one('[data-print-id="visit-written-date"] .print-value').get_text() == "11/26"
    assert soup.select_one('[data-print-id="visit-written-by"] .print-value').get_text() == "架空看護師"
    assert soup.select_one('[data-print-id="written-date"] .print-value').get_text() == "11/26"
    assert soup.select_one('[data-print-id="writer-name"] .print-value').get_text() == "架空看護師"


def test_visit_print_does_not_print_the_hidden_helper_cells_of_the_paper_form():
    document = _visit_document({"wheelchair": "車椅子"})
    texts = _visit_texts(document)
    assert texts.count("車椅子") == 4                                   # 行の見出しと選択肢のラベルだけ（2枚分）。値を入れる作業用のセルは、印刷しない


def test_visit_print_remarks_render_each_non_empty_item_as_separate_cell(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    saved = {
        "id": 501, "ptid": 421, "form_type": "visit", "version": 1, "written_on": None, "created_at": None,
        "field_values": {
            "visit_date": "2026-12-03", "schedule_type": "緊急", "planned_month": "2027-01",
            "public_car_arranged": True, "family_meeting_place": "施設", "visit_reason": "架空の検査",
            "notes": "",
        },
        "field_provenance": {},
        "imedic_snapshot": {"basic": {"ptid": 421}, "diseases": []},
    }
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main.store, "get", lambda *_: saved)

    from bs4 import BeautifulSoup
    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        response = client.get("/visit/7341/501/print")

    assert response.status_code == 200
    soup = BeautifulSoup(response.text, "html.parser")
    text = soup.get_text()
    for left_out in ("緊急", "定期", "2027", "公用車の手配"):
        assert left_out not in text
    for prefix in ("transport", "appointment"):
        meeting = soup.select_one(f'[data-print-id="{prefix}-remarks-family-meeting-place"]')
        assert meeting is not None
        assert meeting.select_one(".print-value").get_text() == "施設"
        reason = soup.select_one(f'[data-print-id="{prefix}-remarks-visit-reason"]')
        assert reason is not None
        assert reason.select_one(".print-value").get_text() == "架空の検査"
        assert soup.select_one(f'[data-print-id="{prefix}-remarks-notes"]') is None


def test_report_footer_does_not_print_none_for_an_empty_writer():
    footer = main.templates.env.get_template("_ui.html").module.report_footer("2026-11-26", None, None)
    assert "None" not in footer




def test_dialog_form_prints_only_a_saved_visit_and_hides_the_source_of_access_values(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    saved = {
        "id": 501, "ptid": 421, "form_type": "visit", "version": 1,
        "field_values": {"visit_date": "2026-12-03", "hospital": "見本病院"},
        "field_provenance": {
            "hospital": {"origin": "access", "recorded_on": "2026-10-09",
                         "source_label": "Access 受診予定", "date_kind": "記録日", "status": "present", "note": ""},
            "resident_name": {"origin": "imedic", "recorded_on": "2026-11-20",
                              "source_label": "利用者台帳", "date_kind": "記録日", "status": "present", "note": ""},
        },
        "imedic_snapshot": {"basic": {"ptid": 421, "name": "開発用花子"}, "diseases": []},
    }
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: _resident())
    monkeypatch.setattr(main, "_prefill_writer", lambda *args, **kwargs: {})
    monkeypatch.setattr(main.store, "latest", lambda *_: None)
    monkeypatch.setattr(main.store, "get", lambda *_: saved)

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        edit = client.get("/visit/7341/501?calendar_dialog=1").text
        new = client.get("/visit/7341?calendar_dialog=1").text

    assert 'data-calendar-print="/visit/7341/501/print"' in edit
    assert 'data-calendar-print=""' in new
    assert "source-reference" not in edit                    # ID・氏名・フロアには取り込み元と記録日を書かない
    assert 'imported' in edit                                # 取り込んだ値の背景色は残る


def test_visit_input_is_one_untitled_table_with_the_planned_month_rule_and_without_the_legacy_item(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: _resident())
    monkeypatch.setattr(main, "_prefill_writer", lambda *args, **kwargs: {})
    monkeypatch.setattr(main.store, "latest", lambda *_: None)

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        page = client.get("/visit/7341?calendar_dialog=1").text

    assert 'class="section-heading"' not in page                       # 見出し「利用者」「受診予定」「記載」は出さない
    assert page.count('class="form-section"') == 1                     # 表は1つに連結する
    assert 'data-inactive-when="visit_date"' in page                   # 受診日があれば予定月は入力できない
    assert page.count("data-dialog-header") == 1                       # 利用者の情報は、見出しの行へ移す
    assert page.count('rows="1"') == 2 and page.count("data-autogrow") == 2   # 内容・備考は1行分から始まり、伸びる


def test_visit_print_does_not_write_the_source_or_date_of_stable_resident_values(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    values = {"visit_date": "2026-12-03", "resident_id": 421, "resident_name": "開発用花子", "resident_floor": "2階"}
    saved = {
        "id": 501, "ptid": 421, "form_type": "visit", "version": 1, "written_on": None, "created_at": None,
        "field_values": values,
        "field_provenance": {
            key: {"origin": "imedic", "recorded_on": "2026-11-20", "source_label": "利用者台帳",
                  "date_kind": "記録日", "status": "present", "note": ""}
            for key in ("resident_id", "resident_name", "resident_floor")
        },
        "imedic_snapshot": {"basic": {"ptid": 421}, "diseases": []},
    }
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main.store, "get", lambda *_: saved)

    from bs4 import BeautifulSoup
    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        response = client.get("/visit/7341/501/print")

    assert response.status_code == 200
    residents = BeautifulSoup(response.text, "html.parser").select(
        '[data-print-id="transport-visit-resident"], [data-print-id="appointment-visit-resident"]',
    )
    assert residents
    for resident in residents:
        text = resident.get_text()
        assert "開発用花子" in text
        assert not resident.select('[data-print-role="note"]')
        assert not [written for written in ("利用者台帳", "記録日", "11/20", "11月20日") if written in text]


def test_new_visit_does_not_carry_anything_over_from_the_previous_visit(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    previous = {
        "id": 500, "ptid": 421, "form_type": "visit", "written_on": dt.date(2026, 10, 7),
        "field_values": {"written_on": "2026-10-07", "writer": "前回の記載者", "writer_floor": "3階",
                         "hospital": "前回の病院", "visit_date": "2026-10-20"},
        "field_provenance": {}, "imedic_snapshot": {"basic": {"ptid": 421}, "diseases": []},
    }
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: _resident())
    monkeypatch.setattr(main, "_prefill_writer", lambda *args, **kwargs: {})
    monkeypatch.setattr(main.store, "latest", lambda *_: previous)
    monkeypatch.setattr(main.store, "get", lambda *_: previous)

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        page = client.get("/visit/7341?calendar_dialog=1").text

    assert "2026-10-07" not in page                                    # 記載日は前回の日付でなく、今日になる


def test_visit_times_are_chosen_from_quarter_hours_and_saved_odd_times_are_kept(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    saved = {
        "id": 501, "ptid": 421, "form_type": "visit", "version": 1,
        "field_values": {"visit_date": "2026-12-03", "departure_time": "10:10", "appointment_time": "18:30"},
        "field_provenance": {}, "imedic_snapshot": {"basic": {"ptid": 421}, "diseases": []},
    }
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: _resident())
    monkeypatch.setattr(main, "_prefill_writer", lambda *args, **kwargs: {})
    monkeypatch.setattr(main.store, "latest", lambda *_: None)
    monkeypatch.setattr(main.store, "get", lambda *_: saved)

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        page = client.get("/visit/7341/501?calendar_dialog=1").text

    assert 'type="time"' not in page                                   # 時刻は入力でなく、一覧から選ぶ
    departure = page.split('name="departure_time"')[1].split("</select>")[0]
    assert '<option value="07:00">7:00</option>' in departure and '<option value="19:00">19:00</option>' in departure
    assert "06:45" not in departure and "19:15" not in departure and "07:01" not in departure
    assert "data-slots-rule" in departure and "byValue" in departure     # 公用車のときは、一覧を 8:30〜17:00 に切り替える（切り替えは form.test.js）
    assert '<option value="10:10" selected>10:10</option>' in departure   # 保存済みの15分刻みでない時刻は、そのまま残す
    appointment = page.split('name="appointment_time"')[1].split("</select>")[0]
    assert '<option value="17:30">17:30</option>' in appointment and "17:45" not in appointment   # 予約時間は 17:30 まで
    assert '<option value="18:30" selected>18:30</option>' in appointment  # 範囲外の時刻も、そのまま残す


def test_time_slots_run_every_step_from_start_to_end_inclusive():
    from app.forms.form_schema import time_slots

    slots = time_slots("08:30", "17:00", 15)
    assert slots[:3] == ("08:30", "08:45", "09:00") and slots[-2:] == ("16:45", "17:00")
    assert len(slots) == 35


def test_official_car_departure_must_be_between_8_30_and_17_00_but_other_transport_may_leave_earlier():
    def errors(transport, departure):
        return FORM.validate({"visit_date": "2026-12-03", "transport": transport, "departure_time": departure})

    assert "departure_time" in errors("公用車あり", "08:00")
    assert "departure_time" in errors("公用車あり", "17:15")
    assert "departure_time" not in errors("公用車あり", "08:30")
    assert "departure_time" not in errors("公用車あり", "17:00")
    assert "departure_time" not in errors("公用車あり", "09:40")        # 15分刻みでない保存済みの時刻は、範囲内なら止めない
    assert "departure_time" not in errors("家族送迎", "07:30")          # 自家用車・介護タクシーなどは、この限りではない
    assert "departure_time" not in errors("", "07:30")                  # 送迎方法が未選択のときも止めない


def test_transport_row_comes_before_the_time_row_because_the_time_choices_depend_on_it(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: _resident())
    monkeypatch.setattr(main, "_prefill_writer", lambda *args, **kwargs: {})
    monkeypatch.setattr(main.store, "latest", lambda *_: None)

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        page = client.get("/visit/7341?calendar_dialog=1").text

    assert page.index('name="transport"') < page.index('name="departure_time"')


def test_visit_form_locks_everything_after_the_category_row_until_it_is_chosen_and_urgent_has_no_appointment(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: _resident())
    monkeypatch.setattr(main, "_prefill_writer", lambda *args, **kwargs: {})
    monkeypatch.setattr(main.store, "latest", lambda *_: None)

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        page = client.get("/visit/7341?calendar_dialog=1").text

    assert page.count('data-gated-by="schedule_type transport"') == 6     # 時間・受診先・内容・同行・補足・記載
    assert page.index('data-gated-by=') > page.index('name="transport"')  # 区分・送迎の行そのものは、鍵がかからない
    appointment = page.split('name="appointment_time"')[1].split(">")[0]
    assert 'data-inactive-when="schedule_type"' in appointment and "data-inactive-values" in appointment


def test_visit_input_offers_the_three_transports_and_has_no_writer_floor(monkeypatch, resident_id_rows):
    resident_id_rows([(421, "7341"), (9_000_000_057, "7342")])
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    monkeypatch.setattr(main, "_fetch_for_form", lambda *_: _resident())
    monkeypatch.setattr(main.store, "latest", lambda *_: None)
    monkeypatch.setattr(main, "_operator", lambda *_: {
        "display_name": "架空看護師", "default_ward": "新館2Fフロア", "terminal_name": "端末", "occurred_at": "2026-11-26T09:00"})

    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        page = client.get("/visit/7341?calendar_dialog=1").text

    transports = [value for value in re.findall(r'name="transport" value="([^"]*)"', page) if value]
    assert transports == ["公用車あり", "自家用車", "介護タクシー"]              # 救急車・家族送迎・その他は選択肢に出ない
    assert "架空看護師" in page                                               # 記載者の名前の初期値は、これまでどおり入る
