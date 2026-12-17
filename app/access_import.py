"""Access ODBC utilities and compatibility adapters for the shared migration runner."""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from app import access_reader, batch_log, config
from app.access_migration import RowRejected
from app.doctype import FORM_DEFINITIONS
from app.forms.access_migration import AccessMigration

UNMATCHED_PATIENT_NUMBER = "i-MEDIC利用者番号が見つからない"
AMBIGUOUS_PATIENT_NUMBER = "i-MEDIC利用者番号が複数人に該当"
JST = dt.timezone(dt.timedelta(hours=9))


def _visit_definition():
    return FORM_DEFINITIONS["visit"]


def _visit_migration() -> AccessMigration:
    migration = _visit_definition().access_migration
    if migration is None:
        raise RuntimeError("受診予定のAccess移行対応表がありません。")
    return migration


# These derived names remain for existing anonymization utilities and callers. The form
# declaration is the only source of Access columns, choices, and cross-table references.
_VISIT_MIGRATION = _visit_migration()
TABLE = _VISIT_MIGRATION.primary_table
_VISIT_TABLE = next(table for table in _VISIT_MIGRATION.tables if table.name == TABLE)
SCHEMA_COLUMNS = _VISIT_TABLE.schema_columns
SELECT_COLUMNS = _VISIT_TABLE.select_columns
FIELD_SOURCE_KEYS = _visit_definition().source_keys
ACCESS_FIELDS = {
    source.column: (
        source.field,
        set(source.allowed_values or _visit_definition().schema.all_fields[source.field].options),
    )
    for source in _VISIT_MIGRATION.columns
    if source.converter == "choice"
}
TEXT_FIELDS = {
    source.column: (
        source.field,
        source.max_length
        if source.max_length is not None
        else _visit_definition().schema.all_fields[source.field].maxlen,
    )
    for source in _VISIT_MIGRATION.columns
    if source.converter == "text"
}
ACCESS_FIELD_OPTIONS: dict[str, dict[str, set[str]]] = {}
ACCESS_KEY_REFERENCES: dict[tuple[str, str], tuple[str, str]] = {}
for definition in FORM_DEFINITIONS.values():
    migration = definition.access_migration
    if migration is None:
        continue
    for source in migration.columns:
        if source.converter == "choice":
            ACCESS_FIELD_OPTIONS.setdefault(source.table or migration.primary_table, {})[
                source.column
            ] = set(source.allowed_values or definition.schema.all_fields[source.field].options)
    for group in migration.choice_groups:
        if group.summary_column:
            field = definition.schema.all_fields[group.field]
            ACCESS_FIELD_OPTIONS.setdefault(migration.primary_table, {})[
                group.summary_column
            ] = set(field.options) | {raw for raw, _mapped in group.summary_aliases}
    for join in migration.joins:
        ACCESS_KEY_REFERENCES[(join.table, join.related_key)] = (
            migration.primary_table, join.primary_key,
        )
ADMISSION_FIELD_OPTIONS = {
    table: columns
    for table, columns in ACCESS_FIELD_OPTIONS.items()
    if table in {table.name for form in FORM_DEFINITIONS.values()
                 if form.access_migration for table in form.access_migration.tables}
    and table != TABLE
}


def normalize_time_text(raw: Any) -> str | None:
    """Return a valid minute-resolution time without exposing malformed source text."""
    if raw is None:
        return None
    if isinstance(raw, dt.datetime):
        raw = raw.time()
    if isinstance(raw, dt.time):
        return raw.strftime("%H:%M") if not raw.second and not raw.microsecond else None
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not re.fullmatch(r"\d{1,2}:\d{2}", text):
        return None
    try:
        value = dt.time.fromisoformat(text.zfill(5))
    except ValueError:
        return None
    return value.strftime("%H:%M")


def allowed_values(table: str, column: str) -> set[str]:
    return ACCESS_FIELD_OPTIONS.get(table, {}).get(column, set())


def _clean_text(raw: Any, label: str, max_length: int | None) -> str | None:
    from app.access_migration import _clean_text as convert

    try:
        return convert(raw, label, max_length)
    except ValueError as error:
        raise RowRejected(str(error)) from error


def _date_value(raw: Any, label: str) -> str | None:
    from app.access_migration import _date_value as convert

    try:
        return convert(raw, label)
    except ValueError as error:
        raise RowRejected(str(error)) from error


def _time_value(raw: Any, label: str) -> str | None:
    from app.access_migration import _time_value as convert

    try:
        return convert(raw, label)
    except ValueError as error:
        raise RowRejected(str(error)) from error


def _boolean_value(raw: Any, label: str) -> bool | None:
    from app.access_migration import _boolean_value as convert

    try:
        return convert(raw, label)
    except ValueError as error:
        raise RowRejected(str(error)) from error


def _local_timestamp(raw: Any, label: str, *, required: bool = True) -> dt.datetime | None:
    from app.access_migration import _local_timestamp as convert

    try:
        return convert(raw, label, required=required)
    except ValueError as error:
        raise RowRejected(str(error)) from error


def _ptid(raw: Any) -> int:
    from app.access_migration import _positive_int

    try:
        return _positive_int(raw, "利用者ID")
    except ValueError as error:
        raise RowRejected(str(error)) from error


def _source_id(raw: Any, table: str = TABLE) -> str:
    from app.access_migration import _access_id, _source_id as make_source_id

    try:
        return make_source_id(_access_id(raw, _VISIT_MIGRATION), table)
    except ValueError as error:
        raise RowRejected(str(error)) from error


def _source_identifier(raw: Any) -> str:
    from app.access_migration import _source_identifier as normalize

    return normalize(raw)


def normalize_access_row(row: dict[str, Any]) -> dict[str, Any]:
    """Compatibility adapter; conversion is performed by the shared mapping interpreter."""
    from app.access_migration import normalize_row

    normalized = normalize_row(_visit_definition(), _visit_migration(), row)
    normalized.pop("ptid", None)
    normalized.pop("record_key", None)
    normalized.pop("cancelled", None)
    normalized.pop("access_id", None)
    return normalized


def patient_numbers(rows: Iterable[dict[str, Any]]) -> list[int]:
    return sorted({
        number
        for row in rows
        if (number := _valid_patient_number(row.get(_visit_migration().patient_number_column))) is not None
    })


def _valid_patient_number(raw: Any) -> int | None:
    try:
        return _ptid(raw)
    except RowRejected:
        return None


def prepare_import(
    rows: Iterable[dict[str, Any]], patient_matches: dict[int, list[int]],
    residents: dict[int, Any], existing_ids: set[str] | None = None,
    duplicate_id_column: str = "ID", duplicate_mode: str = "reject_all",
) -> dict[str, Any]:
    """Compatibility preview implemented through the shared migration stages."""
    from app import access_migration

    if duplicate_mode != _VISIT_MIGRATION.duplicate_rule.mode:
        raise ValueError("重複ID処理が対応表と一致しません。")
    source_rows = list(rows)
    if duplicate_id_column != _VISIT_MIGRATION.access_id_column:
        raise ValueError("重複ID列が対応表と一致しません。")
    plan = access_migration.plan_migration(
        _visit_definition(), _VISIT_MIGRATION, source_rows, {}, patient_matches,
    )
    preview = access_migration._prepare_preview(
        _VISIT_MIGRATION, plan, {"residents": residents}, existing_ids or set(), set(),
    )
    saved_rows = access_migration._build_saved_rows(
        _visit_definition(), _VISIT_MIGRATION, preview,
    )
    return {
        "total": preview["total"],
        "rows": saved_rows,
        "already_imported": preview["already_imported"],
        "rejects": preview["rejects"],
        "warnings": preview["warnings"],
        "waiting": preview["waiting"],
    }


def _odbc_quote(value: str) -> str:
    return "{" + value.replace("}", "}}") + "}"


def load_pyodbc() -> Any:
    try:
        import pyodbc
    except ImportError as error:
        raise RuntimeError("pyodbcがありません。新しい配布一式で、esonaのメニューの「trial を起動」を実行してください。") from error
    return pyodbc


def access_driver(pyodbc: Any) -> str:
    installed = set(pyodbc.drivers())
    drivers = [driver for driver in access_reader.ACCESS_DRIVERS if driver in installed]
    if not drivers:
        raise RuntimeError("Microsoft Access ODBCドライバーがありません。Accessドライバー導入後に再実行してください。")
    return drivers[0]


def access_connection_string(driver: str, path: Path) -> str:
    return f"DRIVER={_odbc_quote(driver)};DBQ={path.resolve()};"


def connect_access(path: Path, *, readonly: bool, pyodbc: Any | None = None) -> Any:
    driver_module = pyodbc or load_pyodbc()
    driver = access_driver(driver_module)
    return driver_module.connect(
        access_connection_string(driver, path), readonly=readonly, timeout=10,
    )


def choose_access_file(title: str = "Accessデータベースを選んでください") -> Path | None:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            selected = filedialog.askopenfilename(
                title=title,
                filetypes=(("Accessデータベース", "*.mdb *.accdb"), ("すべてのファイル", "*.*")),
                initialfile=config.access_database_name(),
            )
        finally:
            root.destroy()
    except Exception as error:
        raise RuntimeError("ファイル選択画面を開けませんでした。Windowsの画面からバッチを実行してください。") from error
    return Path(selected) if selected else None


def run(path: Path, log: batch_log.BatchLogger | None = None) -> int:
    from app.access_migration import run as run_shared_migration

    return run_shared_migration(path, log, forms=(_visit_definition(),))


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    from app.access_migration import main as run_shared_batch

    return run_shared_batch(argv, log_path=log_path)


if __name__ == "__main__":
    sys.exit(main())
