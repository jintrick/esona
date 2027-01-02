"""帳票や予定を月ごと・日ごとに並べる共通カレンダー定義と日付処理。"""

from __future__ import annotations

import calendar as month_calendar
import datetime as dt
from dataclasses import dataclass
from typing import Any

from app import resident_picker


@dataclass(frozen=True)
class CalendarDefinition:
    key: str
    title: str
    form_key: str
    date_field: str
    planned_month_field: str
    order_field: str
    display_fields: tuple[str, ...]
    # 「予定を追加」の利用者選択の選び方。
    resident_choice: resident_picker.Choice = resident_picker.by_floor

    @property
    def has_documents(self) -> bool:
        return True

    @property
    def has_waiting_list(self) -> bool:
        return False

    @property
    def can_add(self) -> bool:
        return self.has_documents or self.has_waiting_list

    @property
    def has_deleted_switch(self) -> bool:
        return False


@dataclass(frozen=True)
class ImedicCalendarDefinition:
    key: str
    title: str
    form_key: str = ""
    record_id_field: str = ""
    waiting_list_form_key: str = ""
    has_deleted_switch: bool = False
    event_form_keys: tuple[tuple[str, str], ...] = ()
    # 「待機者を登録」の利用者選択の選び方。
    resident_choice: resident_picker.Choice = resident_picker.by_floor

    def form_key_for_event(self, event_type: str | None = None) -> str:
        if self.event_form_keys and event_type is not None:
            return dict(self.event_form_keys).get(event_type, "")
        return self.form_key

    def event_type_for_form(self, form_key: str) -> str | None:
        for event_type, fk in self.event_form_keys:
            if fk == form_key:
                return event_type
        return None

    def all_form_keys(self) -> tuple[str, ...]:
        if self.event_form_keys:
            return tuple(dict.fromkeys(fk for _ev, fk in self.event_form_keys if fk))
        return (self.form_key,) if self.form_key else ()

    @property
    def has_documents(self) -> bool:
        return False

    @property
    def has_waiting_list(self) -> bool:
        return bool(self.waiting_list_form_key)

    @property
    def can_add(self) -> bool:
        return self.has_waiting_list


@dataclass(frozen=True)
class DaysCalendarDefinition:
    """開始日から数日分の予定を、日ごとに並べるカレンダー。帳票を1つに定めず、この画面から予定は作らない。"""

    key: str
    title: str
    day_count: int = 3

    @property
    def has_documents(self) -> bool:
        return False

    @property
    def has_waiting_list(self) -> bool:
        return False

    @property
    def can_add(self) -> bool:
        return False

    @property
    def has_deleted_switch(self) -> bool:
        return False


AnyCalendarDefinition = CalendarDefinition | ImedicCalendarDefinition | DaysCalendarDefinition


CALENDARS: dict[str, AnyCalendarDefinition] = {
    "visits": CalendarDefinition(
        key="visits", title="受診予定カレンダー", form_key="visit",
        date_field="visit_date", planned_month_field="planned_month",
        order_field="departure_time",
        display_fields=("resident_floor", "resident_name", "departure_time"),
    ),
    "admissions": ImedicCalendarDefinition(
        key="admissions", title="入所SSカレンダー", form_key="admission", record_id_field="rireki_id",
        waiting_list_form_key="waiting_list", has_deleted_switch=True,
        resident_choice=resident_picker.by_registration,
    ),
    "discharges": ImedicCalendarDefinition(
        key="discharges", title="退所カレンダー", form_key="discharge_contact", record_id_field="rireki_id",
    ),
    "daycare": ImedicCalendarDefinition(
        key="daycare", title="デイケアカレンダー", form_key="daycare_start", record_id_field="rireki_id",
        has_deleted_switch=True,
        event_form_keys=(("start", "daycare_start"), ("end", "daycare_end")),
    ),
    "transport": DaysCalendarDefinition(key="transport", title="送迎予定表"),
}


def month_dates(year: int, month: int) -> tuple[dt.date, ...]:
    first = dt.date(year, month, 1)
    sunday_offset = (first.weekday() + 1) % 7
    start = first - dt.timedelta(days=sunday_offset)
    return tuple(start + dt.timedelta(days=offset) for offset in range(42))


def parse_month(text: str) -> dt.date:
    """「YYYY-MM」を、その月の1日にする。形式が正しくなければ ValueError。"""
    month_start = dt.date.fromisoformat(f"{text}-01")
    if len(text) != 7 or month_start.strftime("%Y-%m") != text:
        raise ValueError(f"年月の形式が正しくありません: {text}")
    return month_start


def next_month_start(month_start: dt.date) -> dt.date:
    return (month_start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)


def parse_start(text: str | None, today: dt.date, day_count: int) -> dt.date:
    """日ごとの表示の開始日「YYYY-MM-DD」。None と空文字は today。

    形式が正しくない・存在しない・表示する日数を足すと日付の上限を超える・today より前なら ValueError。
    """
    if not text:
        return today
    try:
        start = dt.date.fromisoformat(text)
        start + dt.timedelta(days=day_count)
    except (ValueError, OverflowError) as error:
        raise ValueError("日付の形式が正しくありません。") from error
    if len(text) != 10 or start.isoformat() != text:
        raise ValueError("日付の形式が正しくありません。")
    if start < today:
        raise ValueError("今日より前の日付は表示できません。")
    return start


def month_navigation(year: int, month: int) -> dict[str, Any]:
    """月の見出しと、前の月・次の月（「YYYY-MM」）。"""
    first = dt.date(year, month, 1)
    previous = (first - dt.timedelta(days=1)).replace(day=1)
    return {
        "month_value": f"{year:04d}-{month:02d}",
        "month_label": f"{year}年{month}月",
        "previous_month": previous.strftime("%Y-%m"),
        "next_month": next_month_start(first).strftime("%Y-%m"),
    }


JST = dt.timezone(dt.timedelta(hours=9))


def japan_today() -> dt.date:
    return dt.datetime.now(JST).date()


def today_month() -> str:
    """日本時間の今月（「YYYY-MM」）。"""
    return japan_today().strftime("%Y-%m")


def calendar_month(rows: list[dict[str, Any]], definition: CalendarDefinition | ImedicCalendarDefinition,
                   year: int, month: int, today: dt.date,
                   waiting_list: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    dates = month_dates(year, month)
    day_map = {date.isoformat(): [] for date in dates if date.month == month}
    navigation = month_navigation(year, month)
    month_value = navigation["month_value"]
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
    return {
        **navigation,
        "year": year, "month": month, "cells": cells,
        "weeks": [cells[offset:offset + 7] for offset in range(0, len(cells), 7)],
        "undated": undated,
        "waiting_list": waiting_list or [],
        "definition": definition,
    }
