"""Shared types for report sections and semantic print structure.

Forms declare content and grouping here. CSS owns the printed page geometry and
appearance.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping, Sequence

if TYPE_CHECKING:
    from app.forms.form_schema import FormSchema, FieldDefinition


@dataclass(frozen=True)
class PrintPart:
    """A named report value, collection of parts, or sequence of records."""

    key: str
    label: str
    value_key: str = ""
    children: tuple[PrintPart | NamedPrintList, ...] = ()
    records: tuple[tuple[PrintPart, ...], ...] | None = None
    record_source: str = ""
    external: bool = False
    part: str = ""
    unit: str = ""
    checked: str = "あり"
    unchecked: str = "なし"
    literal: tuple[str, ...] | None = None
    formatter: Callable[[Any], Any] | None = None
    state_key: str = ""
    ruby_key: str = ""
    suffix: str = ""
    visible_when: Callable[[Mapping[str, Any]], bool] | None = None
    show_when_input_hidden: bool = False

    def __post_init__(self) -> None:
        if not self.key or not self.label:
            raise ValueError("印刷部品には識別子と名前が必要です")
        if sum((bool(self.value_key), bool(self.children), self.records is not None)) != 1:
            raise ValueError(f"印刷部品の中身は1種類にしてください: {self.key}")
        if self.record_source and (self.records is None or len(self.records) != 1):
            raise ValueError(f"繰り返し元には1件分の部品が必要です: {self.key}")

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()
        for record in self.records or ():
            for child in record:
                yield from child.walk()


@dataclass(frozen=True)
class NamedPrintList:
    part: str
    items: tuple[PrintPart, ...]

    def __post_init__(self) -> None:
        if (not self.part or not self.items or any(
            not item.children or any(isinstance(child, NamedPrintList) for child in item.children)
            for item in self.items
        )):
            raise ValueError("名前付き一覧には役割と子部品を持つ部品が必要です")

    def walk(self):
        for item in self.items:
            yield from item.walk()


@dataclass(frozen=True)
class RenderedNamedPrintList:
    part: str
    items: tuple[RenderedPrintPart, ...]
    is_named_list: bool = True

    @property
    def has_content(self) -> bool:
        return any(item.has_content for item in self.items)


@dataclass(frozen=True)
class RenderedPrintRecord:
    key: str
    children: tuple[RenderedPrintPart, ...]

    @property
    def has_content(self) -> bool:
        return any(child.has_content for child in self.children)


@dataclass(frozen=True)
class RenderedPrintPart:
    key: str
    label: str
    value: str | tuple[str, ...] = ""
    children: tuple[RenderedPrintPart | RenderedNamedPrintList, ...] = ()
    records: tuple[RenderedPrintRecord, ...] | None = None
    part: str = ""
    unit: str = ""
    state: str = "empty"
    reference: str = ""
    source_state: str = ""
    hidden: bool = False
    ruby: str | None = None
    suffix: str = ""
    is_named_list: bool = False

    @property
    def has_content(self) -> bool:
        if self.hidden:
            return False
        if self.children:
            return any(child.has_content for child in self.children
                       if self.state != "none" or child.part == "presence")
        if self.records is not None:
            return any(record.has_content for record in self.records)
        return bool(self.reference or self.source_state or (
            self.state != "empty" and not (self.state == "unchecked" and self.value == "")
        ))


def value_part(key: str, label: str, **options: Any) -> PrintPart:
    return PrintPart(key, label, value_key=key, **options)


def group_part(key: str, label: str, *children: PrintPart | NamedPrintList, **options: Any) -> PrintPart:
    return PrintPart(key, label, children=children, **options)


def named_print_list(part: str, *items: PrintPart) -> NamedPrintList:
    return NamedPrintList(part, items)


def rows_part(key: str, label: str, *parts: PrintPart) -> PrintPart:
    """可変行 key を、行の数だけ parts を繰り返して出す部品。parts の value_key は行の欄のキー。"""
    return PrintPart(key, label, records=(parts,), record_source=key)


def resident_part(*extra: PrintPart, show_address: bool = False) -> PrintPart:
    identity = (
        value_part("resident-name", "氏名", external=True, ruby_key="resident-kana", suffix="様"),
        value_part("resident-birth-date", "生年月日", external=True),
        value_part("resident-age", "年齢", external=True, unit="歳"),
        value_part("resident-sex", "性別", external=True),
        value_part("resident-care-level", "要介護度", external=True),
    )
    address = (value_part("resident-address", "住所", external=True),) if show_address else ()
    return group_part("resident", "利用者", *identity, *address, *extra)


def keyperson_part() -> PrintPart:
    return group_part("key-person", "キーパーソン", *(
        value_part(key, label, external=True) for key, label in (
            ("key-person-name", "氏名"), ("key-person-relationship", "続柄"),
            ("key-person-phone-1", "連絡先①"), ("key-person-phone-2", "連絡先②"),
        )
    ))


DISEASE_RECORD_FIELDS = (("name", "病名"), ("onset", "発症時期"))
DISEASE_RECORD_SOURCES = (("current-diseases", "現病名", "current"),
                          ("past-diseases", "既往歴", "past"))


def diseases_part() -> tuple[PrintPart, ...]:
    return tuple(
        PrintPart(key, label, records=(tuple(
            value_part(field, field_label, external=True) for field, field_label in DISEASE_RECORD_FIELDS
        ),), record_source=key)
        for key, label, _kind in DISEASE_RECORD_SOURCES
    )


@dataclass(frozen=True)
class PrintChoiceDetail:
    value_key: str
    prefix: str = ""
    suffix: str = ""
    empty_text: str = ""


@dataclass(frozen=True)
class PrintChoice:
    value: Any
    label: str
    detail: PrintChoiceDetail | None = None


@dataclass(frozen=True)
class PrintNode:
    """Semantic print content and grouping, with no page geometry or styling."""

    role: str
    label: str = ""
    value_key: str = ""
    text: str = ""
    choices: tuple[PrintChoice, ...] = ()
    choice_display: Literal["all", "selected"] = "all"
    children: tuple[PrintNode, ...] = ()
    when: Callable[[Mapping[str, Any]], bool] | None = None
    identifier: str = ""
    label_suffix: str = ""
    value_prefix: str = ""
    value_suffix: str = ""
    state: Callable[[Mapping[str, Any]], str] | None = None
    # 可変行の項目キー。指定した節は行の数だけ繰り返し（printing.expand_rows）、中の value_key は行の欄のキーになる。
    # identifier の `{row}` は 1 からの行番号になる。
    rows_key: str = ""
    # 行が足りなければ、空の行でこの数まで補う。
    minimum_rows: int = 0

    def selects(self, values: Mapping[str, Any], choice: PrintChoice) -> bool:
        """Check a scalar or multi-select value using the same shared renderer path."""
        selected = values.get(self.value_key)
        if isinstance(selected, (list, tuple, set)):
            return choice.value in selected
        return selected == choice.value


def _field_node(definition: FieldDefinition) -> PrintNode:
    """項目の種類に合う、既定の印刷の節。"""
    key = definition.key
    if definition.kind in ("choice", "multi"):
        choices = tuple(PrintChoice(value, value) for value in definition.options)
        return PrintNode("choices", label=definition.label, value_key=key, choices=choices)
    if definition.kind == "check":
        return PrintNode("choices", label=definition.label, value_key=key,
                         choices=(PrintChoice(True, definition.label),))
    return PrintNode("value", label=definition.label, value_key=key)


def print_structure_from_fields(
    schema: FormSchema,
    sections: Sequence[tuple[str, Sequence[str]]],
    *,
    additional_nodes_by_section: Mapping[str, Sequence[PrintNode]] | None = None,
) -> tuple[PrintNode, ...]:
    """Build the shared field-and-section print structure from a form's declarations."""
    additional = additional_nodes_by_section or {}
    section_titles = {title for title, _field_keys in sections}
    unknown_sections = set(additional) - section_titles
    if unknown_sections:
        raise ValueError(f"印刷項目の追加先区分がありません: {', '.join(sorted(unknown_sections))}")

    result = []
    for title, field_keys in sections:
        children = []
        for key in field_keys:
            if key not in schema.all_fields:
                raise ValueError(f"印刷配置が存在しない項目を参照しています: {schema.key}.{key}")
            definition = schema.all_fields[key]
            if definition.kind == "rows":
                children.append(PrintNode("row", identifier=f"{key}-row-{{row}}", rows_key=key, children=tuple(
                    PrintNode("cell", identifier=f"{key}-{{row}}-{item.key}", children=(_field_node(item),))
                    for item in definition.row_fields
                )))
            else:
                children.append(_field_node(definition))
        children.extend(additional.get(title, ()))
        result.append(PrintNode("section", label=title, children=tuple(children)))
    return tuple(result)


def date_print_nodes(
    value_prefix: str,
    label: str = "",
    *,
    include_year: bool = True,
    include_era: bool = False,
    named_parts: tuple[str, ...] = (),
    identifier_base: str = "",
    when: Callable[[Mapping[str, Any]], bool] | None = None,
) -> tuple[PrintNode, ...]:
    """Build the shared semantic date parts used by printed forms.

    include_era は、元号名（`<prefix>_era_name`）を年の前に出し、年は元号の年（`<prefix>_era_year_number`）にする。
    named_parts に挙げた部分（era・year・month・day・weekday）の値は、`<identifier_base>-<部分>` の名前を持つ。
    名前を持つ値は CSS が並びの位置によらず指せる。単位と文字は名前を持たない。
    """
    if include_era and not include_year:
        raise ValueError("元号を出すには年も出す必要があります")
    if named_parts and not identifier_base:
        raise ValueError("名前を付けるには識別子の基になる名前が必要です")

    def value(part: str, key: str) -> PrintNode:
        identifier = f"{identifier_base}-{part}" if part in named_parts else ""
        return PrintNode("value", identifier=identifier, value_key=key, when=when)

    nodes = [PrintNode("text", text=label)] if label else []
    if include_era:
        nodes.append(value("era", f"{value_prefix}_era_name"))
    parts = ("year", "month", "day") if include_year else ("month", "day")
    units = {"year": "年", "month": "月", "day": "日"}
    for part in parts:
        key = f"{value_prefix}_era_year_number" if include_era and part == "year" else f"{value_prefix}_{part}"
        nodes.append(value(part, key))
        nodes.append(PrintNode("unit", text=units[part], when=when))
    return tuple(nodes)


def date_print_cell(
    identifier: str,
    value_prefix: str,
    source_key: str,
    label: str,
    *,
    include_year: bool = True,
    include_era: bool = False,
    include_weekday: bool = False,
    named_parts: tuple[str, ...] = (),
    shown_when: Callable[[Mapping[str, Any]], bool] | None = None,
) -> PrintNode:
    """日付の欄。source_key に値があり shown_when を満たすときだけ、年月日と単位を出す。

    named_parts の部分の値は、`<identifier>-<部分>` の名前を持つ（weekday を含められる）。
    """
    def has_value(values: Mapping[str, Any]) -> bool:
        return bool(values.get(source_key)) and (shown_when is None or shown_when(values))

    children = list(date_print_nodes(
        value_prefix, label, include_year=include_year, include_era=include_era,
        named_parts=named_parts, identifier_base=identifier, when=has_value,
    ))
    if include_weekday:
        weekday = f"{identifier}-weekday" if "weekday" in named_parts else ""
        children.append(PrintNode(
            "value", identifier=weekday, value_key=f"{value_prefix}_weekday", when=has_value,
        ))
    return PrintNode("cell", identifier=identifier, children=tuple(children))


def time_print_cell(
    identifier: str,
    value_prefix: str,
    source_key: str,
    label: str = "",
    *,
    shown_when: Callable[[Mapping[str, Any]], bool] | None = None,
    wrap_parens: bool = False,
) -> PrintNode:
    """「時」「分」の欄。source_key に値があり shown_when を満たすときだけ、時刻を出す。"""
    def has_value(values: Mapping[str, Any]) -> bool:
        return bool(values.get(source_key)) and (shown_when is None or shown_when(values))

    children = []
    if wrap_parens:
        children.append(PrintNode("text", text="("))
    if label:
        children.append(PrintNode("text", text=label))
    children.extend((
        PrintNode("value", value_key=f"{value_prefix}_hour", when=has_value),
        PrintNode("unit", text="時", when=has_value),
        PrintNode("value", value_key=f"{value_prefix}_minute", when=has_value),
        PrintNode("unit", text="分", when=has_value),
    ))
    if wrap_parens:
        children.append(PrintNode("text", text="）"))
    return PrintNode("cell", identifier=identifier, children=tuple(children))


@dataclass(frozen=True)
class PrintField:
    definition: FieldDefinition
    print_unit: str = ""

    @property
    def unit(self) -> str:
        return self.print_unit or self.definition.unit

    def __getattr__(self, name: str):
        return getattr(self.definition, name)

@dataclass(frozen=True)
class PrintDocument:
    parts: tuple[RenderedPrintPart, ...] = ()
    structure: tuple[PrintNode, ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict)
    identifier: str = ""
    complete_structure: bool = False
    header_value: str = ""
    callout_value: str = ""


@dataclass(frozen=True)
class PrintForm:
    schema: FormSchema
    sections: tuple[PrintPart, ...]
    all_fields: dict[str, PrintField]
    print_title: str = ""
    print_title_field: str = ""
    print_callout_field: str = ""
    show_writer: bool = False
    show_resident_basic: bool = True
    stylesheets: tuple[str, ...] = ()

    def __getattr__(self, name: str):
        return getattr(self.schema, name)


def resolve(
    schema: FormSchema,
    sections: tuple[PrintPart, ...] | None = None,
    *,
    print_title: str = "",
    print_title_field: str = "",
    print_callout_field: str = "",
    show_writer: bool = False,
    show_resident_basic: bool = True,
    stylesheets: tuple[str, ...] = (),
) -> PrintForm:
    """Resolve report parts against the schema and preserve field metadata."""
    all_fields = {item.key: PrintField(item) for item in schema.fields}
    for role, key in (
        ("印刷タイトル欄", print_title_field),
        ("左上枠欄", print_callout_field),
    ):
        if key and key not in all_fields:
            raise ValueError(f"{role}が存在しない項目を参照しています: {schema.key}.{key}")

    reserved = {"written_on", "writer_floor", "writer", print_title_field, print_callout_field}
    row_definitions = {item.key: item for item in schema.fields if item.kind == "rows"}

    def default_part(item: FieldDefinition) -> PrintPart:
        if item.kind == "rows":
            return rows_part(item.key, item.label, *(value_part(sub.key, sub.label) for sub in item.row_fields))
        return value_part(item.key, item.label)

    def outer_parts(parts: Sequence[PrintPart]):
        """parts の中の部品を順にたどる。可変行の中の部品は、行の欄を指すので含めない。"""
        for part in parts:
            yield part
            if part.record_source in row_definitions:
                continue
            for child in part.children:
                yield from outer_parts(child.items if isinstance(child, NamedPrintList) else (child,))
            for record in part.records or ():
                yield from outer_parts(record)

    if sections is None:
        parts = tuple(default_part(item) for item in schema.fields if item.key not in reserved)
        sections = (group_part("fields", "項目", *parts),) if parts else ()
    if sections and show_resident_basic and not any(part.key == "resident" for part in sections):
        sections = (resident_part(), *sections)

    def check_parts(parts: Sequence[PrintPart]) -> None:
        for part in outer_parts(parts):
            if part.record_source in row_definitions:
                row_field_keys = {sub.key for sub in row_definitions[part.record_source].row_fields}
                for item in (node for child in part.records[0] for node in child.walk()):
                    if item.value_key and item.value_key not in row_field_keys:
                        raise ValueError(
                            f"印刷配置が存在しない行の欄を参照しています: "
                            f"{schema.key}.{part.record_source}.{item.value_key}"
                        )
            if part.value_key and not part.external and part.value_key not in all_fields:
                raise ValueError(f"印刷配置が存在しない項目を参照しています: {schema.key}.{part.value_key}")
            if part.state_key and part.state_key not in all_fields:
                raise ValueError(f"印刷状態が存在しない項目を参照しています: {schema.key}.{part.state_key}")

    check_parts(sections)
    if sections:
        def declared_keys(parts: Sequence[PrintPart]) -> set[str]:
            result: set[str] = set()
            for part in outer_parts(parts):
                if part.record_source in row_definitions:
                    result.add(part.record_source)
                result.add(part.key)
                if not part.external:
                    result.add(part.value_key)
            return result

        declared = declared_keys(sections) | reserved
        missing = tuple(default_part(item) for item in schema.fields if item.key not in declared)
        if missing:
            sections += (group_part("other", "その他", *missing),)
    return PrintForm(
        schema=schema,
        sections=sections,
        all_fields=all_fields,
        print_title=print_title or schema.title,
        print_title_field=print_title_field,
        print_callout_field=print_callout_field,
        show_writer=show_writer,
        show_resident_basic=show_resident_basic,
        stylesheets=stylesheets,
    )
