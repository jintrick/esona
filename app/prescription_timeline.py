"""処方薬の時系列の表（薬が行、日付が列）の規則。DB と HTML に依存しない。"""
from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass

from app.importer import Prescription

PERIOD_DAYS = 28
LONG_SUPPLY_DAYS = 14  # これを超える日数の処方は、服用中なら全日を継続中とする
OPEN_ENDED_DAYS = 14  # 終わりの日が無い薬を表に含める日数
EYE_DROPS_DAYS = 28  # 同、点眼薬
MAX_PAGE = 120

_CATEGORY_ORDER = {"regular": 0, "temporary": 1, "as_needed": 2}
_WEEKDAYS = "月火水木金土日"


@dataclass(frozen=True)
class Day:
    date: dt.date
    weekday: str
    is_today: bool


@dataclass(frozen=True)
class Row:
    prescription: Prescription
    marks: tuple[str, ...]  # 日付ごとに "start" / "continuing" / "end" / ""
    start_date_before_table: dt.date | None  # 開始日が表より前で「●」を付けられない薬の、開始日


@dataclass(frozen=True)
class Timeline:
    days: tuple[Day, ...]
    rows: tuple[Row, ...]


def oldest_needed(as_of: dt.date) -> dt.date:
    """読み込みが必要な処方の下限（開始日と終了日の遅いほうが、これ以後）。"""
    return as_of - dt.timedelta(days=PERIOD_DAYS - 1)


def _in_period(item: Prescription, as_of: dt.date) -> bool:
    return item.end_date is not None and item.start_date <= as_of <= item.end_date


def _is_all_continuing(item: Prescription, as_of: dt.date) -> bool:
    """服用中の持参薬と長い処方。開始日と最終日を示さず、表の左端の計算にも含めない。"""
    if not _in_period(item, as_of):
        return False
    return (
        item.is_brought_in
        or (item.days_supplied or 0) > LONG_SUPPLY_DAYS
        or (item.end_date - item.start_date).days + 1 > PERIOD_DAYS
    )


def _first_day(prescriptions: Sequence[Prescription], as_of: dt.date) -> dt.date:
    return min(
        (p.start_date for p in prescriptions if _in_period(p, as_of) and not _is_all_continuing(p, as_of)),
        default=as_of,
    )


def _row(item: Prescription, dates: Sequence[dt.date], as_of: dt.date) -> Row | None:
    first, last = dates[0], dates[-1]
    start, end = item.start_date, item.end_date
    if start > last:
        return None
    if end is None:
        until = start + dt.timedelta(days=(EYE_DROPS_DAYS if item.is_eye_drops else OPEN_ENDED_DAYS) - 1)
        if until < first or until < as_of:
            return None
        marks = tuple("start" if d == start else "" for d in dates)
        return Row(item, marks, start if start < first else None)
    if end < first:
        return None
    if _is_all_continuing(item, as_of):
        return Row(item, ("continuing",) * len(dates), None)
    marks = tuple(
        "start" if d == start else "end" if d == end else "continuing" if start < d < end else ""
        for d in dates
    )
    return Row(item, marks, None)


def build(prescriptions: Sequence[Prescription], as_of: dt.date, page: int) -> Timeline:
    """as_of を今日とし、左端から page 番目の28日間の表を返す。"""
    first = _first_day(prescriptions, as_of) + dt.timedelta(days=PERIOD_DAYS * page)
    dates = [first + dt.timedelta(days=offset) for offset in range(PERIOD_DAYS)]
    ordered = sorted(prescriptions, key=lambda p: (p.start_date, _CATEGORY_ORDER[p.category]))
    rows = (_row(item, dates, as_of) for item in ordered)
    return Timeline(
        days=tuple(Day(d, _WEEKDAYS[d.weekday()], d == as_of) for d in dates),
        rows=tuple(row for row in rows if row is not None),
    )
