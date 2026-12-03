"""退所時情報提供書の項目・入力順・印刷順。"""
from __future__ import annotations

from app.doctype.discharge_info.access_mapping import ACCESS_MIGRATION
from app.doctype.discharge_info.schema import FIELDS, SCHEMA, SECTIONS
from app.forms.definition import FormDefinition
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintChoice, PrintNode
from app import importer
from app.importer import ImportKey


FIELDS_BY_KEY = {field.key: field for field in FIELDS}
INPUT_LAYOUT = tuple(
    Section(title, tuple(
        Group(FIELDS_BY_KEY[key].label, (Control(key),))
        for key in keys
    ))
    for title, keys in SECTIONS
)


def _print_field(key: str) -> PrintNode:
    field = FIELDS_BY_KEY[key]
    if field.kind in {"choice", "multi"}:
        return PrintNode(
            "choices", label=field.label, value_key=field.key,
            choices=tuple(PrintChoice(value, value) for value in field.options),
        )
    if field.kind == "check":
        return PrintNode(
            "choices", label=field.label, value_key=field.key,
            choices=(PrintChoice(True, field.label),),
        )
    return PrintNode("value", label=field.label, value_key=field.key)


PRINT_STRUCTURE = tuple(
    PrintNode(
        "section", label=title,
        children=tuple(_print_field(key) for key in keys) + (
            (PrintNode("value", label="認定有効期間 開始", value_key="care_level_from"),
             PrintNode("value", label="認定有効期間 終了", value_key="care_level_until"))
            if title.startswith("1 ") else ()
        ),
    )
    for title, keys in SECTIONS
)

SOURCE_KEYS = {
    "退所日": ImportKey.DISCHARGE_DATE,
    "要介護認定申請日": importer.DischargeImportKey.CARE_APPLICATION_DATE,
    "care_level_from": importer.DischargeImportKey.CARE_LEVEL_FROM,
    "care_level_until": importer.DischargeImportKey.CARE_LEVEL_UNTIL,
    "water_thickening": ImportKey.DISCHARGE_THICKEN,
    "communication": ImportKey.DISCHARGE_COMMUNICATION,
    "cognition_orientation": ImportKey.DISCHARGE_COGNITION_ORIENTATION,
    "cognition_memory": ImportKey.DISCHARGE_COGNITION_MEMORY,
    "cognition_execution": ImportKey.DISCHARGE_COGNITION_EXECUTION,
    "past_admissions": importer.DischargeImportKey.HOSPITALIZED,
    "admission_frequency": importer.DischargeImportKey.HOSPITAL_FREQUENCY,
    "過去半年間の入院_期間開始": importer.DischargeImportKey.HOSPITAL_FROM,
    "過去半年間の入院_期間終了": importer.DischargeImportKey.HOSPITAL_UNTIL,
    "主介護者_氏名": importer.DischargeImportKey.FAMILY_NAME,
    "主介護者_続柄": importer.DischargeImportKey.FAMILY_RELATIONSHIP,
    "主介護者_年齢": importer.DischargeImportKey.FAMILY_AGE,
    "主介護者_同居": importer.DischargeImportKey.FAMILY_LIVING_TOGETHER,
    "主介護者_電話番号": importer.DischargeImportKey.FAMILY_PHONE,
}

FORM = FormDefinition(
    schema=SCHEMA,
    slug="discharge_info",
    input_sections=INPUT_LAYOUT,
    print_sections=(),
    print_structure=PRINT_STRUCTURE,
    source_keys=SOURCE_KEYS,
    show_keyperson=True,
    show_writer=True,
    access_migration=ACCESS_MIGRATION,
    input_scripts=("js/discharge-info.js",),
    fetch_import_event_date=importer.fetch_discharge_info_event_date,
    fetch_import_at_date=importer.fetch_discharge_info_import,
)
