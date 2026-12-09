"""Shared types for report sections and semantic print structure.

Forms declare content and grouping here. CSS owns the printed page geometry and
appearance.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping, Sequence

if TYPE_CHECKING:
    from app.forms.definition import FormDefinition
    from app.forms.form_schema import FormSchema, FieldDefinition


@dataclass(frozen=True)
class PrintPair:
    label: str
    text: str
    source_key: str | None = None


@dataclass(frozen=True)
class FormattedText:
    text: str
    source_keys: tuple[str, ...] = ()


GroupFormatted = str | FormattedText | Sequence[str] | Sequence[tuple[str, str]] | Sequence[PrintPair]


@dataclass(frozen=True)
class PrintControl:
    key: str
    short: str = ""


@dataclass(frozen=True)
class PrintGroup:
    # layout が "paragraph" / "value-only" のまとまりは値だけを印刷し、label は
    # 出ない。そのため label は空にする（validate_print_group_labels が検査する）。
    label: str
    fields: tuple[PrintControl, ...]
    layout: str = ""
    pair_list_layout: str = ""
    subheading: str = ""
    formatter: PrintFormatter | None = None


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
    when: Callable[[Mapping[str, Any]], bool] | None = None,
) -> tuple[PrintNode, ...]:
    """Build the shared semantic date parts used by printed forms."""
    nodes = [PrintNode("date-label", text=label)] if label else []
    parts = ("year", "month", "day") if include_year else ("month", "day")
    units = {"year": "年", "month": "月", "day": "日"}
    for part in parts:
        nodes.append(PrintNode(f"date-{part}", value_key=f"{value_prefix}_{part}", when=when))
        nodes.append(PrintNode(f"date-{part}-unit", text=units[part], when=when))
    return tuple(nodes)


@dataclass(frozen=True)
class PrintNoteList:
    items: tuple[str, ...]
    bulleted: bool = False


@dataclass(frozen=True)
class PrintSection:
    title: str
    groups: tuple[PrintGroup, ...] = ()
    notes: tuple[PrintNoteList, ...] = ()
    pair_list_layout: str = ""
    when: Callable[[dict[str, Any]], bool] | None = None
    hide_when: tuple[str, Any] | None = None
    repeat_fields: bool = False


def validate_print_group_labels(definitions: Mapping[str, FormDefinition]) -> None:
    """Reject named groups whose name would silently be left off the printout."""
    for key, form in definitions.items():
        for section in form.print_sections or ():
            for group in section.groups:
                if group.label and group.layout in ("paragraph", "value-only"):
                    raise ValueError(
                        f"印刷で名前が出ないまとまりに名前があります（layout={group.layout} は値だけを印刷します）。"
                        f"名前を消してください: {form.schema.title}（{key}） 区分「{section.title}」 まとまり「{group.label}」"
                    )


@dataclass(frozen=True)
class PrintField:
    definition: FieldDefinition
    short: str
    option_groups: tuple[tuple[str, tuple[str, ...]], ...]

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
    layout: str = ""
    pair_list_layout: str = ""
    subheading: str = ""
    formatter: PrintFormatter | None = None


@dataclass(frozen=True)
class ResolvedPrintSection:
    title: str
    groups: tuple[ResolvedPrintGroup, ...] = ()
    notes: tuple[PrintNoteList, ...] = ()
    pair_list_layout: str = ""
    when: Callable[[dict[str, Any]], bool] | None = None
    hide_when: tuple[str, Any] | None = None


@dataclass(frozen=True)
class PrintRow:
    """印刷セクション内の1行。

    layout:
      - "inline" / "wide" / "multiline" / "value-only": field_pair_dl 内の項目ペア
      - "pair-list": 専用の field_pair_dl にまとめるペア群
      - "paragraph": 値だけの独立段落
      - "subheading": セクション内の小見出し
      - "notes": 参照用の箇条書きリスト
    """

    label: str = ""
    text: str = ""
    layout: str = "inline"
    pairs: tuple[PrintPair, ...] = ()
    pair_list_layout: str = ""
    items: tuple[str, ...] = ()
    bulleted: bool = False
    source_keys: tuple[str, ...] | None = None


@dataclass(frozen=True)
class PrintBlock:
    """テンプレートがそのまま描画できるセクション内の並び単位。"""

    kind: str
    rows: tuple[PrintRow, ...] = ()
    pair_list_layout: str = ""
    text: str = ""
    items: tuple[str, ...] = ()
    bulleted: bool = False


@dataclass(frozen=True)
class RenderedPrintSection:
    title: str
    rows: tuple[PrintRow, ...] = ()

    @property
    def blocks(self) -> tuple[PrintBlock, ...]:
        """連続する項目ペアを 1 つの定義リストへ束ねて描画単位にする。"""
        result: list[PrintBlock] = []
        pending_pairs: list[PrintRow] = []

        def flush_pairs() -> None:
            if pending_pairs:
                result.append(PrintBlock(kind="pair_list", rows=tuple(pending_pairs)))
                pending_pairs.clear()

        for row in self.rows:
            if row.layout == "pair-list":
                flush_pairs()
                pair_rows = tuple(
                    PrintRow(
                        label=pair.label,
                        text=pair.text,
                        layout="inline" if pair.label else "value-only",
                        source_keys=(pair.source_key,) if pair.source_key else None,
                    )
                    for pair in row.pairs
                )
                if pair_rows:
                    result.append(
                        PrintBlock(
                            kind="pair_list",
                            rows=pair_rows,
                            pair_list_layout=row.pair_list_layout,
                        )
                    )
            elif row.layout == "notes":
                flush_pairs()
                if row.items:
                    result.append(PrintBlock(kind="notes", items=row.items, bulleted=row.bulleted))
            elif row.layout in ("subheading", "paragraph"):
                flush_pairs()
                result.append(PrintBlock(kind=row.layout, text=row.text))
            else:
                pending_pairs.append(row)
        flush_pairs()
        return tuple(result)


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
                    PrintGroup(item.label, (PrintControl(item.key),))
                    for item in schema.fields
                ),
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
                resolved = PrintField(definition, control.short, options)
                fields.append(resolved)
                all_fields[control.key] = resolved
            groups.append(
                ResolvedPrintGroup(
                    group.label,
                    tuple(fields),
                    group.layout,
                    group.pair_list_layout,
                    group.subheading,
                    group.formatter,
                )
            )
        resolved_sections.append(
            ResolvedPrintSection(
                section.title,
                tuple(groups),
                section.notes,
                section.pair_list_layout,
                section.when,
                section.hide_when,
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
                    ResolvedPrintGroup(item.label, (PrintField(item, "", ()),))
                    for item in missing
                ),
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
