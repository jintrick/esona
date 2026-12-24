"""印刷・一覧用の共通表示整形。

帳票種別を問わない既定の表示ルールと印刷行組み立てを定義する。
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import replace
from typing import Any, Mapping

from app.forms.print_layout import (
    DISEASE_RECORD_FIELDS, DISEASE_RECORD_SOURCES, PrintField as Field, PrintForm, PrintPart,
    NamedPrintList, PrintChoice, PrintNode, RenderedNamedPrintList, RenderedPrintPart, RenderedPrintRecord,
)
from app.forms.provenance import format_source_for_field


_ERAS = (
    ("令和", dt.date(2019, 5, 1)),
    ("平成", dt.date(1989, 1, 8)),
    ("昭和", dt.date(1926, 12, 25)),
    ("大正", dt.date(1912, 7, 30)),
)


def resident_print_context(basic, diseases, onset):
    return {
        "resident-name": basic.get("name") or "",
        "resident-kana": basic.get("kana") or "",
        "resident-birth-date": wareki(basic.get("birth_date")),
        "resident-age": basic.get("age"),
        "resident-sex": basic.get("sex") or "",
        "resident-care-level": basic.get("care_level") or "",
        "resident-address": basic.get("address") or "",
        "key-person-name": basic.get("key_person_name") or "",
        "key-person-relationship": basic.get("key_person_relationship") or "",
        "key-person-phone-1": basic.get("key_person_phone_1") or "",
        "key-person-phone-2": basic.get("key_person_phone_2") or "",
        **{
            key: [
                {DISEASE_RECORD_FIELDS[0][0]: disease.get("name") or "",
                 DISEASE_RECORD_FIELDS[1][0]: onset(disease)}
                for disease in diseases if disease.get("kind") == kind
            ] for key, _label, kind in DISEASE_RECORD_SOURCES
        },
    }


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
    if value is None or value == "" or value == [] or value == ():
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


def format_transport(method: Any, note: Any) -> str:
    """連絡文の送迎・退所手段。手段の後ろに付記を括弧で付け、「その他」は付記だけを出す。"""
    method = str(method or "").strip()
    note = str(note or "").strip()
    if method == "その他":
        return note or "その他"
    if method and note:
        return f"{method}({note})"
    return method


def _clock_of(value: Any) -> tuple[int, int] | None:
    """時刻文字列（h:mm か h:mm:ss）を（時, 分）にする。形か範囲が合わなければ None。"""
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", str(value).strip())
    if not match:
        return None
    hour, minute = int(match[1]), int(match[2])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def format_short_time(value: Any) -> str:
    """時刻文字列を先頭ゼロなしの h:mm 形式にする。解析できない場合はそのまま返す。"""
    if value in (None, "", [], False):
        return ""
    clock = _clock_of(value)
    if clock is None:
        return str(value).strip()
    return f"{clock[0]}:{clock[1]:02d}"


def _choices(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    return (value,) if isinstance(value, str) else tuple(value)


def _cell_value(field: Field, values: Mapping[str, Any]) -> str | tuple[str, ...]:
    """欄の値を文字列にし、複数選択は値の並びを返す。単位は付けない。"""
    value = values.get(field.key)
    if field.kind == "multi":
        return _choices(value)
    if field.kind == "number":
        return "" if value is None or value == "" or value == [] else str(value)
    rendered = display(field, value)
    if field.kind == "text" and field.unit and rendered:
        # 単位付きの自由記述（下剤の日数「3日」等）は、後続の _unit_of で単位を別要素にするため数字直後の末尾単位を除く。
        return re.sub(rf"(?<=\d){re.escape(field.unit)}$", "", rendered.strip())
    return rendered


def field_text(field: Field, values: Mapping[str, Any]) -> str | tuple[str, ...]:
    """欄の値の文字。_cell_value と同じ。ただし時刻は h:mm にする。"""
    if field.kind == "time":
        return format_short_time(values.get(field.key))
    return _cell_value(field, values)


def _provenance_placeholder(item: Mapping[str, Any]) -> str:
    return {
        "missing": "記録なし",
        "empty": "空欄",
        "unreadable": "読取不可",
    }.get(item.get("status"), "")


def expand_rows(
    nodes: tuple[PrintNode, ...], fields: Mapping[str, Any], values: Mapping[str, Any], row_values: dict[str, Any],
) -> tuple[PrintNode, ...]:
    """rows_key を持つ節を行の数だけ繰り返す。各行の欄の値は、行ごとの名前で row_values に入れる。

    選択肢の印（choices）には保存した値を、それ以外には印刷の文字（field_text）を使う。
    """
    result: list[PrintNode] = []
    for node in nodes:
        if not node.rows_key:
            result.append(replace(node, children=expand_rows(node.children, fields, values, row_values)))
            continue
        definition = fields[node.rows_key]
        rows = values.get(node.rows_key) or ()
        for index in range(max(len(rows), node.minimum_rows)):
            row = rows[index] if index < len(rows) else {}
            prefix = f"{node.rows_key}-{index}-"
            for item in definition.row_fields:
                row_values[prefix + item.key] = field_text(item, row)
                row_values[f"{prefix}{item.key}.raw"] = row.get(item.key)
            result.append(_bind_row(node, index + 1, prefix, row))
    return tuple(result)


def _bind_row(node: PrintNode, number: int, prefix: str, row: Mapping[str, Any]) -> PrintNode:
    """1行分の節。参照先をその行の値にし、when と state には行の値を重ねて渡す。

    複数選択の値を指す節は、選ばれた値だけの選択肢の節にし、値を1つずつ別の要素で出す。
    """
    selected = row.get(node.value_key)
    if not node.choices and isinstance(selected, (list, tuple)):
        node = replace(node, choices=tuple(PrintChoice(value, value) for value in selected), choice_display="selected")
    suffix = ".raw" if node.choices else ""
    when, state = node.when, node.state
    return replace(
        node,
        rows_key="",
        minimum_rows=0,
        identifier=node.identifier.replace("{row}", str(number)),
        value_key=f"{prefix}{node.value_key}{suffix}" if node.value_key else "",
        choices=tuple(
            replace(choice, detail=replace(choice.detail, value_key=prefix + choice.detail.value_key))
            if choice.detail else choice
            for choice in node.choices
        ),
        when=None if when is None else lambda values: when({**values, **row}),
        state=None if state is None else lambda values: state({**values, **row}),
        children=tuple(_bind_row(child, number, prefix, row) for child in node.children),
    )


def render_print_part(
    part: PrintPart,
    fields: Mapping[str, Field],
    values: Mapping[str, Any],
    provenance: Mapping[str, dict[str, Any]],
) -> RenderedPrintPart:
    """Resolve one named part without dropping empty or conditionally hidden values."""
    hidden = (
        (part.visible_when is not None and not part.visible_when(values))
        or ((part.value_key or part.record_source) in values.get("_print_hidden_fields", ())
            and not part.show_when_input_hidden)
    )
    common = {"key": part.key, "label": part.label, "part": part.part, "hidden": hidden}
    if part.children:
        state_value = values.get(part.state_key) if part.state_key else None
        children = []
        for child in part.children:
            if isinstance(child, NamedPrintList):
                items = tuple(replace(render_print_part(item, fields, values, provenance), part=child.part)
                              for item in child.items)
                items = tuple(
                    replace(item, children=tuple(
                        replace(member, hidden=True) if member.part != "presence" else member
                        for member in item.children
                    )) if item.state == "none" else item
                    for item in items
                )
                if state_value == "なし" or state_value is False:
                    items = tuple(replace(item, hidden=True) for item in items)
                children.append(RenderedNamedPrintList(child.part, items))
            else:
                children.append(render_print_part(child, fields, values, provenance))
        children = tuple(children)
        state = "none" if state_value == "なし" or state_value is False else (
            "filled" if any(child.has_content for child in children)
            else "empty"
        )
        result = RenderedPrintPart(**common, children=children, state=state)
        return replace(result, hidden=not result.has_content)
    if part.records is not None:
        source_field = fields.get(part.record_source)
        if source_field is not None and source_field.kind == "rows":
            row_fields = {item.key: Field(item) for item in source_field.row_fields}
            records = tuple(
                RenderedPrintRecord(f"{part.key}-{index}", tuple(
                    replace(
                        render_print_part(child, row_fields, {
                            **row, "_print_external_keys": values.get("_print_external_keys", set()),
                        }, {}),
                        key=f"{part.key}-{index}-{child.key}", part=child.part or child.key,
                    )
                    for child in part.records[0]
                ))
                for index, row in enumerate(values.get(part.record_source) or (), 1)
            )
        elif part.record_source:
            record_fields = {key: {field for field, _label in DISEASE_RECORD_FIELDS}
                             for key, _label, _kind in DISEASE_RECORD_SOURCES}
            if part.record_source not in record_fields or part.record_source not in values:
                raise ValueError(f"未知の印刷記録: {part.record_source}")
            for child in part.records[0]:
                for item in child.walk():
                    if item.external and item.literal is None and item.value_key not in record_fields[part.record_source]:
                        raise ValueError(f"未知の印刷外部値: {item.value_key}")
            records = tuple(
                RenderedPrintRecord(f"{part.key}-{index}", tuple(
                    replace(
                        render_print_part(child, fields, {
                            **values, **record,
                            "_print_external_keys": values["_print_external_keys"] | record_fields[part.record_source],
                        }, provenance),
                        key=f"{part.key}-{index}-{child.key}", part=child.part or child.key,
                    )
                    for child in part.records[0]
                ))
                for index, record in enumerate(values.get(part.record_source) or (), 1)
            )
        else:
            records = tuple(
                RenderedPrintRecord(f"{part.key}-{index}", tuple(
                    render_print_part(child, fields, values, provenance) for child in record
                ))
                for index, record in enumerate(part.records, 1)
            )
        state = "filled" if any(record.has_content for record in records) else "empty"
        result = RenderedPrintPart(**common, records=records, state=state)
        return replace(result, hidden=not result.has_content)

    if part.external and part.literal is None and part.value_key not in values.get("_print_external_keys", ()):
        raise ValueError(f"未知の印刷外部値: {part.value_key}")
    if part.ruby_key and part.ruby_key not in values.get("_print_external_keys", ()):
        raise ValueError(f"未知の印刷外部値: {part.ruby_key}")
    ruby = str(values.get(part.ruby_key) or "") if part.ruby_key else None
    value = part.literal if part.literal is not None else values.get(part.value_key)
    field = fields.get(part.value_key)
    if field is None and not part.external:
        raise ValueError(f"印刷配置が存在しない項目を参照しています: {part.value_key}")
    reference = ""
    source_state = ""
    unit = part.unit or (field.unit if field else "")
    if value is None or value == "" or value == [] or value == ():
        rendered: str | tuple[str, ...] = ""
        state = "empty"
        unit = ""
        source = provenance.get(part.value_key)
        if source and field and _prints_source(source, field, values):
            if source.get("reference_value") not in (None, ""):
                reference = str(source["reference_value"])
            else:
                source_state = _provenance_placeholder(source) or "空欄"
    elif field and field.kind == "check":
        state = "unchecked" if value is False else "filled"
        rendered = part.unchecked if value is False else part.checked
    elif field:
        field = replace(field, print_unit=part.unit or field.print_unit)
        rendered = field_text(field, values)
        state = "none" if value == "なし" else "filled"
        unit = _unit_of(field, rendered)
    elif isinstance(value, (tuple, list)):
        rendered = tuple(str(item) for item in value)
        state = "filled"
    else:
        rendered = str(value)
        state = "none" if value == "なし" else "filled"
    if part.formatter and state == "filled":
        rendered = part.formatter(rendered)
    return RenderedPrintPart(
        **common, value=rendered, unit=unit, state=state,
        reference=reference, source_state=source_state, ruby=ruby, suffix=part.suffix,
    )


def _source_note(item: dict[str, Any], field: Field, values: Mapping[str, Any]) -> str:
    return format_source_for_field(item, values.get(field.key), field.kind)


def _prints_source(item: dict[str, Any], field: Field, values: Mapping[str, Any]) -> bool:
    """出どころに、印刷に出すもの（出どころの文字か reference_value）があるか。

    Access から移した記録などは出どころの文字を出さない（ADR 0011）。そうした出どころは、
    reference_value を運ばない限り、行を足す理由にしない。
    """
    return bool(_source_note(item, field, values)) or item.get("reference_value") not in (None, "")


def _unit_of(field: Field, value: str | tuple[str, ...]) -> str:
    """値に付ける単位。自由記述の値は、数字で終わるときだけ単位を付ける。"""
    if not (field.unit and isinstance(value, str) and value):
        return ""
    return field.unit if field.kind != "text" or value[-1].isdigit() else ""


_WEEKDAYS = "月火水木金土日"


def format_print_time(value: Any) -> str:
    """A time value in the legacy report wording, independent of its layout."""
    match = re.match(r"^(\d{1,2}):(\d{2})", str(value or ""))
    return f"{int(match[1])} 時　{int(match[2])} 分" if match else ""


def format_print_time_parts(value: Any) -> tuple[str, str]:
    """Return hour and minute separately for semantic print nodes."""
    match = re.match(r"^(\d{1,2}):(\d{2})", str(value or ""))
    return (str(int(match[1])), str(int(match[2]))) if match else ("", "")


def format_12h_time(value: Any) -> tuple[str, str]:
    """時刻を、旧 Excel と同じく「AM/PM」と「h:mm」（先頭ゼロなし・12時間制）の2つに分ける。

    読めない時刻は、AM/PM を空にして元の文字を返す。空なら両方とも空。
    """
    if value in (None, "", [], False):
        return ("", "")
    clock = _clock_of(value)
    if clock is None:
        return ("", str(value).strip())
    hour, minute = clock
    return ("AM" if hour < 12 else "PM", f"{hour % 12 or 12}:{minute:02d}")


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
        "era_name": era[0] if era else "",
        "era_year_number": str(era[1]) if era else str(parsed.year),
        "md": f"{parsed.month}/{parsed.day}",
        "ymd": f"{parsed.year}年{parsed.month}月{parsed.day}日",
    }[part]
