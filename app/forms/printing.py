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
    PrintCell,
    PrintItem,
    PrintLine,
    RenderedPrintGroup,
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


def _choices(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    return (value,) if isinstance(value, str) else tuple(value)


def _cell_value(field: Field, values: Mapping[str, Any]) -> str | tuple[str, ...]:
    """欄の値。複数選択は選んだ値の並び、チェックされた項目は定義の状態の文字にする。単位は付けない。"""
    value = values.get(field.key)
    if field.kind == "multi":
        return _choices(value)
    if field.kind == "check" and value:
        return field.checked
    if field.kind == "number":
        return "" if value is None or value == "" or value == [] else str(value)
    rendered = display(field, value)
    if field.kind == "text" and field.unit and rendered:
        # 単位付きの自由記述（下剤の日数「3日」等）は、後続の _unit_of で単位を別要素にするため数字直後の末尾単位を除く。
        return re.sub(rf"(?<=\d){re.escape(field.unit)}$", "", rendered.strip())
    return rendered


def field_text(field: Field, values: Mapping[str, Any]) -> str | tuple[str, ...]:
    """欄の値の文字。_cell_value と同じ。ただし時刻は h:mm にする。帳票固有の formatter もこれを使う。"""
    if field.kind == "time":
        return format_short_time(values.get(field.key))
    return _cell_value(field, values)


def format_field_pairs(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> list[PrintCell]:
    """各項目を、項目の名前を持つ個別の欄にする。"""
    return [
        PrintCell(field.key, field_text(field, values), field.short or field.label)
        for field in fields.values()
    ]


def _provenance_placeholder(item: Mapping[str, Any]) -> str:
    return {
        "missing": "記録なし",
        "empty": "空欄",
        "unreadable": "読取不可",
    }.get(item.get("status"), "")


def _line(cells: list[PrintCell]) -> PrintLine:
    """欄を1行にまとめる。欄に表れない項目の出どころは、別の欄として足せる。"""
    return PrintLine(tuple(cells), covers_group=False)


def format_field_summary(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> PrintLine:
    """値のある項目の欄を1行にまとめる。未チェック（False）の項目も「なし」として出す。"""
    return _line([
        PrintCell(field.key, text)
        for field in fields.values()
        if (text := field_text(field, values))
    ])


def format_date_only(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> PrintLine:
    """まとまりに含まれる日付の欄だけを1行にまとめる。"""
    return _line([
        PrintCell(field.key, text)
        for field in fields.values()
        if field.kind == "date" and (text := field_text(field, values))
    ])


def _field_with_suffix(fields: Mapping[str, Field], suffix: str) -> Field | None:
    matches = [field for key, field in fields.items() if key.endswith(suffix)]
    if len(matches) > 1:
        raise ValueError(f"複数の項目が末尾 {suffix} に一致します")
    return matches[0] if matches else None


def format_other_choice(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> PrintLine:
    """選択項目と「その他」の自由記述を1行にまとめる。選んだ「その他」は選択項目の欄に残す。"""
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
    cells: list[PrintCell] = []
    if selected:
        value = tuple(selected) if choice_field.kind == "multi" else selected[0]
        cells.append(PrintCell(choice_field.key, value))
    other = display(other_field, values.get(other_field.key))
    if other and ("その他" in selected or not selected):
        cells.append(PrintCell(other_field.key, other))
    return _line(cells)


def unchecked_cell(
    key: str, values: Mapping[str, Any], fields: Mapping[str, Field], *, name: str = ""
) -> PrintCell | None:
    """チェックの項目が False なら「なし」の欄を返し、それ以外（True・未入力）は None を返す。"""
    if values.get(key) is not False:
        return None
    return PrintCell(key, field_text(fields[key], values), name)


def unchecked_line(
    key: str,
    values: Mapping[str, Any],
    fields: Mapping[str, Field],
    *,
    line_key: str = "",
    line_name: str = "",
) -> PrintLine:
    """チェックの項目が False なら「なし」の欄を持つ行を返し、それ以外は空行を返す。"""
    cell = unchecked_cell(key, values, fields)
    if cell is None:
        return PrintLine(())
    return PrintLine((cell,), key=line_key, name=line_name)


def format_presence_details(
    values: Mapping[str, Any], fields: Mapping[str, Field]
) -> PrintLine:
    """有無の選択に応じた付随情報を、項目の名前を持つ欄の行にする。"""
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
        if presence.kind == "check" and (
            cell := unchecked_cell(presence.key, values, fields, name=presence.short or presence.label)
        ) is not None:
            return _line([cell])
        absent = not presence_value if presence.kind == "check" else presence_value == "なし"
    if absent:
        return _line([])
    return _line([
        PrintCell(field.key, text, field.short or field.label)
        for field in fields.values()
        if field is not presence and (text := field_text(field, values))
    ])


def _source_note(item: dict[str, Any], field: Field, values: Mapping[str, Any]) -> str:
    return format_source_for_field(item, values.get(field.key), field.kind)


def _prints_source(item: dict[str, Any], field: Field, values: Mapping[str, Any]) -> bool:
    """出どころに、印刷に出すもの（出どころの文字か reference_value）があるか。

    Access から移した記録などは出どころの文字を出さない（ADR 0011）。そうした出どころは、
    reference_value を運ばない限り、行を足す理由にしない。
    """
    return bool(_source_note(item, field, values)) or item.get("reference_value") not in (None, "")


def _source_placeholder_text(item: dict[str, Any], field: Field, values: Mapping[str, Any]) -> str:
    """値の無い項目の代わりに出す文字。

    出どころの文字を出す記録では、reference_value はその文字（「参考値 …」）に含まれるので、
    状態だけを出す。出どころの文字を出さない記録では、reference_value を値として出す。
    """
    reference_value = item.get("reference_value")
    if reference_value not in (None, "") and not _source_note(item, field, values):
        return str(reference_value)
    return _provenance_placeholder(item) or "空欄"


def _field_items(g: Group, values: Mapping[str, Any]) -> list[PrintItem]:
    """formatter の無いまとまりの値を、項目ごとの欄にする。何項目かあれば1行にする。"""
    if len(g.fields) == 1:
        field = g.fields[0]
        value = _cell_value(field, values)
        return [PrintCell(field.key, value)] if value else []
    shown = [
        PrintCell(field.key, value) for field in g.fields
        if (value := _cell_value(field, values))
    ]
    return [_line(shown)] if shown else []


def _stripped(cell: PrintCell) -> PrintCell:
    return replace(cell, value=cell.value.strip()) if isinstance(cell.value, str) else cell


def _formatted_items(
    g: Group, formatted: PrintItem | list[PrintItem], values: Mapping[str, Any],
    provenance: Mapping[str, dict[str, Any]],
) -> list[PrintItem]:
    """formatter の結果から値の無い欄と行を除く。

    値の無い欄でも、出どころに印刷に出すものがあれば残し、参考値か状態を入れる。行の中の欄は
    formatter が出すと決めたものなので除かない。行は、名前が無く欄がすべて空のときだけ除く
    （名前のある行は、名前だけでも記録があることを示す）。
    """
    fields = {field.key: field for field in g.fields}
    entries = [formatted] if isinstance(formatted, (PrintCell, PrintLine)) else list(formatted)
    items: list[PrintItem] = []
    for entry in entries:
        if isinstance(entry, PrintLine):
            cells = tuple(_stripped(cell) for cell in entry.cells)
            if any(cell.value for cell in cells):
                items.append(replace(entry, cells=cells))
            continue
        cell = _stripped(entry)
        if not cell.value:
            item = provenance.get(cell.key)
            if item is None or not _prints_source(item, fields[cell.key], values):
                continue
            cell = _without_value(cell, item, fields[cell.key], values)
        items.append(cell)
    return items


def _without_value(
    cell: PrintCell, item: dict[str, Any], field: Field, values: Mapping[str, Any]
) -> PrintCell:
    """値の無い項目の欄。値は空のまま、参考値か状態の文字を欄の外に持たせる。"""
    reference_value = item.get("reference_value")
    if reference_value not in (None, "") and not _source_note(item, field, values):
        return replace(cell, reference=str(reference_value))
    return replace(cell, state=_provenance_placeholder(item) or "空欄")


def _unrepresented_source_items(
    g: Group, items: list[PrintItem], values: Mapping[str, Any], provenance: Mapping[str, dict[str, Any]]
) -> list[PrintItem]:
    """欄に表れず、出どころに印刷に出すものがある項目の欄を足す。"""
    if any(isinstance(item, PrintLine) and item.covers_group for item in items):
        return []  # まとまり全体を表す行がある
    represented = {
        cell.key
        for item in items
        for cell in (item.cells if isinstance(item, PrintLine) else (item,))
    }
    result: list[PrintItem] = []
    for field in g.fields:
        if (field.key not in provenance or field.key in represented
                or not _prints_source(provenance[field.key], field, values)):
            continue
        cell = PrintCell(field.key, field_text(field, values), field.short)
        if not cell.value:
            cell = _without_value(cell, provenance[field.key], field, values)
        result.append(cell)
    return result


def _with_provenance(
    items: list[PrintItem], group: Group, provenance: Mapping[str, dict[str, Any]], values: Mapping[str, Any]
) -> list[PrintItem]:
    """欄に、その項目の出どころの注記を付ける。行の全部の欄が同じ注記なら、行に1つ付ける。"""
    notes = {
        field.key: _source_note(provenance[field.key], field, values)
        for field in group.fields if field.key in provenance
    }

    def noted(cell: PrintCell) -> PrintCell:
        return replace(cell, note=notes.get(cell.key, ""))

    result: list[PrintItem] = []
    for item in items:
        if isinstance(item, PrintCell):
            result.append(noted(item))
            continue
        cells = tuple(noted(cell) for cell in item.cells)
        common = {cell.note for cell in cells}
        if len(cells) > 1 and len(common) == 1:
            cells = tuple(replace(cell, note="") for cell in cells)
            result.append(replace(item, cells=cells, note=common.pop()))
        else:
            result.append(replace(item, cells=cells))
    return result


def _as_printed(item: PrintItem, group_key: str) -> PrintItem:
    """行に名前（data-print-id）を付ける。値のある欄が1つでも行のままにする。"""
    if not isinstance(item, PrintLine) or item.key or not group_key:
        return item
    return replace(item, key=f"{group_key}-row")


def _unit_of(field: Field, value: str | tuple[str, ...]) -> str:
    """値に付ける単位。自由記述の値は、数字で終わるときだけ単位を付ける。"""
    if not (field.unit and isinstance(value, str) and value):
        return ""
    return field.unit if field.kind != "text" or value[-1].isdigit() else ""


def _with_definition(item: PrintItem, fields: Mapping[str, Field], values: Mapping[str, Any]) -> PrintItem:
    """欄に、定義の単位、名前（無ければ定義の短い名前・ラベル）、未チェック状態を入れる。

    名前を紙に出すか、単位をどう並べるか、未チェックの扱いは CSS が決める。
    """
    if isinstance(item, PrintLine):
        return replace(item, cells=tuple(_with_definition(cell, fields, values) for cell in item.cells))
    field = fields[item.key]
    return replace(
        item,
        name=item.name or field.short or field.label,
        unit=_unit_of(field, item.value),
        unchecked=(field.kind == "check" and values.get(item.key) is False),
    )


def print_group_items(
    g: Group, values: dict[str, Any], provenance: dict[str, dict[str, Any]] | None = None
) -> list[PrintItem]:
    """まとまり1件を既定の規則で欄と行に変換する。"""
    provenance = provenance or {}
    if g.formatter is None:
        items = _field_items(g, values)
    else:
        formatted = g.formatter(values, {field.key: field for field in g.fields})
        items = _formatted_items(g, formatted, values, provenance)
    items += _unrepresented_source_items(g, items, values, provenance)
    fields = {field.key: field for field in g.fields}
    return [
        _with_definition(_as_printed(item, g.key), fields, values)
        for item in _with_provenance(items, g, provenance, values)
    ]


def build_print_sections(form: PrintForm, values: dict[str, Any],
                         provenance: dict[str, dict[str, Any]] | None = None) -> tuple[RenderedPrintSection, ...]:
    """全帳票共通の既定規則で印刷セクション一覧を組み立てる。"""
    sections: list[RenderedPrintSection] = []
    for section in form.sections:
        if not section.printed:
            continue
        if section.when is not None and not section.when(values):
            continue
        if section.hide_when is not None and values.get(section.hide_when[0]) == section.hide_when[1]:
            continue
        notes = tuple(note_list for note_list in section.notes if note_list.items)
        # 値の無いまとまりは出さない。
        groups = tuple(
            RenderedPrintGroup(g.key, g.label, tuple(items))
            for g in section.groups
            if (items := print_group_items(g, values, provenance))
        )
        sections.append(RenderedPrintSection(section.title, section.key, notes, groups))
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
