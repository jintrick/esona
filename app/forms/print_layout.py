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
class PrintCell:
    """1つの項目の値を持つ欄。

    value はその項目の値だけにする。複数選択の項目は、選んだ値の並びにする。name は項目の名前
    （空なら印刷処理が定義の短い名前かラベルを入れる）、reference は値が無いときの参考値、state は
    値が無いときの状態。どれも欄とは別の要素になる。unit は値の単位で、
    印刷処理が定義から入れる（value には含めない）。欄の中で値とは別の要素になる。unchecked は
    未チェック（False）のチェック項目かを表し、テンプレートが data-print-state="unchecked" を付ける。
    derived は項目定義に無い合成・派生欄であることを明示し、True のときだけ定義参照を省く。
    """

    key: str
    value: str | tuple[str, ...]
    name: str = ""
    state: str = ""
    reference: str = ""
    unit: str = ""
    unchecked: bool = False
    derived: bool = False


@dataclass(frozen=True)
class PrintLine:
    """何項目かの欄を1行に見せる行。

    key は行の data-print-id（空なら印刷処理が「<まとまりの key>-row」を付ける）。name は行の
    先頭に置く文字。
    covers_group はまとまりの全部の項目を表す行。False の行がある間だけ、欄に表れない項目の
    出どころを欄として足せる。
    """

    cells: tuple[PrintCell, ...]
    key: str = ""
    name: str = ""
    covers_group: bool = True


PrintItem = PrintCell | PrintLine
GroupFormatted = PrintItem | Sequence[PrintItem]


@dataclass(frozen=True)
class PrintControl:
    """印刷に出す項目。short は欄の名前（空なら定義のラベル）。

    checked はチェックの項目がチェックされたときの欄の値。名前と違う意味（状態）の文字にする。
    unit は印刷する値の単位。空なら定義の単位。
    """

    key: str
    short: str = ""
    checked: str = "あり"
    unit: str = ""


@dataclass(frozen=True)
class PrintGroup:
    """印刷のまとまり。

    key は印刷のまとまりの要素が持つ data-print-id。帳票の中で、区分・項目のキーと重ならない値にする。

    label は印刷に出す名前で、空でなければ必ず出し、空なら出さない。formatter の結果の形・
    値の有無・出どころの有無は、名前を出すかどうかを変えない。
    """

    label: str
    fields: tuple[PrintControl, ...]
    formatter: PrintFormatter | None = None
    key: str = ""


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

    def selects(self, values: Mapping[str, Any], choice: PrintChoice) -> bool:
        """Check a scalar or multi-select value using the same shared renderer path."""
        selected = values.get(self.value_key)
        if isinstance(selected, (list, tuple, set)):
            return choice.value in selected
        return selected == choice.value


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
            if definition.kind in ("choice", "multi"):
                choices = tuple(PrintChoice(value, value) for value in definition.options)
                children.append(PrintNode("choices", label=definition.label, value_key=key, choices=choices))
            elif definition.kind == "check":
                children.append(PrintNode(
                    "choices", label=definition.label, value_key=key,
                    choices=(PrintChoice(True, definition.label),),
                ))
            else:
                children.append(PrintNode("value", label=definition.label, value_key=key))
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
class PrintNoteList:
    items: tuple[str, ...]
    bulleted: bool = False


@dataclass(frozen=True)
class PrintSection:
    title: str
    groups: tuple[PrintGroup, ...] = ()
    notes: tuple[PrintNoteList, ...] = ()
    when: Callable[[dict[str, Any]], bool] | None = None
    hide_when: tuple[str, Any] | None = None
    repeat_fields: bool = False
    key: str = ""
    # False の区分は印刷に出さない（入力と保存だけに使う）。
    printed: bool = True


@dataclass(frozen=True)
class PrintField:
    definition: FieldDefinition
    short: str
    option_groups: tuple[tuple[str, tuple[str, ...]], ...]
    checked: str = "あり"
    print_unit: str = ""

    @property
    def unit(self) -> str:
        return self.print_unit or self.definition.unit

    def __getattr__(self, name: str):
        return getattr(self.definition, name)

    def group_of(self, value: object) -> str:
        for title, members in self.option_groups:
            if value in members:
                return title
        return ""


PrintFormatter = Callable[[Mapping[str, Any], Mapping[str, PrintField]], GroupFormatted]


@dataclass(frozen=True)
class ResolvedPrintGroup:
    label: str
    fields: tuple[PrintField, ...]
    formatter: PrintFormatter | None = None
    key: str = ""


@dataclass(frozen=True)
class ResolvedPrintSection:
    title: str
    groups: tuple[ResolvedPrintGroup, ...] = ()
    notes: tuple[PrintNoteList, ...] = ()
    when: Callable[[dict[str, Any]], bool] | None = None
    hide_when: tuple[str, Any] | None = None
    key: str = ""
    printed: bool = True


@dataclass(frozen=True)
class RenderedPrintGroup:
    """値のある印刷のまとまり1件。印刷では1つの要素になる。"""

    key: str = ""
    label: str = ""
    items: tuple[PrintItem, ...] = ()


@dataclass(frozen=True)
class RenderedPrintSection:
    title: str
    key: str = ""
    notes: tuple[PrintNoteList, ...] = ()
    groups: tuple[RenderedPrintGroup, ...] = ()

    @property
    def values(self) -> tuple[str | tuple[str, ...], ...]:
        """区分の全部の欄の値を、印刷に出る順に並べる。"""
        return tuple(
            cell.value
            for group in self.groups
            for item in group.items
            for cell in (item.cells if isinstance(item, PrintLine) else (item,))
        )


@dataclass(frozen=True)
class PrintDocument:
    sections: tuple[RenderedPrintSection, ...]
    structure: tuple[PrintNode, ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict)
    identifier: str = ""
    complete_structure: bool = False
    past_history_note: str = ""
    header_value: str = ""
    callout_value: str = ""


@dataclass(frozen=True)
class PrintForm:
    schema: FormSchema
    sections: tuple[ResolvedPrintSection, ...]
    all_fields: dict[str, PrintField]
    print_title: str = ""
    print_title_field: str = ""
    print_callout_field: str = ""
    past_history_note_field: str = ""
    show_address: bool = False
    show_diseases: bool = False
    show_keyperson: bool = False
    show_writer: bool = False
    show_resident_basic: bool = True
    stylesheets: tuple[str, ...] = ()

    def __getattr__(self, name: str):
        return getattr(self.schema, name)


def resolve(
    schema: FormSchema,
    sections: tuple[PrintSection, ...] | None = None,
    *,
    print_title: str = "",
    print_title_field: str = "",
    print_callout_field: str = "",
    past_history_note_field: str = "",
    choice_groups: dict[str, tuple[tuple[str, tuple[int, ...]], ...]] | None = None,
    show_address: bool = False,
    show_diseases: bool = False,
    show_keyperson: bool = False,
    show_writer: bool = False,
    show_resident_basic: bool = True,
    stylesheets: tuple[str, ...] = (),
) -> PrintForm:
    """印刷配置を項目定義へ解決し、未指定項目を既定の印刷行として補う。"""
    for role, field_key in (
        ("印刷タイトル欄", print_title_field),
        ("左上枠欄", print_callout_field),
        ("既往歴の備考欄", past_history_note_field),
    ):
        if field_key and field_key not in schema.all_fields:
            raise ValueError(
                f"{role}が存在しない項目を参照しています: {schema.key}.{field_key}"
            )
    if sections is None:
        sections = (
            PrintSection(
                "項目",
                tuple(
                    PrintGroup(item.label, (PrintControl(item.key),), key=f"group-{item.key}")
                    for item in schema.fields
                ),
                key="fields",
            ),
        )
    choice_groups = choice_groups or {}
    used: set[str] = set()
    reserved_fields = {"written_on"} if "written_on" in schema.all_fields else set()
    if show_writer:
        reserved_fields.update(key for key in ("writer_floor", "writer") if key in schema.all_fields)
    resolved_sections: list[ResolvedPrintSection] = []
    all_fields: dict[str, PrintField] = {}
    for field_key in (print_title_field, past_history_note_field):
        if field_key:
            used.add(field_key)
            all_fields[field_key] = PrintField(schema.all_fields[field_key], "", ())
    for section in sections:
        if section.hide_when is not None and section.hide_when[0] not in schema.all_fields:
            raise ValueError(
                f"印刷区分の表示条件が存在しない項目を参照しています: {schema.key}.{section.hide_when[0]}"
            )
        groups: list[ResolvedPrintGroup] = []
        for group in section.groups:
            fields: list[PrintField] = []
            for control in group.fields:
                if control.key not in schema.all_fields:
                    raise ValueError(
                        f"印刷配置が存在しない項目を参照しています: {schema.key}.{control.key}"
                    )
                if control.key in used and not section.repeat_fields:
                    raise ValueError(
                        f"印刷配置で項目が重複しています: {schema.key}.{control.key}"
                    )
                used.add(control.key)
                definition = schema.all_fields[control.key]
                indexes = choice_groups.get(control.key, ())
                options = tuple(
                    (title, tuple(definition.options[i] for i in members))
                    for title, members in indexes
                )
                resolved = PrintField(definition, control.short, options, control.checked, control.unit)
                fields.append(resolved)
                all_fields[control.key] = resolved
            groups.append(
                ResolvedPrintGroup(
                    group.label,
                    tuple(fields),
                    group.formatter,
                    group.key,
                )
            )
        resolved_sections.append(
            ResolvedPrintSection(
                section.title,
                tuple(groups),
                section.notes,
                section.when,
                section.hide_when,
                section.key,
                section.printed,
            )
        )
    if print_callout_field:
        used.add(print_callout_field)
        all_fields.setdefault(
            print_callout_field,
            PrintField(schema.all_fields[print_callout_field], "", ()),
        )
    used.update(reserved_fields)
    missing = [item for item in schema.fields if item.key not in used]
    if missing:
        resolved_sections.append(
            ResolvedPrintSection(
                "その他",
                tuple(
                    ResolvedPrintGroup(item.label, (PrintField(item, "", ()),), key=f"group-{item.key}")
                    for item in missing
                ),
                key="other",
            )
        )
        all_fields.update({item.key: PrintField(item, "", ()) for item in missing})
    return PrintForm(
        schema,
        tuple(resolved_sections),
        all_fields,
        print_title or schema.title,
        print_title_field,
        print_callout_field,
        past_history_note_field,
        show_address,
        show_diseases,
        show_keyperson,
        show_writer,
        show_resident_basic,
        stylesheets,
    )
