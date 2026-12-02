from __future__ import annotations

import datetime as dt
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import access_reader


def test_reader_restores_access_types_from_json_pipe(monkeypatch, tmp_path):
    python_exe = tmp_path / "python.exe"
    python_exe.touch()
    monkeypatch.setattr(access_reader, "ACCESS_PYTHON", python_exe)
    spec = {
        "table": "受診予定",
        "schema_columns": ["ID", "日付", "date_only", "time_only", "enabled", "missing", "empty", "text"],
        "select_columns": ["ID", "日付", "date_only", "time_only", "enabled", "missing", "empty", "text"],
    }

    def run(command, **kwargs):
        if kwargs.get("text"):
            raise UnicodeDecodeError("utf-8", b"\x8d", 0, 1, "invalid stderr byte")
        request = json.loads(kwargs["input"].decode("utf-8"))
        assert command[0] == str(python_exe)
        assert request["path"].endswith("fictional.mdb")
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({
                "tables": [[{
                    "ID": 42,
                    "日付": {"__esona_type__": "datetime", "value": "2026-12-03T08:15:00"},
                    "date_only": {"__esona_type__": "date", "value": "2026-12-03"},
                    "time_only": {"__esona_type__": "time", "value": "08:15:00"},
                    "enabled": True,
                    "missing": None,
                    "empty": "",
                    "text": "合成データ",
                }]]
            }, ensure_ascii=False).encode("utf-8"),
            stderr=b"\x8d",
        )

    monkeypatch.setattr(access_reader.subprocess, "run", run)

    rows = access_reader.read_tables(Path("fictional.mdb"), [spec])

    assert rows == [[{
        "ID": 42,
        "日付": dt.datetime(2026, 12, 3, 8, 15),
        "date_only": dt.date(2026, 12, 3),
        "time_only": dt.time(8, 15),
        "enabled": True,
        "missing": None,
        "empty": "",
        "text": "合成データ",
    }]]


def test_reader_child_uses_utf8_for_japanese_request_and_response(monkeypatch):
    request = {
        "path": "C:/temporary/合成.mdb",
        "tables": [{"table": "受診予定", "schema_columns": ["表示"], "select_columns": ["表示"]}],
    }
    input_buffer = io.BytesIO(json.dumps(request, ensure_ascii=False).encode("utf-8"))
    output_buffer = io.BytesIO()
    monkeypatch.setattr(access_reader.sys, "stdin", io.TextIOWrapper(input_buffer, encoding="cp932"))
    monkeypatch.setattr(access_reader.sys, "stdout", io.TextIOWrapper(output_buffer, encoding="cp932"))

    def read_tables(path, specs):
        assert path == request["path"]
        assert specs == request["tables"]
        return [[{"表示": "合成データ"}]]

    monkeypatch.setattr(access_reader, "_read_tables", read_tables)

    result = access_reader.main()
    access_reader.sys.stdout.flush()
    output_buffer.seek(0)
    response = json.loads(output_buffer.read().decode("utf-8"))

    assert result == 0
    assert response == {"tables": [[{"表示": "合成データ"}]]}


def test_child_opens_access_readonly_and_reads_the_selected_columns(monkeypatch):
    spec = {
        "table": "受診予定",
        "schema_columns": ["ID", "利用者ID", "氏名"],
        "select_columns": ["ID", "利用者ID"],
    }
    statements = []
    connect_options = []

    class Cursor:
        description = [("ID",), ("利用者ID",)]

        def columns(self, *, table):
            assert table == spec["table"]
            return [SimpleNamespace(column_name=name) for name in spec["schema_columns"]]

        def execute(self, statement):
            statements.append(statement)

        def fetchall(self):
            return [(701, 421)]

    class Connection:
        closed = False

        def cursor(self):
            return Cursor()

        def close(self):
            self.closed = True

    class OdbcError(Exception):
        pass

    connection = Connection()

    def connect(connection_string, *, readonly, timeout):
        connect_options.append((connection_string, readonly, timeout))
        return connection

    pyodbc = SimpleNamespace(
        Error=OdbcError,
        drivers=lambda: ["Microsoft Access Driver (*.mdb, *.accdb)"],
        connect=connect,
    )
    monkeypatch.setitem(sys.modules, "pyodbc", pyodbc)

    rows = access_reader._read_tables("fictional.mdb", [spec])

    assert connect_options == [(
        "DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=fictional.mdb;",
        True,
        10,
    )]
    assert statements == ['SELECT "ID", "利用者ID" FROM "受診予定"']
    assert rows == [[{"ID": 701, "利用者ID": 421}]]
    assert connection.closed


@pytest.mark.parametrize(
    "driver",
    ["Microsoft Access Driver (*.mdb)", "Microsoft Access Driver (*.mdb, *.accdb)"],
)
def test_reader_accepts_both_mdb_driver_names(driver):
    pyodbc = SimpleNamespace(drivers=lambda: [driver])

    assert access_reader._driver_name(pyodbc) == driver


def test_reader_reports_missing_mdb_driver_in_japanese():
    pyodbc = SimpleNamespace(drivers=lambda: ["Microsoft Excel Driver (*.xls)"])

    with pytest.raises(access_reader.AccessReadError, match="32ビットの Microsoft Access ODBC ドライバー"):
        access_reader._driver_name(pyodbc)


@pytest.mark.parametrize("importer", [
    pytest.param("visit", id="visit-import"),
    pytest.param("admission", id="admission-import"),
])
def test_missing_driver_response_stops_both_importers_before_database_writes(
    monkeypatch, tmp_path, importer,
):
    from app import access_admission_import, access_import, db, store

    python_exe = tmp_path / "python.exe"
    python_exe.touch()
    monkeypatch.setattr(access_reader, "ACCESS_PYTHON", python_exe)
    monkeypatch.setattr(
        access_reader.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1,
            stdout=json.dumps({
                "error": "32ビットの Microsoft Access ODBC ドライバーがありません。*.mdb に対応するドライバーを確認してください。"
            }, ensure_ascii=False).encode("utf-8"),
            stderr=b"",
        ),
    )
    writes = []
    monkeypatch.setattr(db, "init_app_db", lambda: writes.append("init"))
    monkeypatch.setattr(store, "import_access_rows", lambda *_args, **_kwargs: writes.append("save"))
    run = access_import.run if importer == "visit" else access_admission_import.run

    with pytest.raises(access_reader.AccessReadError, match="32ビットの Microsoft Access ODBC ドライバー"):
        run(Path("fictional.mdb"))

    assert writes == []


def test_missing_runtime_stops_visit_import_before_database_writes(monkeypatch):
    from app import access_import, db, store

    monkeypatch.setattr(access_reader, "ACCESS_PYTHON", Path("missing-runtime/python.exe"))
    writes = []
    monkeypatch.setattr(db, "init_app_db", lambda: writes.append("init"))
    monkeypatch.setattr(store, "import_access_rows", lambda *_args, **_kwargs: writes.append("save"))

    with pytest.raises(access_reader.AccessReadError, match="32ビット Python がありません"):
        access_import.run(Path("fictional.mdb"))

    assert writes == []


def test_missing_runtime_stops_admission_import_before_database_writes(monkeypatch):
    from app import access_admission_import, db, store

    monkeypatch.setattr(access_reader, "ACCESS_PYTHON", Path("missing-runtime/python.exe"))
    writes = []
    monkeypatch.setattr(db, "init_app_db", lambda: writes.append("init"))
    monkeypatch.setattr(store, "import_access_rows", lambda *_args, **_kwargs: writes.append("save"))

    with pytest.raises(access_reader.AccessReadError, match="32ビット Python がありません"):
        access_admission_import.run(Path("fictional.mdb"))

    assert writes == []
