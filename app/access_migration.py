"""Shared interpreter for data-only Access mappings attached to form definitions."""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

from dotenv import load_dotenv


def _load_development_environment(app_root: Path) -> None:
    if (app_root / ".env").is_file():
        return
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=app_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    if completed.returncode != 0 or not completed.stdout.strip():
        return
    common_dir = Path(completed.stdout.strip())
    if not common_dir.is_absolute():
        common_dir = (app_root / common_dir).resolve()
    env_file = common_dir.parent / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)


_load_development_environment(Path(__file__).resolve().parent.parent)

from app import access_reader, batch_log, db, importer, store
from app.doctype import FORM_DEFINITIONS
from app.forms.access_migration import AccessMigration
from app.forms.definition import FormDefinition
from app.forms.records import restore_calculated_fields, snapshot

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
        for join in migration.joins:
            required_by_table[migration.primary_table].add(join.primary_key)
            required_by_table[join.table].update({join.related_key, join.latest_by})
        for table_name, required in required_by_table.items():
            table = tables.get(table_name)
            if table is None:
                raise RuntimeError(f"{migration.primary_table}の対応表にAccess表「{table_name}」がありません。")
            missing = required - set(table.schema_columns)
            unreadable = required - set(table.select_columns)
            if missing or unreadable:
                absent = "、".join(sorted(missing | unreadable))
                raise RuntimeError(
                    f"{migration.primary_table}の対応表でAccess表「{table_name}」の列が不足しています: {absent}"
                )
        if migration.lookup.kind == "admission_history":
            if not migration.lookup.date_field or not migration.lookup.cancelled_column:
                raise RuntimeError(f"{migration.primary_table}のi-MEDIC照合条件が不足しています。")
            if migration.lookup.date_field not in form.schema.all_fields:
                raise RuntimeError(f"{migration.primary_table}の照合日が帳票の項目にありません。")
        if migration.duplicate_rule.phase == "source" and migration.duplicate_rule.fields != ("access_id",):
            raise RuntimeError(f"{migration.primary_table}のAccess ID重複規則が不正です。")

        for table in migration.tables:
            if not table.schema_columns or not table.select_columns:
                raise RuntimeError(f"Access表「{table.name}」の列指定が空です。")
            spec = {
                "table": table.name,
                "schema_columns": list(table.schema_columns),
                "select_columns": list(table.select_columns),
            }
            previous = by_name.get(table.name)
            if previous is not None and previous != spec:
                raise RuntimeError(f"Access表「{table.name}」の読取定義が帳票間で一致しません。")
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


def _source_id(raw: str | int, table: str) -> str:
    return f"legacy:{table}:{raw}"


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


def _date_value(raw: Any, label: str) -> str | None:
    if raw is None:
        return None
    value = raw.date() if isinstance(raw, dt.datetime) else raw
    if not isinstance(value, dt.date):
        raise RowRejected(f"{label}の形式不正")
    return value.isoformat()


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
    form: FormDefinition,
    source: Any,
    raw: Any,
    invalid_times: Counter[str],
) -> tuple[Any, tuple[str, Any] | None]:
    field = form.schema.all_fields[source.field]
    label = source.label or field.label or source.column
    if raw is None:
        if source.required:
            raise RowRejected(f"{label}なし")
        return None, None

    if source.converter == "text":
        max_length = source.max_length if source.max_length is not None else field.maxlen
        return _clean_text(raw, label, max_length), None
    if source.converter == "boolean":
        return _boolean_value(raw, source.column), None
    if source.converter == "date" or source.converter == "datetime_date":
        value = _date_value(raw, label)
        if value is None and source.required:
            raise RowRejected(f"{label}なし")
        return value, None
    if source.converter == "month":
        value = _date_value(raw, label)
        return (value[:7] if value else None), None
    if source.converter == "datetime_time":
        if raw is None:
            if source.required:
                raise RowRejected(f"{label}なし")
            return None, None
        value = _local_timestamp(raw, label, required=source.required)
        if value is None:
            return None, None
        if value.second or value.microsecond:
            invalid_times[source.invalid_time_label or label] += 1
            return None, None
        return value.strftime("%H:%M"), None
    if source.converter == "time":
        return _time_value(raw, label), None
    if source.converter == "time_text":
        if isinstance(raw, str) and not raw.strip():
            return None, None
        value = _time_text(raw)
        if value is None:
            invalid_times[source.invalid_time_label or label] += 1
        return value, None
    if source.converter == "choice":
        max_length = source.max_length if source.max_length is not None else field.maxlen
        value = _clean_text(raw, label, max_length)
        if value is None:
            return None, None
        allowed = set(source.allowed_values or field.options)
        if value in allowed:
            return value, None
        if source.unknown_choice == "clear":
            return None, None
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


def normalize_row(
    form: FormDefinition,
    migration: AccessMigration,
    source_row: dict[str, Any],
    related_rows: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Convert one row through the declared column map and shared converters."""
    access_id = _access_id(source_row.get(migration.access_id_column), migration)
    patient_number = _positive_int(source_row.get(migration.patient_number_column), "利用者ID")
    values = {field.key: None for field in form.fields}
    invalid_times: Counter[str] = Counter()
    related_rows = related_rows or {}
    for source in migration.columns:
        table_name = _source_table(migration, source)
        row = source_row if table_name == migration.primary_table else related_rows.get(table_name)
        value, additional = _convert_column(
            form, source, row.get(source.column) if row is not None else None, invalid_times,
        )
        values[source.field] = value
        if additional is not None:
            extra_field, extra_value = additional
            values[extra_field] = extra_value

    required = set(migration.required_timestamps)
    created_at = _local_timestamp(
        source_row.get(migration.created_at_column) if migration.created_at_column else None,
        "作成日時", required="created_at" in required,
    )
    updated_at = _local_timestamp(
        source_row.get(migration.updated_at_column) if migration.updated_at_column else None,
        "最終更新日時", required="updated_at" in required,
    )
    if migration.reject_created_after_updated and created_at and updated_at and created_at > updated_at:
        raise RowRejected("作成日時と最終更新日時の順序不正")

    cancelled = None
    if migration.lookup.kind == "admission_history":
        cancelled = _boolean_value(
            source_row.get(migration.lookup.cancelled_column or ""), "キャンセル",
        )
        if cancelled is None:
            raise RowRejected("キャンセルの形式不正")
        values = form.prepare_external_input(values, {"cancelled": cancelled})

    values = form.prepare_input(values)
    errors = form.validate(values, include_input=False)
    if errors:
        reason_map = dict(migration.validation_reasons)
        reason = next((reason_map[key] for key in errors if key in reason_map), None)
        raise RowRejected(reason or migration.validation_fallback_reason)

    return {
        "source_id": _source_id(access_id, migration.primary_table),
        "source_identifier": _source_identifier(source_row.get(migration.access_id_column)),
        "access_id": access_id,
        "access_patient_number": patient_number,
        "ptid": None,
        "record_key": None,
        "cancelled": cancelled,
        "values": values,
        "created_at": created_at,
        "updated_at": updated_at,
        "invalid_times": invalid_times,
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
            and _source_id(access_id, migration.primary_table) in existing_source_ids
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
        except RowRejected as error:
            if is_existing:
                already_imported += 1
            else:
                rejects[error.reason] += 1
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
        if migration.lookup.kind == "admission_history":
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
    }


def _patient_numbers(
    definitions: tuple[tuple[FormDefinition, AccessMigration], ...],
    tables: dict[str, list[dict[str, Any]]],
    existing_source_ids: set[str] | None = None,
) -> list[int]:
    numbers = set()
    existing_source_ids = existing_source_ids or set()
    for _form, migration in definitions:
        for row in tables[migration.primary_table]:
            try:
                access_id = _access_id(row.get(migration.access_id_column), migration)
            except RowRejected:
                access_id = None
            if (
                migration.duplicate_rule.phase == "source"
                and access_id is not None
                and _source_id(access_id, migration.primary_table) in existing_source_ids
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
    return (
        int(record["ptid"]),
        _date_key(record["admission_date"]),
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
    if migration.lookup.kind != "admission_history":
        return []
    date_field = migration.lookup.date_field
    return [
        {
            "ptid": row["ptid"],
            "admission_date": _date_key(row["values"][date_field]),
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
        if migration.lookup.kind != "admission_history":
            continue
        records = _records_for_lookup(migration, item["plan"])
        try:
            candidates = importer.fetch_admission_import_candidates(records)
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
) -> dict[str, Any]:
    rejects: Counter[str] = Counter(plan["rejects"])
    rows = []
    already_imported = int(plan.get("already_imported", 0))
    invalid_times: Counter[str] = Counter()
    matched_candidates = 0
    for row in plan["records"]:
        if row["source_id"] in existing_source_ids:
            already_imported += 1
            continue
        imported = None
        external_record_id = None
        if migration.lookup.kind == "resident":
            imported = lookup.get("residents", {}).get(row["ptid"])
            if imported is None:
                rejects["i-MEDIC利用者ID不一致"] += 1
                continue
        elif migration.lookup.kind == "admission_history":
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
            rejects["アプリに既に入所連絡票がある"] += 1
            continue
        candidate = dict(row)
        candidate["imported"] = imported
        candidate["external_record_id"] = external_record_id
        rows.append(candidate)
        invalid_times.update(row["invalid_times"])
    return {
        "total": plan["total"],
        "waiting": plan["waiting"],
        "rows": rows,
        "already_imported": already_imported,
        "rejects": rejects,
        "invalid_times": invalid_times,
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
    if migration.lookup.kind == "admission_history":
        if form.fetch_external_imports is None:
            raise RuntimeError(f"{migration.primary_table}の外部予定取込関数が帳票定義にありません。")
        external_imports = form.fetch_external_imports(
            [(row["ptid"], row["external_record_id"]) for row in preview["rows"]]
        )
    for index, row in enumerate(preview["rows"]):
        if progress is not None:
            progress(index, total)
        imported = row["imported"]
        if migration.lookup.kind == "admission_history":
            imported = external_imports[(int(row["ptid"]), str(row["external_record_id"]))]
            if bool(imported.external_state.get("cancelled")) is not row["cancelled"]:
                raise RuntimeError("移行中にi-MEDICの予定状態が変わりました。最初から再実行してください。")

        values = dict(row["values"])
        provenance = restore_calculated_fields(form, values, imp=imported)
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
                "status": "empty" if value is None else "present",
                "note": "",
            }
        saved = {
            "source_id": row["source_id"],
            "source_identifier": row["source_identifier"],
            "ptid": row["ptid"],
            "values": values,
            "provenance": provenance,
            "snapshot": snapshot(imported) if imported is not None else {"basic": {}, "diseases": []},
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if row["external_record_id"] is not None:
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
    if invalid_times := preview.get("invalid_times"):
        for field, count in sorted(invalid_times.items()):
            say(f"  時刻として読めない{field}: {count}件（空欄で移行）")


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
        _source_id(access_id, migration.primary_table)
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
        if migration.lookup.kind != "admission_history":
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
                        "all_unique_constraints"
                        if migration.lookup.kind == "admission_history"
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
    configured = os.environ.get("ESONA_WHEELS_DIR", "").strip()
    if configured:
        return Path(configured)
    local = app_root / "wheels"
    if local.is_dir():
        return local

    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=app_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        completed = None
    if completed is not None and completed.returncode == 0:
        common_dir = Path(completed.stdout.strip())
        repository_root = common_dir.parent
        bundled = repository_root.parent / "esona_bundle" / "wheels"
        if bundled.is_dir():
            return bundled
    raise FileNotFoundError("Access読み取り用の32ビット Python と pyodbc の wheels が見つかりません。")


def _prepare_access_runtime(log: batch_log.BatchLogger | None = None) -> None:
    import trial_setup

    app_root = access_reader.HERE
    runtime_root = app_root / "runtime" / "access32"
    if trial_setup.access_runtime_ready(runtime_root):
        (log.say if log is not None else print)(
            "      Access読み取り用の32ビット Python は準備済みです。"
        )
        return
    wheels_dir = _wheels_directory(app_root)
    trial_setup.prepare_access_runtime(runtime_root, wheels_dir)


def _choose_access_file() -> Path | None:
    from app.access_import import choose_access_file

    return choose_access_file("受診予定と入所記録が入ったAccessファイルを選んでください")


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    def run_with_runtime(path: Path, log: batch_log.BatchLogger) -> int:
        log.set_stage("Access読み取り用Python環境の確認")
        _prepare_access_runtime(log)
        return run(path, log)

    return batch_log.run_batch(
        description="Accessの受診予定と入所記録を一括で移行します",
        batch_label="Access帳票移行",
        argv=argv,
        choose_file_fn=_choose_access_file,
        run_fn=run_with_runtime,
        log_path=log_path,
        app_root=access_reader.HERE,
    )


if __name__ == "__main__":
    sys.exit(main())
