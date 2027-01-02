"""Shared interpreter for data-only Access mappings attached to form definitions."""

from __future__ import annotations

import datetime as dt
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

from dotenv import dotenv_values, load_dotenv

from app.repo_paths import shared_repository_root


def _load_development_environment(app_root: Path) -> None:
    if (app_root / ".env").is_file():
        return
    repository_root = shared_repository_root(app_root)
    if repository_root is None:
        return
    env_file = repository_root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)


_load_development_environment(Path(__file__).resolve().parent.parent)

from app import access_reader, batch_log, db, importer, store

_HISTORY_LOOKUPS = {"admission_history", "daycare_history", "daycare_end_history"}
from app.doctype import FORM_DEFINITIONS
from app.forms.access_migration import (
    AccessChoiceGroup,
    AccessMigration,
)
from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition, parse_row_error_key
from app.forms.row_values import empty_row, is_blank_row
from app.forms.records import restore_calculated_fields, snapshot
from app.value_parsing import parse_date_text, parse_number_value

JST = dt.timezone(dt.timedelta(hours=9))
UNMATCHED_PATIENT_NUMBER = "i-MEDIC利用者番号が見つからない"
AMBIGUOUS_PATIENT_NUMBER = "i-MEDIC利用者番号が複数人に該当"


class RowRejected(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _forms_with_mappings(forms: Iterable[FormDefinition]) -> tuple[tuple[FormDefinition, AccessMigration], ...]:
    return tuple(
        (form, form.access_migration)
        for form in forms
        if form.access_migration is not None
    )


def _migrations() -> tuple[tuple[FormDefinition, AccessMigration], ...]:
    return _forms_with_mappings(FORM_DEFINITIONS.values())


def _table_map(migration: AccessMigration) -> dict[str, Any]:
    return {table.name: table for table in migration.tables}


def _source_table(migration: AccessMigration, column: Any) -> str:
    return column.table or migration.primary_table


def _read_specs(
    definitions: tuple[tuple[FormDefinition, AccessMigration], ...],
) -> list[dict[str, Any]]:
    by_name: dict[str, dict[str, Any]] = {}
    for form, migration in definitions:
        tables = _table_map(migration)
        primary = tables.get(migration.primary_table)
        if primary is None:
            raise RuntimeError(f"{migration.primary_table}の対応表に主表がありません。")

        required_by_table: dict[str, set[str]] = defaultdict(set)
        required_by_table[migration.primary_table].update({
            migration.patient_number_column,
            migration.access_id_column,
            migration.created_at_column,
            migration.updated_at_column,
        } - {""})
        required_by_table[migration.primary_table].update(
            rule.column for rule in migration.exclusions
        )
        if migration.lookup.cancelled_column:
            required_by_table[migration.primary_table].add(migration.lookup.cancelled_column)
        for source in migration.columns:
            table = _source_table(migration, source)
            required_by_table[table].add(source.column)
            if source.field not in form.schema.all_fields:
                raise RuntimeError(
                    f"{migration.primary_table}の対応表に帳票の項目「{source.field}」がありません。"
                )
            if source.unknown_field and source.unknown_field not in form.schema.all_fields:
                raise RuntimeError(
                    f"{migration.primary_table}の対応表に帳票の項目「{source.unknown_field}」がありません。"
                )
        for source in (item for group in migration.row_groups for row in group.rows for item in row):
            required_by_table[_source_table(migration, source)].add(source.column)
        for group in migration.choice_groups:
            required_by_table[migration.primary_table].update(
                column for column, _value in group.checks
            )
            if group.summary_column:
                required_by_table[migration.primary_table].add(group.summary_column)
            field = form.schema.all_fields.get(group.field)
            if field is None:
                raise RuntimeError(
                    f"{migration.primary_table}の対応表に帳票の項目「{group.field}」がありません。"
                )
            if group.multiple != (field.kind == "multi"):
                raise RuntimeError(
                    f"{migration.primary_table}の対応表で帳票の項目「{group.field}」の選択形式が一致しません。"
                )
            if group.unknown_choice == "allow" and not field.allow_custom_choice:
                raise RuntimeError(
                    f"{migration.primary_table}の対応表で帳票の項目「{group.field}」は任意選択を許可していません。"
                )
            if group.unknown_choice == "other" and (
                not group.unknown_field
                or group.unknown_field not in form.schema.all_fields
            ):
                raise RuntimeError(
                    f"{migration.primary_table}の対応表で帳票の項目「{group.field}」のその他欄がありません。"
                )
            choices = set(field.options)
            choices.update(value for _column, value in group.checks)
            if group.default_value is not None:
                choices.add(group.default_value)
            if group.unknown_choice != "allow" and any(
                value not in field.options
                for _column, value in group.checks
            ):
                raise RuntimeError(
                    f"{migration.primary_table}の対応表で帳票の項目「{group.field}」のチェック値が選択肢にありません。"
                )
            if group.default_value is not None and (
                group.default_value not in field.options
                and not (group.unknown_choice == "allow" and field.allow_custom_choice)
            ):
                raise RuntimeError(
                    f"{migration.primary_table}の対応表で帳票の項目「{group.field}」の既定値が選択肢にありません。"
                )
            if group.unknown_choice != "allow" and any(
                value not in choices for _raw, value in group.summary_aliases
            ):
                raise RuntimeError(
                    f"{migration.primary_table}の対応表で帳票の項目「{group.field}」の選択肢変換が不正です。"
                )
        for split in migration.split_columns:
            required_by_table[migration.primary_table].add(split.column)
            missing_fields = set(split.fields) - set(form.schema.all_fields)
            if missing_fields:
                raise RuntimeError(
                    f"{migration.primary_table}の対応表に帳票の項目「{', '.join(sorted(missing_fields))}」がありません。"
                )
        for time_parts in migration.time_parts:
            required_by_table[migration.primary_table].update({
                time_parts.hour_column, time_parts.minute_column,
            })
            if time_parts.field not in form.schema.all_fields:
                raise RuntimeError(
                    f"{migration.primary_table}の対応表に帳票の項目「{time_parts.field}」がありません。"
                )
        for disease_group in migration.disease_groups:
            if len(disease_group.names) != len(disease_group.onset_dates):
                raise RuntimeError(
                    f"{migration.primary_table}の病名対応列の組が一致しません。"
                )
            required_by_table[migration.primary_table].update(disease_group.names)
            required_by_table[migration.primary_table].update(disease_group.onset_dates)
        for join in migration.joins:
            required_by_table[migration.primary_table].add(join.primary_key)
            required_by_table[join.table].update({join.related_key, join.latest_by})
        for table_name, required in required_by_table.items():
            table = tables.get(table_name)
            if table is None:
                raise RuntimeError(f"{migration.primary_table}の対応表にAccess表「{table_name}」がありません。")
            schema_columns = table.schema_columns or (
                migration.source_columns if table_name == migration.primary_table else ()
            )
            select_columns = table.select_columns or (
                migration.source_columns if table_name == migration.primary_table else ()
            )
            missing = required - set(schema_columns)
            unreadable = required - set(select_columns)
            if missing or unreadable:
                absent = "、".join(sorted(missing | unreadable))
                raise RuntimeError(
                    f"{migration.primary_table}の対応表でAccess表「{table_name}」の列が不足しています: {absent}"
                )
        if migration.lookup.kind == "floor_day":
            if (migration.lookup.floor_field not in form.schema.all_fields
                    or migration.lookup.date_field not in form.schema.all_fields):
                raise RuntimeError(f"{migration.primary_table}のフロアか日付が帳票の項目にありません。")
        elif not migration.patient_number_column:
            raise RuntimeError(f"{migration.primary_table}の対応表に利用者IDの列がありません。")
        if migration.lookup.kind in _HISTORY_LOOKUPS:
            if not migration.lookup.date_field or not migration.lookup.cancelled_column:
                raise RuntimeError(f"{migration.primary_table}のi-MEDIC照合条件が不足しています。")
            if migration.lookup.date_field not in form.schema.all_fields:
                raise RuntimeError(f"{migration.primary_table}の照合日が帳票の項目にありません。")
        if migration.duplicate_rule.phase == "source" and migration.duplicate_rule.fields != ("access_id",):
            raise RuntimeError(f"{migration.primary_table}のAccess ID重複規則が不正です。")

        for table in migration.tables:
            schema_columns = table.schema_columns or (
                migration.source_columns if table.name == migration.primary_table else ()
            )
            select_columns = table.select_columns or (
                migration.source_columns if table.name == migration.primary_table else ()
            )
            if not schema_columns or not select_columns:
                raise RuntimeError(f"Access表「{table.name}」の列指定が空です。")
            spec = {
                "table": table.name,
                "schema_columns": list(schema_columns),
                "select_columns": list(select_columns),
            }
            previous = by_name.get(table.name)
            if previous is not None:
                spec = {
                    "table": table.name,
                    "schema_columns": list(dict.fromkeys([*previous["schema_columns"], *schema_columns])),
                    "select_columns": list(dict.fromkeys([*previous["select_columns"], *select_columns])),
                }
            by_name[table.name] = spec
    return list(by_name.values())


def _positive_int(raw: Any, label: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise RowRejected(f"{label}不正")
    return raw


def _access_id(raw: Any, migration: AccessMigration) -> str | int:
    if migration.access_id_type == "integer":
        if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
            raise RowRejected("Access IDなしまたは形式不正")
        return raw
    if not isinstance(raw, str) or not raw.strip():
        raise RowRejected("Access IDなしまたは形式不正")
    return raw.strip()


def _valid_access_id(raw: Any, migration: AccessMigration) -> str | int | None:
    try:
        return _access_id(raw, migration)
    except RowRejected:
        return None


def _source_identifier(raw: Any) -> str:
    return "(空欄)" if raw is None or not str(raw).strip() else str(raw).strip()


def _source_id(raw: str | int, table: str, prefix: str = "") -> str:
    return f"legacy:{table}:{prefix}:{raw}" if prefix else f"legacy:{table}:{raw}"


def _clean_text(raw: Any, label: str, max_length: int | None) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise RowRejected(f"{label}の形式不正")
    value = raw.strip()
    if not value:
        return None
    if max_length is not None and len(value) > max_length:
        raise RowRejected(f"{label}が帳票の上限超過")
    return value


def _number_value(raw: Any, label: str) -> int | float | None:
    """Access の数の値。数の型のほか、数を文字で持つ列（VARCHAR）の、数として読める文字も受け付ける。

    文字は全角を半角にし、前後の空白を除く。空なら値なし。単位付きなど数として読めない文字は形式不正。
    """
    try:
        return parse_number_value(raw)
    except ValueError as error:
        raise RowRejected(f"{label}の形式不正") from error


def _date_value(raw: Any, label: str) -> str | None:
    if raw is None:
        return None
    value = raw.date() if isinstance(raw, dt.datetime) else raw
    if not isinstance(value, dt.date):
        raise RowRejected(f"{label}の形式不正")
    return value.isoformat()


def _date_text_value(raw: Any, label: str) -> str | None:
    try:
        return parse_date_text(raw)
    except ValueError as error:
        raise RowRejected(f"{label}の形式不正") from error


def _time_value(raw: Any, label: str) -> str | None:
    if raw is None:
        return None
    value = raw.time() if isinstance(raw, dt.datetime) else raw
    if not isinstance(value, dt.time):
        raise RowRejected(f"{label}の形式不正")
    if value.second or value.microsecond:
        raise RowRejected(f"{label}に分単位で扱えない値")
    return value.strftime("%H:%M")


def _time_text(raw: Any) -> str | None:
    from app.access_import import normalize_time_text

    return normalize_time_text(raw)


def _boolean_value(raw: Any, label: str) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        value = raw.strip().casefold()
        if not value:
            return None
        if value == "true":
            return True
        if value == "false":
            return False
    raise RowRejected(f"{label}の形式不正")


def _local_timestamp(raw: Any, label: str, *, required: bool) -> dt.datetime | None:
    if raw is None:
        if required:
            raise RowRejected(f"{label}なしまたは形式不正")
        return None
    if isinstance(raw, dt.date) and not isinstance(raw, dt.datetime):
        raw = dt.datetime.combine(raw, dt.time.min)
    if not isinstance(raw, dt.datetime):
        raise RowRejected(f"{label}なしまたは形式不正")
    if raw.tzinfo is None:
        return raw.replace(tzinfo=JST)
    return raw.astimezone(JST)


def _convert_column(
    field: FieldDefinition,
    source: Any,
    raw: Any,
) -> tuple[Any, tuple[str, Any] | None]:
    label = source.label or field.label or source.column
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if source.required:
            raise RowRejected(f"{label}なし")
        return None, None

    if source.converter == "number":
        return _number_value(raw, label), None
    if source.converter == "text":
        max_length = source.max_length if source.max_length is not None else field.maxlen
        return _clean_text(raw, label, max_length), None
    if source.converter == "boolean":
        value = _boolean_value(raw, source.column)
        if value is not None and source.boolean_labels:
            return (source.boolean_labels[0] if value else source.boolean_labels[1]), None
        return value, None
    if source.converter == "date" or source.converter == "datetime_date":
        value = _date_value(raw, label)
        if value is None and source.required:
            raise RowRejected(f"{label}なし")
        return value, None
    if source.converter == "date_text":
        value = _date_text_value(raw, label)
        if value is None and source.required:
            raise RowRejected(f"{label}なし")
        return value, None
    if source.converter == "month":
        value = _date_value(raw, label)
        return (value[:7] if value else None), None
    if source.converter == "datetime_time":
        value = _local_timestamp(raw, label, required=source.required)
        if value is None:
            return None, None
        if value.second or value.microsecond:
            raise RowRejected(f"{label}に分単位で扱えない値")
        return value.strftime("%H:%M"), None
    if source.converter == "time":
        return _time_value(raw, label), None
    if source.converter == "time_text":
        value = _time_text(raw)
        if value is None:
            raise RowRejected(f"{label}の形式不正")
        return value, None
    if source.converter == "choice":
        max_length = source.max_length if source.max_length is not None else field.maxlen
        value = _clean_text(raw, label, max_length)
        if value is None:
            return None, None
        allowed = set(source.allowed_values or field.options)
        if value in allowed:
            return value, None
        for fragment, choice in source.choice_containing:
            if fragment in value:
                return choice, None
        if source.unknown_choice == "clear":
            raise RowRejected(f"{label}に未対応の値")
        if source.unknown_choice == "other":
            if not source.unknown_field:
                raise RuntimeError(f"帳票項目「{source.field}」のその他の保存先がありません。")
            return "その他", (source.unknown_field, value)
        raise RowRejected(f"{label}に未対応の値")
    raise RuntimeError(f"対応していないAccess変換です: {source.converter}")


def _related_indexes(
    migration: AccessMigration,
    related_tables: dict[str, list[dict[str, Any]]],
) -> dict[tuple[str, str, str, str], dict[Any, dict[str, Any]]]:
    indexes = {}
    for join in migration.joins:
        index: dict[Any, dict[str, Any]] = {}
        for related in related_tables[join.table]:
            key = related.get(join.related_key)
            if key is None:
                continue
            previous = index.get(key)
            timestamp = related.get(join.latest_by)
            previous_timestamp = previous.get(join.latest_by) if previous else None
            if previous is None or (
                timestamp is not None
                and (previous_timestamp is None or timestamp > previous_timestamp)
            ):
                index[key] = related
        indexes[(join.table, join.primary_key, join.related_key, join.latest_by)] = index
    return indexes


def _join_row(
    migration: AccessMigration,
    primary: dict[str, Any],
    indexes: dict[tuple[str, str, str, str], dict[Any, dict[str, Any]]],
) -> dict[str, dict[str, Any] | None]:
    related = {}
    for join in migration.joins:
        index = indexes[(join.table, join.primary_key, join.related_key, join.latest_by)]
        related[join.table] = index.get(primary.get(join.primary_key))
    return related


def _choice_group_value(
    form: FormDefinition,
    group: AccessChoiceGroup,
    source_row: dict[str, Any],
) -> tuple[Any, tuple[str, Any] | None, tuple[str, ...], bool]:
    field = form.schema.all_fields[group.field]
    selected_values = set()
    invalid_columns = []
    for column, value in group.checks:
        try:
            checked = _boolean_value(source_row.get(column), column)
        except RowRejected:
            invalid_columns.append(column)
            continue
        if checked:
            selected_values.add(value)
    if invalid_columns:
        return None, None, tuple(invalid_columns), False
    selected = [value for _column, value in group.checks if value in selected_values]
    if selected:
        multi_checked = not group.multiple and len(selected) > 1
        return (selected if group.multiple else selected[0]), None, (), multi_checked

    raw = source_row.get(group.summary_column) if group.summary_column else None
    if raw is None:
        return group.default_value, None, (), False
    label = group.summary_column or field.label or group.field
    try:
        value = _clean_text(raw, label, field.maxlen)
    except RowRejected:
        return None, None, (label,), False
    if value is None:
        return group.default_value, None, (), False
    value = dict(group.summary_aliases).get(value, value)
    allowed = set(field.options)
    if value in allowed:
        return ([value] if group.multiple else value), None, (), False
    if group.unknown_choice == "allow" and field.allow_custom_choice:
        return ([value] if group.multiple else value), None, (), False
    if group.unknown_choice == "other":
        return "その他", (group.unknown_field, value), (), False
    if group.unknown_choice == "clear":
        return None, None, (label,), False
    return None, None, (label,), False


def _split_number_pair(raw: Any, column: str, separator: str) -> tuple[int | float, int | float]:
    if not isinstance(raw, str):
        raise RowRejected(f"{column}の形式不正")
    escaped = re.escape(separator)
    if separator == "/":
        escaped = r"[/／]"
    match = re.fullmatch(
        rf"\s*([+-]?\d+(?:\.\d+)?)\s*{escaped}\s*([+-]?\d+(?:\.\d+)?)\s*",
        raw,
    )
    if match is None:
        raise RowRejected(f"{column}の形式不正")
    return _number_value(float(match.group(1)), column), _number_value(float(match.group(2)), column)


def _time_parts_value(hour: Any, minute: Any) -> str | None:
    if hour is None and minute is None:
        return None
    if (
        isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23
        or isinstance(minute, bool) or not isinstance(minute, int) or not 0 <= minute <= 59
    ):
        raise RowRejected("測定時刻の形式不正")
    return f"{hour:02d}:{minute:02d}"


# i-MEDIC の発症日不詳を表す番兵の日付（1910/12/31 以前）。app/importer.py の取り込みと揃える。
_UNKNOWN_ONSET_LIMIT = dt.date(1910, 12, 31)
_EXCEL_EPOCH = dt.date(1899, 12, 30)


def _past_onset_text(raw: str) -> str:
    """既往歴の発症日の文字を移す形にする。

    旧 Excel から保存された日付の内部の数値（半角数字だけで、1900〜2100 の西暦の年ではないもの）は、
    1900年基準の日付とみなして YYYY/M/D に直す。1910/12/31 以前は発症日不詳。
    それ以外は書かれたとおり返す。
    """
    text = raw.strip()
    if not re.fullmatch(r"[0-9]+", text) or 1900 <= int(text) <= 2100:
        return raw
    try:
        date = _EXCEL_EPOCH + dt.timedelta(days=int(text))
    except OverflowError:
        return raw
    if date <= _UNKNOWN_ONSET_LIMIT:
        return "発症日不詳"
    return f"{date.year}/{date.month}/{date.day}"


def _disease_values(
    migration: AccessMigration,
    source_row: dict[str, Any],
    warnings: Counter[str],
) -> list[dict[str, Any]]:
    diseases = []
    for group in migration.disease_groups:
        for sequence, (name_column, date_column) in enumerate(
            zip(group.names, group.onset_dates, strict=True),
            start=1,
        ):
            try:
                name = _clean_text(source_row.get(name_column), name_column, None)
            except RowRejected:
                warnings[f"{name_column}を読めず空にした"] += 1
                name = None
            # Access で使っていない欄には「0」が入っている。病名が無い欄は発症日があっても移さない。
            if name is None or name == "0":
                continue
            raw_date = source_row.get(date_column)
            onset_date = None
            onset_text = None
            if group.kind == "current":
                try:
                    onset_date = _date_value(raw_date, date_column)
                except RowRejected:
                    warnings[f"{date_column}を読めず空にした"] += 1
            elif raw_date is not None and raw_date != "":
                if isinstance(raw_date, str):
                    onset_text = _past_onset_text(raw_date)
                elif isinstance(raw_date, dt.datetime):
                    onset_text = raw_date.isoformat(sep=" ")
                elif isinstance(raw_date, dt.date):
                    onset_text = raw_date.isoformat()
                else:
                    warnings[f"{date_column}を読めず空にした"] += 1
            disease = {
                "kind": group.kind,
                "sequence": sequence,
                "primary": False,
                "name": name,
                "onset_date": onset_date if group.kind == "current" else None,
                "onset_unknown": False,
                "onset_text": onset_text,
            }
            diseases.append(disease)
    return diseases


def normalize_row(
    form: FormDefinition,
    migration: AccessMigration,
    source_row: dict[str, Any],
    related_rows: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Convert one row through the declared column map and shared converters."""
    access_id = _access_id(source_row.get(migration.access_id_column), migration)
    patient_number = (
        None if migration.lookup.kind == "floor_day"
        else _positive_int(source_row.get(migration.patient_number_column), "利用者ID")
    )
    values = {field.key: None for field in form.fields}
    warnings: Counter[str] = Counter()
    related_rows = related_rows or {}
    for source in migration.columns:
        table_name = _source_table(migration, source)
        row = source_row if table_name == migration.primary_table else related_rows.get(table_name)
        raw = row.get(source.column) if row is not None else None
        try:
            value, additional = _convert_column(form.schema.all_fields[source.field], source, raw)
        except RowRejected:
            if source.required or not (migration.clear_unreadable_optional or source.invalid_time_label):
                raise
            values[source.field] = None
            if source.unknown_field:
                values[source.unknown_field] = None
            warning_label = source.invalid_time_label or source.column
            warnings[f"{warning_label}を読めず空にした"] += 1
            continue
        values[source.field] = value
        if additional is not None:
            extra_field, extra_value = additional
            values[extra_field] = extra_value

    row_columns: dict[str, list[dict[str, str]]] = {}
    for row_group in migration.row_groups:
        definition = form.schema.all_fields[row_group.field]
        rows: list[dict[str, Any]] = []
        columns_of_rows: list[dict[str, str]] = []
        for sources in row_group.rows:
            converted = empty_row(definition)
            columns: dict[str, str] = {}
            for source in sources:
                table_name = _source_table(migration, source)
                row = source_row if table_name == migration.primary_table else related_rows.get(table_name)
                raw = row.get(source.column) if row is not None else None
                columns[source.field] = source.column
                try:
                    value, additional = _convert_column(definition.row_field(source.field), source, raw)
                except RowRejected:
                    if source.required or not (migration.clear_unreadable_optional or source.invalid_time_label):
                        raise
                    warnings[f"{source.invalid_time_label or source.column}を読めず空にした"] += 1
                    continue
                if value is not None:
                    converted[source.field] = value
                if additional is not None:
                    converted[additional[0]] = additional[1]
            if not is_blank_row(converted):
                rows.append(converted)
                columns_of_rows.append(columns)
        values[row_group.field] = rows
        row_columns[row_group.field] = columns_of_rows

    for group in migration.choice_groups:
        value, additional, invalid_columns, multi_checked = _choice_group_value(
            form, group, source_row,
        )
        if invalid_columns:
            if not migration.clear_unreadable_optional:
                raise RowRejected(f"{invalid_columns[0]}の形式不正")
            values[group.field] = None
            if group.unknown_field:
                values[group.unknown_field] = None
            for column in invalid_columns:
                warnings[f"{column}を読めず空にした"] += 1
            continue
        values[group.field] = value
        if multi_checked:
            warnings[f"{group.summary_column or group.field}の複数チェックのため先頭を採用"] += 1
        if additional is not None:
            extra_field, extra_value = additional
            values[extra_field] = extra_value

    for group in migration.weekday_bits:
        selected: list[str] = []
        for column, choice_value in group.columns:
            raw = source_row.get(column)
            if raw is None or raw == "":
                continue
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise RowRejected(f"{column}の形式不正")
            if raw & group.bit:
                selected.append(choice_value)
        values[group.field] = selected or None

    for split in migration.split_columns:
        raw = source_row.get(split.column)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        try:
            values[split.fields[0]], values[split.fields[1]] = _split_number_pair(
                raw, split.column, split.separator,
            )
        except RowRejected:
            if not migration.clear_unreadable_optional:
                raise
            values[split.fields[0]] = None
            values[split.fields[1]] = None
            warnings[split.invalid_reason or f"{split.column}を読めず空にした"] += 1

    for time_parts in migration.time_parts:
        hour = source_row.get(time_parts.hour_column)
        minute = source_row.get(time_parts.minute_column)
        if isinstance(hour, str) and not hour.strip():
            hour = None
        if isinstance(minute, str) and not minute.strip():
            minute = None
        try:
            values[time_parts.field] = _time_parts_value(hour, minute)
        except RowRejected:
            if not migration.clear_unreadable_optional:
                raise
            values[time_parts.field] = None
            warnings[
                time_parts.invalid_reason
                or f"{time_parts.hour_column}/{time_parts.minute_column}を読めず空にした"
            ] += 1

    diseases = _disease_values(migration, source_row, warnings)

    required = set(migration.required_timestamps)
    def local_timestamp(column: str, label: str, key: str) -> dt.datetime | None:
        raw = source_row.get(column) if column else None
        try:
            return _local_timestamp(raw, label, required=key in required)
        except RowRejected:
            if key in required or not migration.clear_unreadable_optional:
                raise
            warnings[f"{column or label}を読めず空にした"] += 1
            return None

    created_at = local_timestamp(migration.created_at_column, "作成日時", "created_at")
    updated_at = local_timestamp(migration.updated_at_column, "最終更新日時", "updated_at")
    if migration.reject_created_after_updated and created_at and updated_at and created_at > updated_at:
        raise RowRejected("作成日時と最終更新日時の順序不正")

    cancelled = None
    if migration.lookup.kind in _HISTORY_LOOKUPS:
        cancelled = _boolean_value(
            source_row.get(migration.lookup.cancelled_column or ""), "キャンセル",
        )
        if cancelled is None:
            raise RowRejected("キャンセルの形式不正")
        values = form.prepare_external_input(values, {"cancelled": cancelled})

    values = form.prepare_input(values)
    errors = form.validate(values, include_input=False)
    if errors:
        required_fields = {source.field for source in migration.columns if source.required}
        error_fields = errors.field_errors
        if errors.non_field_errors or required_fields.intersection(error_fields) or not migration.clear_unreadable_optional:
            reason_map = dict(migration.validation_reasons)
            reason = next((reason_map[key] for key in error_fields if key in reason_map), None)
            raise RowRejected(reason or migration.validation_fallback_reason)
        source_labels = {source.field: source.column for source in migration.columns}
        source_labels.update({group.field: group.summary_column or group.field for group in migration.choice_groups})
        cleared_rows: set[str] = set()
        for field_key in error_fields:
            if field_key in values:
                values[field_key] = None
                label = source_labels.get(field_key, field_key)
                warnings[f"{label}を読めず空にした"] += 1
                continue
            parsed = parse_row_error_key(field_key)
            if parsed is None or parsed[0] not in row_columns:
                continue
            name, index, sub_key = parsed
            values[name][index][sub_key] = empty_row(form.schema.all_fields[name])[sub_key]
            warnings[f"{row_columns[name][index].get(sub_key, field_key)}を読めず空にした"] += 1
            cleared_rows.add(name)
        for name in cleared_rows:
            values[name] = [row for row in values[name] if not is_blank_row(row)]
        errors = form.validate(values, include_input=False)
        if errors:
            reason_map = dict(migration.validation_reasons)
            reason = next((reason_map[key] for key in errors.field_errors if key in reason_map), None)
            raise RowRejected(reason or migration.validation_fallback_reason)

    return {
        "source_id": _source_id(access_id, migration.primary_table, migration.source_id_prefix),
        "source_identifier": _source_identifier(source_row.get(migration.access_id_column)),
        "access_id": access_id,
        "access_patient_number": patient_number,
        "ptid": None,
        "record_key": None,
        "cancelled": cancelled,
        "values": values,
        "diseases": diseases,
        "created_at": created_at,
        "updated_at": updated_at,
        "warnings": warnings,
    }


def _field_value(record: dict[str, Any], field: str) -> Any:
    if field in {"access_id", "ptid", "source_id", "created_at", "updated_at"}:
        return record.get(field)
    return record["values"].get(field)


def _deduplicate(
    migration: AccessMigration,
    records: list[dict[str, Any]],
    rejects: Counter[str],
) -> list[dict[str, Any]]:
    rule = migration.duplicate_rule
    if rule.phase == "source":
        return records
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        groups[tuple(_field_value(record, field) for field in rule.fields)].append(record)
    kept = []
    for group in groups.values():
        if len(group) == 1:
            kept.extend(group)
        elif rule.mode == "reject_all":
            rejects[rule.reason] += len(group)
        elif rule.mode == "keep_latest":
            def order(record: dict[str, Any]) -> tuple[tuple[bool, Any], ...]:
                return tuple(
                    (value is not None, value)
                    for value in (_field_value(record, field) for field in rule.order_by)
                )

            winner = max(group, key=order)
            kept.append(winner)
            rejects[rule.reason] += len(group) - 1
        else:
            raise RuntimeError(f"{migration.primary_table}の重複規則が不正です。")
    return kept


def plan_migration(
    form: FormDefinition,
    migration: AccessMigration,
    source_rows: list[dict[str, Any]],
    related_tables: dict[str, list[dict[str, Any]]],
    patient_matches: dict[int, list[int]],
    existing_source_ids: set[str] | None = None,
) -> dict[str, Any]:
    rejects: Counter[str] = Counter()
    waiting = 0
    already_imported = 0
    warnings: Counter[str] = Counter()
    records = []
    existing_source_ids = existing_source_ids or set()
    rule = migration.duplicate_rule
    duplicated_source_ids: set[str] = set()
    if rule.phase == "source" and rule.mode == "reject_all":
        counts = Counter(_source_identifier(row.get(migration.access_id_column)) for row in source_rows)
        duplicated_source_ids = {identifier for identifier, count in counts.items() if count > 1}
    indexes = _related_indexes(migration, related_tables)

    for source in source_rows:
        identifier = _source_identifier(source.get(migration.access_id_column))
        if identifier in duplicated_source_ids:
            continue
        try:
            access_id = _access_id(source.get(migration.access_id_column), migration)
        except RowRejected:
            access_id = None
        is_existing = (
            access_id is not None
            and _source_id(access_id, migration.primary_table, migration.source_id_prefix) in existing_source_ids
        )
        if is_existing and rule.phase == "source":
            already_imported += 1
            continue

        excluded = False
        try:
            for exclusion in migration.exclusions:
                value = _boolean_value(source.get(exclusion.column), exclusion.column)
                if value is exclusion.value:
                    waiting += 1
                    excluded = True
                    break
            if excluded:
                if is_existing:
                    already_imported += 1
                continue
            record = normalize_row(form, migration, source, _join_row(migration, source, indexes))
            warnings.update(record["warnings"])
        except RowRejected as error:
            if is_existing:
                already_imported += 1
            else:
                rejects[error.reason] += 1
            continue

        if migration.lookup.kind == "floor_day":
            floor_field, date_field = migration.lookup.floor_field, migration.lookup.date_field
            record["subject"] = (record["values"][floor_field], dt.date.fromisoformat(record["values"][date_field]))
            records.append(record)
            continue
        matches = patient_matches.get(record["access_patient_number"], [])
        if not matches:
            if is_existing:
                already_imported += 1
            else:
                rejects[UNMATCHED_PATIENT_NUMBER] += 1
            continue
        if len(matches) > 1:
            if is_existing:
                already_imported += 1
            else:
                rejects[AMBIGUOUS_PATIENT_NUMBER] += 1
            continue
        record["ptid"] = matches[0]
        if migration.lookup.kind in _HISTORY_LOOKUPS:
            date_field = migration.lookup.date_field
            record["record_key"] = (
                record["ptid"],
                dt.date.fromisoformat(record["values"][date_field]),
                record["cancelled"],
            )
        records.append(record)

    records = _deduplicate(migration, records, rejects)
    if rule.phase == "mapped":
        already_imported += sum(row["source_id"] in existing_source_ids for row in records)
        records = [row for row in records if row["source_id"] not in existing_source_ids]
    if rule.phase == "source" and rule.mode == "reject_all" and duplicated_source_ids:
        rejects[rule.reason] += sum(
            1 for row in source_rows
            if _source_identifier(row.get(migration.access_id_column)) in duplicated_source_ids
        )
    return {
        "total": len(source_rows),
        "waiting": waiting,
        "already_imported": already_imported,
        "records": records,
        "rejects": rejects,
        "warnings": warnings,
    }


def _patient_numbers(
    definitions: tuple[tuple[FormDefinition, AccessMigration], ...],
    tables: dict[str, list[dict[str, Any]]],
    existing_source_ids: set[str] | None = None,
) -> list[int]:
    numbers = set()
    existing_source_ids = existing_source_ids or set()
    for _form, migration in definitions:
        if migration.lookup.kind == "floor_day":
            continue   # 利用者の記録ではないので、i-MEDIC の利用者番号変換表で照合しない
        for row in tables[migration.primary_table]:
            try:
                access_id = _access_id(row.get(migration.access_id_column), migration)
            except RowRejected:
                access_id = None
            if (
                migration.duplicate_rule.phase == "source"
                and access_id is not None
                and _source_id(access_id, migration.primary_table, migration.source_id_prefix) in existing_source_ids
            ):
                continue
            try:
                numbers.add(_positive_int(row.get(migration.patient_number_column), "利用者ID"))
            except RowRejected:
                continue
    return sorted(numbers)


def _date_key(raw_date: Any) -> dt.date:
    if isinstance(raw_date, dt.datetime):
        return raw_date.date()
    if isinstance(raw_date, dt.date):
        return raw_date
    return dt.date.fromisoformat(str(raw_date))


def _candidate_key(record: dict[str, Any]) -> tuple[int, dt.date, bool]:
    raw_date = record.get("admission_date")
    if raw_date is None:
        raw_date = record.get("start_date")
    if raw_date is None:
        raw_date = record["end_date"]
    return (
        int(record["ptid"]),
        _date_key(raw_date),
        bool(record["is_cancelled"]),
    )


def _candidate_map(records: list[dict[str, Any]]) -> dict[tuple[int, dt.date, bool], list[str]]:
    result: dict[tuple[int, dt.date, bool], list[str]] = defaultdict(list)
    for record in records:
        key = _candidate_key(record)
        if record.get("record_ids") is not None:
            result[key].extend(str(record_id) for record_id in record["record_ids"])
        elif record.get("record_id") is not None:
            result[key].append(str(record["record_id"]))
        else:
            result[key]
    return dict(result)


_CANDIDATE_REASONS = {
    "no_same_day_record": "利用者はいるがその日の予定が無い",
    "unsupported_record_type": "予定の種類が対象外",
    "cancellation_state_mismatch": "取消の状態が合わない",
    "multiple_candidates": "候補が複数ある",
}


def _candidate_reasons(records: list[dict[str, Any]]) -> dict[tuple[int, dt.date, bool], str]:
    return {
        _candidate_key(record): _CANDIDATE_REASONS[record["match_status"]]
        for record in records
        if record.get("match_status") in _CANDIDATE_REASONS
    }


def _records_for_lookup(
    migration: AccessMigration,
    plan: dict[str, Any],
) -> list[dict[str, Any]]:
    if migration.lookup.kind not in _HISTORY_LOOKUPS:
        return []
    date_field = migration.lookup.date_field
    date_key = (
        "admission_date" if migration.lookup.kind == "admission_history"
        else "end_date" if migration.lookup.kind == "daycare_end_history"
        else "start_date"
    )
    return [
        {
            "ptid": row["ptid"],
            date_key: _date_key(row["values"][date_field]),
            "cancelled": row["cancelled"],
        }
        for row in plan["records"]
    ]


def _resolve_lookups(
    prepared: list[dict[str, Any]],
) -> None:
    resident_ids = sorted({
        row["ptid"]
        for item in prepared
        if item["migration"].lookup.kind == "resident"
        for row in item["plan"]["records"]
    })
    if resident_ids:
        try:
            residents = importer.fetch_visit_residents(resident_ids)
        except Exception as error:
            raise RuntimeError("i-MEDICから利用者情報を確認できませんでした。何も書き込みません。") from error
        for item in prepared:
            if item["migration"].lookup.kind == "resident":
                item["lookup"] = {"residents": residents}

    for item in prepared:
        migration = item["migration"]
        if migration.lookup.kind not in _HISTORY_LOOKUPS:
            continue
        records = _records_for_lookup(migration, item["plan"])
        try:
            candidates = (
                importer.fetch_admission_import_candidates(records)
                if migration.lookup.kind == "admission_history"
                else importer.fetch_daycare_end_import_candidates(records)
                if migration.lookup.kind == "daycare_end_history"
                else importer.fetch_daycare_import_candidates(records)
            )
        except Exception as error:
            raise RuntimeError(
                f"i-MEDICで{migration.primary_table}の予定を確認できませんでした。何も書き込みません。"
            ) from error
        item["lookup"] = {
            "candidates": _candidate_map(candidates),
            "reasons": _candidate_reasons(candidates),
        }


def _count_rejections(rejections: dict[str, Any]) -> dict[str, int]:
    return {
        reason: len(count) if isinstance(count, (list, tuple, set)) else int(count)
        for reason, count in rejections.items()
    }


def _prepare_preview(
    migration: AccessMigration,
    plan: dict[str, Any],
    lookup: dict[str, Any],
    existing_source_ids: set[str],
    existing_external_keys: set[tuple[int, str]],
    existing_floor_days: set[tuple[str, dt.date]] = frozenset(),
    form_title: str = "入所連絡票",
) -> dict[str, Any]:
    rejects: Counter[str] = Counter(plan["rejects"])
    warnings: Counter[str] = Counter(plan.get("warnings", {}))
    rows = []
    already_imported = int(plan.get("already_imported", 0))
    matched_candidates = 0
    for row in plan["records"]:
        if row["source_id"] in existing_source_ids:
            already_imported += 1
            continue
        imported = None
        external_record_id = None
        if migration.lookup.kind == "floor_day":
            if row["subject"] in existing_floor_days:
                rejects["アプリに既に同じフロア・日付の記録がある"] += 1
                continue
        elif migration.lookup.kind == "resident":
            imported = lookup.get("residents", {}).get(row["ptid"])
            if imported is None:
                rejects["i-MEDIC利用者ID不一致"] += 1
                continue
        elif migration.lookup.kind in _HISTORY_LOOKUPS:
            record_ids = lookup.get("candidates", {}).get(row["record_key"], [])
            if not record_ids:
                reason = lookup.get("reasons", {}).get(row["record_key"], "i-MEDICに結び付かない")
                rejects[reason] += 1
                continue
            if len(record_ids) != 1:
                reason = lookup.get("reasons", {}).get(row["record_key"], "i-MEDICの候補が1件に決まらない")
                rejects[reason] += 1
                continue
            matched_candidates += 1
            external_record_id = record_ids[0]
        if external_record_id is not None and (row["ptid"], external_record_id) in existing_external_keys:
            rejects[f"アプリに既に{form_title}がある"] += 1
            continue
        candidate = dict(row)
        candidate["imported"] = imported
        candidate["external_record_id"] = external_record_id
        rows.append(candidate)
    return {
        "total": plan["total"],
        "waiting": plan["waiting"],
        "rows": rows,
        "already_imported": already_imported,
        "rejects": rejects,
        "warnings": warnings,
        "matched_candidates": matched_candidates,
    }


def _build_saved_rows(
    form: FormDefinition,
    migration: AccessMigration,
    preview: dict[str, Any],
    progress: Callable[[int, int], None] | None = None,
) -> list[dict[str, Any]]:
    saved_rows = []
    total = len(preview["rows"])
    external_imports = {}
    if migration.lookup.kind in _HISTORY_LOOKUPS:
        if form.fetch_external_imports is None:
            raise RuntimeError(f"{migration.primary_table}の外部予定取込関数が帳票定義にありません。")
        external_imports = form.fetch_external_imports(
            [(row["ptid"], row["external_record_id"]) for row in preview["rows"]]
        )
    for index, row in enumerate(preview["rows"]):
        if progress is not None:
            progress(index, total)
        imported = row["imported"]
        if migration.lookup.kind in _HISTORY_LOOKUPS:
            imported = external_imports[(int(row["ptid"]), str(row["external_record_id"]))]
            if bool(imported.external_state.get("cancelled")) is not row["cancelled"]:
                raise RuntimeError("移行中にi-MEDICの予定状態が変わりました。最初から再実行してください。")

        values = dict(row["values"])
        provenance = restore_calculated_fields(form, values, imp=imported)
        for group in migration.weekday_bits:
            if group.only_when is not None:
                cond_field, cond_values = group.only_when
                if values.get(cond_field) not in cond_values:
                    values[group.field] = None
        external_state = getattr(imported, "external_state", {}) if imported else {}
        values = form.prepare_external_input(values, external_state)
        values = form.prepare_input(values)
        errors = form.validate(values, include_input=False)
        if errors:
            raise RuntimeError(f"{migration.primary_table}の帳票項目を保存できる形にできませんでした。")

        recorded_on = values.get("written_on")
        for field in form.fields:
            if field.key in provenance or field.key == "written_on":
                continue
            value = values.get(field.key)
            provenance[field.key] = {
                "origin": "access",
                "recorded_on": recorded_on,
                "source_label": migration.source_label or f"Access {migration.primary_table}",
                "date_kind": "記録日",
                "status": "empty" if value is None or (field.kind == "rows" and not value) else "present",
                "note": "",
            }
        saved_snapshot = (
            snapshot(imported)
            if imported is not None
            else {"basic": {}, "diseases": []}
        )
        if migration.disease_groups:
            saved_snapshot["diseases"] = row["diseases"]
        saved = {
            "source_id": row["source_id"],
            "source_identifier": row["source_identifier"],
            "ptid": row["ptid"],
            **({"subject_floor": row["subject"][0], "subject_date": row["subject"][1]}
               if migration.lookup.kind == "floor_day" else {}),
            "values": values,
            "provenance": provenance,
            "snapshot": saved_snapshot,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if row.get("external_record_id") is not None:
            saved["external_record_id"] = row["external_record_id"]
        saved_rows.append(saved)
    return saved_rows


def _format_result(
    migration: AccessMigration,
    preview: dict[str, Any],
    imported_count: int,
    skipped_on_insert: int,
    log: batch_log.BatchLogger | None,
) -> None:
    say = log.say if log is not None else print
    rejects = _count_rejections(preview.get("rejects", {}))
    if waiting := int(preview.get("waiting", 0)):
        waiting_reason = next(
            (rule.reason for rule in migration.exclusions), "その他の除外",
        )
        rejects[waiting_reason] = rejects.get(waiting_reason, 0) + waiting
    excluded = sum(rejects.values())
    skipped = int(preview.get("already_imported", 0)) + skipped_on_insert
    total = int(preview["total"])
    say(
        f"{migration.primary_table}: 対象 {total}件 / 移した {imported_count}件 / "
        f"移行済みで飛ばした {skipped}件 / 移さない {excluded}件"
    )
    for reason, count in sorted(rejects.items()):
        say(f"  {reason}: {count}件")
    for reason, count in sorted(preview.get("warnings", {}).items()):
        say(f"  {reason}: {count}件")


def run(
    path: Path,
    log: batch_log.BatchLogger | None = None,
    *,
    forms: Iterable[FormDefinition] | None = None,
) -> int:
    """Read Access once, interpret each form's declaration, prepare all rows, then save."""
    selected_forms = tuple(FORM_DEFINITIONS.values()) if forms is None else tuple(forms)
    definitions = _forms_with_mappings(selected_forms)
    if not definitions:
        raise RuntimeError("Access移行の対応表が登録されていません。")

    say = log.say if log is not None else print
    selected_labels = [_form_choice_label(form, migration) for form, migration in definitions]
    say(f"選んだ帳票（{len(definitions)}件）: {'、'.join(selected_labels)}")
    if log is not None:
        log.set_context(選んだ帳票="、".join(selected_labels))

    def stage(name: str) -> None:
        if log is not None:
            log.set_stage(name)

    def done(message: str) -> None:
        (log.say if log is not None else print)(f"      {message}")

    imedic_before = dict(db.imedic_stats)

    def imedic_load() -> str:
        queries = db.imedic_stats["queries"] - imedic_before["queries"]
        seconds = db.imedic_stats["seconds"] - imedic_before["seconds"]
        return f"i-MEDICへの問い合わせ: {queries:,}本、計{seconds:.1f}秒"

    stage("Accessファイルの読み取り")
    read_specs = _read_specs(definitions)
    table_names = [spec["table"] for spec in read_specs]
    def report_replaced(table: str, column: str, count: int) -> None:
        message = (
            f"      読み解けない文字を「�」に置き換えました: "
            f"表「{table}」列「{column}」 {count}件"
        )
        if log is not None:
            log.say(message)
        else:
            print(message)

    table_rows = access_reader.read_tables(path, read_specs, on_replaced=report_replaced)
    tables = dict(zip(table_names, table_rows, strict=True))
    done("Accessを読み終えました: " + "、".join(
        f"{name} {len(rows):,}件" for name, rows in tables.items()
    ))

    source_ids = sorted({
        _source_id(access_id, migration.primary_table, migration.source_id_prefix)
        for _form, migration in definitions
        for source in tables[migration.primary_table]
        for access_id in [_valid_access_id(source.get(migration.access_id_column), migration)]
        if access_id is not None
    })
    stage("移行済みAccess行の確認")
    try:
        existing_source_ids = store.access_source_ids(source_ids)
    except Exception as error:
        raise RuntimeError(
            "独自データ用DBで移行履歴を確認できませんでした。接続設定と権限を確認してください。"
        ) from error
    done(f"移行済みの行: {len(existing_source_ids):,}件（{len(source_ids):,}件中）")

    stage("i-MEDICの照合（利用者番号変換表）")
    patient_numbers = _patient_numbers(definitions, tables, existing_source_ids)
    if patient_numbers:
        try:
            patient_matches = importer.fetch_access_patient_matches(patient_numbers)
        except Exception as error:
            raise RuntimeError(
                "i-MEDICの利用者番号変換表（tbl_ptcnv）を読み取れませんでした。"
                "権限と接続を確認してください。何も書き込みません。"
            ) from error
    else:
        patient_matches = {}
    done(f"i-MEDICの照合が終わりました: 利用者番号 {len(patient_numbers):,}件を照合")

    prepared = []
    for form, migration in definitions:
        stage(f"{migration.primary_table}の行整理")
        related = {
            table.name: tables[table.name]
            for table in migration.tables
            if table.name != migration.primary_table
        }
        plan = plan_migration(
            form, migration, tables[migration.primary_table], related, patient_matches,
            existing_source_ids,
        )
        prepared.append({
            "form": form,
            "migration": migration,
            "plan": plan,
            "lookup": {},
            "preview": None,
            "rows_to_save": None,
        })
        done(f"{migration.primary_table}: {len(plan['records']):,}件を整理しました")

    stage("i-MEDICの照合（利用者情報・入所の予定）")
    _resolve_lookups(prepared)
    done("i-MEDICの照合が終わりました")

    stage("独自データ用DBの表の更新")
    try:
        db.init_app_db()
    except Exception as error:
        raise RuntimeError(
            "独自データ用DBの準備または表の更新に失敗しました。接続設定と権限を確認してください。"
        ) from error
    done("表の更新が終わりました")

    external_keys_by_form: dict[str, list[tuple[int, str]]] = {}
    for item in prepared:
        migration = item["migration"]
        if migration.lookup.kind not in _HISTORY_LOOKUPS:
            continue
        candidates = item["lookup"].get("candidates", {})
        keys = {
            (row["ptid"], record_ids[0])
            for row in item["plan"]["records"]
            if len(record_ids := candidates.get(row["record_key"], [])) == 1
        }
        external_keys_by_form[item["form"].key] = sorted(keys)

    stage("既存移行履歴の確認")
    try:
        existing_external_by_form = {
            form_type: store.existing_external_record_keys(form_type, keys)
            for form_type, keys in external_keys_by_form.items()
            if keys
        }
    except Exception as error:
        raise RuntimeError("独自データ用DBで移行履歴を確認できませんでした。接続設定と権限を確認してください。") from error
    done("移行履歴の確認が終わりました")

    existing_floor_days_by_form: dict[str, set[tuple[str, dt.date]]] = {}
    for item in prepared:
        if item["migration"].lookup.kind == "floor_day":
            keys = sorted({row["subject"] for row in item["plan"]["records"]})
            try:
                existing_floor_days_by_form[item["form"].key] = store.existing_floor_day_keys(item["form"].key, keys)
            except Exception as error:
                raise RuntimeError("独自データ用DBで既存の記録を確認できませんでした。接続設定と権限を確認してください。") from error

    # Build every form's final row before the first write. Preparation failure therefore cannot
    # leave a preceding form saved while the log still claims that saving has not started.
    for item in prepared:
        form = item["form"]
        migration = item["migration"]
        stage(f"{migration.primary_table}の保存データ準備")
        item["preview"] = _prepare_preview(
            migration,
            item["plan"],
            item["lookup"],
            existing_source_ids,
            existing_external_by_form.get(form.key, set()),
            existing_floor_days_by_form.get(form.key, set()),
            form_title=form.title,
        )
        try:
            item["rows_to_save"] = _build_saved_rows(
                form, migration, item["preview"],
                progress=log.set_progress if log is not None else None,
            )
        except Exception as error:
            raise RuntimeError(
                f"{migration.primary_table}を移行するデータの準備に失敗しました。保存は開始していません。"
            ) from error
        done(f"{migration.primary_table}: 保存する行 {len(item['rows_to_save'] or []):,}件")

    saved_counts: list[tuple[str, int]] = []
    for item in prepared:
        form = item["form"]
        migration = item["migration"]
        rows_to_save = item["rows_to_save"]
        imported_count = 0
        if rows_to_save:
            stage(f"{migration.primary_table}の独自データ用DBへの保存")
            try:
                imported_count = store.import_access_rows(
                    rows_to_save,
                    form.key,
                    conflict_target=(
                        "all_unique_constraints" if migration.lookup.kind in _HISTORY_LOOKUPS
                        else "floor_day" if migration.lookup.kind == "floor_day"
                        else "access_source_id"
                    ),
                )
            except Exception as error:
                say = log.say if log is not None else print
                prior = "、".join(f"{table} {count}件" for table, count in saved_counts) or "なし"
                say(f"今回の失敗前に保存済みの帳票: {prior}")
                raise RuntimeError(f"{migration.primary_table}を独自データ用DBへ保存できませんでした。") from error
        skipped_on_insert = len(rows_to_save) - imported_count
        saved_counts.append((migration.primary_table, imported_count))
        _format_result(migration, item["preview"], imported_count, skipped_on_insert, log)
    stage("完了")
    done(imedic_load())
    done("移行が完了しました")
    return 0


def _wheels_directory(app_root: Path) -> Path:
    local = app_root / "wheels"
    if local.is_dir():
        return local

    repository_root = shared_repository_root(app_root)
    if repository_root is not None:
        wheels = repository_root / "wheels"
        if wheels.is_dir():
            return wheels
    raise FileNotFoundError("Access読み取り用の32ビット Python と pyodbc の wheels が見つかりません。")


def _load_trial_setup():
    try:
        import trial_setup

        return trial_setup
    except ModuleNotFoundError as error:
        if error.name != "trial_setup":
            raise
        from facility import trial_setup

        return trial_setup


def _prepare_access_runtime(log: batch_log.BatchLogger | None = None) -> None:
    trial_setup = _load_trial_setup()

    app_root = access_reader.HERE
    runtime_root = app_root / "runtime" / "access32"
    if trial_setup.access_runtime_ready(runtime_root):
        (log.say if log is not None else print)(
            "      Access読み取り用の32ビット Python は準備済みです。"
        )
        return
    wheels_dir = _wheels_directory(app_root)
    trial_setup.prepare_access_runtime(runtime_root, wheels_dir)


def _form_choice_label(form: FormDefinition, migration: AccessMigration) -> str:
    if form.title == migration.primary_table:
        return form.title
    return f"{form.title}（{migration.primary_table}）"


def _build_form_selector_dialog(
    root: Any,
    definitions: tuple[tuple[FormDefinition, AccessMigration], ...],
) -> dict[str, Any]:
    import tkinter as tk

    if hasattr(root, "title"):
        root.title("移行する帳票の選択")
    if hasattr(root, "resizable"):
        root.resizable(False, False)

    container = tk.Frame(root, padx=16, pady=12)
    container.pack(fill="both", expand=True)

    tk.Label(
        container,
        text="移行する帳票を選んでください（複数選択可）",
        anchor="w",
    ).pack(fill="x", pady=(0, 8))

    bulk_frame = tk.Frame(container)
    bulk_frame.pack(fill="x", pady=(0, 8))

    list_frame = tk.Frame(container)
    list_frame.pack(fill="x", pady=(0, 12))

    action_frame = tk.Frame(container)
    action_frame.pack(fill="x")

    result: dict[str, tuple[FormDefinition, ...] | None] = {"selected": None}
    items: list[tuple[FormDefinition, tk.BooleanVar]] = []
    checkbuttons: dict[str, tk.Checkbutton] = {}

    def update_state() -> None:
        any_selected = any(var.get() for _form, var in items)
        start_button.configure(state="normal" if any_selected else "disabled")

    def select_all() -> None:
        for _form, var in items:
            var.set(True)
        update_state()

    def clear_all() -> None:
        for _form, var in items:
            var.set(False)
        update_state()

    def confirm() -> None:
        chosen = tuple(form for form, var in items if var.get())
        if not chosen:
            return
        result["selected"] = chosen
        root.quit()

    def cancel() -> None:
        result["selected"] = None
        root.quit()

    select_all_button = tk.Button(bulk_frame, text="すべて選択", command=select_all)
    select_all_button.pack(side="left", padx=(0, 6))
    clear_all_button = tk.Button(bulk_frame, text="すべて解除", command=clear_all)
    clear_all_button.pack(side="left")

    for form, migration in definitions:
        var = tk.BooleanVar(master=root, value=False)
        items.append((form, var))
        button = tk.Checkbutton(
            list_frame,
            text=_form_choice_label(form, migration),
            variable=var,
            command=update_state,
            anchor="w",
        )
        button.pack(fill="x", pady=2)
        checkbuttons[form.key] = button

    close_button = tk.Button(action_frame, text="閉じる", command=cancel)
    close_button.pack(side="right")
    start_button = tk.Button(
        action_frame,
        text="移行を開始",
        state="disabled",
        command=confirm,
    )
    start_button.pack(side="right", padx=(0, 8))

    if hasattr(root, "protocol"):
        root.protocol("WM_DELETE_WINDOW", cancel)

    return {
        "vars": {form.key: var for form, var in items},
        "checkbuttons": checkbuttons,
        "select_all_button": select_all_button,
        "clear_all_button": clear_all_button,
        "start_button": start_button,
        "close_button": close_button,
        "get_result": lambda: result["selected"],
    }


def choose_access_forms(
    forms: Iterable[FormDefinition] | None = None,
) -> tuple[FormDefinition, ...] | None:
    selected_forms = tuple(FORM_DEFINITIONS.values()) if forms is None else tuple(forms)
    definitions = _forms_with_mappings(selected_forms)
    if not definitions:
        raise RuntimeError("Access移行の対応表が登録されていません。")
    try:
        import tkinter as tk

        root = tk.Tk()
        try:
            dialog = _build_form_selector_dialog(root, definitions)
            root.mainloop()
            return dialog["get_result"]()
        finally:
            root.destroy()
    except Exception as error:
        raise RuntimeError(
            "帳票選択画面を開けませんでした。Windowsの画面からバッチを実行してください。"
        ) from error


def _choose_forms() -> tuple[FormDefinition, ...] | None:
    return choose_access_forms()


def _choose_access_file() -> Path | None:
    from app.access_import import choose_access_file

    return choose_access_file("移行する帳票が入ったAccessファイルを選んでください")


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    def run_with_runtime(path: Path, log: batch_log.BatchLogger) -> int:
        log.say(f"書き込み先のデータベース: {os.environ.get('APP_DB_NAME') or '(未設定)'}")
        log.set_stage("移行する帳票の選択", heartbeat=False)
        selected_forms = _choose_forms()
        if not selected_forms:
            log.say("帳票が選ばれませんでした。データベースは変更していません。")
            return 0
        log.set_stage("Access読み取り用Python環境の確認")
        _prepare_access_runtime(log)
        return run(path, log, forms=selected_forms)

    return batch_log.run_batch(
        description="Accessの帳票を画面で選んで移行します",
        batch_label="Access帳票移行",
        argv=argv,
        choose_file_fn=_choose_access_file,
        run_fn=run_with_runtime,
        log_path=log_path,
        app_root=access_reader.HERE,
    )


def choose_environment(app_root: Path, read: Callable[[str], str] = input) -> None:
    """書き込み先が本番か開発用かを決める。本番の設定が無ければ、今までどおり .env を使う。"""
    production = app_root / ".env.production"
    if not production.is_file():
        return
    choices = {"1": ("本番", production), "2": ("開発用", app_root / ".env")}
    print("どちらのデータベースへ移行しますか。")
    for number, (label, path) in choices.items():
        print(f"  {number}: {label}（{dotenv_values(path, encoding='utf-8-sig').get('APP_DB_NAME')}）")
    answer = ""
    while answer not in choices:
        answer = read("番号を入れて Enter: ").strip()
    label, path = choices[answer]
    os.environ["ESONA_ENV_FILE"] = str(path)
    load_dotenv(path, override=True, encoding="utf-8-sig")
    print(f"書き込み先: {label}（{os.environ.get('APP_DB_NAME')}）")


if __name__ == "__main__":
    choose_environment(Path(__file__).resolve().parent.parent)
    sys.exit(main())
