"""Page resolution and answer handling shared by form wizards."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from starlette.datastructures import FormData

from app.forms.errors import FormErrors
from app.forms.input_layout import InputForm, InputGroup, ValueCondition


@dataclass(frozen=True)
class Page:
    key: str
    group: InputGroup
    field_keys: frozenset[str]
    input_keys: frozenset[str]
    display_fields: tuple[Any, ...]


def pages(layout: InputForm) -> tuple[Page, ...]:
    return tuple(
        Page(
            group.key,
            group,
            frozenset(field.key for field in group.fields if field.kind != "calculated" and field.input_visible),
            frozenset(field.key for field in group.fields if field.kind != "calculated" and field.input_visible),
            tuple(group.fields) + tuple(group.context_fields),
        )
        for section in layout.sections
        for group in section.groups
        if not group.header
        and any(field.kind != "calculated" and field.input_visible for field in group.fields)
    )


def active_pages(
    layout: InputForm,
    values: dict[str, Any],
    *,
    external_state: dict[str, Any] | None = None,
) -> tuple[Page, ...]:
    active: list[Page] = []
    prior_values = {
        field.key: values[field.key]
        for field in layout.schema.fields
        if field.kind == "calculated" and field.key in values
    }
    prior_values["_is_cancelled"] = bool((external_state or {}).get("cancelled"))
    for definition_page in pages(layout):
        page = definition_page
        condition = page.group.visible_when
        if condition is None or condition(prior_values):
            page_values = dict(prior_values)
            page_values.update({key: values[key] for key in page.input_keys if key in values})
            visible_group_fields = tuple(
                field
                for field in page.group.fields
                if field.visible_when is None or field.visible_when(page_values)
            )
            visible_context_fields = tuple(
                field
                for field in page.group.context_fields
                if field.visible_when is None or field.visible_when(page_values)
            )
            visible_input_keys = frozenset(
                field.key
                for field in visible_group_fields
                if field.kind != "calculated" and field.input_visible
            )
            if not visible_input_keys:   # 尋ねる欄が無いページは通らない
                continue
            page = Page(
                key=page.key,
                group=page.group,
                field_keys=visible_input_keys,
                input_keys=page.input_keys,
                display_fields=visible_group_fields + visible_context_fields,
            )
            active.append(page)
            for key in page.field_keys:
                if key in values:
                    prior_values[key] = values[key]
    return tuple(active)


def visible_values(layout: InputForm, values: dict[str, Any], active: tuple[Page, ...]) -> dict[str, Any]:
    active_keys = {key for page in active for key in page.field_keys}
    page_keys = {key for page in pages(layout) for key in page.input_keys}
    return {key: value for key, value in values.items() if key not in page_keys or key in active_keys}


def review_fields(layout: InputForm, values: dict[str, Any], external_state: dict[str, Any] | None = None):
    condition_values = {
        field.key: values[field.key]
        for field in layout.schema.fields
        if field.kind == "calculated" and field.key in values
    }
    condition_values["_is_cancelled"] = bool((external_state or {}).get("cancelled"))
    visible = set()
    for section in layout.sections:
        for group in section.groups:
            if group.visible_when is not None and not group.visible_when(condition_values):
                continue
            visible.update(
                field.key
                for field in group.fields
                if field.kind == "calculated"
                and field.input_visible
                and (field.visible_when is None or field.visible_when(condition_values))
            )
    return tuple(field for field in layout.wizard_review_fields if field.key in visible)


def errors_for_active_pages(errors: FormErrors, active: tuple[Page, ...]) -> FormErrors:
    visible_fields = {key for page in active for key in page.field_keys}
    result = FormErrors()
    for key, messages in errors.field_errors.items():
        if key in visible_fields:
            result.field_errors[key] = list(messages)
    result.non_field_errors.extend(errors.non_field_errors)
    return result


def errors_for_page(
    errors: FormErrors,
    page: Page,
    remaining_pages: tuple[Page, ...] = (),
) -> FormErrors:
    page_keys = page.field_keys
    remaining_keys = {key for later in remaining_pages for key in later.field_keys}
    result = FormErrors()
    for key, messages in errors.field_errors.items():
        if key in page_keys and key not in remaining_keys:
            result.field_errors[key] = list(messages)
    result.non_field_errors.extend(errors.non_field_errors)
    return result


def raw_values(layout: InputForm, values: dict[str, Any]) -> dict[str, Any]:
    """Encode saved values in the shape expected by HTML form controls."""
    encoded: dict[str, Any] = {}
    for field in layout.schema.fields:
        if field.kind == "calculated" or not field.input_visible:
            continue
        value = values.get(field.key)
        if field.kind == "multi":
            encoded[field.key] = [str(item) for item in (value or [])]
        elif field.kind == "check":
            if value:
                encoded[field.key] = "1"
        elif field.kind == "time" and field.time_toggle_label:
            if value:
                encoded[field.key] = str(value)
                encoded[f"{field.key}_enabled"] = "1"
        elif field.kind == "choice" and field.allow_custom_choice and value and value not in field.options:
            encoded[field.key] = "__custom__"
            encoded[f"{field.key}_custom"] = str(value)
        elif value is not None:
            encoded[field.key] = str(value)
    return encoded


def form_data(layout: InputForm, raw: dict[str, Any]) -> FormData:
    pairs: list[tuple[str, str]] = []
    for field in layout.schema.fields:
        if field.kind == "calculated" or not field.input_visible:
            continue
        value = raw.get(field.key)
        if field.kind == "multi":
            if isinstance(value, list):
                pairs.extend((field.key, str(item)) for item in value)
        elif value is not None:
            pairs.append((field.key, str(value)))
        for suffix in ("_custom", "_enabled"):
            companion = raw.get(f"{field.key}{suffix}")
            if companion is not None:
                pairs.append((f"{field.key}{suffix}", str(companion)))
    return FormData(pairs)


def restrict_answers(layout: InputForm, answers: dict[str, Any], active: tuple[Page, ...]) -> dict[str, Any]:
    allowed = {field.key for page in active for field in page.group.fields if field.key in page.field_keys}
    allowed.update(
        f"{field.key}_{suffix}"
        for page in active
        for field in page.group.fields if field.key in page.field_keys
        for suffix, enabled in (("custom", field.kind == "choice" and field.allow_custom_choice),
                                ("enabled", field.kind == "time" and bool(field.time_toggle_label)))
        if enabled
    )
    return {key: value for key, value in answers.items() if key in allowed}


def value_condition_keys(condition: Any) -> set[str]:
    return set(condition.by_field) if isinstance(condition, ValueCondition) else set()
