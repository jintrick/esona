"""可変行（kind="rows"）の値の読み取りと、画面に渡す形への変換。

値は行の辞書（欄のキー → 値）の並びで、どの行も全部の欄のキーを持つ。何も書いていない行は持たない。
送信名と誤りのキーは `項目キー-行番号-欄のキー`（app/forms/form_schema.py の row_error_key）。
画面の部品は ui.form_rows と app/static/js/form-rows.js（docs/ui-guidelines.md 6.11）。
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from app.forms import input_layout, print_layout
from app.forms.definition import FormDefinition
from app.forms.form_rows import FormRow, FormRows
from app.forms.form_schema import FieldDefinition, parse_row_error_key, row_error_key


def empty_row(definition: FieldDefinition) -> dict[str, Any]:
    return {
        item.key: [] if item.kind == "multi" else False if item.kind == "check" else None
        for item in definition.row_fields
    }


def is_blank_row(row: Mapping[str, Any]) -> bool:
    """何も書いていない行か。数の 0 は書いた値とする（`0 == False` なので `is` で比べる）。"""
    return all(value is None or value is False or value == "" or value == [] for value in row.values())


def _indexes(definition: FieldDefinition, data: Mapping[str, Any]) -> list[int]:
    pattern = re.compile(rf"{re.escape(definition.key)}-(\d+)-")
    return sorted({int(match[1]) for name in data.keys() if (match := pattern.match(name))})


def has_rows(definition: FieldDefinition, data: Mapping[str, Any]) -> bool:
    """送信に、この可変行の欄が1つでもあるか。"""
    return bool(_indexes(definition, data))


def read_rows(
    definition: FieldDefinition,
    data: Mapping[str, Any],
    read_value: Callable[[FieldDefinition, Any], tuple[Any, str | None, Any, bool]],
) -> tuple[list[dict[str, Any]], list[tuple[str, str]], list[dict[str, Any]]]:
    """送信値を行の並びにする。戻り値は (保存する行, (誤りのキー, 文言) の並び, 再表示する行)。

    行は番号順に読み、何も書いていない行を捨てて詰める。誤りのキーの行番号は、詰めた後のもの。
    再表示する行は、読めなかった欄を打ったままの文字にする。
    """
    rows: list[dict[str, Any]] = []
    display_rows: list[dict[str, Any]] = []
    errors: list[tuple[str, str]] = []
    for number in _indexes(definition, data):
        row, display = {}, {}
        messages: list[tuple[str, str]] = []
        for item in definition.row_fields:
            proxy = replace(item, key=row_error_key(definition.key, number, item.key))
            converted, message, raw, _failed = read_value(proxy, data)
            row[item.key] = converted
            display[item.key] = converted
            if message is not None:
                messages.append((item.key, message))
                display[item.key] = raw
        if not messages and is_blank_row(row):
            continue
        errors.extend((row_error_key(definition.key, len(rows), key), message) for key, message in messages)
        rows.append(row)
        display_rows.append(display)
    return rows, errors, display_rows


def input_rows(
    name: str,
    columns: Sequence[Any],
    rows: Sequence[Mapping[str, Any]] | None,
    errors: Mapping[str, Sequence[str]],
) -> FormRows:
    """入力画面の ui.form_rows に渡す形。行が無ければ、空の1行を出す。"""
    by_row: dict[int, dict[str, list[str]]] = {}
    for key, messages in errors.items():
        parsed = parse_row_error_key(key)
        if parsed and parsed[0] == name:
            by_row.setdefault(parsed[1], {})[parsed[2]] = list(messages)
    return FormRows(
        name, tuple(columns),
        tuple(FormRow(row, by_row.get(index, {})) for index, row in enumerate(rows or ({},))),
    )


def validate_row_forms(definitions: Mapping[str, FormDefinition]) -> None:
    """可変行の使えない組み合わせや、存在しない行の欄への参照があれば、起動させない。"""
    for key, form in definitions.items():
        rows = {item.key: item for item in form.schema.fields if item.kind == "rows"}
        copy = form.saved_form_copy
        if copy is not None and copy.source_form in definitions:
            source_fields = definitions[copy.source_form].schema.all_fields
            for target, source in copy.fields:
                if target in rows or (source in source_fields and source_fields[source].kind == "rows"):
                    raise ValueError(f"可変行は、ほかの帳票から写せません: {key}.{target}")
        if not rows:
            continue
        if form.wizard:
            raise ValueError(f"ウィザードの帳票では、可変行を使えません: {key}")
        offered = sorted(name for name in rows if form.carry_overrides.get(name) == "offer")
        if offered:
            raise ValueError(f"可変行は前回の文章として出せません: {key}.{', '.join(offered)}")
        input_layout.resolve(form.schema, form.input_sections)
        print_layout.resolve(form.schema, form.print_sections)
        _check_print_rows(key, rows, form.print_structure)
        _check_access_rows(key, rows, form)


def _check_print_rows(key: str, rows: Mapping[str, FieldDefinition], nodes: Sequence[Any],
                      row: FieldDefinition | None = None) -> None:
    for node in nodes:
        current = row
        if node.rows_key:
            if row is not None or node.rows_key not in rows:
                raise ValueError(f"印刷の繰り返しが可変行を指していません: {key}.{node.rows_key}")
            current = rows[node.rows_key]
        if current is not None:
            used = [node.value_key, *(choice.detail.value_key for choice in node.choices if choice.detail)]
            for name in used:
                if name and current.row_field(name) is None:
                    raise ValueError(f"印刷が存在しない行の欄を参照しています: {key}.{current.key}.{name}")
        _check_print_rows(key, rows, node.children, current)


def _check_access_rows(key: str, rows: Mapping[str, FieldDefinition], form: FormDefinition) -> None:
    migration = form.access_migration
    if migration is None:
        return
    for group in migration.row_groups:
        definition = rows.get(group.field)
        if definition is None:
            raise ValueError(f"Accessの対応表が可変行を指していません: {key}.{group.field}")
        for source in (item for row in group.rows for item in row):
            targets = (source.field, source.unknown_field) if source.unknown_field else (source.field,)
            for target in targets:
                if definition.row_field(target) is None:
                    raise ValueError(f"Accessの対応表が存在しない行の欄を指しています: {key}.{group.field}.{target}")
    flat_targets = [
        *(source.field for source in migration.columns),
        *(source.unknown_field for source in migration.columns),
        *(group.field for group in migration.choice_groups),
        *(group.unknown_field for group in migration.choice_groups),
        *(target for split in migration.split_columns for target in split.fields),
        *(parts.field for parts in migration.time_parts),
    ]
    for target in flat_targets:
        if target in rows:
            raise ValueError(f"Accessの可変行は row_groups に指定してください: {key}.{target}")
