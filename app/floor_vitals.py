"""フロアごとの検温表・血圧測定表の印刷ロジック。"""
from __future__ import annotations

import datetime as dt
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from app import calendars, config, nursing_care_schedule


@dataclass(frozen=True)
class VitalFormat:
    """測定用の表の形式定義。"""

    key: str
    title: str
    measures: tuple[str, ...]
    has_weekdays: bool
    has_spo2_option: bool
    count_without_spo2: int
    count_with_spo2: int


VITAL_FORMATS: dict[str, VitalFormat] = {
    "bath": VitalFormat(
        key="bath",
        title="検温表（入浴用）",
        measures=("体温",),
        has_weekdays=True,
        has_spo2_option=False,
        count_without_spo2=7,
        count_with_spo2=7,
    ),
    "daily": VitalFormat(
        key="daily",
        title="検温表（毎日）",
        measures=("体温",),
        has_weekdays=False,
        has_spo2_option=True,
        count_without_spo2=7,
        count_with_spo2=7,
    ),
    "bp": VitalFormat(
        key="bp",
        title="血圧測定表",
        measures=("血圧", "脈拍"),
        has_weekdays=True,
        has_spo2_option=True,
        count_without_spo2=7,
        count_with_spo2=5,
    ),
    "vital": VitalFormat(
        key="vital",
        title="バイタル測定表",
        measures=("体温", "脈拍", "血圧", "SpO2"),
        has_weekdays=False,
        has_spo2_option=False,
        count_without_spo2=1,
        count_with_spo2=1,
    ),
}

WEEKDAY_LABELS: dict[int, str] = {
    1: "月",
    2: "火",
    3: "水",
    4: "木",
    5: "金",
    6: "土",
    7: "日",
}


def list_wards() -> tuple[str, ...]:
    """DAILY_LOG_FLOORS の各フロアに含まれる病棟名を順に展開して返す。"""
    return tuple(ward for wards in config.daily_log_floors().values() for ward in wards)


def default_start_date() -> dt.date:
    """開始日の初期値（翌日）を返す。"""
    return calendars.japan_today() + dt.timedelta(days=1)


def compute_dates(
    format_key: str,
    start_date: dt.date,
    weekdays: Collection[int],
    include_spo2: bool,
) -> list[dt.date]:
    """形式・開始日・選択曜日・SpO2有無に応じた印刷対象の日付一覧を返す。"""
    fmt = VITAL_FORMATS.get(format_key)
    if fmt is None:
        raise ValueError(f"未定義の形式です: {format_key}")
    count = fmt.count_with_spo2 if (fmt.has_spo2_option and include_spo2) else fmt.count_without_spo2
    if not fmt.has_weekdays:
        return [start_date + dt.timedelta(days=i) for i in range(count)]

    selected = {int(w) for w in weekdays if 1 <= int(w) <= 7}
    if not selected:
        raise ValueError("曜日を1つ以上選んでください。")

    dates: list[dt.date] = []
    current = start_date
    while len(dates) < count:
        if current.isoweekday() in selected:
            dates.append(current)
        current += dt.timedelta(days=1)
    return dates


def build_print_model(
    ward: str,
    format_key: str,
    start_date: dt.date,
    weekdays: Collection[int],
    include_spo2: bool,
    people: list[dict[str, Any]],
) -> dict[str, Any]:
    """印刷テンプレートに渡す構造化データを組み立てる。"""
    fmt = VITAL_FORMATS.get(format_key)
    if fmt is None:
        raise ValueError(f"未定義の形式です: {format_key}")
    dates = compute_dates(format_key, start_date, weekdays, include_spo2)
    measures = fmt.measures + (("SpO2",) if fmt.has_spo2_option and include_spo2 else ())
    residents = nursing_care_schedule.residents_on_floor(people, (ward,))
    return {
        "title": fmt.title,
        "ward": ward,
        "start_date": start_date,
        "days": [
            {
                "date": d,
                "month_day": f"{d.month}/{d.day}",
                "weekday": WEEKDAY_LABELS[d.isoweekday()],
                "iso": d.isoformat(),
            }
            for d in dates
        ],
        "measures": measures,
        "residents": [
            {
                "ptid": r["ptid"],
                "room": r.get("room") or "",
                "bed": r.get("bed") or "",
                "name": r.get("name") or "",
            }
            for r in residents
        ],
    }
