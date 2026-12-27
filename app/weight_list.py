"""体重推移表の一覧の行を作る（docs/summary_field_mapping.md 15章）。

値の読み取りは app/importer.py（fetch_body_measurements）が行う。ここは計算と表示用の値だけを作る。
計算は旧 Excel（legacy/excel/体重推移アプリ/weight_monthly_app_v4.html）に合わせる:
  - 体重・前回との差は小数第1位まで（四捨五入）。差の計算は、丸めた体重どうしで行う。
  - 増加には「+」を付ける。
  - BMI は小数第2位まで。体重と身長が両方あるときだけ出す。
  - 差が +1kg 以上を rise、-1kg 以下を fall とする（色の区別は CSS と data 属性で行う）。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

ONE_PLACE = Decimal("0.1")
TWO_PLACES = Decimal("0.01")
RISE_KG = Decimal("1")
FALL_KG = Decimal("-1")


def _round(value: Decimal, unit: Decimal) -> Decimal:
    return value.quantize(unit, rounding=ROUND_HALF_UP)


def _change(diff: Decimal | None) -> str:
    if diff is None:
        return ""
    if diff >= RISE_KG:
        return "rise"
    if diff <= FALL_KG:
        return "fall"
    return ""


def _diff_text(diff: Decimal | None) -> str:
    if diff is None:
        return ""
    return f"+{diff}" if diff > 0 else str(diff)


def build_rows(people: Sequence[Mapping[str, Any]], measurements: Mapping[int, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """在所中の人を、受け取った順（病棟・居室・ベッドの順）に1人1行で返す。

    measurements は fetch_body_measurements の結果。測定が無い人も行は出し、測定の欄は空にする。
    """
    rows: list[dict[str, Any]] = []
    for person in people:
        if not person["in_residence"]:
            continue
        measured = measurements.get(person["ptid"], {})
        weight = measured.get("weight")
        previous = measured.get("previous_weight")
        height = measured.get("height")

        weight_1 = _round(weight, ONE_PLACE) if weight is not None else None
        previous_1 = _round(previous, ONE_PLACE) if previous is not None else None
        diff = weight_1 - previous_1 if weight_1 is not None and previous_1 is not None else None
        bmi = None
        if weight_1 is not None and height:
            bmi = _round(weight_1 / ((height / Decimal(100)) ** 2), TWO_PLACES)

        room = person.get("room") or ""
        bed = person.get("bed") or ""
        rows.append({
            "ptid": person["ptid"],
            "resident_number": person.get("resident_number") or "",
            "name": person.get("name") or "",
            "kana": person.get("kana") or "",
            "ward": person.get("ward_name") or "",
            "room_bed": f"{room}-{bed}" if bed else room,
            "sex": person.get("sex") or "",
            "weight": str(weight_1) if weight_1 is not None else "",
            "weight_date": measured.get("weight_date") or "",
            "diff": _diff_text(diff),
            "change": _change(diff),
            "bmi": str(bmi) if bmi is not None else "",
        })
    return rows
