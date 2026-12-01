"""Create a local, anonymized Access copy without exposing source values."""
from __future__ import annotations

import argparse
import csv
import ctypes
import datetime as dt
import os
import secrets
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from app import config, importer
from app import access_import

RULE_ACTIONS = {
    "KEEP", "FAKE_KEY", "FAKE_VISIT_ID", "FAKE_KEY_REFERENCE", "REMAP_RESIDENT",
    "REMAP_RESIDENT_LONG", "ALLOWLIST", "TIME", "EMPTY",
}
BATCH_SIZE = 500
VISIT_ID_PREFIX = "DEV63-VISIT-"
VISIT_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "resona:issue-63:visit-id")

SQL_CHAR = 1
SQL_NUMERIC = 2
SQL_DECIMAL = 3
SQL_INTEGER = 4
SQL_SMALLINT = 5
SQL_FLOAT = 6
SQL_REAL = 7
SQL_DOUBLE = 8
SQL_DATE = 9
SQL_TIME = 10
SQL_TIMESTAMP = 11
SQL_VARCHAR = 12
SQL_TYPE_DATE = 91
SQL_TYPE_TIME = 92
SQL_TYPE_TIMESTAMP = 93
SQL_TINYINT = -6
SQL_BIT = -7
SQL_WCHAR = -8
SQL_WVARCHAR = -9
SQL_LONGVARCHAR = -1
SQL_WLONGVARCHAR = -10


class AnonymizationError(RuntimeError):
    """An expected failure with a message that contains no source row values."""


@dataclass(frozen=True)
class Column:
    name: str
    data_type: int
    type_name: str
    size: int
    decimal_digits: int
    nullable: bool
    auto_increment: bool


@dataclass(frozen=True)
class Index:
    name: str
    unique: bool
    columns: tuple[str, ...]


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    primary_key_name: str | None
    primary_key: tuple[str, ...]
    indexes: tuple[Index, ...]


def _identifier(value: str) -> str:
    return "[" + value.replace("]", "]]") + "]"


def load_rules(path: Path | None = None) -> dict[str, dict[str, dict[str, str]]]:
    path = path or config.access_anonymization_rules_path()
    if path is None:
        raise AnonymizationError("匿名化ルールのパスが設定されていません。")
    rules: dict[str, dict[str, dict[str, str]]] = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames != ["table_name", "column_name", "action", "rationale"]:
                raise AnonymizationError("匿名化ルールの列定義が不正です。")
            for row in reader:
                table_name = row["table_name"]
                column_name = row["column_name"]
                action = row["action"]
                if not table_name or not column_name or action not in RULE_ACTIONS or not row["rationale"]:
                    raise AnonymizationError("匿名化ルールに未確定の列があります。")
                table_rules = rules.setdefault(table_name, {})
                if column_name in table_rules:
                    raise AnonymizationError("匿名化ルールに重複した列があります。")
                table_rules[column_name] = {"action": action, "rationale": row["rationale"]}
    except OSError as error:
        raise AnonymizationError("匿名化ルールを読み取れませんでした。") from error
    return rules


def _catalog_tables(cursor: Any) -> list[str]:
    return sorted(
        row.table_name for row in cursor.tables(tableType="TABLE")
        if not row.table_name.startswith("MSys") and not row.table_name.startswith("~")
    )


def _read_indexes(cursor: Any, table_name: str) -> tuple[Index, ...]:
    grouped: dict[str, list[Any]] = {}
    unique: dict[str, bool] = {}
    try:
        rows = cursor.statistics(table=table_name, unique=False, quick=False).fetchall()
    except Exception as error:
        raise AnonymizationError("Access の索引定義を読み取れませんでした。") from error
    for row in rows:
        if row.index_name is None or row.column_name is None or row.type == 0:
            continue
        grouped.setdefault(row.index_name, []).append(row)
        unique[row.index_name] = not bool(row.non_unique)
    indexes = []
    for name, rows in grouped.items():
        ordered = sorted(rows, key=lambda row: row.ordinal_position)
        indexes.append(Index(name, unique[name], tuple(row.column_name for row in ordered)))
    return tuple(indexes)


def _read_table(cursor: Any, table_name: str, rules: dict[str, dict[str, dict[str, str]]]) -> Table:
    columns = []
    for row in cursor.columns(table=table_name).fetchall():
        columns.append(Column(
            name=row.column_name,
            data_type=int(row.data_type),
            type_name=str(row.type_name or ""),
            size=int(row.column_size or 0),
            decimal_digits=int(row.decimal_digits or 0),
            nullable=int(row.nullable) != 0,
            auto_increment=str(getattr(row, "is_autoincrement", "NO")).upper() == "YES",
        ))
    if not columns:
        raise AnonymizationError("列定義を読み取れない表があります。")
    indexes = _read_indexes(cursor, table_name)
    primary_columns = {
        name for name, rule in rules[table_name].items()
        if rule["action"] in {"FAKE_KEY", "FAKE_VISIT_ID"}
    }
    primary_indexes = [
        index for index in indexes
        if index.unique and set(index.columns) == primary_columns
    ] if primary_columns else []
    if primary_columns and len(primary_indexes) != 1:
        raise AnonymizationError("主キー列と一意索引を照合できない表があります。")
    primary_name = primary_indexes[0].name if primary_indexes else None
    primary_key = primary_indexes[0].columns if primary_indexes else ()
    return Table(table_name, tuple(columns), primary_name, primary_key, indexes)


def _read_schema(cursor: Any, rules: dict[str, dict[str, dict[str, str]]]) -> list[Table]:
    table_names = _catalog_tables(cursor)
    if set(table_names) != set(rules):
        raise AnonymizationError("匿名化ルールと MDB の表定義が一致しません。")
    tables = [_read_table(cursor, name, rules) for name in table_names]
    problems = 0
    for table in tables:
        actual = {column.name for column in table.columns}
        expected = set(rules[table.name])
        problems += len(actual ^ expected)
        if table.primary_key and not set(table.primary_key) <= actual:
            problems += 1
        for index in table.indexes:
            if not set(index.columns) <= actual:
                problems += 1
        for column in table.columns:
            action = rules[table.name].get(column.name, {}).get("action")
            if action is None:
                continue
            if action in {"FAKE_KEY", "FAKE_VISIT_ID"} and not table.primary_key:
                problems += 1
            if action in {"REMAP_RESIDENT", "REMAP_RESIDENT_LONG"} and column.data_type not in {
                SQL_TINYINT, SQL_SMALLINT, SQL_INTEGER,
            }:
                problems += 1
            try:
                _access_sql_type(column)
            except AnonymizationError:
                problems += 1
    if problems:
        raise AnonymizationError(f"匿名化できない表・列・索引定義があります（件数: {problems}）。")
    return tables


def _access_sql_type(column: Column) -> str:
    if column.data_type == SQL_BIT:
        return "YESNO"
    if column.data_type == SQL_TINYINT:
        return "BYTE"
    if column.data_type == SQL_SMALLINT:
        return "SHORT"
    if column.data_type == SQL_INTEGER:
        return "LONG"
    if column.data_type in {SQL_REAL}:
        return "SINGLE"
    if column.data_type in {SQL_FLOAT, SQL_DOUBLE}:
        return "DOUBLE"
    if column.data_type in {SQL_NUMERIC, SQL_DECIMAL}:
        if column.size < 1 or column.size > 28 or column.decimal_digits > 28:
            raise AnonymizationError("Access で再現できない数値列があります。")
        return f"DECIMAL({column.size}, {column.decimal_digits})"
    if column.data_type in {SQL_DATE, SQL_TIME, SQL_TIMESTAMP,
                            SQL_TYPE_DATE, SQL_TYPE_TIME, SQL_TYPE_TIMESTAMP}:
        return "DATETIME"
    if column.data_type in {SQL_CHAR, SQL_VARCHAR, SQL_WCHAR, SQL_WVARCHAR}:
        if 1 <= column.size <= 255:
            return f"TEXT({column.size})"
        return "MEMO"
    if column.data_type in {SQL_LONGVARCHAR, SQL_WLONGVARCHAR}:
        return "MEMO"
    raise AnonymizationError("Access で再現できない列型があります。")


def _build_create_table(table: Table, rules: dict[str, dict[str, dict[str, str]]]) -> str:
    definitions = []
    for column in table.columns:
        # Counter values are replaced and the clone is read-only during development.
        action = rules[table.name][column.name]["action"]
        sql_type = (
            "LONG" if column.auto_increment or action == "REMAP_RESIDENT_LONG"
            else _access_sql_type(column)
        )
        nullable = "" if column.nullable or column.auto_increment else " NOT NULL"
        definitions.append(f"{_identifier(column.name)} {sql_type}{nullable}")
    if table.primary_key:
        key_name = table.primary_key_name or "PrimaryKey"
        key_columns = ", ".join(_identifier(name) for name in table.primary_key)
        definitions.append(f"CONSTRAINT {_identifier(key_name)} PRIMARY KEY ({key_columns})")
    return f"CREATE TABLE {_identifier(table.name)} ({', '.join(definitions)})"


def _create_access_database(path: Path, driver: str) -> None:
    if os.name != "nt":
        raise AnonymizationError("Access データベースの作成は Windows で実行してください。")
    try:
        installer = ctypes.WinDLL("odbccp32.dll")
        configure = installer.SQLConfigDataSourceW
        configure.argtypes = (ctypes.c_void_p, ctypes.c_ushort, ctypes.c_wchar_p, ctypes.c_wchar_p)
        configure.restype = ctypes.c_int
        created = configure(None, 1, driver, f"CREATE_DB={path.resolve()}\0")
    except (AttributeError, OSError) as error:
        raise AnonymizationError("Windows の ODBC 機能で Access 複製を作成できませんでした。") from error
    if not created or not path.is_file():
        raise AnonymizationError("Access 複製を作成できませんでした。ドライバーを確認してください。")


def _source_values(cursor: Any, table: Table, column_name: str) -> set[Any]:
    cursor.execute(
        f"SELECT DISTINCT {_identifier(column_name)} FROM {_identifier(table.name)} "
        f"WHERE {_identifier(column_name)} IS NOT NULL"
    )
    return {row[0] for row in cursor.fetchall()}


def _sort_values(values: Iterable[Any]) -> list[Any]:
    return sorted(values, key=lambda value: (type(value).__name__, str(value)))


def _integer_domain(column: Column) -> int:
    if column.data_type == SQL_TINYINT:
        return 255
    if column.data_type == SQL_SMALLINT:
        return 32767
    if column.data_type == SQL_INTEGER:
        return 2147483647
    raise AnonymizationError("利用者 ID を格納できる列型ではありません。")


def _fake_key_map(column: Column, action: str, source_values: set[Any]) -> dict[Any, Any]:
    values = _sort_values(source_values)
    if action == "FAKE_VISIT_ID":
        if (column.data_type not in {SQL_CHAR, SQL_VARCHAR, SQL_WCHAR, SQL_WVARCHAR,
                                    SQL_LONGVARCHAR, SQL_WLONGVARCHAR}
                or column.size < len(VISIT_ID_PREFIX) + 32
                or any(not isinstance(value, str) for value in values)):
            raise AnonymizationError("安定した開発用受診予定 ID を格納できる文字列列ではありません。")
        result: dict[Any, str] = {}
        generated: set[str] = set()
        for source_value in values:
            candidate = f"{VISIT_ID_PREFIX}{uuid.uuid5(VISIT_ID_NAMESPACE, source_value).hex}"
            if candidate in source_values or candidate in generated:
                raise AnonymizationError("開発用受診予定 ID が一意でないため処理を停止しました。")
            result[source_value] = candidate
            generated.add(candidate)
        return result
    if column.data_type in {
        SQL_CHAR, SQL_VARCHAR, SQL_WCHAR, SQL_WVARCHAR,
        SQL_LONGVARCHAR, SQL_WLONGVARCHAR,
    }:
        result: dict[Any, str] = {}
        taken = set(source_values)
        for source_value in values:
            candidate = f"DEV63-KEY-{uuid.uuid4().hex}"
            while candidate in taken:
                candidate = f"DEV63-KEY-{uuid.uuid4().hex}"
            result[source_value] = candidate
            taken.add(candidate)
        return result

    maximum = _integer_domain(column)
    if len(values) > maximum:
        raise AnonymizationError(f"列型の範囲に収まらない識別子があります（不足件数: {len(values) - maximum}）。")
    result_numeric: dict[Any, int] = {}
    taken_numeric = {
        value for value in source_values
        if isinstance(value, int) and 1 <= value <= maximum
    }
    for source_value in values:
        if isinstance(source_value, bool) or not isinstance(source_value, int):
            raise AnonymizationError("数値キーの形式が不正な列があります。")
        if len(taken_numeric) >= maximum:
            raise AnonymizationError("列型の範囲に収まらない識別子があります。")
        candidate = secrets.randbelow(maximum) + 1
        while candidate in taken_numeric:
            candidate = secrets.randbelow(maximum) + 1
        result_numeric[source_value] = candidate
        taken_numeric.add(candidate)
    return result_numeric


def _resident_id_values(cursor: Any, tables: list[Table], rules: dict[str, dict[str, dict[str, str]]]
                        ) -> tuple[set[int], int]:
    resident_ids: set[int] = set()
    maximum = 2147483647
    invalid_count = 0
    for table in tables:
        for column in table.columns:
            action = rules[table.name][column.name]["action"]
            if action not in {"REMAP_RESIDENT", "REMAP_RESIDENT_LONG"}:
                continue
            column_maximum = (
                2147483647 if action == "REMAP_RESIDENT_LONG" else _integer_domain(column)
            )
            maximum = min(maximum, column_maximum)
            for value in _source_values(cursor, table, column.name):
                if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                    invalid_count += 1
                else:
                    resident_ids.add(value)
    if invalid_count:
        raise AnonymizationError(f"利用者 ID を対応付けできない値があります（件数: {invalid_count}）。")
    return resident_ids, maximum


def _appointment_dates(cursor: Any, tables: list[Table]) -> dict[int, dt.date]:
    appointments = next((table for table in tables if table.name == access_import.TABLE), None)
    if appointments is None:
        return {}
    available = {column.name for column in appointments.columns}
    date_columns = [name for name in ("受診日", "予定月") if name in available]
    if "利用者ID" not in available or not date_columns:
        return {}

    selected = ["利用者ID", *date_columns]
    projection = ", ".join(_identifier(name) for name in selected)
    cursor.execute(f"SELECT {projection} FROM {_identifier(appointments.name)}")
    latest: dict[int, dt.date] = {}
    for row in cursor.fetchall():
        resident_id = row[0]
        if isinstance(resident_id, bool) or not isinstance(resident_id, int) or resident_id <= 0:
            continue
        values = dict(zip(selected[1:], row[1:], strict=True))
        appointment_date = None
        raw_visit_date = values.get("受診日")
        try:
            visit_date = access_import._date_value(raw_visit_date, "受診日")
        except access_import.RowRejected:
            visit_date = None
        if visit_date is not None:
            appointment_date = dt.date.fromisoformat(visit_date)
        else:
            try:
                planned_month = access_import._month_value(values.get("予定月"))
            except access_import.RowRejected:
                planned_month = None
            if planned_month is not None:
                appointment_date = dt.date.fromisoformat(f"{planned_month}-01")
        if appointment_date is not None and appointment_date > latest.get(resident_id, dt.date.min):
            latest[resident_id] = appointment_date
    return latest


def _resident_mapping(resident_ids: set[int], maximum: int, residents: Iterable[dict[str, Any]],
                      appointment_dates: dict[int, dt.date] | None = None) -> dict[int, int]:
    states: dict[int, bool] = {}
    for resident in residents:
        ptid = resident.get("ptid")
        if isinstance(ptid, bool) or not isinstance(ptid, int) or ptid <= 0 or ptid > maximum:
            continue
        states[ptid] = states.get(ptid, False) or bool(resident.get("in_residence"))
    candidates = sorted(ptid for ptid, active in states.items() if active)
    candidates.extend(sorted(ptid for ptid, active in states.items() if not active))
    candidates = [ptid for ptid in candidates if ptid not in resident_ids]
    missing = len(resident_ids) - len(candidates)
    if missing > 0:
        raise AnonymizationError(f"利用者 ID の割当先が不足しています（不足件数: {missing}）。")
    appointment_dates = appointment_dates or {}
    source_order = sorted(
        resident_ids,
        key=lambda source_id: (
            source_id not in appointment_dates,
            -appointment_dates[source_id].toordinal() if source_id in appointment_dates else 0,
            source_id,
        ),
    )
    return dict(zip(source_order, candidates, strict=False))


def _build_value_maps(cursor: Any, tables: list[Table], rules: dict[str, dict[str, dict[str, str]]],
                      residents: Iterable[dict[str, Any]]) -> tuple[dict[tuple[str, str], dict[Any, Any]], dict[int, int]]:
    resident_ids, max_resident_id = _resident_id_values(cursor, tables, rules)
    appointment_dates = _appointment_dates(cursor, tables)
    resident_map = _resident_mapping(resident_ids, max_resident_id, residents, appointment_dates)
    value_maps: dict[tuple[str, str], dict[Any, Any]] = {}
    for table in tables:
        for column in table.columns:
            action = rules[table.name][column.name]["action"]
            if action in {"FAKE_KEY", "FAKE_VISIT_ID"}:
                source_values = _source_values(cursor, table, column.name)
                value_maps[(table.name, column.name)] = _fake_key_map(
                    column, action, source_values,
                )
    for table in tables:
        for column in table.columns:
            action = rules[table.name][column.name]["action"]
            if action == "FAKE_KEY_REFERENCE":
                target = access_import.ACCESS_KEY_REFERENCES.get((table.name, column.name))
                if target is None or target not in value_maps:
                    raise AnonymizationError("置き換え元の識別子を確認できませんでした。")
                source_values = _source_values(cursor, table, column.name)
                parent_map = value_maps[target]
                value_maps[(table.name, column.name)] = {
                    value: parent_map[value] for value in source_values if value in parent_map
                }
    return value_maps, resident_map


def _allowed_values(table_name: str, column_name: str) -> set[str]:
    return access_import.allowed_values(table_name, column_name)


def _transform(value: Any, table_name: str, column_name: str,
               action: str, value_maps: dict[tuple[str, str], dict[Any, Any]],
               resident_map: dict[int, int]) -> Any:
    if value is None or action == "KEEP":
        return value
    if action == "EMPTY":
        return None
    if action == "ALLOWLIST":
        return value if value in _allowed_values(table_name, column_name) else None
    if action == "TIME":
        return access_import.normalize_time_text(value)
    if action == "FAKE_KEY_REFERENCE":
        return value_maps[(table_name, column_name)].get(value)
    if action in {"REMAP_RESIDENT", "REMAP_RESIDENT_LONG"}:
        try:
            return resident_map[value]
        except KeyError as error:
            raise AnonymizationError("利用者 ID の割当先が不足しています（不足件数: 1）。") from error
    try:
        return value_maps[(table_name, column_name)][value]
    except KeyError as error:
        raise AnonymizationError("識別子を置き換えられない列があります。") from error


def _create_tables_and_indexes(connection: Any, tables: list[Table],
                                rules: dict[str, dict[str, dict[str, str]]]) -> None:
    cursor = connection.cursor()
    for table in tables:
        cursor.execute(_build_create_table(table, rules))
    for table in tables:
        primary = set(table.primary_key)
        for index in table.indexes:
            if index.unique and index.columns == table.primary_key:
                continue
            if index.columns == table.primary_key and primary:
                continue
            fields = ", ".join(_identifier(name) for name in index.columns)
            uniqueness = "UNIQUE " if index.unique else ""
            cursor.execute(
                f"CREATE {uniqueness}INDEX {_identifier(index.name)} "
                f"ON {_identifier(table.name)} ({fields})"
            )
    connection.commit()


def _verify_target_schema(connection: Any, tables: list[Table],
                          rules: dict[str, dict[str, dict[str, str]]]) -> None:
    cursor = connection.cursor()
    for table in tables:
        target_column_metadata = cursor.columns(table=table.name).fetchall()
        target_columns = {row.column_name for row in target_column_metadata}
        if target_columns != {column.name for column in table.columns}:
            raise AnonymizationError("複製の列定義を確認できませんでした。")
        target_types = {row.column_name: int(row.data_type) for row in target_column_metadata}
        for column in table.columns:
            if (rules[table.name][column.name]["action"] == "REMAP_RESIDENT_LONG"
                    and target_types[column.name] != SQL_INTEGER):
                raise AnonymizationError("利用者 ID 列を LONG 型で作成できませんでした。")


def _copy_rows(source: Any, target: Any, tables: list[Table],
               rules: dict[str, dict[str, dict[str, str]]],
               value_maps: dict[tuple[str, str], dict[Any, Any]], resident_map: dict[int, int]) -> int:
    source_cursor = source.cursor()
    target_cursor = target.cursor()
    total = 0
    for table in tables:
        columns = [column.name for column in table.columns]
        identifiers = ", ".join(_identifier(name) for name in columns)
        placeholders = ", ".join("?" for _ in columns)
        source_cursor.execute(f"SELECT {identifiers} FROM {_identifier(table.name)}")
        insert_statement = (
            f"INSERT INTO {_identifier(table.name)} ({identifiers}) VALUES ({placeholders})"
        )
        while rows := source_cursor.fetchmany(BATCH_SIZE):
            transformed = [tuple(
                _transform(value, table.name, column.name,
                           rules[table.name][column.name]["action"], value_maps, resident_map)
                for column, value in zip(table.columns, row, strict=True)
            ) for row in rows]
            target_cursor.executemany(insert_statement, transformed)
            total += len(transformed)
        target.commit()
    return total


def _verify_copy(source: Any, target: Any, tables: list[Table],
                 rules: dict[str, dict[str, dict[str, str]]],
                 value_maps: dict[tuple[str, str], dict[Any, Any]],
                 resident_map: dict[int, int]) -> int:
    source_cursor = source.cursor()
    target_cursor = target.cursor()
    checks = 0
    for table in tables:
        source_cursor.execute(f"SELECT COUNT(*) FROM {_identifier(table.name)}")
        source_count = source_cursor.fetchone()[0]
        target_cursor.execute(f"SELECT COUNT(*) FROM {_identifier(table.name)}")
        if source_count != target_cursor.fetchone()[0]:
            raise AnonymizationError("複製の行数が元データと一致しません。")
        for column in table.columns:
            action = rules[table.name][column.name]["action"]
            if action not in {
                "EMPTY", "FAKE_KEY", "FAKE_VISIT_ID", "FAKE_KEY_REFERENCE",
                "REMAP_RESIDENT", "REMAP_RESIDENT_LONG", "TIME",
            }:
                continue
            target_cursor.execute(
                f"SELECT DISTINCT {_identifier(column.name)} FROM {_identifier(table.name)} "
                f"WHERE {_identifier(column.name)} IS NOT NULL"
            )
            target_values = {row[0] for row in target_cursor.fetchall()}
            if action == "EMPTY":
                if target_values:
                    raise AnonymizationError("空欄化した列に値が残っています。")
            elif action in {"FAKE_KEY", "FAKE_VISIT_ID"}:
                source_values = set(value_maps[(table.name, column.name)])
                expected = set(value_maps[(table.name, column.name)].values())
                if source_values & target_values or target_values != expected:
                    raise AnonymizationError("置き換え対象の識別子を確認できませんでした。")
            elif action == "FAKE_KEY_REFERENCE":
                expected = set(value_maps[(table.name, column.name)].values())
                if target_values != expected:
                    raise AnonymizationError("外部キーの置き換えを確認できませんでした。")
            elif action == "TIME":
                source_values = _source_values(source_cursor, table, column.name)
                expected = {
                    transformed for value in source_values
                    if (transformed := _transform(
                        value, table.name, column.name, action, value_maps, resident_map,
                    )) is not None
                }
                if target_values != expected:
                    raise AnonymizationError("選択肢または時刻の匿名化を確認できませんでした。")
            else:
                source_values = _source_values(source_cursor, table, column.name)
                expected = {resident_map[value] for value in source_values}
                if source_values & target_values or target_values != expected:
                    raise AnonymizationError("利用者 ID の置き換えを確認できませんでした。")
            checks += 1
    return checks


def _temporary_path(directory: Path) -> Path:
    handle, name = tempfile.mkstemp(prefix=".access-anonymize-", suffix=".mdb", dir=directory)
    os.close(handle)
    path = Path(name)
    path.unlink()
    return path


def _remove_temporary_files(path: Path) -> None:
    for candidate in (path, path.with_suffix(".laccdb"), path.with_suffix(".ldb")):
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            pass


def anonymize_database(source_path: Path, output_path: Path, residents: Iterable[dict[str, Any]],
                       *, rules_path: Path | None = None,
                       pyodbc: Any | None = None) -> dict[str, int]:
    if source_path.resolve() == output_path.resolve():
        raise AnonymizationError("元データと複製先に同じファイルを指定できません。")
    if not source_path.is_file():
        raise AnonymizationError("元の Access ファイルが見つかりません。")
    driver_module = pyodbc or access_import.load_pyodbc()
    driver = access_import.access_driver(driver_module)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary_path(output_path.parent)
    source = target = None
    try:
        source = access_import.connect_access(source_path, readonly=True, pyodbc=driver_module)
        rules = load_rules(rules_path)
        tables = _read_schema(source.cursor(), rules)
        _create_access_database(temporary, driver)
        target = access_import.connect_access(temporary, readonly=False, pyodbc=driver_module)
        _create_tables_and_indexes(target, tables, rules)
        # Read ODBC catalog metadata before querying PostgreSQL; the installed Access driver
        # can return undecodable catalog text if PostgreSQL has already been queried in-process.
        _verify_target_schema(target, tables, rules)
        value_maps, resident_map = _build_value_maps(source.cursor(), tables, rules, residents)
        total_rows = _copy_rows(source, target, tables, rules, value_maps, resident_map)
        checks = _verify_copy(source, target, tables, rules, value_maps, resident_map)
        target.close()
        target = None
        source.close()
        source = None
        os.replace(temporary, output_path)
        return {"tables": len(tables), "rows": total_rows, "checked_columns": checks}
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()
        _remove_temporary_files(temporary)


def run(source_path: Path, output_path: Path, rules_path: Path | None = None) -> int:
    if source_path.resolve() == output_path.resolve():
        raise AnonymizationError("元データと複製先に同じファイルを指定できません。")
    if not source_path.is_file():
        raise AnonymizationError("元の Access ファイルが見つかりません。")
    try:
        driver_module = access_import.load_pyodbc()
        access_import.access_driver(driver_module)
        settings = config.imedic_db()
    except RuntimeError as error:
        raise AnonymizationError(str(error)) from error
    if settings.name != "imedic_dev":
        raise AnonymizationError("接続先が imedic_dev ではないため処理を停止しました。")
    def resident_directory() -> Iterable[dict[str, Any]]:
        yield from importer.fetch_resident_directory()

    result = anonymize_database(source_path, output_path, resident_directory(),
                                rules_path=rules_path, pyodbc=driver_module)
    print(f"匿名化した表: {result['tables']}、行: {result['rows']}、検査列: {result['checked_columns']}、残存: 0件")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Access の開発用匿名化複製を作成します")
    parser.add_argument("--source", type=Path, help="匿名化元の Access ファイル。省略時は選択画面を開きます")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--rules", type=Path, help="施設側で管理する匿名化ルール表")
    args = parser.parse_args(argv)
    try:
        source_path = args.source or access_import.choose_access_file(
            "匿名化する元の Access ファイルを選んでください",
        )
        if source_path is None:
            print("キャンセルしました。複製は作成していません。")
            return 0
        output_path = args.output or source_path.with_name(
            f"{source_path.stem}.anonymized{source_path.suffix}"
        )
        return run(source_path, output_path, args.rules)
    except AnonymizationError as error:
        print(f"[停止] {error}")
        return 1
    except Exception:
        print("[停止] Access 複製の匿名化処理を完了できませんでした。既存の複製は変更していません。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
