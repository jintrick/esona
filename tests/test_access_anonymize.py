"""Access anonymization contracts using synthetic rows and an in-memory ODBC fixture."""
from __future__ import annotations

import copy
import csv
import datetime as dt
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import access_anonymize


def _column(name: str, data_type: int, type_name: str, size: int = 255) -> SimpleNamespace:
    return SimpleNamespace(
        column_name=name, data_type=data_type, type_name=type_name,
        column_size=size, decimal_digits=0, nullable=1, is_autoincrement="NO",
    )


def _catalog():
    columns = {
        "受診予定": [
            _column("ID", access_anonymize.SQL_VARCHAR, "varchar", 64),
            _column("利用者ID", access_anonymize.SQL_INTEGER, "integer", 4),
            _column("氏名", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("定期か緊急", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("受診日", access_anonymize.SQL_TIMESTAMP, "datetime", 8),
            _column("予定月", access_anonymize.SQL_TIMESTAMP, "datetime", 8),
            _column("病院名", access_anonymize.SQL_VARCHAR, "varchar"),
        ],
        "介護サマリー": [
            _column("ID", access_anonymize.SQL_INTEGER, "integer", 4),
            _column("利用者ID", access_anonymize.SQL_SMALLINT, "smallint", 2),
            _column("既往歴_備考", access_anonymize.SQL_LONGVARCHAR, "longvarchar", 0),
        ],
    }
    indexes = {
        table: [SimpleNamespace(
            index_name="PrimaryKey", non_unique=False, ordinal_position=1,
            column_name="ID", type=3,
        )]
        for table in columns
    }
    return columns, indexes


def _rules_file(
    path: Path, *, include_summary_note: bool = True, include_admission: bool = False,
) -> Path:
    rows = [
        ("受診予定", "ID", "FAKE_VISIT_ID", "開発用の一意IDへ置換"),
        ("受診予定", "利用者ID", "REMAP_RESIDENT", "開発用利用者へ対応"),
        ("受診予定", "氏名", "EMPTY", "識別情報を空欄化"),
        ("受診予定", "定期か緊急", "ALLOWLIST", "既存取込の許可値のみ"),
        ("受診予定", "受診日", "KEEP", "予定表示に使う"),
        ("受診予定", "予定月", "KEEP", "予定表示に使う"),
        ("受診予定", "病院名", "EMPTY", "識別情報を空欄化"),
        ("介護サマリー", "ID", "FAKE_KEY", "主キーを架空値へ置換"),
        ("介護サマリー", "利用者ID", "REMAP_RESIDENT_LONG", "複製側だけLONG型へ拡張"),
    ]
    if include_summary_note:
        rows.append(("介護サマリー", "既往歴_備考", "EMPTY", "自由記述を空欄化"))
    if include_admission:
        rows.extend([
            ("入所", "ID", "FAKE_KEY", "主キーを架空値へ置換"),
            ("入所", "last_update", "KEEP", "型付き履歴日時を保持"),
            ("入所", "利用者ID", "REMAP_RESIDENT", "開発用利用者へ対応"),
            ("入所", "入所日時", "KEEP", "予定日を保持"),
            ("入所", "待機", "KEEP", "待機区分を保持"),
            ("入所", "キャンセル", "KEEP", "取消状態を保持"),
            ("入所", "到着時刻", "TIME", "有効な時刻だけを保持"),
            ("入所", "抗原検査", "TIME", "有効な時刻だけを保持"),
            ("入所", "入所時送迎", "ALLOWLIST", "帳票の選択肢だけ保持"),
            ("入所", "退所時送迎", "ALLOWLIST", "帳票の選択肢だけ保持"),
            ("入所", "持参薬", "EMPTY", "自由記述を空欄化"),
            ("入所", "備考", "EMPTY", "自由記述を空欄化"),
            ("入所", "加算_人工呼吸器", "KEEP", "型付き業務項目を保持"),
            ("送迎", "ID", "FAKE_KEY", "主キーを架空値へ置換"),
            ("送迎", "入所ID", "FAKE_KEY_REFERENCE", "親IDと同じ置換値を使う"),
            ("送迎", "利用者ID", "REMAP_RESIDENT", "開発用利用者へ対応"),
            ("送迎", "出発日時_迎", "KEEP", "型付き出発日時を保持"),
            ("送迎", "出発日時_送", "KEEP", "型付き出発日時を保持"),
            ("送迎", "車椅子_迎", "ALLOWLIST", "帳票の選択肢だけ保持"),
            ("送迎", "行き先_迎", "EMPTY", "自由記述を空欄化"),
            ("送迎", "備考_迎", "EMPTY", "自由記述を空欄化"),
        ])
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(("table_name", "column_name", "action", "rationale"))
        writer.writerows(rows)
    return path


class _Result:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class _Cursor:
    def __init__(self, columns, indexes, data):
        self.schema = columns
        self.indexes = indexes
        self.data = data
        self.result = []
        self.position = 0

    def tables(self, tableType=None):
        assert tableType == "TABLE"
        return _Result(SimpleNamespace(table_name=name) for name in self.schema)

    def columns(self, table):
        return _Result(self.schema[table])

    def primaryKeys(self, table):
        return _Result([SimpleNamespace(key_seq=1, column_name="ID", pk_name="PrimaryKey")])

    def statistics(self, table, unique=False, quick=False):
        assert unique is False
        assert quick is False
        return _Result(self.indexes[table])

    def execute(self, statement):
        self.position = 0
        if statement.startswith("CREATE TABLE "):
            table = statement.split("[", 1)[1].split("]", 1)[0]
            definitions = statement.split("(", 1)[1].rsplit(")", 1)[0]
            types = {
                "LONG": (access_anonymize.SQL_INTEGER, "integer"),
                "SHORT": (access_anonymize.SQL_SMALLINT, "smallint"),
                "BYTE": (access_anonymize.SQL_TINYINT, "tinyint"),
                "YESNO": (access_anonymize.SQL_BIT, "bit"),
                "SINGLE": (access_anonymize.SQL_REAL, "real"),
                "DOUBLE": (access_anonymize.SQL_DOUBLE, "double"),
                "DATETIME": (access_anonymize.SQL_TIMESTAMP, "datetime"),
                "MEMO": (access_anonymize.SQL_LONGVARCHAR, "longvarchar"),
            }
            for name, sql_type in re.findall(
                r"\[([^\]]+)\]\s+(LONG|SHORT|BYTE|YESNO|SINGLE|DOUBLE|DATETIME|MEMO)",
                definitions,
            ):
                data_type, type_name = types[sql_type]
                metadata = next(item for item in self.schema[table] if item.column_name == name)
                metadata.data_type = data_type
                metadata.type_name = type_name
            self.result = []
        elif statement.startswith("SELECT DISTINCT "):
            column = statement.split("[", 1)[1].split("]", 1)[0]
            table = statement.split("FROM [", 1)[1].split("]", 1)[0]
            position = [item.column_name for item in self.schema[table]].index(column)
            self.result = [(value,) for value in dict.fromkeys(
                row[position] for row in self.data[table] if row[position] is not None
            )]
        elif statement.startswith("SELECT COUNT(*) FROM "):
            table = statement.split("FROM [", 1)[1].split("]", 1)[0]
            self.result = [(len(self.data[table]),)]
        elif statement.startswith("SELECT "):
            selection, table_part = statement.removeprefix("SELECT ").split(" FROM ", 1)
            table = table_part.strip()[1:-1]
            names = [part.strip()[1:-1] for part in selection.split(",")]
            positions = [[item.column_name for item in self.schema[table]].index(name) for name in names]
            self.result = [tuple(row[index] for index in positions) for row in self.data[table]]
        else:
            self.result = []
        return self

    def fetchall(self):
        rows = self.result[self.position:]
        self.position = len(self.result)
        return rows

    def fetchone(self):
        rows = self.fetchmany(1)
        return rows[0] if rows else None

    def fetchmany(self, size):
        rows = self.result[self.position:self.position + size]
        self.position += len(rows)
        return rows

    def executemany(self, statement, rows):
        table = statement.split("INTO [", 1)[1].split("]", 1)[0]
        self.data[table].extend(rows)


class _Connection:
    def __init__(self, columns, indexes, data):
        self.data = {name: list(rows) for name, rows in data.items()}
        self.columns_by_table = columns
        self.indexes = indexes
        self.closed = False

    def cursor(self):
        return _Cursor(self.columns_by_table, self.indexes, self.data)

    def commit(self):
        pass

    def close(self):
        self.closed = True


def _synthetic_source():
    return {
        "受診予定": [
            ("SOURCE-VISIT-77", 421, "架空の利用者名", "緊急",
             dt.datetime(2026, 11, 15, 10, 30), None, "架空の病院名"),
            ("SOURCE-VISIT-78", 422, "架空の利用者名2", "未定義の選択肢",
             None, dt.datetime(2026, 12, 1), "架空の病院名2"),
            ("SOURCE-VISIT-79", 421, "架空の利用者名3", "定期",
             dt.datetime(2026, 10, 4, 10, 30), None, "架空の病院名3"),
        ],
        "介護サマリー": [
            (77, 423, "架空の病歴記述"),
        ],
    }


def _run_with_synthetic_access(monkeypatch, tmp_path, *, patient_matches,
                               add_unknown_column=False, fail_if_create=False,
                               include_admission=False):
    columns, indexes = _catalog()
    source_data = _synthetic_source()
    if include_admission:
        columns["入所"] = [
            _column("ID", access_anonymize.SQL_INTEGER, "integer", 4),
            _column("last_update", access_anonymize.SQL_TIMESTAMP, "datetime", 8),
            _column("利用者ID", access_anonymize.SQL_INTEGER, "integer", 4),
            _column("入所日時", access_anonymize.SQL_TIMESTAMP, "datetime", 8),
            _column("待機", access_anonymize.SQL_BIT, "bit", 1),
            _column("キャンセル", access_anonymize.SQL_BIT, "bit", 1),
            _column("到着時刻", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("抗原検査", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("入所時送迎", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("退所時送迎", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("持参薬", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("備考", access_anonymize.SQL_LONGVARCHAR, "longvarchar", 0),
            _column("加算_人工呼吸器", access_anonymize.SQL_BIT, "bit", 1),
        ]
        columns["送迎"] = [
            _column("ID", access_anonymize.SQL_INTEGER, "integer", 4),
            _column("入所ID", access_anonymize.SQL_INTEGER, "integer", 4),
            _column("利用者ID", access_anonymize.SQL_INTEGER, "integer", 4),
            _column("出発日時_迎", access_anonymize.SQL_TIMESTAMP, "datetime", 8),
            _column("出発日時_送", access_anonymize.SQL_TIMESTAMP, "datetime", 8),
            _column("車椅子_迎", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("行き先_迎", access_anonymize.SQL_VARCHAR, "varchar"),
            _column("備考_迎", access_anonymize.SQL_VARCHAR, "varchar"),
        ]
        indexes["入所"] = [SimpleNamespace(
            index_name="PrimaryKey", non_unique=False, ordinal_position=1,
            column_name="ID", type=3,
        )]
        indexes["送迎"] = [SimpleNamespace(
            index_name="PrimaryKey", non_unique=False, ordinal_position=1,
            column_name="ID", type=3,
        )]
        source_data["入所"] = [(
            77, dt.datetime(2026, 11, 24), 421, dt.datetime(2026, 11, 25),
            False, True, "9:30", "読めない", "公用車", "未対応値", "架空の薬", "架空の備考", True,
        )]
        source_data["送迎"] = [(
            88, 77, 421, dt.datetime(2026, 11, 25, 9, 10), None,
            "普通", "架空の行き先", "架空の送迎備考",
        )]
    if add_unknown_column:
        columns["介護サマリー"].append(
            _column("新規列", access_anonymize.SQL_VARCHAR, "varchar"),
        )
        source_data["介護サマリー"] = [source_data["介護サマリー"][0] + ("fictional extra",)]
    source_path = tmp_path / "fictional-source.mdb"
    output_path = tmp_path / "fictional-output.mdb"
    source_path.write_bytes(b"synthetic access fixture")
    rules_path = _rules_file(tmp_path / "rules.csv", include_admission=include_admission)
    created = []
    target_connection = _Connection(copy.deepcopy(columns), indexes, {table: [] for table in columns})
    source_connection = _Connection(copy.deepcopy(columns), indexes, source_data)

    class Odbc:
        Error = RuntimeError

        @staticmethod
        def drivers():
            return ["Microsoft Access Driver (*.mdb, *.accdb)"]

        @staticmethod
        def connect(connection_string, *, readonly, timeout):
            assert timeout == 10
            source_database = str(source_path.resolve()).casefold() in connection_string.casefold()
            assert readonly is source_database
            return source_connection if readonly else target_connection

    def create_database(path, _driver):
        if fail_if_create:
            pytest.fail("An unknown column must stop before a new database is created.")
        created.append(path)
        path.write_bytes(b"fictional empty database")

    monkeypatch.setattr(access_anonymize, "_create_access_database", create_database)
    monkeypatch.setattr(
        access_anonymize.importer, "fetch_access_patient_matches",
        lambda access_ids: {
            access_id: patient_matches[access_id]
            for access_id in access_ids
            if access_id in patient_matches
        },
    )
    result = access_anonymize.anonymize_database(
        source_path, output_path, rules_path=rules_path, pyodbc=Odbc,
    )
    return result, source_path, output_path, source_data, target_connection, created


def test_synthetic_access_copy_preserves_unique_patient_numbers_and_clears_free_text(
    monkeypatch, tmp_path,
):
    result, source, output, original, target_connection, created = _run_with_synthetic_access(
        monkeypatch, tmp_path,
        patient_matches={421: [50003], 422: [], 423: [50004, 50005]},
    )
    copied = target_connection.data

    assert result == {
        "tables": 2,
        "rows": 4,
        "checked_columns": 7,
        "matched_resident_ids": 1,
        "unmatched_resident_ids": 1,
        "ambiguous_resident_ids": 1,
    }
    assert source.read_bytes() == b"synthetic access fixture"
    assert output.read_bytes() == b"fictional empty database"
    assert len(created) == 1
    assert copied["受診予定"][0][0].startswith("DEV63-VISIT-")
    assert copied["受診予定"][0][0] != original["受診予定"][0][0]
    assert copied["受診予定"][0][1] == 421
    assert copied["受診予定"][0][2] is None
    assert copied["受診予定"][0][3] == "緊急"
    assert copied["受診予定"][0][4] == dt.datetime(2026, 11, 15, 10, 30)
    assert copied["受診予定"][0][5] is None
    assert copied["受診予定"][0][6] is None
    assert copied["受診予定"][1][1] is None
    assert copied["受診予定"][1][3] is None
    assert copied["受診予定"][1][5] == dt.datetime(2026, 12, 1)
    assert copied["受診予定"][2][1] == 421
    assert copied["介護サマリー"][0][1] is None
    assert copied["介護サマリー"][0][2] is None
    assert copied["介護サマリー"][0][0] != original["介護サマリー"][0][0]
    target_column = next(
        column for column in target_connection.columns_by_table["介護サマリー"]
        if column.column_name == "利用者ID"
    )
    assert target_column.data_type == access_anonymize.SQL_INTEGER


def test_synthetic_admission_copy_keeps_times_and_remaps_ride_foreign_key(monkeypatch, tmp_path):
    result, _source, _output, original, target_connection, _created = _run_with_synthetic_access(
        monkeypatch, tmp_path,
        patient_matches={421: [50002], 422: [50003], 423: [50004]},
        include_admission=True,
    )
    copied = target_connection.data
    admission_columns = [column.column_name for column in target_connection.columns_by_table["入所"]]
    ride_columns = [column.column_name for column in target_connection.columns_by_table["送迎"]]
    admission = dict(zip(admission_columns, copied["入所"][0], strict=True))
    ride = dict(zip(ride_columns, copied["送迎"][0], strict=True))

    assert result["tables"] == 4
    assert admission["ID"] != original["入所"][0][0]
    assert ride["入所ID"] == admission["ID"]
    assert admission["利用者ID"] == ride["利用者ID"]
    assert admission["到着時刻"] == "09:30"
    assert admission["抗原検査"] is None
    assert admission["入所時送迎"] == "公用車"
    assert admission["退所時送迎"] is None
    assert admission["持参薬"] is None
    assert admission["備考"] is None
    assert admission["加算_人工呼吸器"] is True
    assert ride["車椅子_迎"] == "普通"
    assert ride["行き先_迎"] is None
    assert ride["備考_迎"] is None

    identifying_fields = {
        "受診予定": ("氏名", "病院名"),
        "介護サマリー": ("既往歴_備考",),
        "入所": ("持参薬", "備考"),
        "送迎": ("行き先_迎", "備考_迎"),
    }
    remaining_values = 0
    for table_name, field_names in identifying_fields.items():
        columns = [column.column_name for column in target_connection.columns_by_table[table_name]]
        for row in copied[table_name]:
            remaining_values += sum(
                row[columns.index(field_name)] is not None for field_name in field_names
            )
    assert remaining_values == 0


def test_unknown_column_stops_before_replacing_existing_copy(monkeypatch, tmp_path):
    output = tmp_path / "fictional-output.mdb"
    output.write_bytes(b"previous anonymized copy")

    with pytest.raises(access_anonymize.AnonymizationError):
        _run_with_synthetic_access(
            monkeypatch, tmp_path,
            patient_matches={},
            add_unknown_column=True,
            fail_if_create=True,
        )

    assert output.read_bytes() == b"previous anonymized copy"


def test_missing_rules_stop_before_replacing_existing_copy(monkeypatch, tmp_path):
    class Odbc:
        @staticmethod
        def drivers():
            return ["Microsoft Access Driver (*.mdb, *.accdb)"]

    class SourceConnection:
        def close(self):
            pass

        def cursor(self):
            pytest.fail("A source query must not run without anonymization rules.")

    source_path = tmp_path / "fictional-source.mdb"
    source_path.write_bytes(b"synthetic access fixture")
    output_path = tmp_path / "fictional-output.mdb"
    output_path.write_bytes(b"previous anonymized copy")

    monkeypatch.setattr(access_anonymize.config, "access_anonymization_rules_path", lambda: None)
    monkeypatch.setattr(
        access_anonymize.access_import, "connect_access",
        lambda _path, *, readonly, pyodbc: SourceConnection() if readonly else pytest.fail(
            "A destination connection must not be opened without anonymization rules."
        ),
    )
    monkeypatch.setattr(
        access_anonymize, "_create_access_database",
        lambda *_args: pytest.fail("A destination must not be created without anonymization rules."),
    )

    with pytest.raises(access_anonymize.AnonymizationError, match="ルールのパスが設定"):
        access_anonymize.anonymize_database(source_path, output_path, pyodbc=Odbc)

    assert output_path.read_bytes() == b"previous anonymized copy"


def test_unmatched_and_ambiguous_patient_numbers_are_blank():
    mapping, unmatched, ambiguous = access_anonymize._resident_mapping(
        {421, 422, 423},
        {421: [9001], 422: [], 423: [9002, 9003]},
    )

    assert mapping == {421: 421, 422: None, 423: None}
    assert unmatched == 1
    assert ambiguous == 1


def test_visit_ids_stay_stable_when_new_source_rows_are_added():
    column = access_anonymize.Column("ID", access_anonymize.SQL_VARCHAR, "varchar", 255, 0, True, False)
    original_values = {"SOURCE-VISIT-77", "SOURCE-VISIT-78"}
    first_mapping = access_anonymize._fake_key_map(column, "FAKE_VISIT_ID", original_values)
    expanded_mapping = access_anonymize._fake_key_map(
        column, "FAKE_VISIT_ID", original_values | {"SOURCE-VISIT-01"},
    )

    assert first_mapping == {key: expanded_mapping[key] for key in original_values}
    assert len(set(expanded_mapping.values())) == len(expanded_mapping)
    assert all(value.startswith("DEV63-VISIT-") for value in expanded_mapping.values())
    assert not original_values & set(expanded_mapping.values())


def test_imedic_database_guard_stops_before_access_copy(monkeypatch, tmp_path):
    class Odbc:
        @staticmethod
        def drivers():
            return ["Microsoft Access Driver (*.mdb, *.accdb)"]

    monkeypatch.setattr(access_anonymize.access_import, "load_pyodbc", lambda: Odbc)
    monkeypatch.setattr(access_anonymize.config, "imedic_db", lambda: SimpleNamespace(name="imedic"))
    monkeypatch.setattr(
        access_anonymize, "anonymize_database",
        lambda *_args, **_kwargs: pytest.fail(
            "The source database guard must run before opening or querying Access data."
        ),
    )

    source_path = tmp_path / "fictional.mdb"
    source_path.write_bytes(b"synthetic source")
    with pytest.raises(access_anonymize.AnonymizationError, match="imedic_dev"):
        access_anonymize.run(source_path, tmp_path / "output.mdb")


def test_anonymization_cli_uses_safe_candidate_output_by_default(monkeypatch, tmp_path):
    selected = tmp_path / "fictional-source.mdb"
    existing_copy = selected.with_name("fictional-source.anonymized.mdb")
    existing_copy.write_bytes(b"existing anonymized copy")
    candidate_copy = selected.with_name("fictional-source.anonymized.candidate.mdb")
    calls = []
    monkeypatch.setattr(access_anonymize.access_import, "choose_access_file", lambda _title: selected)

    def create_candidate(source, output, rules):
        calls.append((source, output, rules))
        output.write_bytes(b"new candidate copy")
        return 0

    monkeypatch.setattr(
        access_anonymize, "run", create_candidate,
    )

    assert access_anonymize.main([]) == 0
    assert calls == [(selected, candidate_copy, None)]
    assert existing_copy.read_bytes() == b"existing anonymized copy"
    assert candidate_copy.read_bytes() == b"new candidate copy"
