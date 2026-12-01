"""帳票を月ごとに並べる共通カレンダー定義と日付処理。"""

from __future__ import annotations

import calendar as month_calendar
import datetime as dt
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CalendarDefinition:
    key: str
    title: str
    form_key: str
    date_field: str
    planned_month_field: str
    order_field: str
    display_fields: tuple[str, ...]

    @property
    def has_documents(self) -> bool:
        return True

    @property
    def has_waiting_list(self) -> bool:
        return False

    @property
    def can_add(self) -> bool:
        return self.has_documents or self.has_waiting_list


@dataclass(frozen=True)
class ImedicCalendarDefinition:
    key: str
    title: str
    form_key: str = ""
    record_id_field: str = ""
    waiting_list_form_key: str = ""

    @property
    def has_documents(self) -> bool:
        return False

    @property
    def has_waiting_list(self) -> bool:
        return bool(self.waiting_list_form_key)

    @property
    def can_add(self) -> bool:
        return self.has_waiting_list


CALENDARS: dict[str, CalendarDefinition | ImedicCalendarDefinition] = {
    "visits": CalendarDefinition(
        key="visits", title="受診予定カレンダー", form_key="visit",
        date_field="visit_date", planned_month_field="planned_month",
        order_field="departure_time",
        display_fields=("resident_floor", "resident_name", "departure_time"),
    ),
    "admissions": ImedicCalendarDefinition(
        key="admissions", title="入所SSカレンダー", form_key="admission", record_id_field="rireki_id",
        waiting_list_form_key="waiting_list",
    ),
}


def month_dates(year: int, month: int) -> tuple[dt.date, ...]:
    first = dt.date(year, month, 1)
    sunday_offset = (first.weekday() + 1) % 7
    start = first - dt.timedelta(days=sunday_offset)
    return tuple(start + dt.timedelta(days=offset) for offset in range(42))


def calendar_month(rows: list[dict[str, Any]], definition: CalendarDefinition | ImedicCalendarDefinition,
                   year: int, month: int, today: dt.date,
                   waiting_list: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    dates = month_dates(year, month)
    day_map = {date.isoformat(): [] for date in dates if date.month == month}
    month_value = f"{year:04d}-{month:02d}"
    undated: list[dict[str, Any]] = []
    for row in rows:
        values = row.get("field_values") or {}
        date_value = row.get("calendar_date")
        planned_month = row.get("calendar_planned_month")
        if date_value is None and isinstance(definition, CalendarDefinition):
            date_value = values.get(definition.date_field)
        if planned_month is None and isinstance(definition, CalendarDefinition):
            planned_month = values.get(definition.planned_month_field)
        if date_value:
            date_text = str(date_value)[:10]
            if date_text in day_map:
                day_map[date_text].append(row)
        elif planned_month == month_value:
            undated.append(row)
    cells = [
        {"date": date, "in_month": date.month == month,
         "is_today": date == today, "summaries": day_map.get(date.isoformat(), [])}
        for date in dates
    ]
    first = dt.date(year, month, 1)
    previous = (first - dt.timedelta(days=1)).replace(day=1)
    next_month = (first.replace(day=month_calendar.monthrange(year, month)[1]) + dt.timedelta(days=1)).replace(day=1)
    return {
        "year": year, "month": month, "month_value": month_value,
        "month_label": f"{year}年{month}月", "cells": cells,
        "weeks": [cells[offset:offset + 7] for offset in range(0, len(cells), 7)],
        "undated": undated,
        "waiting_list": waiting_list or [],
        "previous_month": previous.strftime("%Y-%m"),
        "next_month": next_month.strftime("%Y-%m"),
        "definition": definition,
    }
