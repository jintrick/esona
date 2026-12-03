"""印刷・一覧用の共通表示整形。

帳票種別を問わない既定の表示ルールと印刷行組み立てを定義する。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Mapping

from app.forms.print_layout import (
    PrintField as Field,
    PrintForm,
    PrintPair,
    PrintRow,
    FormattedText,
    RenderedPrintSection,
    ResolvedPrintGroup as Group,
    ResolvedPrintSection as Section,
)
from app.forms.provenance import format_source_for_field


_ERAS = (
    ("令和", dt.date(2019, 5, 1)),
    ("平成", dt.date(1989, 1, 8)),
    ("昭和", dt.date(1926, 12, 25)),
    ("大正", dt.date(1912, 7, 30)),
)


def _parse_date(value: Any) -> dt.date | None:
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return value
    if not value:
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def wareki(iso: Any) -> str:
    """YYYY-MM-DD を「昭和 4年 3月 25日」の形にする。"""
    if not iso:
        return ""
    d = _parse_date(iso)
    if d is None:
        return str(iso)
    for name, start in _ERAS:
        if d >= start:
            return f"{name} {d.year - start.year + 1}年 {d.month}月 {d.day}日"
    return f"{d.year}年 {d.month}月 {d.day}日"


def era_month(value: Any) -> str:
    """日付を和暦の「令和N年M月分」の形にする。"""
    d = _parse_date(value)
    if d is None:
        return ""
    for name, start in _ERAS:
        if d >= start:
            return f"{name}{d.year - start.year + 1}年{d.month}月分"
    return f"{d.year}年{d.month}月分"


def _ymd(iso: Any) -> str:
    if not iso:
        return ""
    try:
        d = dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        return str(iso)
    return f"{d.year}/{d.month}/{d.day}"


def format_header_value(form: PrintForm, values: dict[str, Any]) -> str:
    """帳票のタイトル右隣に出す項目の値を表示用文字列にする。"""
    key = form.print_title_field
    if not key:
        return ""
    field = form.all_fields[key]
    value = values.get(key)
    if field.kind == "date":
        return era_month(value)
    return display(field, value)


def format_callout_value(form: PrintForm, values: dict[str, Any]) -> str:
    """ページ左上隅の枠に出す項目の値を表示用文字列にする。"""
    key = form.print_callout_field
    if not key:
        return ""
    field = form.all_fields[key]
    return display(field, values.get(key))


def display(f: Field, value: Any) -> str:
    """印刷・一覧用の表示文字列。"""
    if f.kind == "check":
        if value is None:
            return ""
        return "あり" if value else "なし"
    if value is None or value == "" or value == []:
        return ""
    if f.kind == "multi":
        return "、".join(value)
    if f.kind == "date":
        return _ymd(value)
    text = str(value)
    return f"{text} {f.unit}".strip() if f.unit and f.kind == "number" else text


def format_print_choices(
    options: tuple[str, ...] | list[str],
    selected: Any,
    *,
    other_text: str = "",
    other_option: str = "その他",
    details: Mapping[str, str] | None = None,
) -> str:
    """様式の選択肢を、選択状態と並びを保った印刷用文字列にする。"""
    if isinstance(selected, (list, tuple, set)):
        selected_values = set(selected)
    elif selected in (None, ""):
        selected_values = set()
    else:
        selected_values = {selected}

    details = details or {}
    if not other_text:
        other_text = " "
    rendered = []
    for option in options:
        if option == other_option:
            label = f"{option}（{other_text}）"
        else:
            label = f"{option}{details.get(option, '')}"
        mark = "■" if option in selected_values else "□"
        rendered.append(f"{mark} {label}")
    return "　".join(rendered)


def format_short_time(value: Any) -> str:
    """時刻文字列を先頭ゼロなしの h:mm 形式にする。解析できない場合はそのまま返す。"""
    if value in (None, "", [], False):
        return ""
    text = str(value).strip()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", text)
    if not match:
        return text
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return text
    return f"{hour}:{minute:02d}"


def _field_text(field: Field, values: Mapping[str, Any]) -> str:
    value = values.get(field.key)
    if field.kind == "time":
        return format_short_time(value)
    if field.kind in {"check", "date", "multi"}:
        return display(field, value)
    text = str(value) if value is not None and value != "" and value != [] else ""
    return f"{text}{field.unit}" if text and field.kind == "number" and field.unit else text


def format_field_pairs(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> list[PrintPair]:
    """各項目を個別の印刷行へし、出どころを対応する項目へ結び付ける。"""
    return [
        PrintPair(field.short or field.label, _field_text(field, values), field.key)
        for field in fields.values()
    ]


def _provenance_placeholder(item: Mapping[str, Any]) -> str:
    return {
        "missing": "記録なし",
        "empty": "空欄",
        "unreadable": "読取不可",
    }.get(item.get("status"), "")


def format_field_summary(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> FormattedText:
    """項目の表示値を連結し、表示に使った項目を印刷行へ対応付ける。"""
    rendered = [
        (field.key, text)
        for field in fields.values()
        if (text := _field_text(field, values))
    ]
    separator = " " if any(field.kind == "time" for field in fields.values()) else "　"
    return FormattedText(separator.join(text for _, text in rendered), tuple(key for key, _ in rendered))


def format_date_only(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> FormattedText:
    """まとまりに含まれる日付だけを表示し、該当項目に結び付ける。"""
    rendered = [
        (field.key, text)
        for field in fields.values()
        if field.kind == "date" and (text := _field_text(field, values))
    ]
    return FormattedText("　".join(text for _, text in rendered), tuple(key for key, _ in rendered))


def _field_with_suffix(fields: Mapping[str, Field], suffix: str) -> Field | None:
    matches = [field for key, field in fields.items() if key.endswith(suffix)]
    if len(matches) > 1:
        raise ValueError(f"複数の項目が末尾 {suffix} に一致します")
    return matches[0] if matches else None


def format_other_choice(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> FormattedText:
    """選択項目と「その他」の自由記述を共通の一行へまとめる。"""
    choice_fields = [field for field in fields.values() if field.kind in {"choice", "multi"}]
    if len(choice_fields) != 1:
        raise ValueError("その他項目の整形には選択項目が1つ必要です")
    other_field = _field_with_suffix(fields, "_other")
    if other_field is None:
        raise ValueError("その他項目の印刷定義がありません")
    choice_field = choice_fields[0]
    selected = values.get(choice_field.key) or []
    if isinstance(selected, str):
        selected = [selected]
    selected_values = [value for value in selected if value != "その他"]
    parts: list[str] = []
    source_keys: list[str] = []
    if selected_values:
        parts.extend(selected_values)
        source_keys.append(choice_field.key)
    other = display(other_field, values.get(other_field.key))
    if other and ("その他" in selected or not selected):
        parts.append(other)
        source_keys.append(other_field.key)
    return FormattedText("、".join(parts), tuple(source_keys))


def format_presence_details(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> FormattedText:
    """有無の選択に応じた付随情報を項目定義から整形する。"""
    presence_fields = [
        field for field in fields.values()
        if field.kind == "check"
        or (field.kind == "choice" and {"あり", "なし"} <= set(field.options))
    ]
    if len(presence_fields) > 1:
        raise ValueError("有無の印刷定義が複数あります")
    presence = presence_fields[0] if presence_fields else None
    absent = False
    if presence is not None:
        presence_value = values.get(presence.key)
        absent = not presence_value if presence.kind == "check" else presence_value == "なし"
    if absent:
        return FormattedText("")
    rendered = [
        (field.key, f"{field.short or field.label} {text}")
        for field in fields.values()
        if field is not presence and (text := _field_text(field, values))
    ]
    return FormattedText("　".join(text for _, text in rendered), tuple(key for key, _ in rendered))


def _with_subheading(g: Group, rows: list[PrintRow]) -> list[PrintRow]:
    if g.subheading and rows:
        return [PrintRow(text=g.subheading, layout="subheading"), *rows]
    return rows


def _source_suffix(item: dict[str, Any], field: Field, values: dict[str, Any]) -> str:
    source = format_source_for_field(item, values.get(field.key), field.kind)
    return f"（{source}）" if source else ""


def _with_provenance(
    rows: list[PrintRow], group: Group, provenance: dict[str, dict[str, Any]], values: dict[str, Any]
) -> list[PrintRow]:
    sourced = [(field, provenance[field.key]) for field in group.fields if field.key in provenance]
    if not sourced:
        return rows
    if not rows:
        return [
            PrintRow(field.label, f"{_provenance_placeholder(item) or '空欄'} {_source_suffix(item, field, values)}")
            for field, item in sourced
        ]

    result: list[PrintRow] = []
    for row in rows:
        if row.layout == "subheading":
            result.append(row)
            continue
        if row.pairs:
            pairs: list[PrintPair] = []
            for pair in row.pairs:
                if pair.source_key:
                    matches = [(field, item) for field, item in sourced if field.key == pair.source_key]
                else:
                    matches = [(field, item) for field, item in sourced
                               if pair.label in (field.short, field.key, field.label)]
                suffix = " ".join(dict.fromkeys(_source_suffix(item, field, values)
                                                for field, item in matches))
                pairs.append(PrintPair(pair.label, f"{pair.text} {suffix}".strip(), pair.source_key))
            result.append(PrintRow(row.label, row.text, row.layout, tuple(pairs), row.pair_list_layout,
                                   row.items, row.bulleted, row.source_keys))
        else:
            row_sources = sourced
            if row.source_keys is not None:
                row_sources = [(field, item) for field, item in sourced if field.key in row.source_keys]
            suffix = " ".join(dict.fromkeys(_source_suffix(item, field, values)
                                            for field, item in row_sources))
            result.append(PrintRow(row.label, f"{row.text} {suffix}".strip(), row.layout, row.pairs,
                                   row.pair_list_layout, row.items, row.bulleted, row.source_keys))
    return result


def print_group_rows(
    g: Group, values: dict[str, Any], provenance: dict[str, dict[str, Any]] | None = None
) -> list[PrintRow]:
    """まとまり1件を既定の規則で印刷行に変換する。"""
    provenance = provenance or {}
    layout = g.layout or ("multiline" if any(f.kind == "textarea" for f in g.fields) else "inline")
    if g.formatter is not None:
        fields = {field.key: field for field in g.fields}
        formatted = g.formatter(values, fields)
        if isinstance(formatted, FormattedText):
            text = formatted.text.strip()
            label = "" if layout in ("paragraph", "value-only") else g.label
            rows = [
                PrintRow(label, text, layout, source_keys=formatted.source_keys)
            ] if text else []
            represented = set(formatted.source_keys)
            for field in g.fields:
                if field.key not in provenance or field.key in represented:
                    continue
                source_text = _field_text(field, values)
                if not source_text:
                    reference_value = provenance[field.key].get("reference_value")
                    source_text = (
                        str(reference_value) if reference_value not in (None, "")
                        else _provenance_placeholder(provenance[field.key]) or "空欄"
                    )
                rows.append(PrintRow(field.short or field.label, source_text, layout,
                                     source_keys=(field.key,)))
            return _with_provenance(_with_subheading(g, rows), g, provenance, values)
        if isinstance(formatted, str):
            text = formatted.strip()
            label = "" if layout in ("paragraph", "value-only") else g.label
            rows = _with_subheading(g, [PrintRow(label, text, layout)]) if text else []
            return _with_provenance(rows, g, provenance, values)
        entries = list(formatted)
        if entries and isinstance(entries[0], (tuple, PrintPair)):
            pairs_list: list[PrintPair] = []
            for entry in entries:
                if isinstance(entry, PrintPair):
                    pair = entry
                    text = pair.text.strip()
                else:
                    text = str(entry[1]).strip()
                    pair = PrintPair(entry[0], text)
                source_key = pair.source_key
                if not source_key:
                    source_key = next((
                        field.key for field in g.fields
                        if pair.label in (field.short, field.key, field.label)
                    ), None)
                if not text and source_key in provenance:
                    text = _provenance_placeholder(provenance[source_key])
                if text or source_key in provenance:
                    pairs_list.append(PrintPair(pair.label, text, source_key))
            pairs = tuple(pairs_list)
            if g.pair_list_layout or layout == "pair-list":
                rows = [PrintRow(layout="pair-list", pairs=pairs, pair_list_layout=g.pair_list_layout)] if pairs else []
            else:
                rows = []
                for pair in pairs:
                    matching_keys = (pair.source_key,) if pair.source_key else tuple(
                        field.key for field in g.fields
                        if pair.label in (field.short, field.key, field.label)
                    )
                    if not matching_keys and len(g.fields) == 1:
                        matching_keys = (g.fields[0].key,)
                    rows.append(PrintRow(
                        pair.label, pair.text, "value-only" if not pair.label else layout,
                        source_keys=matching_keys,
                    ))
            return _with_provenance(_with_subheading(g, rows), g, provenance, values)
        items = [str(item).strip() for item in entries if str(item).strip()]
        item_layout = g.layout or "paragraph"
        item_label = "" if item_layout in ("paragraph", "value-only") else g.label
        rows = _with_subheading(g, [PrintRow(item_label, item, item_layout) for item in items]) if items else []
        return _with_provenance(rows, g, provenance, values)

    has_group_provenance = any(field.key in provenance for field in g.fields)
    if has_group_provenance and len(g.fields) > 1:
        rows: list[PrintRow] = []
        for field in g.fields:
            text = display(field, values.get(field.key))
            if not text and field.key in provenance:
                reference_value = provenance[field.key].get("reference_value")
                text = (
                    str(reference_value) if reference_value not in (None, "")
                    else _provenance_placeholder(provenance[field.key]) or "空欄"
                )
            if text:
                rows.append(PrintRow(field.short or field.label, text, layout, source_keys=(field.key,)))
        return _with_provenance(_with_subheading(g, rows), g, provenance, values)
    parts: list[str] = []
    for field in g.fields:
        text = display(field, values.get(field.key))
        if not text:
            continue
        if len(g.fields) == 1:
            parts.append(text)
        elif field.kind == "check":
            parts.append(field.short)
        else:
            parts.append(f"{field.short} {text}")
    label = "" if layout in ("paragraph", "value-only") else g.label
    rows = _with_subheading(g, [PrintRow(label, "　".join(parts), layout)]) if parts else []
    return _with_provenance(rows, g, provenance, values)


def print_rows(section: Section, values: dict[str, Any],
               provenance: dict[str, dict[str, Any]] | None = None) -> list[PrintRow]:
    """印刷用に、区分の中身を「まとまりごとに1行」にまとめる。値の無いまとまりは出さない。"""
    rows = [
        PrintRow(layout="notes", items=note_list.items, bulleted=note_list.bulleted)
        for note_list in section.notes
        if note_list.items
    ]
    for g in section.groups:
        rows.extend(print_group_rows(g, values, provenance))
    if section.pair_list_layout and rows:
        pairs = tuple(PrintPair(r.label, r.text) for r in rows if r.text)
        return [PrintRow(layout="pair-list", pairs=pairs, pair_list_layout=section.pair_list_layout)] if pairs else []
    return rows


def build_print_sections(form: PrintForm, values: dict[str, Any],
                         provenance: dict[str, dict[str, Any]] | None = None) -> tuple[RenderedPrintSection, ...]:
    """全帳票共通の既定規則で印刷セクション一覧を組み立てる。"""
    sections: list[RenderedPrintSection] = []
    for section in form.sections:
        if section.title == "記載":
            continue
        if section.when is not None and not section.when(values):
            continue
        if section.hide_when is not None and values.get(section.hide_when[0]) == section.hide_when[1]:
            continue
        sections.append(RenderedPrintSection(section.title, tuple(print_rows(section, values, provenance))))
    return tuple(sections)


_WEEKDAYS = "月火水木金土日"


def format_print_time(value: Any) -> str:
    """A time value in the legacy report wording, independent of its layout."""
    match = re.match(r"^(\d{1,2}):(\d{2})", str(value or ""))
    return f"{int(match[1])} 時　{int(match[2])} 分" if match else ""


def format_print_time_parts(value: Any) -> tuple[str, str]:
    """Return hour and minute separately for semantic print nodes."""
    match = re.match(r"^(\d{1,2}):(\d{2})", str(value or ""))
    return (str(int(match[1])), str(int(match[2]))) if match else ("", "")


def format_print_floor(value: Any) -> str:
    """A floor value in the legacy report wording, independent of its layout."""
    match = re.match(r"^(\d+)F$", str(value or ""))
    return f"{match[1]}階" if match else str(value or "")


def format_print_date(value: Any, part: str = "ymd") -> str:
    """A date part used by structured print templates."""
    parsed = _parse_date(value)
    if parsed is None:
        return ""
    return {
        "year": str(parsed.year),
        "month": str(parsed.month),
        "day": str(parsed.day),
        "weekday": f"({_WEEKDAYS[parsed.weekday()]})",
        "md": f"{parsed.month}/{parsed.day}",
        "ymd": f"{parsed.year}年{parsed.month}月{parsed.day}日",
    }[part]
