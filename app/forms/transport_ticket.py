"""公用車の送迎票。入所連絡票の迎え・送りと、退所連絡票の退所側で同じ入力欄と印刷を使う。

項目のキーは「<接頭辞>_departure_date」などで、接頭辞は呼ぶ帳票が決める（"pickup"・"dropoff"）。
帳票は、この接頭辞を持つ6項目と、記載日・記載者・利用者ID・氏名の項目を定義する。
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from app.forms.errors import FormErrors
from app.forms.input_layout import Control, FormAction
from app.forms.print_layout import PrintChoice, PrintNode, date_print_cell, time_print_cell
from app.forms.printing import format_print_date, format_print_time_parts


PUBLIC_CAR = "公用車"
WHEELCHAIR_CHOICES = ("普通", "リクライニング", "なし", "ストレッチャー")

_SUFFIXES = ("departure_date", "departure_time", "destination", "wheelchair", "companions", "notes")


def ticket_controls(
    prefix: str,
    *,
    date_suggestion: Callable[[dict[str, Any]], str | None] | None = None,
    time_suggestion: Callable[[dict[str, Any]], str | None] | None = None,
) -> tuple[Control, ...]:
    """送迎票の入力欄。行き先には、項目 resident_address の住所を取り込むボタンを置く。"""
    return (
        Control(f"{prefix}_departure_date", value_suggestion=date_suggestion),
        Control(f"{prefix}_departure_time", time_suggestion=time_suggestion),
        Control(f"{prefix}_destination", actions=(
            FormAction("台帳の住所から取り込む", copy_values=((f"{prefix}_destination", "resident_address"),)),
        )),
        Control(f"{prefix}_wheelchair"),
        Control(f"{prefix}_companions"),
        Control(f"{prefix}_notes"),
    )


def validate_departure(values: Mapping[str, Any], prefix: str, errors: FormErrors) -> None:
    """出発時刻だけがあって出発日が無ければ、出発日の誤りを足す。"""
    if values.get(f"{prefix}_departure_time") and not values.get(f"{prefix}_departure_date"):
        errors.add_error(f"{prefix}_departure_date", "出発時刻を選んだ場合は出発日も入力してください。")


def ticket_print_values(
    values: Mapping[str, Any], prefix: str, transport_key: str, *, floor_key: str,
) -> dict[str, Any]:
    """送迎票の印刷に使う値。公用車でなければ、送迎票の項目の値を空にする。"""
    result: dict[str, Any] = {
        "resident_floor_number": str(values.get(floor_key) or "")[:1],
    }
    for part in ("year", "month", "day"):
        result[f"written_on_{part}"] = format_print_date(values.get("written_on"), part)
    departure_date = values.get(f"{prefix}_departure_date")
    departure_time = values.get(f"{prefix}_departure_time")
    if values.get(transport_key) != PUBLIC_CAR:
        for suffix in _SUFFIXES:
            result[f"{prefix}_{suffix}"] = None
        departure_date = None
        departure_time = None
    for part in ("year", "month", "day"):
        result[f"{prefix}_departure_date_{part}"] = format_print_date(departure_date, part)
    hour, minute = format_print_time_parts(departure_time)
    result[f"{prefix}_departure_time_hour"] = hour
    result[f"{prefix}_departure_time_minute"] = minute
    return result


def ticket_print_group(direction: str, prefix: str, transport_key: str, *, floor_key: str) -> PrintNode:
    """送迎票1枚の印刷の構造。direction は見出しに出す「入所」か「退所」。"""
    def is_public_car(values: Mapping[str, Any]) -> bool:
        return values.get(transport_key) == PUBLIC_CAR

    def has_floor(values: Mapping[str, Any]) -> bool:
        return bool(str(values.get(floor_key) or ""))

    return PrintNode("group", identifier=f"{prefix}-ticket", label=f"送迎票（{direction}）", children=(
        PrintNode("row", identifier=f"{prefix}-ticket-date-row", children=(
            date_print_cell(
                f"{prefix}-ticket-date", "written_on", "written_on", "日付：", include_year=False,
            ),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-departure", children=(
            date_print_cell(
                f"{prefix}-ticket-departure-date", f"{prefix}_departure_date", f"{prefix}_departure_date",
                "出発日時：", shown_when=is_public_car,
            ),
            time_print_cell(
                f"{prefix}-ticket-departure-time", f"{prefix}_departure_time", f"{prefix}_departure_time",
                shown_when=is_public_car,
            ),
        )),
        PrintNode("row", identifier=f"{prefix}-ticket-resident", children=(
            PrintNode("cell", identifier=f"{prefix}-ticket-resident-name", label="利用者氏名：", value_key="resident_name"),
            PrintNode("cell", identifier=f"{prefix}-ticket-honorific", text="様"),
            PrintNode("cell", identifier=f"{prefix}-ticket-floor", children=(
                PrintNode("value", value_key="resident_floor_number"),
                PrintNode("unit", text="F", when=has_floor),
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
            date_print_cell(
                f"{prefix}-ticket-record-date", "written_on", "written_on", "日付", include_year=False,
            ),
            PrintNode("cell", identifier=f"{prefix}-ticket-recipient", label="受取者"),
            PrintNode("cell", identifier=f"{prefix}-ticket-writer", label="記入者", value_key="writer"),
        )),
    ))
