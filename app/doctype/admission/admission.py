"""入所連絡票の項目、配置、i-MEDIC からの取り込み元と適用条件。"""

from datetime import date, datetime, time, timedelta
from typing import Any, Mapping

from app.forms.definition import CopyMessageView, ExternalRecordGuidance, FormDefinition, FormHooks
from app.forms.form_schema import FieldDefinition, FormSchema, time_slots
from app.forms.errors import FormErrors
from app.forms.access_migration import (
    AccessColumn, AccessDuplicateRule, AccessExclusion, AccessJoin, AccessLookup, AccessMigration, AccessTable,
)
from app.forms.input_layout import Control, FormAction, Group, Section, ValueCondition
from app.forms.print_layout import PrintChoice, PrintNode, date_print_nodes
from app.forms.printing import display, format_print_date, format_print_time_parts, format_short_time
from app.importer import (
    AdmissionImportKey, fetch_admission_external_state, fetch_admission_import, fetch_admission_imports,
)


def _arrival_suggestion(values: dict[str, object]) -> str:
    admission_time = values.get("admission_time")
    if not admission_time:
        return "09:40"
    return (datetime.strptime(str(admission_time), "%H:%M") - timedelta(minutes=20)).strftime("%H:%M")


def _scheduled_datetime(values: dict[str, object], date_key: str, time_key: str) -> datetime | None:
    date_value = values.get(date_key)
    time_value = values.get(time_key)
    if not date_value or not time_value:
        return None
    try:
        return datetime.combine(date.fromisoformat(str(date_value)[:10]), time.fromisoformat(str(time_value)))
    except ValueError:
        return None


def _pickup_departure(values: dict[str, object]) -> datetime | None:
    scheduled = _scheduled_datetime(values, "admission_date", "admission_time")
    return scheduled - timedelta(minutes=30) if scheduled else None


def _pickup_departure_time(values: dict[str, object]) -> str | None:
    suggested = _pickup_departure(values)
    return suggested.strftime("%H:%M") if suggested else None


def _pickup_departure_date(values: dict[str, object]) -> str | None:
    suggested = _pickup_departure(values)
    return suggested.date().isoformat() if suggested else None


def _dropoff_departure_time(values: dict[str, object]) -> str | None:
    scheduled = values.get("discharge_time")
    return str(scheduled)[:5] if scheduled else None


def _dropoff_departure_date(values: dict[str, object]) -> str | None:
    scheduled = values.get("discharge_date")
    return str(scheduled)[:10] if scheduled else None


def _is_short_stay(values: dict[str, object]) -> bool:
    return values.get("admission_category") == "S"


def _has_public_car(values: dict[str, object]) -> bool:
    return any(values.get(key) == "公用車" for key in ("admission_transport", "discharge_transport"))


def _dialog_title(values: dict[str, object]) -> str:
    category = {"S": "ショートステイ", "再": "再利用", "新": "新規"}.get(str(values.get("admission_category")))
    return f"{SCHEMA.title}（{category}）" if category else SCHEMA.title


def _bbs_datetime(date_value: object, time_value: object) -> str:
    month = format_print_date(date_value, "month")
    if not month:
        return ""
    day = format_print_date(date_value, "day")
    weekday = format_print_date(date_value, "weekday")
    date_part = f"{month}月{day}日{weekday}"
    time_part = format_short_time(time_value)
    return f"{date_part} {time_part}" if time_part else date_part


def _bbs_transport_text(values: Mapping[str, Any], method_key: str, note_key: str) -> str:
    method = str(values.get(method_key) or "").strip()
    note = str(values.get(note_key) or "").strip()
    if method == "その他":
        return note or "その他"
    if method and note:
        return f"{method}({note})"
    return method


def build_bbs_message(values: dict[str, Any]) -> str:
    """保存済みの入所連絡票の値から、旧カレンダーと同じ形の掲示板連絡文を作る。"""
    category = str(values.get("admission_category") or "")
    is_ss = category == "S"
    admission_type = {"S": "SS", "再": "再利用", "新": "新規入所"}.get(category, category)
    resident_id = values.get("resident_id")
    room = str(values.get("room_name") or "").strip()
    admission_dt = _bbs_datetime(values.get("admission_date"), values.get("admission_time"))
    arrival = format_short_time(values.get("arrival_time"))

    lines = [
        f"[入所連絡] {admission_type}",
        f"[I D] {resident_id if resident_id is not None else ''}",
        f"[氏名] {values.get('resident_name') or ''}",
        f"[居室] {room}" if is_ss else f"[居室] {room or '未定'}",
    ]
    if is_ss:
        lines.append(f"[入所] {admission_dt}（到着:{arrival}）")
        lines.append(f"[退所] {_bbs_datetime(values.get('discharge_date'), values.get('discharge_time'))}")
        in_transport = _bbs_transport_text(values, "admission_transport", "admission_transport_note")
        out_transport = _bbs_transport_text(values, "discharge_transport", "discharge_transport_note")
        if in_transport == out_transport:
            lines.append(f"[送迎] {in_transport}（入退所時）")
        else:
            lines.append(f"[送迎] {in_transport}（入所時）, {out_transport}（退所時）")
        lines.append(f"[現状況] {values.get('before_status') or ''}")
        checked_additions = [
            SCHEMA.all_fields[key].label for key in HEAVY_CARE_FIELDS if values.get(key) is True
        ]
        if checked_additions:
            lines.append("[重度療養管理加算] あり")
            lines.append(f"[加算根拠] {' '.join(checked_additions)}")
    else:
        antigen = format_short_time(values.get("antigen_test_time"))
        detail = f"(抗原検査:{antigen})" if antigen else f"(到着:{arrival})"
        lines.append(f"[入所] {admission_dt}{detail}")
        lines.append(f"[送迎] {_bbs_transport_text(values, 'admission_transport', 'admission_transport_note')}")
        lines.append(f"[持参薬]{values.get('medication') or ''}")
        lines.append(f"[現状況] {values.get('before_status') or ''}")

    lines.append(f"[備考] {values.get('notes') or ''}")
    message = "\n".join(lines)
    cancel_reason = str(values.get("cancel_reason") or "").strip()
    if cancel_reason:
        return f"下記予定はキャンセルとなります（{cancel_reason}）\n\n{message}"
    return message


def _date_print_node(
    identifier: str,
    prefix: str,
    source_key: str,
    label: str,
    *,
    include_year: bool = True,
    include_weekday: bool = False,
    transport_key: str = "",
) -> PrintNode:
    def has_value(values: Mapping[str, Any]) -> bool:
        return bool(values.get(source_key)) and (
            not transport_key or values.get(transport_key) == "公用車"
        )

    children = list(date_print_nodes(
        prefix, label, include_year=include_year, when=has_value,
    ))
    if include_weekday:
        children.append(PrintNode("value", value_key=f"{prefix}_weekday", when=has_value))
    return PrintNode("cell", identifier=identifier, children=tuple(children))


def _time_print_node(
    identifier: str,
    prefix: str,
    source_key: str,
    label: str = "",
    transport_key: str = "",
    *,
    wrap_parens: bool = False,
) -> PrintNode:
    def has_value(values: Mapping[str, Any]) -> bool:
        return bool(values.get(source_key)) and (
            not transport_key or values.get(transport_key) == "公用車"
        )

    children = []
    if wrap_parens:
        children.append(PrintNode("text", text="("))
    if label:
        children.append(PrintNode("text", text=label))
    children.extend((
        PrintNode("value", value_key=f"{prefix}_hour", when=has_value),
        PrintNode("unit", text="時", when=has_value),
        PrintNode("value", value_key=f"{prefix}_minute", when=has_value),
        PrintNode("unit", text="分", when=has_value),
    ))
    if wrap_parens:
        children.append(PrintNode("text", text="）"))
    return PrintNode("cell", identifier=identifier, children=tuple(children))


TRANSPORT_CHOICES = ("公用車", "家族", "タクシー", "その他")
WHEELCHAIR_CHOICES = ("普通", "リクライニング", "なし", "ストレッチャー")
def _prepare_input(values: dict[str, object]) -> dict[str, object]:
    for method_key, date_key, time_key in (
        ("admission_transport", "pickup_departure_date", "pickup_departure_time"),
        ("discharge_transport", "dropoff_departure_date", "dropoff_departure_time"),
    ):
        if values.get(method_key) == "公用車" and not values.get(time_key):
            values[date_key] = None
    return values


def _prepare_values(values: dict[str, object]) -> dict[str, object]:
    for method_key, note_key in (
        ("admission_transport", "admission_transport_note"),
        ("discharge_transport", "discharge_transport_note"),
    ):
        method = values.get(method_key)
        if method and method not in TRANSPORT_CHOICES:
            values[method_key] = "その他"
            values[note_key] = values.get(note_key) or method
    return _prepare_input(values)


def _prepare_external_input(
    values: dict[str, Any], external_state: dict[str, Any],
) -> dict[str, Any]:
    if not external_state.get("cancelled"):
        values["cancel_reason"] = None
    return values


def _copy_message_view(
    values: dict[str, Any], external_state: dict[str, Any], has_saved_record: bool,
) -> CopyMessageView:
    is_cancelled = bool(external_state.get("cancelled"))
    copy_values = dict(values)
    if not is_cancelled:
        copy_values["cancel_reason"] = None
    if is_cancelled and not str(copy_values.get("cancel_reason") or "").strip():
        return CopyMessageView(notice="キャンセル理由を入力して保存すると、連絡文をクリップボードにコピーできます。")
    if not has_saved_record:
        return CopyMessageView()
    return CopyMessageView(message=build_bbs_message(copy_values))


HEAVY_CARE_FIELDS = (
    "sputum_suction",
    "ventilator",
    "central_venous_injection",
    "artificial_dialysis",
    "constant_monitoring",
    "stoma_care",
    "gastrostomy",
    "bedsore_treatment",
    "tracheotomy",
)


def _inactive_fields(values: dict[str, object]) -> set[str]:
    care_level_rank = values.get("care_level_rank")
    eligible = (
        _is_short_stay(values)
        and values.get("care_level_in_effect") is True
        and isinstance(care_level_rank, int)
        and care_level_rank >= 4
    )
    return set() if eligible else set(HEAVY_CARE_FIELDS)


def _validate_input(values: dict[str, object]) -> FormErrors:
    inactive_fields = _inactive_fields(values)
    errors = FormErrors()
    for key in HEAVY_CARE_FIELDS:
        if values.get(key) and key in inactive_fields:
            errors.add_error(key, "SSで入所日に有効な要介護4以上の認定がある場合だけ入力できます。")
    for date_key, time_key in (
        ("pickup_departure_date", "pickup_departure_time"),
        ("dropoff_departure_date", "dropoff_departure_time"),
    ):
        if values.get(time_key) and not values.get(date_key):
            errors.add_error(date_key, "出発時刻を選んだ場合は出発日も入力してください。")
    return errors


FIELDS = (
    FieldDefinition("resident_id", "利用者ID", "calculated"),
    FieldDefinition("resident_name", "氏名", "calculated"),
    FieldDefinition("admission_category", "区分", "calculated"),
    FieldDefinition("admission_date", "入所日", "calculated"),
    FieldDefinition("admission_time", "入所時刻", "calculated"),
    FieldDefinition("discharge_date", "退所日", "calculated"),
    FieldDefinition("discharge_time", "退所時刻", "calculated"),
    FieldDefinition("room_name", "居室", "calculated"),
    FieldDefinition("care_level", "要介護度", "calculated"),
    FieldDefinition("care_level_rank", "要介護度の段階", "calculated", input_visible=False),
    FieldDefinition("care_level_in_effect", "入所日に有効な認定", "calculated", input_visible=False),
    FieldDefinition("before_status", "入所前の状態", "calculated"),
    FieldDefinition("before_facility", "入所前の病院・施設名", "calculated"),
    FieldDefinition("resident_address", "住所", "calculated", input_visible=False),
    FieldDefinition("admission_transport", "入所時の送迎方法", "choice", TRANSPORT_CHOICES),
    FieldDefinition("admission_transport_note", "入所時の付記", maxlen=255),
    FieldDefinition("discharge_transport", "退所時の送迎方法", "choice", TRANSPORT_CHOICES),
    FieldDefinition("discharge_transport_note", "退所時の付記", maxlen=255),
    FieldDefinition("arrival_time", "到着時刻", "time"),
    FieldDefinition("antigen_test_time", "抗原検査の時刻", "time",
                    time_slots=time_slots("08:00", "17:30", 10), time_toggle_label="抗原検査"),
    FieldDefinition("pickup_departure_date", "迎えの出発日", "date"),
    FieldDefinition("pickup_departure_time", "迎えの出発時刻", "time"),
    FieldDefinition("pickup_destination", "迎え先", maxlen=255),
    FieldDefinition("pickup_wheelchair", "迎えの車椅子", "choice", WHEELCHAIR_CHOICES),
    FieldDefinition("pickup_companions", "迎えの同乗者", maxlen=255),
    FieldDefinition("pickup_notes", "迎えの備考", "textarea", maxlen=255, rows=1),
    FieldDefinition("dropoff_departure_date", "送りの出発日", "date"),
    FieldDefinition("dropoff_departure_time", "送りの出発時刻", "time"),
    FieldDefinition("dropoff_destination", "送り先", maxlen=255),
    FieldDefinition("dropoff_wheelchair", "送りの車椅子", "choice", WHEELCHAIR_CHOICES),
    FieldDefinition("dropoff_companions", "送りの同乗者", maxlen=255),
    FieldDefinition("dropoff_notes", "送りの備考", "textarea", maxlen=255, rows=1),
    FieldDefinition("medication", "持参薬", "textarea", maxlen=255, rows=1),
    FieldDefinition("notes", "備考", "textarea", rows=1),
    FieldDefinition("cancel_reason", "キャンセル理由", "textarea", maxlen=255, rows=1),
    FieldDefinition("sputum_suction", "常時喀痰吸引", "check"),
    FieldDefinition("ventilator", "人工呼吸器", "check"),
    FieldDefinition("central_venous_injection", "中心静脈注射", "check"),
    FieldDefinition("artificial_dialysis", "人工腎臓", "check"),
    FieldDefinition("constant_monitoring", "常時モニター", "check"),
    FieldDefinition("stoma_care", "ストーマ処置", "check"),
    FieldDefinition("gastrostomy", "胃ろう等", "check"),
    FieldDefinition("bedsore_treatment", "褥そう治療", "check"),
    FieldDefinition("tracheotomy", "気管切開", "check"),
    FieldDefinition("written_on", "記載日", "date"),
    FieldDefinition("writer", "記載者", maxlen=255),
)

SCHEMA = FormSchema("admission", "入所連絡票", "2026-12-01", FIELDS)


def _has_admission_category(values: Mapping[str, Any]) -> bool:
    return values.get("admission_category") in ("S", "再", "新")


def _has_room_name(values: Mapping[str, Any]) -> bool:
    return bool(str(values.get("room_name") or ""))


def _print_extras(values: dict[str, object]) -> dict[str, Any]:
    room_name = str(values.get("room_name") or "")
    category = {"S": "ショートステイ", "再": "再利用", "新": "新規"}.get(
        str(values.get("admission_category")), "",
    )
    extras: dict[str, Any] = {
        "resident_floor_number": room_name[:1] if room_name else "",
        "admission_category_label": category,
        "admission_date_weekday": format_print_date(values.get("admission_date"), "weekday_name"),
        "discharge_date_weekday": format_print_date(values.get("discharge_date"), "weekday_name"),
    }
    for key in HEAVY_CARE_FIELDS:
        extras[f"{key}_display"] = display(SCHEMA.all_fields[key], values.get(key))
    for source_key, prefix in (
        ("admission_date", "admission_date"),
        ("discharge_date", "discharge_date"),
        ("written_on", "written_on"),
    ):
        for part in ("year", "month", "day"):
            extras[f"{prefix}_{part}"] = format_print_date(values.get(source_key), part)
    for source_key, prefix in (
        ("admission_time", "admission_time"),
        ("arrival_time", "arrival_time"),
        ("discharge_time", "discharge_time"),
    ):
        hour, minute = format_print_time_parts(values.get(source_key))
        extras[f"{prefix}_hour"] = hour
        extras[f"{prefix}_minute"] = minute
    for transport_key, prefix in (
        ("admission_transport", "pickup"),
        ("discharge_transport", "dropoff"),
    ):
        departure_date = values.get(f"{prefix}_departure_date")
        departure_time = values.get(f"{prefix}_departure_time")
        if values.get(transport_key) != "公用車":
            for suffix in ("departure_date", "departure_time", "destination", "wheelchair", "companions", "notes"):
                extras[f"{prefix}_{suffix}"] = None
            departure_date = None
            departure_time = None
        for part in ("year", "month", "day"):
            extras[f"{prefix}_departure_date_{part}"] = format_print_date(departure_date, part)
        hour, minute = format_print_time_parts(departure_time)
        extras[f"{prefix}_departure_time_hour"] = hour
        extras[f"{prefix}_departure_time_minute"] = minute
    return extras


def _transport_ticket(direction: str, prefix: str) -> PrintNode:
    transport_key = "admission_transport" if prefix == "pickup" else "discharge_transport"
    return PrintNode("group", identifier=f"{prefix}-ticket", label=f"送迎票（{direction}）", children=(
        PrintNode("row", identifier=f"{prefix}-ticket-date-row", children=(
            _date_print_node(
                f"{prefix}-ticket-date", "written_on", "written_on", "日付：", include_year=False,
            ),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-departure", children=(
            _date_print_node(
                f"{prefix}-ticket-departure-date", f"{prefix}_departure_date", f"{prefix}_departure_date",
                "出発日時：", transport_key=transport_key,
            ),
            _time_print_node(
                f"{prefix}-ticket-departure-time", f"{prefix}_departure_time", f"{prefix}_departure_time",
                transport_key=transport_key,
            ),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-resident", children=(
            PrintNode("cell", identifier=f"{prefix}-ticket-resident-name", label="利用者氏名：", value_key="resident_name"),
            PrintNode("cell", identifier=f"{prefix}-ticket-honorific", text="様"),
            PrintNode("cell", identifier=f"{prefix}-ticket-floor", children=(
                PrintNode("value", value_key="resident_floor_number"),
                PrintNode("unit", text="F", when=_has_room_name),
            )),
            PrintNode("cell", identifier=f"{prefix}-ticket-resident-id", label="ID：", value_key="resident_id"),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-wheelchair-row", children=(
            PrintNode("cell", identifier=f"{prefix}-ticket-wheelchair", label="車椅子：", value_key=f"{prefix}_wheelchair", choices=(
                PrintChoice("普通", "普通"),
                PrintChoice("リクライニング", "リクライニング"),
                PrintChoice("ストレッチャー", "ストレッチャー"),
                PrintChoice("なし", "なし"),
            )),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-destination-row", children=(
            PrintNode("cell", identifier=f"{prefix}-ticket-destination", label="行き先：", value_key=f"{prefix}_destination"),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-companions-row", children=(
            PrintNode("cell", identifier=f"{prefix}-ticket-companions", label="同乗者：", value_key=f"{prefix}_companions"),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-driver-row", children=(
            PrintNode("cell", identifier=f"{prefix}-ticket-driver", label="運転者："),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-notes-row", children=(
            PrintNode("cell", identifier=f"{prefix}-ticket-notes", label="備考：", value_key=f"{prefix}_notes"),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-record", children=(
            _date_print_node(
                f"{prefix}-ticket-record-date", "written_on", "written_on", "日付", include_year=False,
            ),
            PrintNode("cell", identifier=f"{prefix}-ticket-recipient", label="受取者"),
            PrintNode("cell", identifier=f"{prefix}-ticket-writer", label="記入者", value_key="writer"),
        )),
    ))


PRINT_STRUCTURE = (PrintNode("document", identifier="admission-document", children=(
    PrintNode("section", identifier="admission-sheet", children=(
        PrintNode("row", identifier="admission-header", children=(
            PrintNode("cell", identifier="admission-floor", children=(
                PrintNode("value", value_key="resident_floor_number"),
                PrintNode("unit", text="F", when=_has_room_name),
            )),
            PrintNode("cell", identifier="admission-heading", children=(
                PrintNode("text", text="入所連絡票"),
                PrintNode("text", text="（", when=_has_admission_category),
                PrintNode("value", value_key="admission_category_label", when=_has_admission_category),
                PrintNode("text", text="）", when=_has_admission_category),
            )),
        )),
        PrintNode("row", identifier="admission-identity", children=(
            PrintNode("cell", identifier="resident-id", label="ID:", value_key="resident_id"),
            PrintNode("cell", identifier="resident-room", label="居室：", value_key="room_name"),
            PrintNode("cell", identifier="resident-name", children=(
                PrintNode("value", identifier="resident-name-value", value_key="resident_name"),
                PrintNode("text", identifier="resident-name-honorific", text="様"),
            )),
        )),
        PrintNode("row", identifier="admission-consent-row", children=(
            PrintNode("cell", identifier="admission-consent", children=(
                PrintNode("text", text="□"),
                PrintNode("text", text="入所時、【急変時に関する説明と同意書】の再説明を要する"),
            )),
        )),
        PrintNode("group", identifier="admission-schedule", children=(
            PrintNode("row", identifier="admission-datetime", children=(
                _date_print_node(
                    "admission-date", "admission_date", "admission_date", "入所日時：", include_weekday=True,
                ),
                _time_print_node("admission-time", "admission_time", "admission_time"),
                _time_print_node(
                    "arrival-time", "arrival_time", "arrival_time", "到着時刻：", wrap_parens=True,
                ),
                PrintNode("cell", identifier="admission-transport", value_key="admission_transport"),
            )),
            PrintNode("row", identifier="discharge-datetime", children=(
                _date_print_node(
                    "discharge-date", "discharge_date", "discharge_date", "退所日時：", include_weekday=True,
                ),
                _time_print_node("discharge-time", "discharge_time", "discharge_time"),
                PrintNode("cell", identifier="discharge-transport", value_key="discharge_transport"),
            )),
        )),
        PrintNode("row", identifier="admission-medication-row", children=(
            PrintNode("cell", identifier="admission-medication", label="持参薬：", value_key="medication"),
        )),
        PrintNode("row", identifier="admission-notes-row", children=(
            PrintNode("cell", identifier="admission-notes", label="備考：", value_key="notes"),
        )),
        PrintNode("group", identifier="heavy-care-addition", label="加算：", children=(
            PrintNode("row", identifier="heavy-care-row", children=(
                PrintNode("text", text="重度療養管理加算"),
                *(
                    PrintNode(
                        "cell",
                        identifier=key,
                        label=SCHEMA.all_fields[key].label,
                        value_key=f"{key}_display",
                        when=lambda v, k=key: v.get(k) is not None,
                        state=lambda v, k=key: "unchecked" if v.get(k) is False else "",
                    )
                    for key in HEAVY_CARE_FIELDS
                ),
            )),
        )),
        PrintNode("row", identifier="pre-admission-status-row", children=(
            PrintNode("cell", identifier="pre-admission-status", label="現状況：", value_key="before_status"),
        )),
        PrintNode("row", identifier="pre-admission-facility-row", children=(
            PrintNode("cell", identifier="pre-admission-facility", label="病院施設名：", value_key="before_facility"),
        )),
    )),
    PrintNode("section", identifier="transport-sheet", when=_has_public_car, children=(
        _transport_ticket("入所", "pickup"),
        _transport_ticket("退所", "dropoff"),
    )),
)),)

INPUT_SECTIONS = (
    Section("", (
        Group("", (
            Control("resident_id"), Control("resident_name"), Control("admission_category"),
        ), header=True, context_fields=("admission_date",)),
        Group("予定", (
            Control("admission_date"), Control("admission_time"),
            Control("discharge_date", visible_when=ValueCondition((("admission_category", ("S",)),))),
            Control("discharge_time", visible_when=ValueCondition((("admission_category", ("S",)),))),
            Control("room_name"), Control("care_level"),
        ), key="schedule"),
        Group("入所前", (Control("before_status"), Control("before_facility")), key="before-admission"),
        Group("送迎", (
            Control("admission_transport", compact_choice=True), Control("admission_transport_note"),
            Control("discharge_transport", compact_choice=True), Control("discharge_transport_note"),
            Control("arrival_time", time_suggestion=_arrival_suggestion),
            Control("antigen_test_time", time_suggestion=lambda _: "10:00"),
        ), key="transport", context_fields=("admission_time", "discharge_date", "discharge_time")),
        Group("迎え", (
            Control("pickup_departure_date", value_suggestion=_pickup_departure_date),
            Control("pickup_departure_time", time_suggestion=_pickup_departure_time),
            Control("pickup_destination", actions=(
                FormAction("台帳の住所から取り込む", copy_values=(("pickup_destination", "resident_address"),)),
            )),
            Control("pickup_wheelchair"), Control("pickup_companions"), Control("pickup_notes"),
        ), visible_when=ValueCondition((("admission_transport", ("公用車",)),)), key="pickup",
           context_fields=("admission_time", "before_status", "before_facility")),
        Group("送り", (
            Control("dropoff_departure_date", value_suggestion=_dropoff_departure_date),
            Control("dropoff_departure_time", time_suggestion=_dropoff_departure_time),
            Control("dropoff_destination", actions=(
                FormAction("台帳の住所から取り込む", copy_values=(("dropoff_destination", "resident_address"),)),
            )),
            Control("dropoff_wheelchair"), Control("dropoff_companions"), Control("dropoff_notes"),
        ), visible_when=ValueCondition((("discharge_transport", ("公用車",)),)), actions=(
            FormAction(
                "この内容を送りに複写",
                copy_fields=(
                    ("dropoff_destination", "pickup_destination"),
                    ("dropoff_wheelchair", "pickup_wheelchair"),
                    ("dropoff_companions", "pickup_companions"),
                    ("dropoff_notes", "pickup_notes"),
                ),
                visible_when=ValueCondition((
                    ("admission_transport", ("公用車",)),
                    ("discharge_transport", ("公用車",)),
                )),
            ),
        ), key="dropoff",
           context_fields=("discharge_date", "discharge_time")),
        Group("持参薬", (Control("medication"),), key="medication"),
        Group("備考", (Control("notes"),), key="notes"),
        Group("重度療養管理加算", tuple(Control(key) for key in HEAVY_CARE_FIELDS),
              visible_when=ValueCondition((("admission_category", ("S",)),)), key="heavy-care",
              context_fields=("care_level",)),
        Group("記載", (Control("written_on"), Control("writer")), key="written"),
        Group("キャンセル理由", (Control("cancel_reason"),),
              visible_when=ValueCondition((("_is_cancelled", (True,)),)), key="cancellation"),
    )),
)

ACCESS_MIGRATION = AccessMigration(
    primary_table="入所",
    patient_number_column="利用者ID",
    access_id_column="ID",
    access_id_type="integer",
    tables=(
        AccessTable(
            name="入所",
            schema_columns=(
                "ID", "last_update", "利用者ID", "入所日時", "待機", "キャンセル", "キャンセル理由",
                "到着時刻", "抗原検査", "入所時送迎", "退所時送迎", "持参薬", "備考",
                "加算_常時喀痰吸引", "加算_人工呼吸器", "加算_中心静脈注射", "加算_人工腎臓",
                "加算_常時モニター", "加算_ストーマ処置", "加算_胃ろう等", "加算_褥そう治療",
                "加算_気管切開",
            ),
            select_columns=(
                "ID", "last_update", "利用者ID", "入所日時", "待機", "キャンセル", "キャンセル理由",
                "到着時刻", "抗原検査", "入所時送迎", "退所時送迎", "持参薬", "備考",
                "加算_常時喀痰吸引", "加算_人工呼吸器", "加算_中心静脈注射", "加算_人工腎臓",
                "加算_常時モニター", "加算_ストーマ処置", "加算_胃ろう等", "加算_褥そう治療",
                "加算_気管切開",
            ),
        ),
        AccessTable(
            name="送迎",
            schema_columns=(
                "ID", "入所ID", "last_update", "出発日時_迎", "出発日時_送", "車椅子_迎", "車椅子_送",
                "行き先_迎", "行き先_送", "同乗者_迎", "同乗者_送", "備考_迎", "備考_送",
            ),
            select_columns=(
                "ID", "入所ID", "last_update", "出発日時_迎", "出発日時_送", "車椅子_迎", "車椅子_送",
                "行き先_迎", "行き先_送", "同乗者_迎", "同乗者_送", "備考_迎", "備考_送",
            ),
        ),
    ),
    columns=(
        AccessColumn("入所日時", "admission_date", converter="datetime_date", required=True),
        AccessColumn("入所日時", "admission_time", converter="datetime_time"),
        AccessColumn(
            "入所時送迎", "admission_transport", converter="choice", unknown_choice="other",
            unknown_field="admission_transport_note", max_length=255,
        ),
        AccessColumn(
            "退所時送迎", "discharge_transport", converter="choice", unknown_choice="other",
            unknown_field="discharge_transport_note", max_length=255,
        ),
        AccessColumn(
            "到着時刻", "arrival_time", converter="time_text", invalid_time_label="到着時刻",
        ),
        AccessColumn(
            "抗原検査", "antigen_test_time", converter="time_text", invalid_time_label="抗原検査",
        ),
        AccessColumn("持参薬", "medication"),
        AccessColumn("備考", "notes"),
        AccessColumn("キャンセル理由", "cancel_reason"),
        AccessColumn("加算_常時喀痰吸引", "sputum_suction", converter="boolean"),
        AccessColumn("加算_人工呼吸器", "ventilator", converter="boolean"),
        AccessColumn("加算_中心静脈注射", "central_venous_injection", converter="boolean"),
        AccessColumn("加算_人工腎臓", "artificial_dialysis", converter="boolean"),
        AccessColumn("加算_常時モニター", "constant_monitoring", converter="boolean"),
        AccessColumn("加算_ストーマ処置", "stoma_care", converter="boolean"),
        AccessColumn("加算_胃ろう等", "gastrostomy", converter="boolean"),
        AccessColumn("加算_褥そう治療", "bedsore_treatment", converter="boolean"),
        AccessColumn("加算_気管切開", "tracheotomy", converter="boolean"),
        AccessColumn("last_update", "written_on", converter="date"),
        AccessColumn(
            "出発日時_迎", "pickup_departure_date", table="送迎", converter="datetime_date",
        ),
        AccessColumn(
            "出発日時_迎", "pickup_departure_time", table="送迎", converter="datetime_time",
        ),
        AccessColumn(
            "車椅子_迎", "pickup_wheelchair", table="送迎", converter="choice", unknown_choice="clear",
        ),
        AccessColumn("行き先_迎", "pickup_destination", table="送迎"),
        AccessColumn("同乗者_迎", "pickup_companions", table="送迎"),
        AccessColumn("備考_迎", "pickup_notes", table="送迎"),
        AccessColumn(
            "出発日時_送", "dropoff_departure_date", table="送迎", converter="datetime_date",
        ),
        AccessColumn(
            "出発日時_送", "dropoff_departure_time", table="送迎", converter="datetime_time",
        ),
        AccessColumn(
            "車椅子_送", "dropoff_wheelchair", table="送迎", converter="choice", unknown_choice="clear",
        ),
        AccessColumn("行き先_送", "dropoff_destination", table="送迎"),
        AccessColumn("同乗者_送", "dropoff_companions", table="送迎"),
        AccessColumn("備考_送", "dropoff_notes", table="送迎"),
    ),
    exclusions=(AccessExclusion("待機", True, "待機（対象外）"),),
    joins=(AccessJoin("送迎", "ID", "入所ID", "last_update"),),
    duplicate_rule=AccessDuplicateRule(
        fields=("ptid", "admission_date"),
        order_by=("updated_at", "access_id"),
        mode="keep_latest",
        phase="mapped",
    ),
    lookup=AccessLookup(
        kind="admission_history", date_field="admission_date", cancelled_column="キャンセル",
    ),
    created_at_column="last_update",
    updated_at_column="last_update",
    source_label="Access 入所記録",
)


FORM = FormDefinition(
    schema=SCHEMA,
    slug="admission",
    input_sections=INPUT_SECTIONS,
    wizard=True,
    wizard_review_fields=(
        "resident_id", "resident_name", "admission_category", "admission_date", "admission_time",
        "discharge_date", "discharge_time", "room_name", "care_level", "before_status",
        "before_facility",
    ),
    print_sections=(),
    print_structure=PRINT_STRUCTURE,
    print_stylesheets=("css/pages/print-admission.css",),
    source_keys={
        "resident_id": AdmissionImportKey.RESIDENT_ID,
        "resident_name": AdmissionImportKey.RESIDENT_NAME,
        "admission_category": AdmissionImportKey.CATEGORY,
        "admission_date": AdmissionImportKey.ADMISSION_DATE,
        "admission_time": AdmissionImportKey.ADMISSION_TIME,
        "discharge_date": AdmissionImportKey.DISCHARGE_DATE,
        "discharge_time": AdmissionImportKey.DISCHARGE_TIME,
        "room_name": AdmissionImportKey.ROOM,
        "care_level": AdmissionImportKey.CARE_LEVEL,
        "care_level_rank": AdmissionImportKey.CARE_LEVEL_RANK,
        "care_level_in_effect": AdmissionImportKey.CARE_LEVEL_IN_EFFECT,
        "before_status": AdmissionImportKey.BEFORE_STATUS,
        "before_facility": AdmissionImportKey.BEFORE_FACILITY,
        "resident_address": AdmissionImportKey.ADDRESS,
    },
    snapshot_basic_fallbacks={
        "care_level_in_effect": "care_level_in_effect",
        "resident_address": "address",
    },
    carry_overrides={field.key: "none" for field in FIELDS},
    copy_message_title="掲示板に貼る連絡文",
    copy_message_note="保存済みの内容から作成した連絡文です。",
    copy_message_byte_limit=400,
    hooks=FormHooks(
        validate_input=_validate_input,
        prepare_input=_prepare_input,
        prepare_external_input=_prepare_external_input,
        prepare_values=_prepare_values,
        inactive_fields=_inactive_fields,
        dialog_title=_dialog_title,
        print_extras=_print_extras,
        copy_message_view=_copy_message_view,
    ),
    show_resident_basic=False,
    fetch_external_import=fetch_admission_import,
    fetch_external_imports=fetch_admission_imports,
    fetch_external_state=fetch_admission_external_state,
    access_migration=ACCESS_MIGRATION,
    external_record_guidance=(
        ExternalRecordGuidance(
            "application-cancellation",
            "申込キャンセル",
            "i-MEDIC の「入所サービス実績管理 > 入退所」で予定を取り消してください。取り消すとカレンダーのこの予定が「取消」になり、開いてキャンセル理由を書くとキャンセルの連絡文をクリップボードにコピーできます。",
        ),
        ExternalRecordGuidance(
            "deletion",
            "削除",
            "i-MEDIC の「入所サービス実績管理 > 入退所」で削除の操作をしてください。",
        ),
    ),
)
