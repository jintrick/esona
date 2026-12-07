"""Resolve shared input layout types against a form's field definitions.

Each form supplies its own layout, while this module supplies the layout types and default.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable, TYPE_CHECKING

if TYPE_CHECKING:
    from app.forms.form_schema import FormSchema, FieldDefinition


@dataclass(frozen=True)
class ValueCondition:
    """Values that keep an input group or action visible."""

    fields: tuple[tuple[str, tuple[str, ...]], ...]

    @property
    def by_field(self) -> dict[str, tuple[str, ...]]:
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
    def visibility_values(self) -> dict[str, tuple[str, ...]]:
        return self.visible_when.by_field if isinstance(self.visible_when, ValueCondition) else {}


@dataclass(frozen=True)
class Control:
    key: str
    short: str = ""
    size: str = ""
    option_groups: tuple[tuple[str, tuple[int, ...]], ...] = ()
    compact_choice: bool = False
    time_suggestion: Callable[[dict[str, Any]], str] | None = None
    visible_when: Callable[[dict[str, Any]], bool] | None = None
    value_suggestion: Callable[[dict[str, Any]], str | None] | None = None
    actions: tuple[FormAction, ...] = ()


@dataclass(frozen=True)
class Group:
    label: str
    fields: tuple[Control, ...]
    hint: str = ""
    # ポップアップでは、見出しの行（「閉じる」と同じ行）に出す。表示だけの項目（計算表示）に限る。
    header: bool = False
    # この項目がすべて選ばれる（値が入る）までは、これより後のまとまりを入力できなくする。
    gates: tuple[str, ...] = ()
    visible_when: Callable[[dict[str, Any]], bool] | ValueCondition | None = None
    actions: tuple[FormAction, ...] = ()
    step: str = ""

    @property
    def visibility_values(self) -> dict[str, tuple[str, ...]]:
        return self.visible_when.by_field if isinstance(self.visible_when, ValueCondition) else {}


@dataclass(frozen=True)
class Section:
    title: str
    groups: tuple[Group, ...]


@dataclass(frozen=True)
class InputField:
    definition: FieldDefinition
    short: str
    size: str
    option_groups: tuple[tuple[str, tuple[str, ...]], ...]
    compact_choice: bool = False
    time_suggestion: Callable[[dict[str, Any]], str] | None = None
    visible_when: Callable[[dict[str, Any]], bool] | None = None
    value_suggestion: Callable[[dict[str, Any]], str | None] | None = None
    actions: tuple[FormAction, ...] = ()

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
    gated_by: tuple[str, ...] = ()
    visible_when: Callable[[dict[str, Any]], bool] | ValueCondition | None = None
    actions: tuple[FormAction, ...] = ()
    step: str = ""

    @property
    def visibility_values(self) -> dict[str, tuple[str, ...]]:
        return self.visible_when.by_field if isinstance(self.visible_when, ValueCondition) else {}


@dataclass(frozen=True)
class InputSection:
    title: str
    groups: tuple[InputGroup, ...]


@dataclass(frozen=True)
class InputForm:
    schema: FormSchema
    sections: tuple[InputSection, ...]
    show_diseases: bool = False
    show_resident_basic: bool = True
    note: str = ""
    scripts: tuple[str, ...] = ()
    wizard: bool = False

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
) -> InputForm:
    """配置を項目定義へ解決し、未指定項目を既定の入力欄として補う。"""
    if sections is None:
        sections = (
            Section(
                "入力",
                tuple(
                    Group(item.label, (Control(item.key),)) for item in schema.fields
                ),
            ),
        )
    if wizard and any(group.step for section in sections for group in section.groups):
        raise ValueError("ウィザードと保存後ステップは同時に指定できません。")
    used: set[str] = set()
    resolved_sections: list[InputSection] = []
    gates: list[str] = []          # ここまでに出てきた、「選ぶまで以降を入力できなくする」項目
    for section in sections:
        groups: list[InputGroup] = []
        for group in section.groups:
            fields: list[InputField] = []
            for control in group.fields:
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
                option_groups = tuple(
                    (title, tuple(definition.options[i] for i in indices))
                    for title, indices in control.option_groups
                )
                fields.append(
                    InputField(
                        definition, control.short, control.size, option_groups,
                        compact_choice=control.compact_choice, time_suggestion=control.time_suggestion,
                        visible_when=control.visible_when, value_suggestion=control.value_suggestion,
                        actions=control.actions,
                    )
                )
            groups.append(InputGroup(
                group.label, tuple(fields), group.hint, group.header, tuple(gates),
                group.visible_when, group.actions, group.step,
            ))
            gates.extend(group.gates)
        resolved_sections.append(InputSection(section.title, tuple(groups)))
    missing = [item for item in schema.fields if item.key not in used and item.input_visible]
    if missing:
        resolved_sections.append(
            InputSection(
                "その他",
                tuple(
                    InputGroup(item.label, (InputField(item, "", "", ()),))
                    for item in missing
                ),
            )
        )
    return InputForm(
        schema, tuple(resolved_sections), show_diseases, show_resident_basic,
        note, scripts, wizard,
    )
