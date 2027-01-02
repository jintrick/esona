"""通所連絡票（終了）の項目、配置、i-MEDIC からの取り込み元、連絡文と印刷の構造。"""

from __future__ import annotations

from typing import Any

from app.forms.access_migration import (
    AccessColumn, AccessExclusion, AccessLookup, AccessMigration, AccessTable,
)
from app.forms.definition import FormDefinition, FormHooks
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintNode, date_print_cell
from app.forms.printing import format_print_date
from app.importer import (
    DaycareEndImportKey,
    fetch_daycare_end_import,
    fetch_daycare_end_imports,
)

WEEKDAYS = ("月", "火", "水", "木", "金", "土")
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat")


def _bbs_date(date_value: object) -> str:
    month = format_print_date(date_value, "month")
    if not month:
        return ""
    day = format_print_date(date_value, "day")
    weekday = format_print_date(date_value, "weekday")
    return f"{month}月{day}日{weekday}"


def build_bbs_message(values: dict[str, Any]) -> str:
    """保存済みの通所連絡票（終了）の値から、掲示板に貼る連絡文を作る。"""
    resident_id = values.get("resident_id")
    end_date_str = _bbs_date(values.get("end_date"))
    lines = [
        "[ 通所連絡 ] 終了",
        f"[ ID ] {resident_id if resident_id is not None else ''}",
        f"[ 氏名 ] {values.get('resident_name') or ''}",
        f"[ 終了 ] {end_date_str}",
        f"[ 理由 ] {values.get('end_reason') or ''}",
        f"[ 備考 ] {values.get('notes') or ''}",
    ]
    return "\n".join(lines)


FIELDS = (
    FieldDefinition("resident_id", "利用者ID", "calculated"),
    FieldDefinition("resident_name", "氏名", "calculated"),
    FieldDefinition("resident_kana", "フリガナ", "calculated"),
    FieldDefinition("end_date", "利用終了日", "calculated"),
    FieldDefinition("end_reason", "終了理由", "calculated"),
    FieldDefinition("notes", "備考", "textarea", rows=1),
    FieldDefinition("written_on", "記載日", "date"),
    FieldDefinition("writer", "記載者", maxlen=255),
)

SCHEMA = FormSchema("daycare_end", "通所連絡票（終了）", "2027-01-02", FIELDS)


def _print_extras(values: dict[str, Any]) -> dict[str, Any]:
    extras: dict[str, Any] = {
        "end_date_weekday": format_print_date(values.get("end_date"), "weekday_name"),
    }
    for part in ("year", "month", "day"):
        extras[f"end_date_{part}"] = format_print_date(values.get("end_date"), part)
    return extras


_DAYCARE_END_SLIP = (
    PrintNode("row", identifier="daycare-contact-updated-row", children=(
        PrintNode("cell", identifier="daycare-contact-updated", label="記載日：", value_key="record_updated_on"),
    )),
    PrintNode("row", identifier="daycare-contact-header", children=(
        PrintNode("cell", identifier="daycare-contact-service", text="デイケア"),
        PrintNode("cell", identifier="daycare-contact-heading", children=(
            PrintNode("text", text="通所連絡票"),
            PrintNode("text", identifier="daycare-contact-end-heading-kind", text="終了"),
        )),
    )),
    PrintNode("row", identifier="daycare-contact-resident", children=(
        PrintNode("cell", identifier="daycare-contact-resident-id", label="利用者ID", value_key="resident_id"),
        PrintNode("cell", identifier="daycare-contact-name", label="氏名", children=(
            PrintNode("value", identifier="daycare-contact-kana", value_key="resident_kana"),
            PrintNode("value", identifier="daycare-contact-name-value", value_key="resident_name"),
            PrintNode("text", identifier="daycare-contact-honorific", text="様"),
        )),
    )),
    PrintNode("row", identifier="daycare-contact-notice-row", children=(
        PrintNode("cell", identifier="daycare-contact-notice", text="通所利用者の終了を連絡いたします。"),
    )),
    PrintNode("row", identifier="daycare-contact-dates", children=(
        date_print_cell(
            "daycare-contact-end-date", "end_date", "end_date", "終了日:",
            include_weekday=True, named_parts=("weekday",),
        ),
        PrintNode("cell", identifier="daycare-contact-start-date"),
    )),
    PrintNode("row", identifier="daycare-contact-exam-time-row", children=(
        PrintNode("cell", identifier="daycare-contact-exam-time"),
    )),
    PrintNode("row", identifier="daycare-contact-weekdays-row", children=(
        PrintNode("cell", identifier="daycare-contact-weekdays", label="利用曜日", children=tuple(
            PrintNode("cell", identifier=f"daycare-weekday-{key}", label=weekday, text="□")
            for weekday, key in zip(WEEKDAYS, WEEKDAY_KEYS, strict=True)
        )),
        PrintNode("cell", identifier="daycare-contact-bathing-legend", text="★は入浴あり"),
    )),
    PrintNode("row", identifier="daycare-contact-transport-row", children=(
        PrintNode("cell", identifier="daycare-contact-transport", label="送迎", children=tuple(
            PrintNode("cell", identifier=f"daycare-transport-{key}", label=weekday)
            for weekday, key in zip(WEEKDAYS, WEEKDAY_KEYS, strict=True)
        )),
    )),
    PrintNode("row", identifier="daycare-contact-notes-row", children=(
        PrintNode("cell", identifier="daycare-contact-notes", label="備考:", value_key="notes"),
    )),
    PrintNode("row", identifier="daycare-contact-end-reason-row", children=(
        PrintNode("cell", identifier="daycare-contact-end-reason", label="終了理由:", value_key="end_reason"),
    )),
    PrintNode("row", identifier="daycare-contact-sender-row", children=(
        PrintNode("cell", identifier="daycare-contact-sender", text="デイケア相談員"),
    )),
)

PRINT_STRUCTURE = (PrintNode("document", identifier="daycare-contact-document", children=(
    PrintNode("section", identifier="daycare-contact-sheet", children=(
        PrintNode("copy", identifier="daycare-contact-upper", children=_DAYCARE_END_SLIP),
        PrintNode("copy", identifier="daycare-contact-lower", children=_DAYCARE_END_SLIP),
    )),
)),)

INPUT_SECTIONS = (
    Section("", (
        Group("", (
            Control("resident_id"), Control("resident_name"), Control("resident_kana"),
        ), header=True, context_fields=("end_date",), key="resident"),
        Group("予定", (
            Control("end_date"), Control("end_reason"),
        ), key="schedule"),
        Group("備考", (Control("notes"),), key="notes"),
        Group("記載", (Control("written_on"), Control("writer")), key="written"),
    ), key="fields"),
)

ACCESS_MIGRATION = AccessMigration(
    primary_table="通所",
    patient_number_column="利用者ID",
    access_id_column="ID",
    access_id_type="integer",
    source_id_prefix="end",
    tables=(
        AccessTable(
            name="通所",
            schema_columns=("ID", "last_update", "利用者ID", "利用終了日", "備考", "キャンセル"),
            select_columns=("ID", "last_update", "利用者ID", "利用終了日", "備考", "キャンセル"),
        ),
    ),
    columns=(
        AccessColumn("利用終了日", "end_date", converter="datetime_date", required=True),
        AccessColumn("備考", "notes"),
        AccessColumn("last_update", "written_on", converter="date"),
    ),
    exclusions=(
        AccessExclusion("キャンセル", True, "キャンセル済み"),
    ),
    lookup=AccessLookup(
        kind="daycare_end_history", date_field="end_date", cancelled_column="キャンセル",
    ),
    created_at_column="last_update",
    updated_at_column="last_update",
    source_label="Access 通所記録",
)

FORM = FormDefinition(
    schema=SCHEMA,
    slug="daycare_end",
    input_sections=INPUT_SECTIONS,
    wizard=True,
    wizard_review_fields=(
        "resident_id", "resident_name", "resident_kana", "end_date", "end_reason",
    ),
    print_sections=(),
    print_structure=PRINT_STRUCTURE,
    print_complete_structure=True,
    print_stylesheets=("css/pages/print-daycare_end.css",),
    source_keys={
        "resident_id": DaycareEndImportKey.RESIDENT_ID,
        "resident_name": DaycareEndImportKey.RESIDENT_NAME,
        "resident_kana": DaycareEndImportKey.RESIDENT_KANA,
        "end_date": DaycareEndImportKey.END_DATE,
        "end_reason": DaycareEndImportKey.END_REASON,
    },
    carry_overrides={field.key: "none" for field in FIELDS},
    copy_message_title="掲示板に貼る連絡文",
    copy_message_note="保存済みの内容から作成した連絡文です。",
    copy_message_byte_limit=400,
    hooks=FormHooks(
        print_extras=_print_extras,
        copy_message=build_bbs_message,
    ),
    show_resident_basic=False,
    fetch_external_import=fetch_daycare_end_import,
    fetch_external_imports=fetch_daycare_end_imports,
    access_migration=ACCESS_MIGRATION,
)
