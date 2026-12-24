"""Bind submitted form data and validate the resulting form values."""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.forms.definition import FormDefinition
from app.forms.errors import FormErrors
from app.forms.form_schema import FormSchema
from app.forms.input_layout import InputForm, resolve
from app.forms.row_values import has_rows, read_rows


@dataclass
class BoundInput:
    values: dict[str, Any]
    errors: FormErrors = field(default_factory=FormErrors)
    invalid_values: dict[str, Any] = field(default_factory=dict)
    trusted_provenance: dict[str, Any] = field(default_factory=dict)


def resolve_layout(form: FormDefinition) -> InputForm:
    return resolve(
        form.schema,
        form.input_sections,
        show_diseases=form.show_diseases,
        show_resident_basic=form.show_resident_basic,
        note=form.input_note,
        scripts=form.input_scripts,
        wizard=form.wizard,
        wizard_review_fields=form.wizard_review_fields,
    )


def visible_field_keys(
    layout: InputForm,
    values: dict[str, Any],
    *,
    wizard: bool = False,
    external_state: Mapping[str, Any] | None = None,
) -> set[str]:
    condition_values = dict(values)
    condition_values["_is_cancelled"] = bool((external_state or {}).get("cancelled"))
    if wizard:
        from app.forms import wizard as form_wizard

        active_pages = form_wizard.active_pages(
            layout, values, external_state=dict(external_state or {}),
        )
        visible = {key for page in active_pages for key in page.field_keys}
        visible.update(
            field.key
            for page in active_pages
            for field in page.display_fields
            if field.kind == "calculated" and field.input_visible
        )
        condition_values = {**values, "_is_cancelled": bool((external_state or {}).get("cancelled"))}
        page_groups = {page.key for page in form_wizard.pages(layout)}
        for section in layout.sections:
            for group in section.groups:
                if group.key in page_groups and not group.header:
                    continue
                if group.visible_when is not None and not group.visible_when(condition_values):
                    continue
                visible.update(
                    field.key
                    for field in group.fields
                    if field.kind == "calculated"
                    and field.input_visible
                    and (field.visible_when is None or field.visible_when(condition_values))
                )
        return visible

    visible: set[str] = set()
    for section in layout.sections:
        for group in section.groups:
            if group.visible_when is not None and not group.visible_when(condition_values):
                continue
            visible.update(
                field.key
                for field in group.fields
                if field.visible_when is None or field.visible_when(condition_values)
            )
    return visible


def visible_values(
    layout: InputForm,
    values: dict[str, Any],
    *,
    wizard: bool = False,
    external_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    visible = visible_field_keys(
        layout, values, wizard=wizard, external_state=external_state,
    )
    layout_keys = set(layout.all_fields)
    return {
        key: value
        for key, value in values.items()
        if key not in layout_keys or key in visible
    }


def bind_input(
    form: FormDefinition,
    data,
    *,
    layout: InputForm | None = None,
    previous_values: Mapping[str, Any] | None = None,
    input_keys: set[str] | None = None,
    excluded_keys: set[str] | None = None,
    external_state: Mapping[str, Any] | None = None,
    restore_calculated: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    include_validation: bool = True,
    retain_invalid_for_display: bool = False,
) -> BoundInput:
    """Merge submitted fields, convert them, then validate only visible fields."""
    layout = layout or resolve_layout(form)
    values = dict(previous_values or {})
    saved_values = dict(previous_values or {})
    errors = FormErrors()
    invalid_values: dict[str, Any] = {}
    submitted_keys: set[str] = set()
    conversion_failed_keys: set[str] = set()
    allowed_keys = input_keys if input_keys is not None else set(form.schema.all_fields)
    excluded = excluded_keys or set()

    for definition in form.schema.all_fields.values():
        key = definition.key
        if key not in allowed_keys or definition.kind == "calculated":
            continue
        if key in excluded:
            values[key] = _empty_value(definition.kind)
            continue
        if definition.kind == "rows":
            if has_rows(definition, data):
                submitted_keys.add(key)
            rows, row_errors, display_rows = read_rows(definition, data, _read_value)
            for error_key, message in row_errors:
                errors.add_error(error_key, message)
            if row_errors and retain_invalid_for_display:
                invalid_values[key] = display_rows
            values[key] = rows
            continue
        submitted = _field_was_submitted(key, definition, data)
        if submitted:
            submitted_keys.add(key)
        converted, message, raw_value, conversion_failed = _read_value(definition, data)
        if message is not None:
            errors.add_error(key, message)
            if retain_invalid_for_display:
                invalid_values[key] = raw_value
            if conversion_failed:
                conversion_failed_keys.add(key)
                continue
        values[key] = converted

    prepared_values = form.prepare_input(values)
    # External preparation can mutate in place; keep these values for hidden-field restoration.
    external_values = form.prepare_external_input(dict(prepared_values), dict(external_state or {}))
    values = external_values
    trusted_provenance = restore_calculated(values) if restore_calculated else {}

    visible = visible_field_keys(
        layout, values, wizard=form.wizard, external_state=external_state,
    )
    hidden = set(layout.all_fields) - visible
    for key in hidden:
        definition = form.schema.all_fields.get(key)
        if definition is None or definition.kind == "calculated":
            continue
        if key in conversion_failed_keys or key not in submitted_keys:
            values[key] = saved_values.get(key, _empty_value(definition.kind))
        elif key in prepared_values:
            if prepared_values.get(key) != external_values.get(key):
                values[key] = prepared_values[key]
            else:
                values[key] = external_values.get(key, prepared_values[key])

    filtered_errors = _visible_errors(errors, visible, form.schema)
    if include_validation:
        validation_values = dict(values)
        for key in hidden:
            definition = form.schema.all_fields.get(key)
            if definition is not None and definition.kind != "calculated":
                validation_values[key] = _empty_value(definition.kind)
        validation_errors = form.validate(validation_values)
        for key in visible:
            if key in values and validation_values.get(key) != values[key]:
                values[key] = validation_values[key]
        filtered_errors.extend(_visible_errors(validation_errors, visible, form.schema))

    invalid_values = {key: value for key, value in invalid_values.items() if key in visible}
    return BoundInput(values, filtered_errors, invalid_values, trusted_provenance)


def _read_value(definition, data) -> tuple[Any, str | None, Any, bool]:
    key = definition.key
    kind = definition.kind
    if kind == "multi":
        return [item for item in data.getlist(key) if item in definition.options], None, None, False
    if kind == "check":
        return data.get(key) == "1", None, None, False
    if kind == "time" and definition.time_toggle_label and data.get(f"{key}_enabled") != "1":
        return None, None, None, False

    raw = (data.get(key) or "").replace("\r\n", "\n").strip()
    if kind == "choice" and definition.allow_custom_choice and raw == "__custom__":
        custom = (data.get(f"{key}_custom") or "").strip()
        if definition.maxlen and len(custom) > definition.maxlen:
            return custom or None, (
                f"{definition.maxlen}字以内で入力してください（現在 {len(custom)}字）。"
            ), custom, False
        return custom or None, None, None, False
    if raw == "":
        return None, None, None, False
    if kind == "choice":
        if raw not in definition.options:
            return None, "選択肢にない値です。", raw, True
        return raw, None, None, False
    if kind == "number":
        try:
            number = float(raw)
            if not math.isfinite(number):
                raise ValueError
        except ValueError:
            return None, "数値で入力してください。", raw, True
        return (int(number) if number.is_integer() else number), None, None, False
    if kind == "date":
        try:
            return dt.date.fromisoformat(raw).isoformat(), None, None, False
        except ValueError:
            return None, "日付の形式が正しくありません。", raw, True
    if kind == "month":
        try:
            parsed = dt.date.fromisoformat(f"{raw}-01")
            return parsed.strftime("%Y-%m"), None, None, False
        except ValueError:
            return None, "年月の形式が正しくありません。", raw, True
    if kind == "time":
        try:
            return dt.time.fromisoformat(raw).strftime("%H:%M"), None, None, False
        except ValueError:
            return None, "時刻の形式が正しくありません。", raw, True
    if definition.maxlen and len(raw) > definition.maxlen:
        return raw, f"{definition.maxlen}字以内で入力してください（現在 {len(raw)}字）。", raw, False
    return raw, None, None, False


def _visible_errors(errors: FormErrors, visible: set[str], schema: FormSchema) -> FormErrors:
    filtered = FormErrors()
    for key, messages in errors.field_errors.items():
        definition = schema.field_for_error(key)
        if definition is not None and definition.key in visible:
            filtered.field_errors[key] = list(messages)
    filtered.non_field_errors.extend(errors.non_field_errors)
    return filtered


def _field_was_submitted(key: str, definition, data) -> bool:
    return key in data or (
        definition.kind == "time"
        and bool(definition.time_toggle_label)
        and f"{key}_enabled" in data
    )


def _empty_value(kind: str) -> Any:
    if kind in ("multi", "rows"):
        return []
    if kind == "check":
        return False
    return None
