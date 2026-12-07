"""病院受診予定の帳票定義。"""

from app.forms.definition import FormDefinition, FormHooks
from app.forms.form_schema import FieldDefinition, FormSchema, TimeSlotRule, time_slots
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintChoice, PrintNode, date_print_nodes
from app.forms.printing import format_print_date, format_print_floor, format_print_time
from app.forms.errors import FormError
from app.forms.access_migration import (
    AccessColumn, AccessDuplicateRule, AccessMigration, AccessTable,
)
from app.importer import VisitImportKey, fetch_visit_resident


def _validate_dates(values: dict[str, object]) -> tuple[FormError, ...]:
    errors: list[FormError] = []
    visit_date = values.get("visit_date")
    planned_month = values.get("planned_month")
    if visit_date:
        values["planned_month"] = None
    elif not planned_month:
        errors.append(FormError(
            "受診日が未定の場合は予定月を入力してください。",
            ("visit_date", "planned_month"),
        ))
    return tuple(errors)


def _validate_input(values: dict[str, object]) -> tuple[FormError, ...]:
    """入力画面向けの検証。過去の取り込み行を止めないようデータ整合とは分ける。"""
    errors: list[FormError] = []
    departure = values.get("departure_time")
    if values.get("transport") == OFFICIAL_CAR and departure and not "08:30" <= departure <= "17:00":
        errors.append(FormError(
            "公用車の出発時間は 8:30〜17:00 にしてください。",
            ("transport", "departure_time"),
        ))
    return tuple(errors)


def _catalog_context():
    from app import importer

    hospitals, specialties = importer.fetch_visit_catalog()
    return {
        "suggestions": {"hospital": hospitals, "department": sorted({item for choices in specialties.values() for item in choices})},
        "suggestion_maps": {"hospital": {"department": specialties}},
    }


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
        Group("利用者", (Control("resident_id"), Control("resident_name"), Control("resident_floor")), header=True),
        Group("日付", (Control("visit_date"), Control("planned_month", short="予定月（受診日が決まっていない場合のみ）"))),
        Group("区分・送迎", (Control("schedule_type"), Control("transport"), Control("public_car_arranged")),
              gates=("schedule_type", "transport")),   # 定期・緊急と送迎方法を選ぶまで、時間以降は入力できない
        Group("時間", (Control("departure_time"), Control("appointment_time"))),
        Group("受診先", (Control("hospital"), Control("department"))),
        Group("内容", (Control("visit_reason"),)),
        Group("同行", (Control("family_meeting_place"), Control("wheelchair"))),
        Group("補足", (Control("notes"),)),
        Group("記載", (Control("written_on"), Control("writer"))),
    )),
)

def _print_extras(values):
    """印刷用の連結備考と、意味構造テンプレートで使う表示値を作る。"""
    lines = []
    if values.get("family_meeting_place"):
        lines.append(f"家族待ち合わせ場所：{values['family_meeting_place']}")
    for key in ("visit_reason", "notes"):
        if values.get(key):
            lines.append(str(values[key]))
    return {
        "remarks": "\n".join(lines),
        "visit_year": format_print_date(values.get("visit_date"), "year"),
        "visit_month": format_print_date(values.get("visit_date"), "month"),
        "visit_day": format_print_date(values.get("visit_date"), "day"),
        "visit_weekday": format_print_date(values.get("visit_date"), "weekday"),
        "departure_time_display": format_print_time(values.get("departure_time")),
        "appointment_time_display": format_print_time(values.get("appointment_time")),
        "resident_floor_display": format_print_floor(values.get("resident_floor")),
        "written_on_display": format_print_date(values.get("written_on"), "md"),
    }


_VISIT_DATE = PrintNode("visit-date", children=(
    *date_print_nodes("visit", "日付"),
    PrintNode("date-weekday", value_key="visit_weekday"),
))

_TRANSPORT_CHOICES = PrintNode("transport-options", value_key="transport", choices=(
    PrintChoice("公用車あり", "公用車"),
    PrintChoice("自家用車", "自家用車"),
    PrintChoice("介護タクシー", "介護タクシー"),
))

_VISIT_TIMES = PrintNode("visit-times", children=(
    PrintNode("departure-time", label="出発時間", value_key="departure_time_display"),
    PrintNode("appointment-time", label="予約時間", value_key="appointment_time_display"),
))

_VISIT_RESIDENT = PrintNode("visit-resident", children=(
    PrintNode("resident-name", label="利用者氏名", value_key="resident_name"),
    PrintNode("resident-id", label="ID:", value_key="resident_id"),
    PrintNode("resident-floor", value_key="resident_floor_display"),
))

_VISIT_WHEELCHAIR = PrintNode("wheelchair-options", label="車椅子", value_key="wheelchair", choices=(
    PrintChoice("車椅子", "車椅子"),
    PrintChoice("リクライニング車椅子", "リクライニング車椅子"),
    PrintChoice("ストレッチャー", "ストレッチャー"),
))

_VISIT_HOSPITAL = PrintNode("visit-hospital", children=(
    PrintNode("hospital-name", label="病院名", value_key="hospital"),
    PrintNode("department-name", label="科", value_key="department"),
))

_VISIT_WRITER = PrintNode("visit-writer", children=(
    PrintNode("written-date", label="記入日", value_key="written_on_display"),
    PrintNode("writer-name", label="記入者", value_key="writer"),
))

PRINT_STRUCTURE = (PrintNode("visit-document", children=(
    PrintNode("visit-transport-ticket", children=(
        PrintNode("visit-heading", text="送迎票（病院受診専用）"),
        _VISIT_DATE,
        _TRANSPORT_CHOICES,
        _VISIT_TIMES,
        _VISIT_RESIDENT,
        _VISIT_WHEELCHAIR,
        _VISIT_HOSPITAL,
        PrintNode("driver-section", children=(
            PrintNode("driver-label", text="運転者"),
            PrintNode("driver-departure", text="送"),
            PrintNode("driver-return", text="迎"),
            PrintNode("driver-handwritten"),
        )),
        PrintNode("visit-remarks-heading", text="備　考"),
        PrintNode("visit-remarks", value_key="remarks"),
        PrintNode("visit-ticket-record", children=(
            PrintNode("visit-written-date", label="記入日", value_key="written_on_display"),
            PrintNode("visit-written-by", label="記入者", value_key="writer"),
            PrintNode("visit-received-date", label="受取日"),
            PrintNode("visit-received-by", label="受取者"),
        )),
    )),
    PrintNode("visit-appointment-sheet", children=(
        PrintNode("visit-heading", text="受診票"),
        _VISIT_DATE,
        _TRANSPORT_CHOICES,
        _VISIT_TIMES,
        _VISIT_RESIDENT,
        _VISIT_WHEELCHAIR,
        _VISIT_HOSPITAL,
        PrintNode("document-checklist", children=(
            PrintNode("provider-information-letter", choices=(PrintChoice(None, "Dr情報提供書（　　/　　）"), PrintChoice(None, "コピー"))),
            PrintNode("nursing-information-letter", choices=(PrintChoice(None, "Ns情報提供書（　　/　　）"), PrintChoice(None, "コピー"))),
            PrintNode("social-worker-copy", choices=(PrintChoice(None, "相談員用コピー"),)),
            PrintNode("document-submission", choices=(PrintChoice(None, "提出（　　/　　）"),)),
            PrintNode("family-contact", choices=(PrintChoice(None, "家族連絡（　　/　　）"),)),
            PrintNode("prescription-copy", choices=(PrintChoice(None, "処方箋コピー（　　/　　）"),)),
            PrintNode("document-preparation", choices=(PrintChoice(None, "書類準備"),)),
            PrintNode("outside-notification", choices=(PrintChoice(None, "外出届"),)),
            PrintNode("meal-reservation", choices=(PrintChoice(None, "当日食事取り置き連絡"),)),
            PrintNode("meal-stop", choices=(PrintChoice(None, "食事中止時 食事箋"),)),
        )),
        PrintNode("appointment-remarks-heading", text="備考"),
        PrintNode("appointment-remarks", value_key="remarks"),
        _VISIT_WRITER,
        PrintNode("vital-signs", children=(
            PrintNode("pre-visit-vitals", label="受診前V/S", children=(
                PrintNode("temperature", label="KT"),
                PrintNode("temperature-pulse", text="℃   P"),
                PrintNode("blood-pressure", label="BP"),
                PrintNode("blood-pressure-unit", text="mmHg"),
                PrintNode("oxygen-saturation", label="SpO₂"),
                PrintNode("oxygen-saturation-unit", text="%"),
            )),
            PrintNode("return-vitals", label="帰所時V/S", children=(
                PrintNode("temperature", label="KT"),
                PrintNode("temperature-pulse", text="℃   P"),
                PrintNode("blood-pressure", label="BP"),
                PrintNode("blood-pressure-unit", text="mmHg"),
                PrintNode("oxygen-saturation", label="SpO₂"),
                PrintNode("oxygen-saturation-unit", text="%"),
            )),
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
    source_keys={
        "resident_id": VisitImportKey.RESIDENT_ID,
        "resident_name": VisitImportKey.RESIDENT_NAME,
        "resident_floor": VisitImportKey.RESIDENT_FLOOR,
    },
    carry_overrides={field.key: "none" for field in FIELDS},   # 受診予定は、前回の値を何も引き継がない
    hooks=FormHooks(
        validate=_validate_dates,
        validate_input=_validate_input,
        input_context=_catalog_context,
        print_extras=_print_extras,
    ),
    show_writer=True,
    show_resident_basic=False,
    fetch_import=fetch_visit_resident,
    access_migration=ACCESS_MIGRATION,
)
