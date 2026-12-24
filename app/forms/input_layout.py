"""Resolve shared input layout types against a form's field definitions.

Each form supplies its own layout, while this module supplies the layout types and default.
"""

from __future__ import annotations
from dataclasses import dataclass, replace
import re
from typing import Any, Callable, TYPE_CHECKING

if TYPE_CHECKING:
    from app.forms.form_schema import FormSchema, FieldDefinition


@dataclass(frozen=True)
class ValueCondition:
    """Values that keep an input group or action visible."""

    fields: tuple[tuple[str, tuple[Any, ...]], ...]

    @property
    def by_field(self) -> dict[str, tuple[Any, ...]]:
        return dict(self.fields)

    def __call__(self, values: dict[str, Any]) -> bool:
        return all(values.get(key) in choices for key, choices in self.fields)


@dataclass(frozen=True)
class FormAction:
    label: str
    copy_fields: tuple[tuple[str, str], ...] = ()
    copy_values: tuple[tuple[str, str], ...] = ()
    visible_when: Callable[[dict[str, Any]], bool] | ValueCondition | None = None

    @property
    def visibility_values(self) -> dict[str, tuple[Any, ...]]:
        return self.visible_when.by_field if isinstance(self.visible_when, ValueCondition) else {}


@dataclass(frozen=True)
class Control:
    key: str
    short: str = ""
    size: str = ""
    option_groups: tuple[tuple[str, tuple[int, ...]], ...] = ()
    compact_choice: bool = False
    time_suggestion: Callable[[dict[str, Any]], str] | None = None
    visible_when: Callable[[dict[str, Any]], bool] | ValueCondition | None = None
    value_suggestion: Callable[[dict[str, Any]], str | None] | None = None
    actions: tuple[FormAction, ...] = ()
    # 文字の入力欄が空のときに出す警告。保存は止めない。空なら出さない。
    empty_warning: str = ""
    # 可変行（kind="rows"）の、行の中の欄の並びと幅。省くと row_fields の順に既定の見た目。
    columns: tuple[Control, ...] = ()


@dataclass(frozen=True)
class Group:
    label: str
    fields: tuple[Control, ...]
    hint: str = ""
    # ポップアップでは、見出しの行（「閉じる」と同じ行）に出す。表示だけの項目（計算表示）に限る。
    header: bool = False
    visible_when: Callable[[dict[str, Any]], bool] | ValueCondition | None = None
    actions: tuple[FormAction, ...] = ()
    key: str = ""
    context_fields: tuple[str, ...] = ()

    @property
    def visibility_values(self) -> dict[str, tuple[Any, ...]]:
        return self.visible_when.by_field if isinstance(self.visible_when, ValueCondition) else {}


@dataclass(frozen=True)
class Section:
    title: str
    groups: tuple[Group, ...]
    key: str = ""


@dataclass(frozen=True)
class InputField:
    definition: FieldDefinition
    short: str
    size: str
    option_groups: tuple[tuple[str, tuple[str, ...]], ...]
    compact_choice: bool = False
    time_suggestion: Callable[[dict[str, Any]], str] | None = None
    visible_when: Callable[[dict[str, Any]], bool] | ValueCondition | None = None
    value_suggestion: Callable[[dict[str, Any]], str | None] | None = None
    actions: tuple[FormAction, ...] = ()
    empty_warning: str = ""
    columns: tuple[InputField, ...] = ()

    @property
    def visibility_values(self) -> dict[str, tuple[Any, ...]]:
        return self.visible_when.by_field if isinstance(self.visible_when, ValueCondition) else {}

    def __getattr__(self, name: str):
        return getattr(self.definition, name)

    def group_of(self, value: object) -> str:
        for title, members in self.option_groups:
            if value in members:
                return title
        return ""


@dataclass(frozen=True)
class InputGroup:
    label: str
    fields: tuple[InputField, ...]
    hint: str = ""
    header: bool = False
    visible_when: Callable[[dict[str, Any]], bool] | ValueCondition | None = None
    actions: tuple[FormAction, ...] = ()
    key: str = ""
    context_fields: tuple[InputField, ...] = ()
    print_id: str = ""

    @property
    def visibility_values(self) -> dict[str, tuple[Any, ...]]:
        return self.visible_when.by_field if isinstance(self.visible_when, ValueCondition) else {}


@dataclass(frozen=True)
class InputSection:
    title: str
    groups: tuple[InputGroup, ...]
    key: str = ""


@dataclass(frozen=True)
class InputForm:
    schema: FormSchema
    sections: tuple[InputSection, ...]
    show_diseases: bool = False
    show_resident_basic: bool = True
    note: str = ""
    scripts: tuple[str, ...] = ()
    wizard_review_fields: tuple[InputField, ...] = ()

    def __getattr__(self, name: str):
        return getattr(self.schema, name)

    @property
    def all_fields(self) -> dict[str, InputField]:
        return {
            field.key: field
            for section in self.sections
            for group in section.groups
            for field in group.fields
        }


def resolve(
    schema: FormSchema,
    sections: tuple[Section, ...] | None = None,
    *,
    show_diseases: bool = False,
    show_resident_basic: bool = True,
    note: str = "",
    scripts: tuple[str, ...] = (),
    wizard: bool = False,
    wizard_review_fields: tuple[str, ...] = (),
) -> InputForm:
    """配置を項目定義へ解決し、未指定項目を既定の入力欄として補う。"""
    if sections is None:
        sections = (
            Section(
                "入力",
                tuple(
                    Group(item.label, (Control(item.key),), key=item.key) for item in schema.fields
                ),
                key="fields",
            ),
        )
    def row_columns(definition: FieldDefinition, control: Control) -> tuple[InputField, ...]:
        if definition.kind != "rows":
            if control.columns:
                raise ValueError(f"columns は可変行にだけ指定できます: {schema.key}.{control.key}")
            return ()
        controls = control.columns or tuple(Control(item.key) for item in definition.row_fields)
        if sorted(item.key for item in controls) != sorted(item.key for item in definition.row_fields):
            raise ValueError(f"columns には行の欄を1回ずつ指定してください: {schema.key}.{control.key}")
        result = []
        for item in controls:
            sub = definition.row_field(item.key)
            if (item.visible_when or item.actions or item.empty_warning or item.time_suggestion
                    or item.value_suggestion or item.columns):
                raise ValueError(f"可変行の欄には使えない指定です: {schema.key}.{control.key}.{item.key}")
            option_groups = tuple(
                (title, tuple(sub.options[i] for i in indices)) for title, indices in item.option_groups
            )
            result.append(InputField(sub, item.short, item.size, option_groups,
                                     compact_choice=item.compact_choice))
        return tuple(result)

    used: set[str] = set()
    resolved_sections: list[InputSection] = []
    page_keys: set[str] = set()
    page_fields: dict[str, set[str]] = {}
    ordered_pages: list[tuple[str, Group]] = []
    resolved_fields: dict[str, InputField] = {}
    context_references: list[tuple[str, tuple[str, ...]]] = []
    context_keys_by_group: dict[int, tuple[str, ...]] = {}

    def require_value_condition(condition, label: str) -> None:
        if wizard and condition is not None and not isinstance(condition, ValueCondition):
            raise ValueError(f"ウィザードの表示条件には ValueCondition を使ってください: {schema.key}.{label}")

    for section in sections:
        groups: list[InputGroup] = []
        for group in section.groups:
            if wizard:
                require_value_condition(group.visible_when, group.key or group.label)
            fields: list[InputField] = []
            for control in group.fields:
                require_value_condition(control.visible_when, control.key)
                if control.key not in schema.all_fields:
                    raise ValueError(
                        f"入力配置が存在しない項目を参照しています: {schema.key}.{control.key}"
                    )
                if control.key in used:
                    raise ValueError(
                        f"入力配置で項目が重複しています: {schema.key}.{control.key}"
                    )
                used.add(control.key)
                definition = schema.all_fields[control.key]
                if control.empty_warning and definition.kind not in ("text", "textarea"):
                    raise ValueError(f"空のときの警告は文字の入力欄にだけ付けられます: {schema.key}.{control.key}")
                option_groups = tuple(
                    (title, tuple(definition.options[i] for i in indices))
                    for title, indices in control.option_groups
                )
                if definition.kind == "rows" and len(group.fields) != 1:
                    raise ValueError(f"可変行は1つのまとまりに単独で置いてください: {schema.key}.{control.key}")
                fields.append(
                    InputField(
                        definition, control.short, control.size, option_groups,
                        compact_choice=control.compact_choice, time_suggestion=control.time_suggestion,
                        visible_when=control.visible_when, value_suggestion=control.value_suggestion,
                        actions=control.actions, empty_warning=control.empty_warning,
                        columns=row_columns(definition, control),
                    )
                )
                resolved_fields[control.key] = fields[-1]
            context_references.append((group.key or group.label, group.context_fields))
            context_keys_by_group[id(group)] = group.context_fields
            groups.append(InputGroup(
                group.label, tuple(fields), group.hint, group.header,
                group.visible_when, group.actions, group.key,
                print_id=f"group-{group.key}" if group.key else "",
            ))
            input_keys = {
                field.key for field in fields
                if field.kind != "calculated" and field.input_visible
            }
            if wizard and not group.header and input_keys:
                require_value_condition(group.visible_when, group.key)
                if not group.key or not re.fullmatch(r"[a-z][a-z0-9_-]*", group.key):
                    raise ValueError(f"ウィザードページのキーが不正です: {schema.key}.{group.key}")
                if group.key in page_keys:
                    raise ValueError(f"ウィザードページのキーが重複しています: {schema.key}.{group.key}")
                page_keys.add(group.key)
                field_keys = input_keys
                page_fields[group.key] = field_keys
                ordered_pages.append((group.key, group))
            elif wizard and not group.header and not input_keys and not fields:
                raise ValueError(f"ウィザードの表示専用グループに項目がありません: {schema.key}.{group.label}")
        resolved_sections.append(InputSection(section.title, tuple(groups), key=section.key))
    missing = [item for item in schema.fields if item.key not in used and item.input_visible]
    if missing and wizard:
        raise ValueError(
            f"ウィザードでページに配置されていない入力項目があります: "
            f"{schema.key} ({', '.join(item.key for item in missing)})"
        )
    if missing:
        resolved_sections.append(
            InputSection(
                "その他",
                tuple(
                    InputGroup(
                        item.label,
                        (InputField(item, "", "", (), columns=row_columns(item, Control(item.key))),),
                        key=item.key,
                        print_id=f"group-{item.key}",
                    )
                    for item in missing
                ),
                key="other",
            )
        )
    if wizard:
        if not page_keys:
            raise ValueError(f"ウィザードに入力ページがありません: {schema.key}")
        if any(not fields for fields in page_fields.values()):
            raise ValueError(f"ウィザードに入力項目のないページがあります: {schema.key}")
        field_page = {
            field_key: page_key
            for page_key, field_keys in page_fields.items()
            for field_key in field_keys
        }
        known_fields = set(schema.all_fields)
        server_fields = {
            field.key for field in schema.fields
            if field.kind == "calculated" and field.input_visible
        }
        external_fields = {"_is_cancelled"}
        allowed_condition_fields = server_fields | external_fields

        for group_label, referenced_keys in context_references:
            if len(referenced_keys) != len(set(referenced_keys)):
                raise ValueError(f"ウィザードの表示項目が重複しています: {schema.key}.{group_label}")
            for key in referenced_keys:
                field = resolved_fields.get(key)
                if field is None or field.kind != "calculated" or not field.input_visible:
                    raise ValueError(f"ウィザードの表示項目は配置済みの表示可能な計算欄にしてください: {schema.key}.{key}")

        page_group_ids = {id(group) for _, group in ordered_pages}
        for section in sections:
            for group in section.groups:
                if id(group) in page_group_ids:
                    continue
                conditions = [group.visible_when, *(field.visible_when for field in group.fields)]
                for condition in conditions:
                    if not isinstance(condition, ValueCondition):
                        continue
                    for source_key in condition.by_field:
                        if source_key not in allowed_condition_fields:
                            if source_key not in known_fields:
                                raise ValueError(f"表示条件が存在しない項目を参照しています: {schema.key}.{source_key}")
                            raise ValueError(f"表示専用グループの条件は計算欄だけを参照できます: {schema.key}.{source_key}")

        if len(wizard_review_fields) != len(set(wizard_review_fields)):
            raise ValueError(f"ウィザードの見直し項目が重複しています: {schema.key}")
        review_fields: list[InputField] = []
        for key in wizard_review_fields:
            field = resolved_fields.get(key)
            if field is None or field.kind != "calculated" or not field.input_visible:
                raise ValueError(f"ウィザードの見直し項目は配置済みの表示可能な計算欄にしてください: {schema.key}.{key}")
            review_fields.append(field)

        resolved_sections = [
            InputSection(
                section.title,
                tuple(
                    replace(
                        group,
                        context_fields=tuple(
                            resolved_fields[key]
                            for key in context_keys_by_group.get(id(original_group), ())
                            if key in resolved_fields
                        ),
                    )
                    for group, original_group in zip(section.groups, original_section.groups, strict=True)
                ),
                key=section.key,
            )
            for section, original_section in zip(resolved_sections, sections, strict=True)
        ]

        preceding_fields: set[str] = set()
        for page_key, group in ordered_pages:
            if isinstance(group.visible_when, ValueCondition):
                for source_key in group.visible_when.by_field:
                    if source_key not in known_fields and source_key not in external_fields:
                        raise ValueError(f"ページ条件が存在しない項目を参照しています: {schema.key}.{source_key}")
                    if source_key not in preceding_fields and source_key not in allowed_condition_fields:
                        raise ValueError(f"ページ条件は前のページの項目だけを参照できます: {schema.key}.{source_key}")
            for field in group.fields:
                if isinstance(field.visible_when, ValueCondition):
                    source_keys = set(field.visible_when.by_field)
                elif field.visible_when is not None:
                    raise ValueError(f"ウィザードの項目表示条件には ValueCondition を使ってください: {schema.key}.{field.key}")
                else:
                    source_keys = set()
                for source_key in source_keys:
                    if source_key not in known_fields and source_key not in external_fields:
                        raise ValueError(f"項目表示条件が存在しない項目を参照しています: {schema.key}.{source_key}")
                    if (field_page.get(source_key) != page_key and source_key not in preceding_fields
                            and source_key not in allowed_condition_fields):
                        raise ValueError(f"項目表示条件は同じページか前のページの項目だけを参照できます: {schema.key}.{source_key}")
            group_field_keys = page_fields[page_key]
            preceding_fields.update(group_field_keys)
        resolved_review_fields = tuple(review_fields)
    else:
        resolved_review_fields = ()
    return InputForm(
        schema, tuple(resolved_sections), show_diseases, show_resident_basic, note, scripts,
        resolved_review_fields,
    )
