"""退所連絡票の項目、配置、i-MEDIC からの取り込み元と連絡文。"""

from typing import Any

from app.forms.definition import FormDefinition, FormHooks
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.forms.printing import format_print_date, format_short_time, format_transport
from app.importer import DischargeContactImportKey, fetch_discharge_contact_import


# 入所連絡票の送迎方法とは使う職種が違い、選択肢も違う。
TRANSPORT_CHOICES = ("公用車", "家族", "タクシー", "介護タクシー", "救急車", "その他")

FIELDS = (
    FieldDefinition("resident_id", "利用者ID", "calculated"),
    FieldDefinition("resident_name", "氏名", "calculated"),
    FieldDefinition("resident_floor", "フロア", "calculated"),
    FieldDefinition("discharge_date", "退所日", "calculated"),
    FieldDefinition("discharge_time", "退所時刻", "calculated"),
    FieldDefinition("destination_kind", "退所先の種類", "calculated"),
    FieldDefinition("destination_name", "退所先の名称", "calculated"),
    FieldDefinition("discharge_transport", "退所手段", "choice", TRANSPORT_CHOICES),
    FieldDefinition("discharge_transport_note", "退所手段の付記"),
    FieldDefinition("pre_discharge_visit", "退所前訪問"),
    FieldDefinition("post_discharge_visit", "退所後訪問"),
    FieldDefinition("pre_discharge_liaison", "退所前連携"),
    FieldDefinition("care_conference", "担当者会議"),
    FieldDefinition("repeat_use", "繰り返し利用", "choice", ("なし", "あり")),
    FieldDefinition("notes", "備考", "textarea", rows=1),
    FieldDefinition("written_on", "記載日", "date"),
    FieldDefinition("writer", "記載者"),
)

SCHEMA = FormSchema("discharge_contact", "退所連絡票", "2026-12-22", FIELDS)

INPUT_SECTIONS = (
    Section("", (
        Group("", (
            Control("resident_id"), Control("resident_name"), Control("resident_floor"),
        ), header=True, key="resident"),
        Group("退所", (
            Control("discharge_date"), Control("discharge_time"),
            Control("discharge_transport", compact_choice=True), Control("discharge_transport_note"),
        ), key="discharge"),
        Group("退所先", (Control("destination_kind"), Control("destination_name")), key="destination"),
        Group("訪問・連携", (
            Control("pre_discharge_visit"), Control("post_discharge_visit"),
            Control("pre_discharge_liaison"), Control("care_conference"),
        ), key="coordination"),
        Group("繰り返し利用", (Control("repeat_use"),), key="repeat-use"),
        Group("備考", (Control("notes"),), key="notes"),
        Group("記載", (Control("written_on"), Control("writer")), key="written"),
    ), key="fields"),
)


def _copy_message(values: dict[str, Any]) -> str:
    """保存済みの値から、旧 VBA と同じ順の掲示板連絡文を作る。"""
    def text(key: str) -> str:
        return str(values.get(key) or "")

    date = text("discharge_date")
    if date:
        date = "/".join(format_print_date(date, part) for part in ("year", "month", "day"))
    time = format_short_time(values.get("discharge_time"))
    destination = text("destination_kind")
    if text("destination_name"):
        destination += f"（{text('destination_name')}）"

    lines = [
        f"退所連絡: [利用者ID]{text('resident_id')}",
        f"[氏名]{text('resident_name')}",
        f"[フロア]{text('resident_floor')}",
        f"[退所日]{' '.join(part for part in (date, time) if part)}",
        f"[退所手段]{format_transport(values.get('discharge_transport'), values.get('discharge_transport_note'))}",
        f"[退所先]{destination}",
    ]
    lines.extend(
        f"[{SCHEMA.all_fields[key].label}]{text(key)}"
        for key in ("pre_discharge_visit", "post_discharge_visit", "pre_discharge_liaison", "care_conference")
        if text(key)
    )
    if text("repeat_use"):
        lines.append(f"[繰り返し利用]{text('repeat_use')}")
    lines.append(f"[備考]{text('notes')}")
    return "\n".join(lines)


FORM = FormDefinition(
    schema=SCHEMA,
    slug="discharge_contact",
    printable=False,
    input_sections=INPUT_SECTIONS,
    print_sections=(),
    show_resident_basic=False,
    fetch_external_import=fetch_discharge_contact_import,
    source_keys={
        "resident_id": DischargeContactImportKey.RESIDENT_ID,
        "resident_name": DischargeContactImportKey.RESIDENT_NAME,
        "resident_floor": DischargeContactImportKey.FLOOR,
        "discharge_date": DischargeContactImportKey.DISCHARGE_DATE,
        "discharge_time": DischargeContactImportKey.DISCHARGE_TIME,
        "destination_kind": DischargeContactImportKey.DESTINATION_KIND,
        "destination_name": DischargeContactImportKey.DESTINATION_NAME,
    },
    carry_overrides={field.key: "none" for field in FIELDS},
    hooks=FormHooks(copy_message=_copy_message),
    copy_message_title="掲示板に貼る連絡文",
    copy_message_note="保存済みの内容から作成した連絡文です。",
    copy_message_byte_limit=400,
)
