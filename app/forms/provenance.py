"""Shared source and recording-date text for form entry and printing."""

from __future__ import annotations

import datetime as dt
from typing import Any


def format_source(item: dict[str, Any], include_date: bool = True) -> str:
    selections = item.get("selections")
    if isinstance(selections, dict) and selections:
        rendered = [
            f"{value}：{text}"
            for value, source in selections.items()
            if isinstance(value, str) and isinstance(source, dict)
            if (text := format_source(
                {**source, "show_source_text": item.get("show_source_text")},
                include_date=include_date,
            ))
        ]
        return "、".join(rendered)
    if item.get("origin") in ("access", "saved_form"):
        # esona 自身の DB から読んだ値には、項目ごとの取り込み元・記録日を書かない（ADR 0011）。
        # ほかの帳票から写した値の写し元は、帳票ごとに1行で示す（app/forms/saved_form_copy.py）。
        return ""
    if item.get("origin") == "imedic" and item.get("show_source_text") is not True:
        return ""
    if item.get("origin") == "prev":
        source = "前回サマリー"
    else:
        source = f"i-MEDIC（{item.get('source_label') or '記録'}）"
    recorded_on = item.get("recorded_on")
    date = ""
    if recorded_on and include_date:
        try:
            parsed = dt.date.fromisoformat(str(recorded_on)[:10])
            date = f"{parsed.year}/{parsed.month}/{parsed.day}"
        except ValueError:
            date = ""
    date_kind = str(item.get("date_kind") or "記録日")
    status = item.get("status")
    state_text = {
        "missing": "記録なし",
        "empty": "記録あり・空欄",
        "unreadable": "読取不可",
    }.get(status, "")
    reference_value = item.get("reference_value")
    note = f"参考値 {reference_value}" if reference_value not in (None, "") else item.get("note") or ""
    text = " ".join(part for part in (
        source, f"{date_kind} {date}" if date else "", state_text,
    ) if part)
    return f"{text} {note}".strip()


def format_source_for_field(item: dict[str, Any], value: Any, field_kind: str) -> str:
    """値自体が記録日の項目では、重複する日付表示を省く。"""
    same_date_value = (
        field_kind == "date"
        and str(value or "")[:10] == str(item.get("recorded_on") or "")
    )
    return format_source(item, include_date=not same_date_value)
