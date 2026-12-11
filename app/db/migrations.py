"""Repeatable upgrades for data stored by older application versions."""
from __future__ import annotations

import copy
import datetime as dt
import logging
import re
from decimal import Decimal
from typing import Any

from psycopg2 import sql
from psycopg2.extras import Json

logger = logging.getLogger(__name__)

_ADVISORY_LOCK_KEY = 1_179_795_501
_LEGACY_BLOOD_PRESSURE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*\Z")
LEGACY_BLOOD_PRESSURE_RAW_KEY = "_legacy_vital_bp_raw"
LEGACY_BLOOD_PRESSURE_FIELD_KEYS = ("vital_bp_systolic", "vital_bp_diastolic")
_BASIC_KEY_RENAMES = {
    "pt_name": "name",
    "pt_kana": "kana",
    "pt_birthday": "birth_date",
    "kaigodo_name": "care_level",
    "keyperson_name": "key_person_name",
    "keyperson_relationship": "key_person_relationship",
    "keyperson_tel1": "key_person_phone_1",
    "keyperson_tel2": "key_person_phone_2",
}


def _empty_strings_to_null(value: Any) -> Any:
    if isinstance(value, str) and value == "":
        return None
    if isinstance(value, list):
        return [_empty_strings_to_null(item) for item in value]
    if isinstance(value, dict):
        return {key: _empty_strings_to_null(item) for key, item in value.items()}
    return value


def _numeric_value(value: str) -> int | float:
    number = Decimal(value)
    if number == number.to_integral_value():
        return int(number)
    return float(number)


def _upgrade_field_values(source: Any, summary_id: int) -> dict[str, Any]:
    values = _empty_strings_to_null(copy.deepcopy(source or {}))
    if not isinstance(values, dict) or "vital_bp" not in values:
        return values

    raw = values.pop("vital_bp")
    match = _LEGACY_BLOOD_PRESSURE.fullmatch(raw) if isinstance(raw, str) else None
    if match:
        values.setdefault("vital_bp_systolic", _numeric_value(match.group(1)))
        values.setdefault("vital_bp_diastolic", _numeric_value(match.group(2)))
    else:
        logger.warning("保存済みサマリー %s の旧血圧を変換できません。原文=%r", summary_id, raw)
        if raw is not None:
            values[LEGACY_BLOOD_PRESSURE_RAW_KEY] = raw
        values["vital_bp_systolic"] = None
        values["vital_bp_diastolic"] = None
    return values


def _rename_keys(target: dict[str, Any], renames: dict[str, str]) -> None:
    for old, new in renames.items():
        if old not in target:
            continue
        target.setdefault(new, target[old])
        del target[old]


def _upgrade_snapshot(source: Any) -> dict[str, Any]:
    snapshot = _empty_strings_to_null(copy.deepcopy(source or {}))
    if not isinstance(snapshot, dict):
        return snapshot

    basic = snapshot.get("basic")
    if isinstance(basic, dict):
        _rename_keys(basic, _BASIC_KEY_RENAMES)
        if basic.get("sex") == "男性":
            basic["sex"] = "男"
        elif basic.get("sex") == "女性":
            basic["sex"] = "女"
        elif basic.get("sex") not in (None, "男", "女"):
            basic["sex"] = None

    diseases = snapshot.get("diseases")
    if isinstance(diseases, list):
        for disease in diseases:
            if not isinstance(disease, dict):
                continue
            _rename_keys(disease, {"seq": "sequence", "is_main": "primary", "disease_name": "name"})
            onset = disease.get("onset_date")
            if disease.get("kind") == "current" and isinstance(onset, str):
                try:
                    unknown = dt.date.fromisoformat(onset[:10]) <= dt.date(1910, 12, 31)
                except ValueError:
                    unknown = False
                if unknown:
                    disease.setdefault("onset_unknown", True)
                    disease["onset_date"] = None
            disease.setdefault("onset_unknown", False)
    return snapshot


def _upgrade_rows(cur: Any, table: str) -> None:
    cur.execute(f"SELECT id, writer, field_values, imedic_snapshot FROM {table}")
    rows = cur.fetchall()
    for row in rows:
        summary_id = int(row["id"])
        writer = None if row["writer"] == "" else row["writer"]
        values = _upgrade_field_values(row["field_values"], summary_id)
        snapshot = _upgrade_snapshot(row["imedic_snapshot"])
        if (writer, values, snapshot) == (row["writer"], row["field_values"], row["imedic_snapshot"]):
            continue
        cur.execute(
            f"UPDATE {table} SET writer = %s, field_values = %s, imedic_snapshot = %s WHERE id = %s",
            (writer, Json(values), Json(snapshot), summary_id),
        )


def _ensure_form_type_constraint(cur: Any) -> None:
    from app.doctype import FORM_DEFINITIONS

    form_types = tuple(FORM_DEFINITIONS)
    if not form_types:
        raise ValueError("FORM_DEFINITIONS に帳票が登録されていません")

    constraint_name = "summary_form_type_check"
    cur.execute(
        "SELECT pg_get_expr(conbin, conrelid) AS expression "
        "FROM pg_constraint WHERE conrelid = to_regclass('summary') AND conname = %s",
        (constraint_name,),
    )
    row = cur.fetchone()
    if row is not None:
        current = row["expression"]
        if current is None:
            current = ""
        current = current.strip()
        if current.startswith("(") and current.endswith(")"):
            current = current[1:-1].strip()
        expected_literals = ", ".join(
            cur.mogrify("%s::text", (form_type,)).decode("utf-8") for form_type in form_types
        )
        expected = f"form_type = ANY (ARRAY[{expected_literals}])"
        if " ".join(current.split()) == expected:
            return
        cur.execute(
            sql.SQL("ALTER TABLE summary DROP CONSTRAINT {}").format(sql.Identifier(constraint_name))
        )

    allowed_values = sql.SQL(", ").join(sql.Literal(form_type) for form_type in form_types)
    check = sql.SQL("form_type IN ({})").format(allowed_values)
    cur.execute(
        sql.SQL("ALTER TABLE summary ADD CONSTRAINT {} CHECK ({})").format(
            sql.Identifier(constraint_name), check,
        )
    )


def _ensure_floor_day_subject(cur: Any) -> None:
    """記録の対象を、利用者かフロアと日付のどちらか1つにする（ADR 0022）。"""
    cur.execute("ALTER TABLE summary ALTER COLUMN ptid DROP NOT NULL")
    cur.execute("ALTER TABLE summary ADD COLUMN IF NOT EXISTS subject_floor text")
    cur.execute("ALTER TABLE summary ADD COLUMN IF NOT EXISTS subject_date date")
    cur.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = to_regclass('summary') AND conname = 'summary_subject_check'
            ) THEN
                ALTER TABLE summary ADD CONSTRAINT summary_subject_check CHECK (
                    (ptid IS NOT NULL AND subject_floor IS NULL AND subject_date IS NULL)
                    OR (ptid IS NULL AND subject_floor IS NOT NULL AND subject_date IS NOT NULL)
                );
            END IF;
        END $$
    """)
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS summary_floor_day_idx "
        "ON summary (form_type, subject_floor, subject_date) "
        "WHERE subject_floor IS NOT NULL AND deleted_at IS NULL"
    )


def initialize_schema(cur: Any, schema_sql: str) -> None:
    """Create current tables and apply legacy conversions in the caller's transaction."""
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (_ADVISORY_LOCK_KEY,))
    cur.execute(schema_sql)
    cur.execute("ALTER TABLE summary ADD COLUMN IF NOT EXISTS access_source_id text")
    cur.execute("ALTER TABLE summary ADD COLUMN IF NOT EXISTS external_record_ptid bigint")
    cur.execute("ALTER TABLE summary ADD COLUMN IF NOT EXISTS external_record_id text")
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS summary_external_record_idx "
        "ON summary (form_type, external_record_ptid, external_record_id) "
        "WHERE external_record_ptid IS NOT NULL AND external_record_id IS NOT NULL"
    )
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS summary_access_source_idx "
        "ON summary (access_source_id) WHERE access_source_id IS NOT NULL"
    )
    cur.execute("ALTER TABLE summary ADD COLUMN IF NOT EXISTS field_provenance jsonb NOT NULL DEFAULT '{}'")
    cur.execute("ALTER TABLE summary_revision ADD COLUMN IF NOT EXISTS field_provenance jsonb NOT NULL DEFAULT '{}'")
    cur.execute("ALTER TABLE summary ALTER COLUMN writer DROP NOT NULL, ALTER COLUMN writer DROP DEFAULT")
    cur.execute("ALTER TABLE summary_revision ALTER COLUMN writer DROP NOT NULL, ALTER COLUMN writer DROP DEFAULT")
    _ensure_form_type_constraint(cur)
    _ensure_floor_day_subject(cur)
    cur.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = to_regclass('summary') AND conname = 'summary_origin_check'
            ) THEN
                ALTER TABLE summary ADD CONSTRAINT summary_origin_check
                    CHECK (origin IN ('app', 'access'));
            END IF;
        END $$
    """)
    _upgrade_rows(cur, "summary")
    _upgrade_rows(cur, "summary_revision")
