"""Shared types for report sections and semantic print structure.

Forms declare content and grouping here. CSS owns the printed page geometry and
appearance.
"""

from __future__ import annotations
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping, Sequence

if TYPE_CHECKING:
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
    """印刷のまとまり。

    key は印刷のまとまりの要素が持つ data-print-id。帳票の中で、区分・項目のキーと重ならない値にする。

    label は印刷に出す名前で、空でなければ必ず出し、空なら出さない。layout・formatter の
    結果の形・値の有無・出どころの有無は、名前を出すかどうかを変えない。
    """

    label: str
    fields: tuple[PrintControl, ...]
    layout: str = ""
    pair_list_layout: str = ""
    subheading: str = ""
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
    key: str = ""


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
    key: str = ""


@dataclass(frozen=True)
class ResolvedPrintSection:
    title: str
    groups: tuple[ResolvedPrintGroup, ...] = ()
    notes: tuple[PrintNoteList, ...] = ()
    pair_list_layout: str = ""
    when: Callable[[dict[str, Any]], bool] | None = None
    hide_when: tuple[str, Any] | None = None
    key: str = ""


@dataclass(frozen=True)
class PrintRow:
    """印刷セクション内の1行。

    layout:
      - "inline" / "wide" / "multiline" / "value-only": field_pair_dl 内の項目ペア（label が空なら名前の無いペア）
      - "pair-list": 専用の field_pair_dl にまとめるペア群
      - "paragraph": 値だけの独立段落
      - "subheading": セクション内の小見出し
      - "notes": 参照用の箇条書きリスト

    label を出すのは項目ペアの行だけである。"pair-list"・"paragraph" の行は label を持たず、
    まとまりの名前は印刷処理（app/forms/printing.py）が "subheading" の行として前に置く。
    """

    label: str = ""
    text: str = ""
    layout: str = "inline"
    pairs: tuple[PrintPair, ...] = ()
    pair_list_layout: str = ""
    items: tuple[str, ...] = ()
    bulleted: bool = False
    source_keys: tuple[str, ...] | None = None
    # 1つの項目だけを表す行の、欄の data-print-id（その項目のキー）。RenderedPrintGroup.blocks が入れる。
    print_id: str = ""


@dataclass(frozen=True)
class PrintBlock:
    """テンプレートがそのまま描画できるセクション内の並び単位。"""

    kind: str
    rows: tuple[PrintRow, ...] = ()
    pair_list_layout: str = ""
    text: str = ""
    items: tuple[str, ...] = ()
    bulleted: bool = False
    print_id: str = ""


@dataclass(frozen=True)
class RenderedPrintGroup:
    """値のある印刷のまとまり1件。印刷では1つの要素になる。"""

    key: str = ""
    rows: tuple[PrintRow, ...] = ()
    # 区分の項目ペアをまとめる定義リストの配置（ResolvedPrintSection.pair_list_layout）。
    pair_list_layout: str = ""
    # まとまりに含まれる項目のキー。行がどの欄を表すかを決めるのに使う。
    field_keys: tuple[str, ...] = ()

    @property
    def blocks(self) -> tuple[PrintBlock, ...]:
        """まとまりの中の連続する項目ペアを 1 つの定義リストへ束ねて描画単位にする。

        区分の pair_list_layout は、その定義リストに付けるだけで、見出し・段落・
        まとまりの組の一覧など、ほかの種類の行は変えない。
        """
        result: list[PrintBlock] = []
        pending_pairs: list[PrintRow] = []

        def flush_pairs() -> None:
            if pending_pairs:
                result.append(PrintBlock(
                    kind="pair_list", rows=tuple(pending_pairs), pair_list_layout=self.pair_list_layout,
                ))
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
                        print_id=pair.source_key or "",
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
            elif row.layout == "subheading":
                flush_pairs()
                result.append(PrintBlock(kind=row.layout, text=row.text))
            elif row.layout == "paragraph":
                flush_pairs()
                result.append(PrintBlock(kind=row.layout, text=row.text, print_id=self._field_of(row)))
            else:
                pending_pairs.append(replace(row, print_id=self._field_of(row)))
        flush_pairs()
        return _without_shared_print_ids(tuple(result))

    def _field_of(self, row: PrintRow) -> str:
        """行が1つの項目だけを表すなら、その項目のキー。それ以外は空。"""
        keys = self.field_keys if row.source_keys is None else row.source_keys
        return keys[0] if len(keys) == 1 else ""


def _without_shared_print_ids(blocks: tuple[PrintBlock, ...]) -> tuple[PrintBlock, ...]:
    """同じ項目が2つ以上の行になるときは、どの行にも欄の名前を付けない。"""
    counts = Counter(
        print_id
        for block in blocks
        for print_id in (block.print_id, *(row.print_id for row in block.rows))
        if print_id
    )
    shared = {print_id for print_id, count in counts.items() if count > 1}
    if not shared:
        return blocks
    return tuple(
        replace(
            block,
            print_id="" if block.print_id in shared else block.print_id,
            rows=tuple(replace(row, print_id="") if row.print_id in shared else row for row in block.rows),
        )
        for block in blocks
    )


@dataclass(frozen=True)
class RenderedPrintSection:
    title: str
    key: str = ""
    notes: tuple[PrintRow, ...] = ()
    groups: tuple[RenderedPrintGroup, ...] = ()

    @property
    def note_blocks(self) -> tuple[PrintBlock, ...]:
        return tuple(PrintBlock(kind="notes", items=row.items, bulleted=row.bulleted) for row in self.notes)

    @property
    def rows(self) -> tuple[PrintRow, ...]:
        """区分の全部の行を、印刷に出る順に並べる。"""
        return (*self.notes, *(row for group in self.groups for row in group.rows))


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
                    group.key,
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
                section.key,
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
