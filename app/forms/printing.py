"""印刷・一覧用の共通表示整形。

帳票種別を問わない既定の表示ルールと印刷行組み立てを定義する。
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import replace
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


def _era_year(d: dt.date) -> tuple[str, int] | None:
    """日付の元号名と元号の年。最も古い元号より前なら None。元号の判定はここだけで行う。"""
    for name, start in _ERAS:
        if d >= start:
            return name, d.year - start.year + 1
    return None


def wareki(iso: Any) -> str:
    """YYYY-MM-DD を「昭和 4年 3月 25日」の形にする。"""
    if not iso:
        return ""
    d = _parse_date(iso)
    if d is None:
        return str(iso)
    era = _era_year(d)
    if era:
        return f"{era[0]} {era[1]}年 {d.month}月 {d.day}日"
    return f"{d.year}年 {d.month}月 {d.day}日"


def era_month(value: Any) -> str:
    """日付を和暦の「令和N年M月分」の形にする。"""
    d = _parse_date(value)
    if d is None:
        return ""
    era = _era_year(d)
    if era:
        return f"{era[0]}{era[1]}年{d.month}月分"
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


def _source_suffix(item: dict[str, Any], field: Field, values: Mapping[str, Any]) -> str:
    source = format_source_for_field(item, values.get(field.key), field.kind)
    return f"（{source}）" if source else ""


def _field_source_suffix(
    field: Field, provenance: Mapping[str, dict[str, Any]], values: Mapping[str, Any]
) -> str:
    item = provenance.get(field.key)
    return _source_suffix(item, field, values) if item is not None else ""


def _prints_source(item: dict[str, Any], field: Field, values: Mapping[str, Any]) -> bool:
    """出どころに、印刷に出すもの（出どころの文字か reference_value）があるか。

    Access から移した記録などは出どころの文字を出さない（ADR 0011）。そうした出どころは、
    reference_value を運ばない限り、行を足す理由にしない。
    """
    return bool(_source_suffix(item, field, values)) or item.get("reference_value") not in (None, "")


def _source_placeholder_text(item: dict[str, Any], field: Field, values: Mapping[str, Any]) -> str:
    """値の無い項目の代わりに出す文字。

    出どころの文字を出す記録では、reference_value はその文字（「参考値 …」）に含まれるので、
    状態だけを出す。出どころの文字を出さない記録では、reference_value を値として出す。
    """
    reference_value = item.get("reference_value")
    if reference_value not in (None, "") and not _source_suffix(item, field, values):
        return str(reference_value)
    return _provenance_placeholder(item) or "空欄"


def _field_layout(field: Field) -> str:
    return "multiline" if field.kind == "textarea" else "inline"


def _with_provenance(
    rows: list[PrintRow], group: Group, provenance: dict[str, dict[str, Any]], values: dict[str, Any]
) -> list[PrintRow]:
    sourced = [(field, provenance[field.key]) for field in group.fields if field.key in provenance]
    if not sourced:
        return rows

    result: list[PrintRow] = []
    for row in rows:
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
            result.append(replace(row, pairs=tuple(pairs)))
        else:
            row_sources = sourced
            if row.source_keys is not None:
                row_sources = [(field, item) for field, item in sourced if field.key in row.source_keys]
            suffix = " ".join(dict.fromkeys(_source_suffix(item, field, values)
                                            for field, item in row_sources))
            result.append(replace(row, text=f"{row.text} {suffix}".strip()))
    return result


def _field_rows(
    g: Group, values: Mapping[str, Any], provenance: Mapping[str, dict[str, Any]], layout: str
) -> list[PrintRow]:
    """formatter の無いまとまりの値を、まとまりの名前を持たない行にする。"""
    if len(g.fields) == 1:
        field = g.fields[0]
        text = display(field, values.get(field.key))
        return [PrintRow("", text, layout)] if text else []
    # 複数項目では check の short（「あり」など）が値を表すので、チェックされた項目だけを出す。
    shown = [
        (field, text) for field in g.fields
        if (text := display(field, values.get(field.key))) and (field.kind != "check" or values.get(field.key))
    ]
    if not shown:
        return []
    # 項目ごとに出どころの文字（記録日）が違うときだけ、どの値がどの記録かを示すため項目ごとの行に分ける。
    if len({_field_source_suffix(field, provenance, values) for field, _ in shown}) > 1:
        return [
            PrintRow(field.short, text, _field_layout(field), source_keys=(field.key,))
            for field, text in shown
        ]
    parts = [field.short if field.kind == "check" else f"{field.short} {text}" for field, text in shown]
    return [PrintRow("", "　".join(parts), layout, source_keys=tuple(field.key for field, _ in shown))]


def _formatted_rows(
    g: Group, formatted: Any, values: Mapping[str, Any],
    provenance: Mapping[str, dict[str, Any]], layout: str,
) -> list[PrintRow]:
    """formatter の結果を、まとまりの名前を持たない行にする。"""
    if isinstance(formatted, FormattedText):
        text = formatted.text.strip()
        return [PrintRow("", text, layout, source_keys=formatted.source_keys)] if text else []
    if isinstance(formatted, str):
        text = formatted.strip()
        return [PrintRow("", text, layout)] if text else []
    entries = list(formatted)
    if not (entries and isinstance(entries[0], (tuple, PrintPair))):
        return [
            PrintRow("", text, g.layout or "paragraph")
            for item in entries if (text := str(item).strip())
        ]
    fields = {field.key: field for field in g.fields}
    pairs: list[PrintPair] = []
    for entry in entries:
        if isinstance(entry, PrintPair):
            pair = entry
            text = pair.text.strip()
        else:
            text = str(entry[1]).strip()
            pair = PrintPair(entry[0], text)
        source_key = pair.source_key or next((
            field.key for field in g.fields
            if pair.label in (field.short, field.key, field.label)
        ), None)
        prints_source = (
            source_key in provenance
            and _prints_source(provenance[source_key], fields[source_key], values)
        )
        if not text and prints_source:
            text = _source_placeholder_text(provenance[source_key], fields[source_key], values)
        if text or prints_source:
            pairs.append(PrintPair(pair.label, text, source_key))
    if g.pair_list_layout or layout == "pair-list":
        return [PrintRow(layout="pair-list", pairs=tuple(pairs), pair_list_layout=g.pair_list_layout)] if pairs else []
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
    return rows


def _unrepresented_source_rows(
    g: Group, rows: list[PrintRow], values: Mapping[str, Any], provenance: Mapping[str, dict[str, Any]]
) -> list[PrintRow]:
    """値の行に表れず、出どころに印刷に出すものがある項目を、項目ごとの行にする。"""
    if any(row.source_keys is None and not row.pairs for row in rows):
        return []  # まとまり全体を表す行がある
    represented = {key for row in rows for key in row.source_keys or ()}
    represented.update(pair.source_key for row in rows for pair in row.pairs)
    return [
        PrintRow(
            field.short,
            _field_text(field, values) or _source_placeholder_text(provenance[field.key], field, values),
            _field_layout(field),
            source_keys=(field.key,),
        )
        for field in g.fields
        if field.key in provenance and field.key not in represented
        and _prints_source(provenance[field.key], field, values)
    ]


def _with_group_label(label: str, rows: list[PrintRow]) -> list[PrintRow]:
    """まとまりの名前を、空でなければ必ず印刷に出す。

    名前の無い項目ペア1行なら、その行の名前にする。それ以外（複数の行、名前を持つ行、
    段落・組の一覧）は、行の上の見出しにする。
    """
    if not label or not rows:
        return rows
    if len(rows) == 1 and not rows[0].label and rows[0].layout not in ("paragraph", "pair-list"):
        return [replace(rows[0], label=label)]
    return [PrintRow(text=label, layout="subheading"), *rows]


def print_group_rows(
    g: Group, values: dict[str, Any], provenance: dict[str, dict[str, Any]] | None = None
) -> list[PrintRow]:
    """まとまり1件を既定の規則で印刷行に変換する。

    名前を出すかどうかは g.label だけで決まる。layout・formatter の結果の形・値の有無・
    出どころの有無は、名前を捨てたり別の名前に差し替えたりしない。
    """
    provenance = provenance or {}
    layout = g.layout or ("multiline" if any(f.kind == "textarea" for f in g.fields) else "inline")
    if g.formatter is None:
        rows = _field_rows(g, values, provenance, layout)
    else:
        formatted = g.formatter(values, {field.key: field for field in g.fields})
        rows = _formatted_rows(g, formatted, values, provenance, layout)
    rows += _unrepresented_source_rows(g, rows, values, provenance)
    rows = _with_provenance(rows, g, provenance, values)
    return _with_subheading(g, _with_group_label(g.label, rows))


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
        sections.append(RenderedPrintSection(
            section.title, tuple(print_rows(section, values, provenance)), section.pair_list_layout,
        ))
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
    era = _era_year(parsed)
    return {
        "year": str(parsed.year),
        "month": str(parsed.month),
        "day": str(parsed.day),
        "weekday": f"({_WEEKDAYS[parsed.weekday()]})",
        "weekday_name": _WEEKDAYS[parsed.weekday()],
        "era_year": f"{era[0]}{era[1]}年" if era else f"{parsed.year}年",
        "md": f"{parsed.month}/{parsed.day}",
        "ymd": f"{parsed.year}年{parsed.month}月{parsed.day}日",
    }[part]
