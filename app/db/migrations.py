"""Repeatable upgrades for data stored by older application versions."""
from __future__ import annotations

import copy
import datetime as dt
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from psycopg2 import sql
from psycopg2.extras import Json

from app.value_parsing import parse_date_text, parse_number_value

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


@dataclass
class CopyMigrationReport:
    converted: list[tuple[int, str]] = field(default_factory=list)
    unresolved: list[tuple[int, str]] = field(default_factory=list)

    @property
    def has_activity(self) -> bool:
        return bool(self.converted or self.unresolved)

    def log_lines(self, stage: str) -> list[str]:
        converted_records = len({row_id for row_id, _ in self.converted})
        unresolved_records = len({row_id for row_id, _ in self.unresolved})
        lines = [
            f"退所時指導書の値の変換 {stage} "
            f"変換 {converted_records}件・{len(self.converted)}項目 "
            f"復元不能 {unresolved_records}件・{len(self.unresolved)}項目",
        ]
        lines.extend(f"記録ID {row_id} 項目 {key}" for row_id, key in self.unresolved)
        return lines


def _restore_copy_values(values: dict[str, Any], summary_id: int, report: CopyMigrationReport) -> None:
    from app.doctype import FORM_DEFINITIONS

    copy_spec = FORM_DEFINITIONS["discharge_guidance"].saved_form_copy
    source_fields = FORM_DEFINITIONS[copy_spec.source_form].schema.all_fields
    for target, source in copy_spec.fields:
        raw = values.get(target)
        definition = source_fields[source]
        if not isinstance(raw, str) or definition.kind not in {"multi", "date", "check", "number"}:
            continue
        try:
            if definition.kind == "multi":
                restored = raw.split("、")
                if not all(item in definition.options for item in restored):
                    raise ValueError
            elif definition.kind == "date":
                restored = parse_date_text(raw)
                if restored is None:
                    raise ValueError
            elif definition.kind == "check":
                if raw not in ("あり", "なし"):
                    raise ValueError
                restored = raw == "あり"
            else:
                suffix = f" {definition.unit}" if definition.unit else ""
                if suffix and not raw.endswith(suffix):
                    raise ValueError
                number_text = raw[:-len(suffix)] if suffix else raw
                restored = parse_number_value(number_text)
                if restored is None or Decimal(str(restored)) != Decimal(number_text):
                    raise ValueError
        except (ValueError, ArithmeticError):
            report.unresolved.append((summary_id, target))
            continue
        if restored != raw:
            values[target] = restored
            report.converted.append((summary_id, target))


def _upgrade_field_values(
    source: Any, summary_id: int, report: CopyMigrationReport | None = None,
) -> dict[str, Any]:
    values = _empty_strings_to_null(copy.deepcopy(source or {}))
    if isinstance(values, dict) and report is not None:
        _restore_copy_values(values, summary_id, report)
    if not isinstance(values, dict) or "vital_bp" not in values:
        return values

    raw = values.pop("vital_bp")
    match = _LEGACY_BLOOD_PRESSURE.fullmatch(raw) if isinstance(raw, str) else None
    if match:
        values.setdefault("vital_bp_systolic", _numeric_value(match.group(1)))
        values.setdefault("vital_bp_diastolic", _numeric_value(match.group(2)))
    else:
        logger.warning("保存済みサマリー %s の旧血圧を変換できません。", summary_id)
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


def _upgrade_rows(cur: Any, table: str, report: CopyMigrationReport | None = None) -> None:
    form_type = ", form_type" if table == "summary" else ""
    cur.execute(f"SELECT id, writer, field_values, imedic_snapshot{form_type} FROM {table} FOR UPDATE")
    rows = cur.fetchall()
    for row in rows:
        summary_id = int(row["id"])
        writer = None if row["writer"] == "" else row["writer"]
        row_report = report if table == "summary" and row["form_type"] == "discharge_guidance" else None
        values = _upgrade_field_values(row["field_values"], summary_id, row_report)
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


def _ensure_page_icon_svg(cur: Any) -> None:
    """ページアイコンを PNG（192/512）または SVG のどちらか1形式で保存する。"""
    cur.execute("ALTER TABLE page_icon ALTER COLUMN icon_192 DROP NOT NULL")
    cur.execute("ALTER TABLE page_icon ALTER COLUMN icon_512 DROP NOT NULL")
    cur.execute("ALTER TABLE page_icon ADD COLUMN IF NOT EXISTS icon_svg bytea")
    cur.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = to_regclass('page_icon') AND conname = 'page_icon_format_check'
            ) THEN
                ALTER TABLE page_icon ADD CONSTRAINT page_icon_format_check CHECK (
                    (icon_svg IS NOT NULL AND icon_192 IS NULL AND icon_512 IS NULL)
                    OR (icon_svg IS NULL AND icon_192 IS NOT NULL AND icon_512 IS NOT NULL)
                );
            END IF;
        END $$
    """)


# ホームのグループの初期値（Issue #356）。後で項目の定義が変わっても意味が変わらないように、キーは文字列で書く。
_INITIAL_HOME_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("入所", (
        "calendar:visits",
        "calendar:admissions",
        "calendar:discharges",
        "form:kango",
        "form:kaigo",
        "form:nurse_info",
        "form:discharge_info",
        "form:discharge_guidance",
        "form:specified_disease",
        "page:daily_log",
        "page:nursing_care_schedule",
        "page:residents",
        "page:weights",
    )),
    ("デイケア", (
        "notice:daycare_absence",
        "page:daycare_absence",
        "page:residents",
    )),
    ("支援課", (
        "notice:daycare_absence",
        "calendar:visits",
        "calendar:admissions",
        "calendar:discharges",
        "form:discharge_info",
        "form:discharge_guidance",
        "page:daycare_absence",
        "page:residents",
    )),
    ("栄養科", (
        "page:residents",
        "page:weights",
    )),
    ("リハビリ科（入所）", (
        "calendar:visits",
        "calendar:admissions",
        "calendar:discharges",
        "form:kaigo",
        "form:discharge_info",
        "form:discharge_guidance",
        "page:residents",
    )),
    ("リハビリ科（通所）", (
        "notice:daycare_absence",
        "page:daycare_absence",
        "page:residents",
    )),
    ("リハビリ科（訪問）", ()),
)


def _insert_initial_home_groups(cur: Any) -> None:
    for position, (name, item_keys) in enumerate(_INITIAL_HOME_GROUPS, start=1):
        cur.execute("INSERT INTO home_group (name, position) VALUES (%s, %s) RETURNING id", (name, position))
        group_id = cur.fetchone()["id"]
        for item_key in item_keys:
            cur.execute(
                "INSERT INTO home_group_item (group_id, item_key) VALUES (%s, %s)", (group_id, item_key),
            )
    cur.execute("INSERT INTO home_group_settings (id) VALUES (1)")


# リハ送迎の初期値（Issue #361）。(ISO の曜日番号, 出発時刻, 目的, 利用者の欄の文)
_INITIAL_REHAB_TRANSPORTS = (
    (3, "12:20", "リハ迎え", "(複数名・要確認)"),
    (3, "15:00", "リハ送り", "(複数名・要確認)"),
)


def _insert_initial_rehab_transports(cur: Any) -> None:
    cur.executemany(
        "INSERT INTO rehab_transport (weekday, departure_time, purpose, resident_text) VALUES (%s, %s, %s, %s)",
        _INITIAL_REHAB_TRANSPORTS,
    )
    cur.execute("INSERT INTO rehab_transport_settings (id) VALUES (1)")


def initialize_schema(cur: Any, schema_sql: str) -> CopyMigrationReport:
    """Create current tables and apply legacy conversions in the caller's transaction."""
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (_ADVISORY_LOCK_KEY,))
    # 表を作る前に調べる。表が無い起動でだけ初期値を登録するので、職員が削除・変更した設定は戻らない。
    cur.execute("SELECT to_regclass('home_group') IS NULL AS missing")
    home_groups_missing = cur.fetchone()["missing"]
    cur.execute("SELECT to_regclass('rehab_transport') IS NULL AS missing")
    rehab_transports_missing = cur.fetchone()["missing"]
    cur.execute("SELECT to_regclass('home_intro_settings') IS NULL AS missing")
    home_intro_missing = cur.fetchone()["missing"]
    cur.execute(schema_sql)
    if home_groups_missing:
        _insert_initial_home_groups(cur)
    if rehab_transports_missing:
        _insert_initial_rehab_transports(cur)
    if home_intro_missing:
        cur.execute("INSERT INTO home_intro_settings (id, description) VALUES (1, NULL)")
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
    _ensure_page_icon_svg(cur)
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
    report = CopyMigrationReport()
    _upgrade_rows(cur, "summary", report)
    _upgrade_rows(cur, "summary_revision")
    return report
