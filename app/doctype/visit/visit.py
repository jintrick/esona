"""病院受診予定の帳票定義。"""

import re

from app.forms.definition import FormDefinition, FormHooks
from app.forms.form_schema import FieldDefinition, FormSchema, TimeSlotRule, time_slots
from app.forms.hospital_catalog import hospital_department_suggestions
from app.forms.errors import FormErrors
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintChoice, PrintNode, date_print_nodes
from app.forms.printing import format_print_date, format_print_time_parts
from app.forms.access_migration import (
    AccessColumn, AccessDuplicateRule, AccessMigration, AccessTable,
)
from app.importer import VisitImportKey, fetch_visit_resident


def _validate_dates(values):
    errors = FormErrors()
    visit_date = values.get("visit_date")
    planned_month = values.get("planned_month")
    if visit_date:
        values["planned_month"] = None
    elif not planned_month:
        errors.add_error("planned_month", "受診日が未定の場合は予定月を入力してください。")
    return errors


def _validate_input(values):
    """入力画面向けの検証。過去の取り込み行を止めないようデータ整合とは分ける。"""
    errors = FormErrors()
    departure = values.get("departure_time")
    if values.get("transport") == OFFICIAL_CAR and departure and not "08:30" <= departure <= "17:00":
        errors.add_error("departure_time", "公用車の出発時間は 8:30〜17:00 にしてください。")
    return errors


# 受診予定の時刻は、15分間隔から選ぶ。
# 出発時間の 8:30〜17:00 は公用車の決まりで、逸脱できない。公用車以外（自家用車・介護タクシーなど）は 7:00〜19:00。
OFFICIAL_CAR_TIMES = time_slots("08:30", "17:00", 15)
OTHER_DEPARTURE_TIMES = time_slots("07:00", "19:00", 15)
APPOINTMENT_TIMES = time_slots("08:30", "17:30", 15)
OFFICIAL_CAR = "公用車あり"
URGENT = "緊急"          # 緊急の受診には、予約時間がない

FIELDS = (
    FieldDefinition("resident_id", "ID", "calculated"),
    FieldDefinition("resident_name", "氏名", "calculated"),
    FieldDefinition("resident_floor", "フロア", "calculated"),
    FieldDefinition("visit_date", "受診日", "date"),
    FieldDefinition("planned_month", "予定月", "month", inactive_when="visit_date"),
    FieldDefinition("departure_time", "出発時間", "time", time_slots=OTHER_DEPARTURE_TIMES,
                    time_slot_rule=TimeSlotRule("transport", ((OFFICIAL_CAR, OFFICIAL_CAR_TIMES),))),
    FieldDefinition("appointment_time", "予約時間", "time", time_slots=APPOINTMENT_TIMES,
                    inactive_when="schedule_type", inactive_values=(URGENT,)),
    FieldDefinition("hospital", "病院名", "suggest", maxlen=255),
    FieldDefinition("department", "科", "suggest", maxlen=255),
    FieldDefinition("visit_reason", "受診内容", "textarea", maxlen=255, rows=1),
    FieldDefinition("schedule_type", "定期・緊急", "choice", ("定期", URGENT)),
    FieldDefinition("transport", "送迎方法", "choice", (OFFICIAL_CAR, "自家用車", "介護タクシー")),
    FieldDefinition("public_car_arranged", "公用車の手配", "check"),
    FieldDefinition("family_meeting_place", "家族との待合せ場所", "choice", ("施設", "病院", "その他")),
    FieldDefinition("wheelchair", "車椅子", "choice", ("車椅子", "リクライニング車椅子", "ストレッチャー")),
    FieldDefinition("notes", "備考", "textarea", maxlen=255, rows=1),
    FieldDefinition("written_on", "記載日", "date"),
    FieldDefinition("writer", "記載者", maxlen=255),
)

SCHEMA = FormSchema("visit", "受診予定", "2026-11-25", FIELDS)

INPUT_SECTIONS = (
    Section("", (
        Group("利用者", (Control("resident_id"), Control("resident_name"), Control("resident_floor")),
              header=True, key="resident"),
        Group("日付", (Control("visit_date"), Control("planned_month", short="予定月（受診日が決まっていない場合のみ）")),
              key="date"),
        Group("区分・送迎", (Control("schedule_type"), Control("transport"), Control("public_car_arranged")),
              gates=("schedule_type", "transport"), key="category-transport"),   # 定期・緊急と送迎方法を選ぶまで、時間以降は入力できない
        Group("時間", (Control("departure_time"), Control("appointment_time")), key="time"),
        Group("受診先", (Control("hospital"), Control("department")), key="destination"),
        Group("内容", (Control("visit_reason"),), key="reason"),
        Group("同行", (Control("family_meeting_place"), Control("wheelchair")), key="companion-wheelchair"),
        Group("補足", (Control("notes"),), key="notes"),
        Group("記載", (Control("written_on"), Control("writer")), key="written"),
    ), key="fields"),
)

def _print_extras(values):
    """意味構造テンプレートで使う表示値を作る。"""
    departure_hour, departure_minute = format_print_time_parts(values.get("departure_time"))
    appointment_hour, appointment_minute = format_print_time_parts(values.get("appointment_time"))
    floor_raw = str(values.get("resident_floor") or "")
    floor_match = re.match(r"^(\d+)F$", floor_raw)
    resident_floor_number = floor_match[1] if floor_match else floor_raw
    return {
        "visit_year": format_print_date(values.get("visit_date"), "year"),
        "visit_month": format_print_date(values.get("visit_date"), "month"),
        "visit_day": format_print_date(values.get("visit_date"), "day"),
        "visit_weekday": format_print_date(values.get("visit_date"), "weekday_name"),
        "departure_time_hour": departure_hour,
        "departure_time_minute": departure_minute,
        "appointment_time_hour": appointment_hour,
        "appointment_time_minute": appointment_minute,
        "resident_floor_number": resident_floor_number,
        "written_on_display": format_print_date(values.get("written_on"), "md"),
    }


def _has_visit_date(values) -> bool:
    return bool(values.get("visit_date"))


def _has_departure_time(values) -> bool:
    return bool(values.get("departure_time"))


def _has_appointment_time(values) -> bool:
    return bool(values.get("appointment_time"))


def _has_floor(values) -> bool:
    return bool(str(values.get("resident_floor") or ""))


def _visit_date_and_transport_row(prefix: str) -> PrintNode:
    return PrintNode("row", identifier=f"{prefix}-date-and-transport", children=(
        PrintNode("cell", identifier=f"{prefix}-visit-date", children=(
            *date_print_nodes("visit", "日付", when=_has_visit_date),
            PrintNode("text", text="(", when=_has_visit_date),
            PrintNode("value", value_key="visit_weekday", when=_has_visit_date),
            PrintNode("text", text=")", when=_has_visit_date),
        )),
        PrintNode("cell", identifier=f"{prefix}-transport-options", value_key="transport", choices=(
            PrintChoice("公用車あり", "公用車"),
            PrintChoice("自家用車", "自家用車"),
            PrintChoice("介護タクシー", "介護タクシー"),
        )),
    ))


def _time_cell(cell_id: str, label: str, time_prefix: str, when) -> PrintNode:
    return PrintNode("cell", identifier=cell_id, children=(
        PrintNode("text", text=label),
        PrintNode("value", value_key=f"{time_prefix}_hour", when=when),
        PrintNode("unit", text="時", when=when),
        PrintNode("value", value_key=f"{time_prefix}_minute", when=when),
        PrintNode("unit", text="分", when=when),
    ))


def _visit_times_row(prefix: str) -> PrintNode:
    return PrintNode("row", identifier=f"{prefix}-visit-times", children=(
        _time_cell(f"{prefix}-departure-time", "出発時間", "departure_time", _has_departure_time),
        _time_cell(f"{prefix}-appointment-time", "予約時間", "appointment_time", _has_appointment_time),
    ))


def _visit_resident_row(prefix: str, *, with_honorific: bool) -> PrintNode:
    name_node = (
        PrintNode("cell", identifier=f"{prefix}-resident-name", label="利用者氏名", children=(
            PrintNode("value", identifier=f"{prefix}-resident-name-value", value_key="resident_name"),
            PrintNode("text", identifier=f"{prefix}-resident-name-honorific", text="様"),
        ))
        if with_honorific
        else PrintNode("cell", identifier=f"{prefix}-resident-name", label="利用者氏名", value_key="resident_name")
    )
    return PrintNode("row", identifier=f"{prefix}-visit-resident", children=(
        name_node,
        PrintNode("cell", identifier=f"{prefix}-resident-id", label="ID:", value_key="resident_id"),
        PrintNode("cell", identifier=f"{prefix}-resident-floor", children=(
            PrintNode("value", value_key="resident_floor_number"),
            PrintNode("unit", text="階", when=_has_floor),
        )),
    ))


def _visit_wheelchair_row(prefix: str) -> PrintNode:
    return PrintNode("row", identifier=f"{prefix}-wheelchair-row", children=(
        PrintNode("cell", identifier=f"{prefix}-wheelchair-options", label="車椅子", value_key="wheelchair", choices=(
            PrintChoice("車椅子", "車椅子"),
            PrintChoice("リクライニング車椅子", "リクライニング車椅子"),
            PrintChoice("ストレッチャー", "ストレッチャー"),
        )),
    ))


def _visit_hospital_row(prefix: str) -> PrintNode:
    return PrintNode("row", identifier=f"{prefix}-visit-hospital", children=(
        PrintNode("cell", identifier=f"{prefix}-hospital-name", label="病院名", value_key="hospital"),
        PrintNode("cell", identifier=f"{prefix}-department-name", label="科", value_key="department"),
    ))


def _remarks_group(prefix: str, heading_text: str) -> PrintNode:
    return PrintNode("group", identifier=f"{prefix}-remarks-group", children=(
        PrintNode("row", identifier=f"{prefix}-remarks-heading-row", children=(
            PrintNode("cell", identifier=f"{prefix}-remarks-heading", text=heading_text),
        )),
        PrintNode("row", identifier=f"{prefix}-remarks", children=(
            PrintNode(
                "cell",
                identifier=f"{prefix}-remarks-family-meeting-place",
                label="家族待ち合わせ場所",
                value_key="family_meeting_place",
                when=lambda v: bool(v.get("family_meeting_place")),
            ),
            PrintNode(
                "cell",
                identifier=f"{prefix}-remarks-visit-reason",
                value_key="visit_reason",
                when=lambda v: bool(v.get("visit_reason")),
            ),
            PrintNode(
                "cell",
                identifier=f"{prefix}-remarks-notes",
                value_key="notes",
                when=lambda v: bool(v.get("notes")),
            ),
        )),
    ))


def _vitals_group(prefix: str, label: str) -> PrintNode:
    return PrintNode("group", identifier=f"{prefix}-vitals", label=label, children=(
        PrintNode("row", identifier=f"{prefix}-vitals-row-1", children=(
            PrintNode("cell", identifier=f"{prefix}-temperature", children=(
                PrintNode("text", text="KT"),
                PrintNode("unit", text="℃"),
            )),
            PrintNode("cell", identifier=f"{prefix}-pulse", text="P"),
            PrintNode("cell", identifier=f"{prefix}-blood-pressure", children=(
                PrintNode("text", text="BP"),
                PrintNode("unit", text="mmHg"),
            )),
        )),
        PrintNode("row", identifier=f"{prefix}-vitals-row-2", children=(
            PrintNode("cell", identifier=f"{prefix}-oxygen-saturation", children=(
                PrintNode("text", text="SpO₂"),
                PrintNode("unit", text="%"),
            )),
        )),
    ))


PRINT_STRUCTURE = (PrintNode("document", identifier="visit-document", children=(
    PrintNode("section", identifier="visit-transport-ticket", children=(
        PrintNode("row", identifier="transport-heading-row", children=(
            PrintNode("cell", identifier="transport-heading", text="送迎票（病院受診専用）"),
        )),
        _visit_date_and_transport_row("transport"),
        _visit_times_row("transport"),
        _visit_resident_row("transport", with_honorific=False),
        _visit_wheelchair_row("transport"),
        _visit_hospital_row("transport"),
        PrintNode("row", identifier="driver-section", children=(
            PrintNode("cell", identifier="driver-label", text="運転者"),
            PrintNode("cell", identifier="driver-departure", text="送"),
            PrintNode("cell", identifier="driver-return", text="迎"),
            PrintNode("cell", identifier="driver-handwritten"),
        )),
        _remarks_group("transport", "備考"),
        PrintNode("row", identifier="visit-ticket-record", children=(
            PrintNode("cell", identifier="visit-written-date", label="記入日", value_key="written_on_display"),
            PrintNode("cell", identifier="visit-written-by", label="記入者", value_key="writer"),
            PrintNode("cell", identifier="visit-received-date", label="受取日"),
            PrintNode("cell", identifier="visit-received-by", label="受取者"),
        )),
    )),
    PrintNode("section", identifier="visit-appointment-sheet", children=(
        PrintNode("row", identifier="appointment-heading-row", children=(
            PrintNode("cell", identifier="appointment-heading", text="受診票"),
        )),
        _visit_date_and_transport_row("appointment"),
        _visit_times_row("appointment"),
        _visit_resident_row("appointment", with_honorific=True),
        _visit_wheelchair_row("appointment"),
        _visit_hospital_row("appointment"),
        PrintNode("group", identifier="document-checklist", children=(
            PrintNode("row", identifier="provider-information-letter-row", children=(
                PrintNode("cell", identifier="provider-information-letter", choices=(PrintChoice(None, "Dr情報提供書（　　/　　）"),)),
                PrintNode("cell", identifier="provider-information-letter-copy", choices=(PrintChoice(None, "コピー"),)),
            )),
            PrintNode("row", identifier="nursing-information-letter-row", children=(
                PrintNode("cell", identifier="nursing-information-letter", choices=(PrintChoice(None, "Ns情報提供書（　　/　　）"),)),
                PrintNode("cell", identifier="nursing-information-letter-copy", choices=(PrintChoice(None, "コピー"),)),
            )),
            PrintNode("row", identifier="social-worker-and-submission-row", children=(
                PrintNode("cell", identifier="social-worker-copy", choices=(PrintChoice(None, "相談員用コピー"),)),
                PrintNode("cell", identifier="document-submission", choices=(PrintChoice(None, "提出（　　/　　）"),)),
            )),
            PrintNode("row", identifier="family-contact-row", children=(
                PrintNode("cell", identifier="family-contact", choices=(PrintChoice(None, "家族連絡（　　/　　）"),)),
            )),
            PrintNode("row", identifier="prescription-copy-row", children=(
                PrintNode("cell", identifier="prescription-copy", choices=(PrintChoice(None, "処方箋コピー（　　/　　）"),)),
            )),
            PrintNode("row", identifier="document-preparation-and-outside-row", children=(
                PrintNode("cell", identifier="document-preparation", choices=(PrintChoice(None, "書類準備"),)),
                PrintNode("cell", identifier="outside-notification", choices=(PrintChoice(None, "外出届"),)),
            )),
            PrintNode("row", identifier="meal-reservation-and-stop-row", children=(
                PrintNode("cell", identifier="meal-reservation", choices=(PrintChoice(None, "当日食事取り置き連絡"),)),
                PrintNode("cell", identifier="meal-stop", children=(
                    PrintNode("text", text="□"),
                    PrintNode("text", text="食事中止時"),
                    PrintNode("text", text="食事箋"),
                )),
            )),
        )),
        _remarks_group("appointment", "備考"),
        PrintNode("row", identifier="visit-writer", children=(
            PrintNode("cell", identifier="written-date", label="記入日", value_key="written_on_display"),
            PrintNode("cell", identifier="writer-name", label="記入者", value_key="writer"),
        )),
        PrintNode("group", identifier="vital-signs", children=(
            _vitals_group("pre-visit", "受診前V/S"),
            _vitals_group("return", "帰所時V/S"),
        )),
    )),
)),)


ACCESS_MIGRATION = AccessMigration(
    primary_table="受診予定",
    patient_number_column="利用者ID",
    access_id_column="ID",
    access_id_type="text",
    tables=(AccessTable(
        name="受診予定",
        schema_columns=(
            "ID", "last_update", "利用者ID", "フロア", "氏名", "定期か緊急", "病院名", "科",
            "受診日", "予定月", "受診内容", "診療情報提供書", "予約時間", "出発時間", "送迎方法",
            "車椅子", "公用車手配", "家族待合せ場所", "備考", "入力者名", "create_date",
        ),
        # Accessに重複保存された氏名・フロアは存在確認だけ行い、行データは読み出さない。
        select_columns=(
            "ID", "last_update", "利用者ID", "定期か緊急", "病院名", "科", "受診日", "予定月",
            "受診内容", "診療情報提供書", "予約時間", "出発時間", "送迎方法", "車椅子",
            "公用車手配", "家族待合せ場所", "備考", "入力者名", "create_date",
        ),
    ),),
    columns=(
        AccessColumn("受診日", "visit_date", converter="date"),
        AccessColumn("予定月", "planned_month", converter="month"),
        AccessColumn("出発時間", "departure_time", converter="time"),
        AccessColumn("予約時間", "appointment_time", converter="time"),
        AccessColumn(
            "定期か緊急", "schedule_type", converter="choice", allowed_values=("定期", "緊急"),
        ),
        AccessColumn(
            "送迎方法", "transport", converter="choice",
            allowed_values=("公用車あり", "自家用車", "介護タクシー", "救急車", "家族送迎", "その他"),
        ),
        AccessColumn("公用車手配", "public_car_arranged", converter="boolean"),
        AccessColumn(
            "家族待合せ場所", "family_meeting_place", converter="choice",
            allowed_values=("施設", "病院", "その他"),
        ),
        AccessColumn(
            "車椅子", "wheelchair", converter="choice",
            allowed_values=("車椅子", "リクライニング車椅子", "ストレッチャー"),
        ),
        AccessColumn("病院名", "hospital"),
        AccessColumn("科", "department"),
        AccessColumn("受診内容", "visit_reason"),
        AccessColumn("備考", "notes"),
        AccessColumn("入力者名", "writer"),
        AccessColumn("create_date", "written_on", converter="date", required=True),
    ),
    duplicate_rule=AccessDuplicateRule(
        fields=("access_id",), mode="reject_all", phase="source", reason="Access ID重複",
    ),
    created_at_column="create_date",
    updated_at_column="last_update",
    required_timestamps=("created_at", "updated_at"),
    reject_created_after_updated=True,
    validation_reasons=(("planned_month", "受診日・予定月なし"),),
    validation_fallback_reason="日付項目不正",
    source_label="Access 受診予定",
)


FORM = FormDefinition(
    schema=SCHEMA,
    slug="visit",
    show_in_dashboard=False,
    print_title="受診予定",
    input_sections=INPUT_SECTIONS,
    print_sections=(),
    print_structure=PRINT_STRUCTURE,
    print_stylesheets=("css/pages/print-visit.css",),
    source_keys={
        "resident_id": VisitImportKey.RESIDENT_ID,
        "resident_name": VisitImportKey.RESIDENT_NAME,
        "resident_floor": VisitImportKey.RESIDENT_FLOOR,
    },
    carry_overrides={field.key: "none" for field in FIELDS},   # 受診予定は、前回の値を何も引き継がない
    hooks=FormHooks(
        validate=_validate_dates,
        validate_input=_validate_input,
        input_context=lambda: hospital_department_suggestions("hospital", "department"),
        print_extras=_print_extras,
    ),
    show_writer=True,
    show_resident_basic=False,
    fetch_import=fetch_visit_resident,
    access_migration=ACCESS_MIGRATION,
)
