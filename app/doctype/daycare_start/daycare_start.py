"""通所連絡票（開始）の項目、配置、i-MEDIC からの取り込み元と適用条件。"""

from __future__ import annotations

from typing import Any, Mapping

from app.forms.access_migration import (
    AccessColumn, AccessLookup, AccessMigration, AccessTable, AccessWeekdayBits,
)
from app.forms.definition import CopyMessageView, ExternalRecordGuidance, FormDefinition, FormHooks
from app.forms.errors import FormErrors
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section, ValueCondition
from app.forms.print_layout import PrintNode, date_print_cell
from app.forms.printing import format_print_date, format_short_time
from app.importer import (
    DaycareStartImportKey,
    fetch_daycare_start_external_state,
    fetch_daycare_start_import,
    fetch_daycare_start_imports,
)

WEEKDAYS = ("月", "火", "水", "木", "金", "土")
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat")

HEAVY_CARE_FIELDS = (
    "heavy_stoma",
    "heavy_gastrostomy",
    "heavy_suction",
    "heavy_ventilator",
)


def _split_weekdays(raw: object) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [w for w in WEEKDAYS if w in raw]
    text = str(raw or "").strip()
    if not text:
        return []
    parts = [part.strip() for part in text.split("・") if part.strip()]
    return [w for w in WEEKDAYS if w in parts]


def _use_weekday_list(values: Mapping[str, Any]) -> list[str]:
    return _split_weekdays(values.get("use_weekdays"))


def _effective_bathing_weekdays(values: Mapping[str, Any]) -> list[str]:
    use_days = set(_use_weekday_list(values))
    if not use_days:
        return []
    if str(values.get("syurui_cd") or "") == "66":
        selected = values.get("support_bathing_weekdays") or ()
        return [w for w in WEEKDAYS if w in use_days and w in selected]
    imedic_days = set(_split_weekdays(values.get("imedic_bathing_weekdays")))
    return [w for w in WEEKDAYS if w in use_days and w in imedic_days]


def _is_heavy_care_eligible(values: Mapping[str, Any]) -> bool:
    rank = values.get("care_level_rank")
    return isinstance(rank, int) and rank >= 3


def _initialize(values: dict[str, Any], origin: dict[str, str], operator: dict[str, Any] | None) -> None:
    values["contact_category"] = "新規"
    values["exam_time"] = "10:30"
    use_days = _use_weekday_list(values)
    values["pickup_weekdays"] = list(use_days)
    values["dropoff_weekdays"] = list(use_days)


def _prepare_values(values: dict[str, Any]) -> dict[str, Any]:
    values["heavy_care_addition_status"] = (
        "重度療養加算 算定あり"
        if any(bool(values.get(key)) for key in HEAVY_CARE_FIELDS)
        else ""
    )
    return values


def _prepare_external_input(
    values: dict[str, Any], external_state: dict[str, Any],
) -> dict[str, Any]:
    if not external_state.get("cancelled"):
        values["cancel_reason"] = None
    return values


def _inactive_fields(values: dict[str, Any]) -> set[str]:
    inactive: set[str] = set()
    if not _effective_bathing_weekdays(values):
        inactive.add("bathing_type")
    if not _is_heavy_care_eligible(values):
        inactive.update(HEAVY_CARE_FIELDS)
    return inactive


def _disabled_options(values: dict[str, Any]) -> dict[str, set[str]]:
    allowed = set(_use_weekday_list(values))
    disabled = {w for w in WEEKDAYS if w not in allowed}
    return {
        "pickup_weekdays": disabled,
        "dropoff_weekdays": disabled,
        "support_bathing_weekdays": disabled,
    }


def _validate_input(values: dict[str, Any]) -> FormErrors:
    errors = FormErrors()
    if not _is_heavy_care_eligible(values):
        for key in HEAVY_CARE_FIELDS:
            if values.get(key):
                errors.add_error(key, "要介護3以上の場合だけ入力できます。")
    return errors


def _dialog_title(values: dict[str, Any]) -> str:
    category = str(values.get("contact_category") or "").strip()
    return f"{SCHEMA.title}（{category}）" if category else SCHEMA.title


def _bbs_date(date_value: object) -> str:
    month = format_print_date(date_value, "month")
    if not month:
        return ""
    day = format_print_date(date_value, "day")
    weekday = format_print_date(date_value, "weekday")
    return f"{month}月{day}日{weekday}"


def build_bbs_message(values: dict[str, Any]) -> str:
    """保存済みの通所連絡票の値から、掲示板に貼る連絡文を作る。"""
    category = str(values.get("contact_category") or "新規")
    resident_id = values.get("resident_id")
    start_date_str = _bbs_date(values.get("start_date"))
    exam_time_str = format_short_time(values.get("exam_time"))
    exam_str = f"{start_date_str} {exam_time_str}".strip() if start_date_str else exam_time_str

    use_days = _use_weekday_list(values)
    bath_days = set(_effective_bathing_weekdays(values))
    day_parts = [f"{w}(入浴)" if w in bath_days else w for w in use_days]
    use_line = ", ".join(day_parts)
    bathing_type = str(values.get("bathing_type") or "").strip()
    if bath_days and bathing_type:
        use_line = f"{use_line} ※{bathing_type}" if use_line else f"※{bathing_type}"

    lines = [
        f"[ 通所連絡 ] {category}",
        f"[ ID ] {resident_id if resident_id is not None else ''}",
        f"[ 氏名 ] {values.get('resident_name') or ''}",
        f"[ 開始 ] {start_date_str}",
        f"[ 診察 ] {exam_str}",
        f"[ 利用 ] {use_line}",
        f"[ 備考 ] {values.get('notes') or ''}",
    ]
    message = "\n".join(lines)
    cancel_reason = str(values.get("cancel_reason") or "").strip()
    if cancel_reason:
        return f"下記予定は利用キャンセルとなります（{cancel_reason}）\n\n{message}"
    return message


def _copy_message_view(
    values: dict[str, Any], external_state: dict[str, Any], has_saved_record: bool,
) -> CopyMessageView:
    is_cancelled = bool(external_state.get("cancelled"))
    copy_values = dict(values)
    if not is_cancelled:
        copy_values["cancel_reason"] = None
    if is_cancelled and not str(copy_values.get("cancel_reason") or "").strip():
        return CopyMessageView(notice="利用キャンセルの理由を入力して保存すると、連絡文をクリップボードにコピーできます。")
    if not has_saved_record:
        return CopyMessageView()
    return CopyMessageView(message=build_bbs_message(copy_values))


FIELDS = (
    FieldDefinition("resident_id", "利用者ID", "calculated"),
    FieldDefinition("resident_name", "氏名", "calculated"),
    FieldDefinition("resident_kana", "フリガナ", "calculated"),
    FieldDefinition("start_date", "利用開始日", "calculated"),
    FieldDefinition("syurui_cd", "サービス種類コード", "calculated", input_visible=False),
    FieldDefinition("service_category", "サービス種別", "calculated"),
    FieldDefinition("care_level", "要介護度", "calculated"),
    FieldDefinition("care_level_rank", "要介護度の段階", "calculated", input_visible=False),
    FieldDefinition("use_weekdays", "利用する曜日", "calculated"),
    FieldDefinition("imedic_bathing_weekdays", "入浴する曜日", "calculated"),
    FieldDefinition("contact_category", "種別", "choice", ("新規", "再利用")),
    FieldDefinition("exam_time", "診察の時刻", "time"),
    FieldDefinition("pickup_weekdays", "迎え", "multi", WEEKDAYS),
    FieldDefinition("dropoff_weekdays", "送り", "multi", WEEKDAYS),
    FieldDefinition("support_bathing_weekdays", "入浴する曜日", "multi", WEEKDAYS),
    FieldDefinition(
        "bathing_type", "入浴種別", "choice", ("一般浴", "機械浴"),
        inactive_when="support_bathing_weekdays", inactive_values=("",),
    ),
    FieldDefinition("heavy_stoma", "ストーマ処置", "check"),
    FieldDefinition("heavy_gastrostomy", "胃ろう等", "check"),
    FieldDefinition("heavy_suction", "常時喀痰吸引", "check"),
    FieldDefinition("heavy_ventilator", "人工呼吸器使用", "check"),
    FieldDefinition(
        "heavy_care_addition_status", "重度療養加算", "calculated",
        any_checked_text=(HEAVY_CARE_FIELDS, "重度療養加算 算定あり"),
    ),
    FieldDefinition("notes", "備考", "textarea", rows=1),
    FieldDefinition("cancel_reason", "利用キャンセルの理由", "textarea", maxlen=255, rows=1),
    FieldDefinition("written_on", "記載日", "date"),
    FieldDefinition("writer", "記載者", maxlen=255),
)

SCHEMA = FormSchema("daycare_start", "通所連絡票", "2026-12-28", FIELDS)


def _has_contact_category(values: Mapping[str, Any]) -> bool:
    return values.get("contact_category") in ("新規", "再利用")


def _print_extras(values: dict[str, Any]) -> dict[str, Any]:
    extras: dict[str, Any] = {
        "exam_date_weekday": format_print_date(values.get("start_date"), "weekday_name"),
        "start_date_weekday": format_print_date(values.get("start_date"), "weekday_name"),
        "exam_time_display": format_short_time(values.get("exam_time")),
    }
    for part in ("year", "month", "day"):
        date_part = format_print_date(values.get("start_date"), part)
        extras[f"exam_date_{part}"] = date_part
        extras[f"start_date_{part}"] = date_part

    use_days = set(_use_weekday_list(values))
    bath_days = set(_effective_bathing_weekdays(values))
    pickup_days = set(values.get("pickup_weekdays") or ())
    dropoff_days = set(values.get("dropoff_weekdays") or ())

    for weekday, key in zip(WEEKDAYS, WEEKDAY_KEYS, strict=True):
        if weekday not in use_days:
            extras[f"weekday_mark_{key}"] = "□"
            extras[f"transport_pickup_{key}"] = ""
            extras[f"transport_dropoff_{key}"] = ""
        else:
            extras[f"weekday_mark_{key}"] = "★" if weekday in bath_days else "■"
            extras[f"transport_pickup_{key}"] = "迎" if weekday in pickup_days else ""
            extras[f"transport_dropoff_{key}"] = "送" if weekday in dropoff_days else ""
    return extras


_DAYCARE_SLIP = (
    PrintNode("row", identifier="daycare-contact-updated-row", children=(
        PrintNode("cell", identifier="daycare-contact-updated", label="記載日：", value_key="record_updated_on"),
    )),
    PrintNode("row", identifier="daycare-contact-header", children=(
        PrintNode("cell", identifier="daycare-contact-service", text="デイケア"),
        PrintNode("cell", identifier="daycare-contact-heading", children=(
            PrintNode("text", text="通所連絡票"),
            PrintNode(
                "value", identifier="daycare-contact-heading-kind", value_key="contact_category",
                when=_has_contact_category,
            ),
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
        PrintNode("cell", identifier="daycare-contact-notice", text="新規デイケア利用者様の診察をお願いいたします。"),
    )),
    PrintNode("row", identifier="daycare-contact-dates", children=(
        date_print_cell(
            "daycare-contact-exam-date", "exam_date", "start_date", "診察日:",
            include_weekday=True, named_parts=("weekday",),
        ),
        date_print_cell(
            "daycare-contact-start-date", "start_date", "start_date", "利用開始日：",
            include_weekday=True, named_parts=("weekday",),
        ),
    )),
    PrintNode("row", identifier="daycare-contact-exam-time-row", children=(
        PrintNode("cell", identifier="daycare-contact-exam-time", label="診察時間：", value_key="exam_time_display"),
    )),
    PrintNode("row", identifier="daycare-contact-weekdays-row", children=(
        PrintNode("cell", identifier="daycare-contact-weekdays", label="利用曜日", children=tuple(
            PrintNode("cell", identifier=f"daycare-weekday-{key}", label=weekday, value_key=f"weekday_mark_{key}")
            for weekday, key in zip(WEEKDAYS, WEEKDAY_KEYS, strict=True)
        )),
        PrintNode("cell", identifier="daycare-contact-bathing-legend", text="★は入浴あり"),
    )),
    PrintNode("row", identifier="daycare-contact-transport-row", children=(
        PrintNode("cell", identifier="daycare-contact-transport", label="送迎", children=tuple(
            PrintNode("cell", identifier=f"daycare-transport-{key}", label=weekday, children=(
                PrintNode("value", identifier=f"daycare-transport-pickup-{key}", value_key=f"transport_pickup_{key}"),
                PrintNode("value", identifier=f"daycare-transport-dropoff-{key}", value_key=f"transport_dropoff_{key}"),
            ))
            for weekday, key in zip(WEEKDAYS, WEEKDAY_KEYS, strict=True)
        )),
    )),
    PrintNode("row", identifier="daycare-contact-notes-row", children=(
        PrintNode("cell", identifier="daycare-contact-notes", label="備考:", value_key="notes"),
    )),
    PrintNode("row", identifier="daycare-contact-sender-row", children=(
        PrintNode("cell", identifier="daycare-contact-sender", text="デイケア相談員"),
    )),
)

PRINT_STRUCTURE = (PrintNode("document", identifier="daycare-contact-document", children=(
    PrintNode("section", identifier="daycare-contact-sheet", children=(
        PrintNode("copy", identifier="daycare-contact-upper", children=_DAYCARE_SLIP),
        PrintNode("copy", identifier="daycare-contact-lower", children=_DAYCARE_SLIP),
    )),
)),)

INPUT_SECTIONS = (
    Section("", (
        Group("", (
            Control("resident_id"), Control("resident_name"), Control("resident_kana"),
        ), header=True, context_fields=("start_date",), key="resident"),
        Group("予定", (
            Control("start_date"), Control("service_category"), Control("care_level"), Control("use_weekdays"),
            Control("imedic_bathing_weekdays", visible_when=ValueCondition((("service_category", ("通所リハ",)),))),
        ), key="schedule"),
        Group("種別・診察", (Control("contact_category"), Control("exam_time")), key="category-exam"),
        Group("送迎", (Control("pickup_weekdays"), Control("dropoff_weekdays")),
              key="transport", context_fields=("use_weekdays",)),
        Group("入浴", (
            Control("support_bathing_weekdays", visible_when=ValueCondition((("service_category", ("介護予防通所リハ",)),))),
            Control("bathing_type"),
        ), key="bathing", context_fields=("use_weekdays", "imedic_bathing_weekdays")),
        Group("重度療養加算の確認", (
            *(Control(key) for key in HEAVY_CARE_FIELDS),
            Control("heavy_care_addition_status"),
        ), key="heavy-care", context_fields=("care_level",)),
        Group("備考", (Control("notes"),), key="notes"),
        Group("記載", (Control("written_on"), Control("writer")), key="written"),
        Group("利用キャンセルの理由", (Control("cancel_reason"),),
              visible_when=ValueCondition((("_is_cancelled", (True,)),)), key="cancellation"),
    ), key="fields"),
)

_WEEKDAY_ACCESS_COLUMNS = tuple((w, w) for w in WEEKDAYS)

ACCESS_MIGRATION = AccessMigration(
    primary_table="通所",
    patient_number_column="利用者ID",
    access_id_column="ID",
    access_id_type="integer",
    source_id_prefix="start",
    tables=(
        AccessTable(
            name="通所",
            schema_columns=(
                "ID", "last_update", "新規", "利用者ID", "診察日", "利用開始日",
                "入浴種別", "月", "火", "水", "木", "金", "土", "備考",
                "キャンセル", "キャンセル理由",
            ),
            select_columns=(
                "ID", "last_update", "新規", "利用者ID", "診察日", "利用開始日",
                "入浴種別", "月", "火", "水", "木", "金", "土", "備考",
                "キャンセル", "キャンセル理由",
            ),
        ),
    ),
    columns=(
        AccessColumn("利用開始日", "start_date", converter="datetime_date", required=True),
        AccessColumn("新規", "contact_category", converter="boolean", boolean_labels=("新規", "再利用")),
        AccessColumn("診察日", "exam_time", converter="datetime_time"),
        AccessColumn("入浴種別", "bathing_type", converter="choice", unknown_choice="clear"),
        AccessColumn("備考", "notes"),
        AccessColumn("キャンセル理由", "cancel_reason"),
        AccessColumn("last_update", "written_on", converter="date"),
    ),
    weekday_bits=(
        AccessWeekdayBits(_WEEKDAY_ACCESS_COLUMNS, "pickup_weekdays", 16),
        AccessWeekdayBits(_WEEKDAY_ACCESS_COLUMNS, "dropoff_weekdays", 32),
        AccessWeekdayBits(_WEEKDAY_ACCESS_COLUMNS, "support_bathing_weekdays", 8, only_when=("syurui_cd", ("66",))),
    ),
    lookup=AccessLookup(
        kind="daycare_history", date_field="start_date", cancelled_column="キャンセル",
    ),
    created_at_column="last_update",
    updated_at_column="last_update",
    source_label="Access 通所記録",
)

FORM = FormDefinition(
    schema=SCHEMA,
    slug="daycare_start",
    input_sections=INPUT_SECTIONS,
    wizard=True,
    wizard_review_fields=(
        "resident_id", "resident_name", "resident_kana", "start_date", "service_category", "care_level",
        "use_weekdays", "imedic_bathing_weekdays",
    ),
    print_sections=(),
    print_structure=PRINT_STRUCTURE,
    print_complete_structure=True,
    print_stylesheets=("css/pages/print-daycare_start.css",),
    source_keys={
        "resident_id": DaycareStartImportKey.RESIDENT_ID,
        "resident_name": DaycareStartImportKey.RESIDENT_NAME,
        "resident_kana": DaycareStartImportKey.RESIDENT_KANA,
        "start_date": DaycareStartImportKey.START_DATE,
        "syurui_cd": DaycareStartImportKey.SYURUI_CD,
        "service_category": DaycareStartImportKey.SERVICE_CATEGORY,
        "care_level": DaycareStartImportKey.CARE_LEVEL,
        "care_level_rank": DaycareStartImportKey.CARE_LEVEL_RANK,
        "use_weekdays": DaycareStartImportKey.USE_WEEKDAYS,
        "imedic_bathing_weekdays": DaycareStartImportKey.IMEDIC_BATHING_WEEKDAYS,
    },
    carry_overrides={field.key: "none" for field in FIELDS},
    copy_message_title="掲示板に貼る連絡文",
    copy_message_note="保存済みの内容から作成した連絡文です。",
    copy_message_byte_limit=400,
    hooks=FormHooks(
        initialize=_initialize,
        prepare_values=_prepare_values,
        prepare_external_input=_prepare_external_input,
        inactive_fields=_inactive_fields,
        disabled_options=_disabled_options,
        validate_input=_validate_input,
        dialog_title=_dialog_title,
        print_extras=_print_extras,
        copy_message_view=_copy_message_view,
    ),
    show_resident_basic=False,
    fetch_external_import=fetch_daycare_start_import,
    fetch_external_imports=fetch_daycare_start_imports,
    fetch_external_state=fetch_daycare_start_external_state,
    access_migration=ACCESS_MIGRATION,
    external_record_guidance=(
        ExternalRecordGuidance(
            "deletion",
            "削除",
            "i-MEDIC で利用履歴を削除すると、カレンダーのこの予定が「削除済み」になり、「i-MEDIC で削除した予定も表示」をオンにして開くと利用キャンセルの理由を書き、利用キャンセルの連絡文をクリップボードにコピーできます。",
        ),
    ),
)
