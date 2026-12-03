from __future__ import annotations

import datetime as dt
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import access_reader


def _run_child_reader(monkeypatch, request):
    input_buffer = io.BytesIO(json.dumps(request, ensure_ascii=False).encode("utf-8"))
    output_buffer = io.BytesIO()
    monkeypatch.setattr(access_reader.sys, "stdin", io.TextIOWrapper(input_buffer, encoding="cp932"))
    monkeypatch.setattr(access_reader.sys, "stdout", io.TextIOWrapper(output_buffer, encoding="cp932"))
    status = access_reader.main()
    access_reader.sys.stdout.flush()
    output_buffer.seek(0)
    return status, json.loads(output_buffer.read().decode("utf-8"))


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
    assert response == {"tables": [[{"表示": "合成データ"}]], "replacements": []}


def test_odbc_failure_keeps_only_structured_diagnostics_in_batch_log(
    monkeypatch, tmp_path,
):
    from app import batch_log

    spec = {
        "table": "受診予定",
        "schema_columns": ["利用者番号", "氏名"],
        "select_columns": ["利用者番号", "氏名"],
    }

    class FakeOdbcError(Exception):
        pass

    class Cursor:
        description = [("利用者番号",), ("氏名",)]

        def columns(self, *, table):
            return [SimpleNamespace(column_name=name) for name in spec["schema_columns"]]

        def execute(self, _statement):
            raise FakeOdbcError(
                "42S02",
                "[42S02] Cannot find table '架空秘匿氏名 764321'. "
                "File C:\\private\\施設mdb\\source.mdb value 998877 (-1305) (SQLExecDirectW)",
            )

    class Connection:
        def setdecoding(self, *_args, **_kwargs):
            pass

        def add_output_converter(self, *_args):
            pass

        def cursor(self):
            return Cursor()

        def close(self):
            pass

    pyodbc = SimpleNamespace(
        Error=FakeOdbcError,
        SQL_CHAR=1,
        SQL_VARCHAR=12,
        SQL_LONGVARCHAR=-1,
        SQL_WCHAR=-8,
        SQL_WVARCHAR=-9,
        SQL_WLONGVARCHAR=-10,
        drivers=lambda: ["Microsoft Access Driver (*.mdb)"],
        connect=lambda *_args, **_kwargs: Connection(),
    )
    monkeypatch.setitem(sys.modules, "pyodbc", pyodbc)

    request = {"path": "C:/fictional.mdb", "tables": [spec]}
    status, child_response = _run_child_reader(monkeypatch, request)
    assert status == 1
    diagnostic = child_response["error"]["diagnostic"]
    assert diagnostic["error_type"] == "FakeOdbcError"
    assert diagnostic["sqlstate"] == "42S02"
    assert diagnostic["native_error"] == -1305
    assert diagnostic["stage"] == "Access表データの読み取り"
    assert diagnostic["table"] == "受診予定"
    assert diagnostic["columns"] == spec["select_columns"]
    assert "driver_message" not in diagnostic

    python_exe = tmp_path / "python.exe"
    python_exe.touch()
    monkeypatch.setattr(access_reader, "ACCESS_PYTHON", python_exe)
    monkeypatch.setattr(
        access_reader.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1,
            stdout=json.dumps(child_response, ensure_ascii=False).encode("utf-8"),
            stderr=b"",
        ),
    )
    log_path = tmp_path / "esona.log"
    with batch_log.BatchLogger("Access帳票移行", log_path, app_root=tmp_path) as log:
        log.set_stage("Accessファイルの読み取り")
        try:
            access_reader.read_tables(Path("fictional.mdb"), [spec])
        except access_reader.AccessReadError as error:
            log.record_failure(error)
        else:
            pytest.fail("ODBC の失敗が AccessReadError になりませんでした")

    content = log_path.read_text(encoding="utf-8")
    assert "失敗段階: Access表データの読み取り" in content
    assert "エラー種別: FakeOdbcError" in content
    assert "SQLSTATE=42S02" in content
    assert "ODBC番号=-1305" in content
    assert "表=受診予定" in content
    assert "列=利用者番号, 氏名" in content
    assert "Cannot find table" not in content
    assert "架空秘匿氏名" not in content
    assert "764321" not in content
    assert "998877" not in content
    assert "C:\\private\\施設mdb" not in content


def test_child_reports_missing_access_columns(monkeypatch):
    spec = {
        "table": "架空帳票",
        "schema_columns": ["ID", "存在しない列"],
        "select_columns": ["ID", "存在しない列"],
    }

    class FakeOdbcError(Exception):
        pass

    class Cursor:
        def columns(self, *, table):
            assert table == spec["table"]
            return [SimpleNamespace(column_name="ID")]

    class Connection:
        def setdecoding(self, *_args, **_kwargs):
            pass

        def add_output_converter(self, *_args):
            pass

        def cursor(self):
            return Cursor()

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "pyodbc", SimpleNamespace(
        Error=FakeOdbcError,
        SQL_CHAR=1,
        SQL_VARCHAR=12,
        SQL_LONGVARCHAR=-1,
        SQL_WCHAR=-8,
        SQL_WVARCHAR=-9,
        SQL_WLONGVARCHAR=-10,
        drivers=lambda: ["Microsoft Access Driver (*.mdb)"],
        connect=lambda *_args, **_kwargs: Connection(),
    ))
    status, response = _run_child_reader(
        monkeypatch, {"path": "C:/fictional.mdb", "tables": [spec]},
    )

    assert status == 1
    assert response["error"]["diagnostic"] == {
        "error_type": "AccessColumnMissing",
        "sqlstate": None,
        "native_error": None,
        "stage": "Access表の列定義確認",
        "table": "架空帳票",
        "columns": ["存在しない列"],
    }


@pytest.mark.parametrize(
    ("odbc_message", "native_error"),
    [
        (
            "[HY000] Not an Access database 'C:\\private\\wrong.mdb' "
            "resident 442211 (-1004) (SQLDriverConnect)",
            -1004,
        ),
        (
            "[HY000] Database is locked by '架空秘匿氏名' at C:\\private\\locked.mdb "
            "resident 553322 (-3045) (SQLDriverConnect)",
            -3045,
        ),
    ],
    ids=["not-an-access-file", "file-in-use"],
)
def test_access_open_failures_reach_the_log_without_driver_messages_or_private_values(
    monkeypatch, tmp_path, odbc_message, native_error,
):
    from app import batch_log

    spec = {"table": "受診予定", "schema_columns": ["ID"], "select_columns": ["ID"]}

    class FakeOdbcError(Exception):
        pass

    def connect(*_args, **_kwargs):
        raise FakeOdbcError("HY000", odbc_message)

    monkeypatch.setitem(sys.modules, "pyodbc", SimpleNamespace(
        Error=FakeOdbcError,
        SQL_CHAR=1,
        SQL_VARCHAR=12,
        SQL_LONGVARCHAR=-1,
        SQL_WCHAR=-8,
        SQL_WVARCHAR=-9,
        SQL_WLONGVARCHAR=-10,
        drivers=lambda: ["Microsoft Access Driver (*.mdb)"],
        connect=connect,
    ))
    status, child_response = _run_child_reader(
        monkeypatch, {"path": "C:/fictional.mdb", "tables": [spec]},
    )
    assert status == 1
    assert child_response["error"]["diagnostic"]["stage"] == "Accessファイルを開く"
    assert child_response["error"]["diagnostic"]["native_error"] == native_error

    python_exe = tmp_path / "python.exe"
    python_exe.touch()
    monkeypatch.setattr(access_reader, "ACCESS_PYTHON", python_exe)
    monkeypatch.setattr(
        access_reader.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1,
            stdout=json.dumps(child_response, ensure_ascii=False).encode("utf-8"),
            stderr=b"",
        ),
    )
    log_path = tmp_path / "esona.log"
    with batch_log.BatchLogger("Access帳票移行", log_path, app_root=tmp_path) as log:
        try:
            access_reader.read_tables(Path("fictional.mdb"), [spec])
        except access_reader.AccessReadError as error:
            log.record_failure(error)
        else:
            pytest.fail("開く際の ODBC エラーが AccessReadError になりませんでした")

    content = log_path.read_text(encoding="utf-8")
    assert "失敗段階: Accessファイルを開く" in content
    assert "エラー種別: FakeOdbcError" in content
    assert "SQLSTATE=HY000" in content
    assert f"ODBC番号={native_error}" in content
    assert "Database is locked by" not in content
    assert "Not an Access database" not in content
    assert "架空秘匿氏名" not in content
    assert "442211" not in content
    assert "553322" not in content
    assert "C:\\private" not in content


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

        def __init__(self):
            self.decodings = []
            self.converters = {}

        def setdecoding(self, sqltype, *, encoding):
            self.decodings.append((sqltype, encoding))

        def add_output_converter(self, sqltype, converter):
            self.converters[sqltype] = converter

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
        SQL_CHAR=1,
        SQL_VARCHAR=12,
        SQL_LONGVARCHAR=-1,
        SQL_WCHAR=-8,
        SQL_WVARCHAR=-9,
        SQL_WLONGVARCHAR=-10,
        drivers=lambda: ["Microsoft Access Driver (*.mdb, *.accdb)"],
        connect=connect,
    )
    monkeypatch.setitem(sys.modules, "pyodbc", pyodbc)

    rows = access_reader._read_tables("fictional.mdb", [spec])

    assert connection.decodings == [(1, "cp932")]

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
                "error": {
                    "message": "32ビットの Microsoft Access ODBC ドライバーがありません。",
                    "diagnostic": {
                        "error_type": "AccessDriverNotFound",
                        "stage": "ODBCドライバーの確認",
                        "sqlstate": None,
                        "native_error": None,
                        "table": None,
                        "columns": [],
                    },
                }
            }, ensure_ascii=False).encode("utf-8"),
            stderr=b"",
        ),
    )
    writes = []
    monkeypatch.setattr(db, "init_app_db", lambda: writes.append("init"))
    monkeypatch.setattr(store, "import_access_rows", lambda *_args, **_kwargs: writes.append("save"))
    run = access_import.run if importer == "visit" else access_admission_import.run

    with pytest.raises(access_reader.AccessReadError) as error:
        run(Path("fictional.mdb"))

    assert error.value.diagnostic["error_type"] == "AccessDriverNotFound"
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


def test_child_replaces_undecodable_access_text_and_counts_it_per_column(monkeypatch):
    spec = {
        "table": "架空帳票",
        "schema_columns": ["ID", "備考", "メモ"],
        "select_columns": ["ID", "備考", "メモ"],
    }
    connection_holder = {}

    class Cursor:
        description = [("ID",), ("備考",), ("メモ",)]

        def columns(self, *, table):
            return [SimpleNamespace(column_name=name) for name in spec["schema_columns"]]

        def execute(self, _statement):
            pass

        def fetchall(self):
            converters = connection_holder["connection"].converters
            narrow = converters[12]
            wide = converters[-10]
            return [
                (1, narrow("架空".encode("cp932") + b"\x81"), wide("正常".encode("utf-16-le"))),
                (2, narrow(None), wide(b"\x00\xd8")),
                (3, narrow("架空".encode("cp932")), wide("架空".encode("utf-16-le"))),
            ]

    class Connection:
        def __init__(self):
            self.converters = {}

        def setdecoding(self, *_args, **_kwargs):
            pass

        def add_output_converter(self, sqltype, converter):
            self.converters[sqltype] = converter

        def cursor(self):
            return Cursor()

        def close(self):
            pass

    def connect(*_args, **_kwargs):
        connection_holder["connection"] = Connection()
        return connection_holder["connection"]

    class OdbcError(Exception):
        pass

    monkeypatch.setitem(sys.modules, "pyodbc", SimpleNamespace(
        Error=OdbcError,
        SQL_CHAR=1,
        SQL_VARCHAR=12,
        SQL_LONGVARCHAR=-1,
        SQL_WCHAR=-8,
        SQL_WVARCHAR=-9,
        SQL_WLONGVARCHAR=-10,
        drivers=lambda: ["Microsoft Access Driver (*.mdb)"],
        connect=connect,
    ))

    tables = access_reader._read_tables("fictional.mdb", [spec])

    assert tables[0][0]["備考"] == "架空\ufffd"
    assert tables[0][1]["備考"] is None
    assert tables[0][1]["メモ"] == "\ufffd"
    assert tables[0][2] == {"ID": 3, "備考": "架空", "メモ": "架空"}
    assert access_reader._count_replacements([spec], tables) == [
        {"table": "架空帳票", "column": "備考", "count": 1},
        {"table": "架空帳票", "column": "メモ", "count": 1},
    ]


def test_parent_reports_replacements_and_rejects_unknown_columns():
    spec = {"table": "架空帳票", "schema_columns": ["備考"], "select_columns": ["備考"]}

    assert access_reader._validated_replacements(
        [{"table": "架空帳票", "column": "備考", "count": 2}], [spec],
    ) == [("架空帳票", "備考", 2)]
    assert access_reader._validated_replacements(None, [spec]) == []
    with pytest.raises(access_reader.AccessReadError):
        access_reader._validated_replacements(
            [{"table": "架空帳票", "column": "無い列", "count": 2}], [spec],
        )
