"""退所連絡票の項目、配置、i-MEDIC からの取り込み元、連絡文と印刷の構造。"""

from typing import Any, Mapping, NamedTuple

from app.forms.definition import FormDefinition, FormHooks
from app.forms.errors import FormErrors
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section, ValueCondition
from app.forms.print_layout import PrintNode, date_print_cell
from app.forms.printing import format_12h_time, format_print_date, format_short_time, format_transport
from app.forms.transport_ticket import (
    PUBLIC_CAR, WHEELCHAIR_CHOICES, ticket_controls, ticket_print_group, ticket_print_values, validate_departure,
)
from app.importer import DischargeContactImportKey, fetch_discharge_contact_import


# 入所連絡票の送迎方法とは使う職種が違い、選択肢も違う。
TRANSPORT_CHOICES = (PUBLIC_CAR, "家族", "タクシー", "介護タクシー", "救急車", "その他")

class RequestDocument(NamedTuple):
    key: str
    name: str
    empty_note_warning: str = ""   # 依頼して付記が空のときに知らせる文。空なら知らせない。


# 施設に依頼する必要準備書類等。並びは入力・印刷に出る順。
# 書類はここに1行足せば、選択・付記・見直し・印刷に反映される（css-handoff の見本値にも2行要る）。
# 今ある書類のキーは消さず、別の書類に使い回さない。保存済みの記録がキーで値を持つため。
REQUEST_DOCUMENTS = (
    RequestDocument("request_referral", "診療情報提供書"),
    RequestDocument("request_nursing_summary", "看護サマリー"),
    RequestDocument("request_medicine", "薬", "付記が空です。日数などを確認してください。"),
    RequestDocument("request_nutrition_summary", "栄養サマリー"),
    RequestDocument("request_care_summary", "介護サマリー"),
    RequestDocument("request_discharge_info", "退所時情報提供書"),
    RequestDocument("request_diet_order", "食事箋"),
    RequestDocument("request_science_based_care", "科学的介護の更新"),
)
# 印刷の書類の表に常に出す行数。印刷した紙に手書きで書類を足せるよう、余った行は空のまま出す。
DOCUMENT_ROW_COUNT = 9

FIELDS = (
    FieldDefinition("resident_id", "利用者ID", "calculated"),
    FieldDefinition("resident_name", "氏名", "calculated"),
    FieldDefinition("resident_floor", "フロア", "calculated"),
    FieldDefinition("discharge_date", "退所日", "calculated"),
    FieldDefinition("discharge_time", "退所時刻", "calculated"),
    FieldDefinition("destination_kind", "退所先の種類", "calculated"),
    FieldDefinition("destination_name", "退所先の名称", "calculated"),
    FieldDefinition("resident_address", "住所", "calculated", input_visible=False),
    FieldDefinition("discharge_transport", "退所手段", "choice", TRANSPORT_CHOICES),
    FieldDefinition("discharge_transport_note", "退所手段の付記"),
    FieldDefinition("dropoff_departure_date", "出発日", "date"),
    FieldDefinition("dropoff_departure_time", "出発時刻", "time"),
    FieldDefinition("dropoff_destination", "行き先"),
    FieldDefinition("dropoff_wheelchair", "車椅子", "choice", WHEELCHAIR_CHOICES),
    FieldDefinition("dropoff_companions", "同乗者"),
    FieldDefinition("dropoff_notes", "送迎票の備考", "textarea", rows=1),
    FieldDefinition("pre_discharge_visit", "退所前訪問"),
    FieldDefinition("post_discharge_visit", "退所後訪問"),
    FieldDefinition("pre_discharge_liaison", "退所前連携"),
    FieldDefinition("care_conference", "担当者会議"),
    *(FieldDefinition(item.key, item.name, "check") for item in REQUEST_DOCUMENTS),
    *(FieldDefinition(f"{item.key}_note", f"{item.name}の付記") for item in REQUEST_DOCUMENTS),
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
        ), key="discharge", context_fields=("destination_kind", "destination_name")),
        Group("退所先", (Control("destination_kind"), Control("destination_name")), key="destination"),
        Group(
            "送迎票", ticket_controls("dropoff"),
            visible_when=ValueCondition((("discharge_transport", (PUBLIC_CAR,)),)), key="dropoff",
            context_fields=("discharge_date", "discharge_time", "destination_kind", "destination_name"),
        ),
        Group("訪問・連携", (
            Control("pre_discharge_visit"), Control("post_discharge_visit"),
            Control("pre_discharge_liaison"), Control("care_conference"),
        ), key="coordination"),
        Group("必要準備書類等", tuple(Control(item.key) for item in REQUEST_DOCUMENTS), key="documents"),
        Group("必要準備書類等の付記", tuple(
            Control(
                f"{item.key}_note", visible_when=ValueCondition(((item.key, (True,)),)),
                empty_warning=item.empty_note_warning,
            )
            for item in REQUEST_DOCUMENTS
        ), key="document-notes"),
        Group("繰り返し利用・備考", (Control("repeat_use"), Control("notes")), key="repeat-notes"),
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


def _initialize(values: dict[str, Any], origin: dict[str, str], operator: dict[str, Any] | None) -> None:
    """送迎票の出発日・出発時刻・行き先の初期値を、値として入れる。職員は書き換えられる。"""
    values["dropoff_departure_date"] = values.get("discharge_date")
    values["dropoff_departure_time"] = values.get("discharge_time")
    values["dropoff_destination"] = values.get("destination_name")


def _is_public_car(values: Mapping[str, Any]) -> bool:
    return values.get("discharge_transport") == PUBLIC_CAR


def _validate_input(values: dict[str, Any]) -> FormErrors:
    errors = FormErrors()
    if _is_public_car(values):
        validate_departure(values, "dropoff", errors)
    return errors


def _print_extras(values: dict[str, Any]) -> dict[str, Any]:
    extras = ticket_print_values(values, "dropoff", "discharge_transport", floor_key="resident_floor")
    date = values.get("discharge_date")
    extras["discharge_date_era_name"] = format_print_date(date, "era_name")
    extras["discharge_date_era_year_number"] = format_print_date(date, "era_year_number")
    extras["discharge_date_month"] = format_print_date(date, "month")
    extras["discharge_date_day"] = format_print_date(date, "day")
    extras["discharge_date_weekday"] = format_print_date(date, "weekday_name")
    extras["discharge_time_ampm"], extras["discharge_time_display"] = format_12h_time(values.get("discharge_time"))
    # 「その他」で付記があるときは、付記だけを出す（連絡文と同じ）。
    method = values.get("discharge_transport")
    note = values.get("discharge_transport_note")
    extras["transport_method"] = "" if method == "その他" and note else method
    return extras


def _row(identifier: str, *cells: PrintNode) -> PrintNode:
    return PrintNode("row", identifier=identifier, children=cells)


def _cell(identifier: str, label: str = "", value_key: str = "") -> PrintNode:
    return PrintNode("cell", identifier=identifier, label=label, value_key=value_key)


def _document_row(key: str, name: str) -> PrintNode:
    """依頼した書類の行。欄は準備者チェック・最終チェック・書類名・付記の順で、「□」は印刷した紙にペンで付ける。"""
    return PrintNode("row", identifier=f"{key}-row", when=lambda values: bool(values.get(key)), children=(
        PrintNode("cell", identifier=f"{key}-preparer", text="□"),
        PrintNode("cell", identifier=f"{key}-final", text="□"),
        PrintNode("cell", identifier=f"{key}-name", text=name),
        _cell(f"{key}-note", value_key=f"{key}_note"),
    ))


def _blank_document_row(number: int) -> PrintNode:
    """手書き用の空の行。依頼した書類の行と合わせて DOCUMENT_ROW_COUNT 行になる分だけ出す。"""
    key = f"request_blank_{number}"

    def when(values: Mapping[str, Any]) -> bool:
        return sum(bool(values.get(item.key)) for item in REQUEST_DOCUMENTS) + number <= DOCUMENT_ROW_COUNT

    return PrintNode("row", identifier=f"{key}-row", when=when, children=tuple(
        _cell(f"{key}-{part}") for part in ("preparer", "final", "name", "note")
    ))


_CONTACT_SHEET = (
    _row("discharge-contact-title", PrintNode("heading", text="退所連絡票", identifier="discharge-contact-heading")),
    _row(
        "discharge-contact-resident",
        _cell("discharge-contact-resident-id", "利用者ID", "resident_id"),
        _cell("discharge-contact-floor", value_key="resident_floor"),
        PrintNode("cell", identifier="discharge-contact-name", children=(
            PrintNode("value", value_key="resident_name"),
            PrintNode("text", text="様"),
        )),
    ),
    _row(
        "discharge-contact-datetime",
        date_print_cell(
            "discharge-contact-date", "discharge_date", "discharge_date", "日時：",
            include_era=True, include_weekday=True,
            named_parts=("era", "year", "month", "day", "weekday"),
        ),
        PrintNode("cell", identifier="discharge-contact-time", children=(
            PrintNode("value", identifier="discharge-contact-time-meridiem", value_key="discharge_time_ampm"),
            PrintNode("value", identifier="discharge-contact-time-clock", value_key="discharge_time_display"),
            PrintNode("text", text="発"),
        )),
    ),
    _row(
        "discharge-contact-leaving",
        PrintNode("group", identifier="discharge-contact-destination", label="退所先：", children=(
            _cell("discharge-contact-destination-kind", value_key="destination_kind"),
            _cell("discharge-contact-destination-name", value_key="destination_name"),
        )),
        PrintNode("group", identifier="discharge-contact-transport", label="退所手段：", children=(
            _cell("discharge-contact-transport-method", value_key="transport_method"),
            _cell("discharge-contact-transport-note", value_key="discharge_transport_note"),
        )),
    ),
    _row(
        "discharge-contact-visits",
        _cell("discharge-contact-pre-visit", "退所前訪問：", "pre_discharge_visit"),
        _cell("discharge-contact-post-visit", "退所後訪問：", "post_discharge_visit"),
    ),
    _row(
        "discharge-contact-liaisons",
        _cell("discharge-contact-liaison", "退所前連携：", "pre_discharge_liaison"),
        _cell("discharge-contact-conference", "担当者会議：", "care_conference"),
    ),
    PrintNode("group", identifier="discharge-contact-documents", children=(
        _row(
            "discharge-contact-documents-heading",
            _cell("discharge-contact-preparer-heading", "準備者\nチェック"),
            _cell("discharge-contact-final-heading", "最終\nチェック"),
            _cell("discharge-contact-name-heading", "必要準備書類等"),
        ),
        *(_document_row(item.key, item.name) for item in REQUEST_DOCUMENTS),
        *(_blank_document_row(number) for number in range(1, DOCUMENT_ROW_COUNT + 1)),
    )),
    _row("discharge-contact-notes-row", _cell("discharge-contact-notes", "備考", "notes")),
    _row("discharge-contact-repeat-row", _cell("discharge-contact-repeat", "繰り返し利用：", "repeat_use")),
)

PRINT_STRUCTURE = (PrintNode("document", identifier="discharge-contact-document", children=(
    PrintNode("section", identifier="discharge-contact-sheet", children=(
        PrintNode("copy", identifier="discharge-contact-upper", children=_CONTACT_SHEET),
        PrintNode("copy", identifier="discharge-contact-lower", children=_CONTACT_SHEET),
    )),
    PrintNode("section", identifier="transport-sheet", when=_is_public_car, children=(
        ticket_print_group("退所", "dropoff", "discharge_transport", floor_key="resident_floor"),
    )),
)),)


FORM = FormDefinition(
    schema=SCHEMA,
    slug="discharge_contact",
    input_sections=INPUT_SECTIONS,
    wizard=True,
    wizard_review_fields=(
        "resident_id", "resident_name", "resident_floor", "discharge_date", "discharge_time",
        "destination_kind", "destination_name",
    ),
    print_sections=(),
    print_structure=PRINT_STRUCTURE,
    print_complete_structure=True,
    print_stylesheets=("css/pages/print-discharge_contact.css",),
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
        "resident_address": DischargeContactImportKey.ADDRESS,
    },
    snapshot_basic_fallbacks={"resident_address": "address"},
    carry_overrides={field.key: "none" for field in FIELDS},
    hooks=FormHooks(
        initialize=_initialize, validate_input=_validate_input, print_extras=_print_extras,
        copy_message=_copy_message,
    ),
    copy_message_title="掲示板に貼る連絡文",
    copy_message_note="保存済みの内容から作成した連絡文です。",
    copy_message_byte_limit=400,
)
