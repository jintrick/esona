"""Shared page flow and answer encoding for form wizards."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from starlette.datastructures import FormData

from app.forms.input_layout import InputForm, InputGroup


@dataclass(frozen=True)
class Page:
    key: str
    group: InputGroup


def pages(layout: InputForm) -> tuple[Page, ...]:
    """Return input groups in their declared order with stable request keys."""
    result: list[Page] = []
    for section_index, section in enumerate(layout.sections):
        for group_index, group in enumerate(section.groups):
            if group.header or group.step or not group.fields:
                continue
            result.append(Page(f"page-{section_index}-{group_index}", group))
    return tuple(result)


def active_pages(all_pages: tuple[Page, ...], values: dict[str, Any]) -> tuple[Page, ...]:
    return tuple(
        page for page in all_pages
        if page.group.visible_when is None or page.group.visible_when(values)
    )


def raw_values(layout: InputForm, values: dict[str, Any]) -> dict[str, Any]:
    """Encode saved values as the same strings and repeated entries used by controls."""
    encoded: dict[str, Any] = {}
    for field in layout.schema.fields:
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


def normalize_raw_values(layout: InputForm, raw: Any) -> dict[str, Any]:
    """Keep only form controls and coerce their posted values to safe scalar shapes."""
    if not isinstance(raw, dict):
        return raw_values(layout, {})
    allowed = set(layout.schema.all_fields)
    allowed.update(f"{key}_custom" for key, field in layout.schema.all_fields.items()
                   if field.kind == "choice" and field.allow_custom_choice)
    allowed.update(f"{key}_enabled" for key, field in layout.schema.all_fields.items()
                   if field.kind == "time" and field.time_toggle_label)
    normalized: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in allowed:
            continue
        if isinstance(value, list):
            normalized[key] = [str(item) for item in value if isinstance(item, (str, int, float))]
        elif isinstance(value, (str, int, float)):
            normalized[key] = str(value)
    return normalized


def json_values(values: dict[str, Any]) -> str:
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def form_data(layout: InputForm, raw: dict[str, Any]) -> FormData:
    pairs: list[tuple[str, str]] = []
    for field in layout.schema.fields:
        value = raw.get(field.key)
        if field.kind == "multi":
            if isinstance(value, list):
                pairs.extend((field.key, item) for item in value)
        elif value is not None:
            pairs.append((field.key, str(value)))
        for suffix in ("_custom", "_enabled"):
            companion = raw.get(f"{field.key}{suffix}")
            if companion is not None:
                pairs.append((f"{field.key}{suffix}", str(companion)))
    return FormData(pairs)


def merge_posted_page(
    layout: InputForm,
    raw: dict[str, Any],
    page: Page,
    posted: FormData,
    *,
    inactive_fields: set[str],
    hidden_fields: set[str],
) -> dict[str, Any]:
    """Take this page's live controls while carrying answers from the other pages."""
    result = dict(raw)
    for field in page.group.fields:
        if field.key in inactive_fields or field.key in hidden_fields:
            continue
        if field.kind == "multi":
            result[field.key] = posted.getlist(field.key)
        elif field.kind == "check":
            result.pop(field.key, None)
            if posted.get(field.key) == "1":
                result[field.key] = "1"
        elif field.kind == "time" and field.time_toggle_label:
            result.pop(field.key, None)
            result.pop(f"{field.key}_enabled", None)
            if posted.get(f"{field.key}_enabled") == "1":
                result[field.key] = posted.get(field.key, "")
                result[f"{field.key}_enabled"] = "1"
        elif field.kind == "choice" and field.allow_custom_choice:
            result.pop(f"{field.key}_custom", None)
            selected = posted.get(field.key, "")
            result[field.key] = selected
            if selected == "__custom__":
                result[f"{field.key}_custom"] = posted.get(f"{field.key}_custom", "")
        else:
            result[field.key] = posted.get(field.key, "")
    return result


def clear_inactive_values(layout: InputForm, pages_to_clear: tuple[Page, ...], values: dict[str, Any]) -> None:
    for page in pages_to_clear:
        for field in page.group.fields:
            if field.kind == "calculated":
                continue
            values[field.key] = [] if field.kind == "multi" else False if field.kind == "check" else None


def resolve_active_pages(
    layout: InputForm,
    values: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> tuple[tuple[Page, ...], set[str]]:
    """Clear inactive answers and recalculate page visibility until it stabilizes."""
    all_pages = pages(layout)
    previous_keys: tuple[str, ...] | None = None
    while True:
        active = active_pages(all_pages, {**values, **(context or {})})
        active_keys = tuple(page.key for page in active)
        if active_keys == previous_keys:
            break
        active_key_set = set(active_keys)
        inactive_pages = tuple(page for page in all_pages if page.key not in active_key_set)
        clear_inactive_values(layout, inactive_pages, values)
        previous_keys = active_keys

    active_key_set = set(active_keys)
    active_field_keys = {
        field.key for page in active for field in page.group.fields
    }
    inactive_field_keys = {
        field.key for page in all_pages if page.key not in active_key_set
        for field in page.group.fields if field.key not in active_field_keys
    }
    return active, inactive_field_keys


def first_page_after(active: tuple[Page, ...], current_key: str, excluded_keys: set[str] | None = None) -> Page | None:
    excluded_keys = excluded_keys or set()
    current_index = next((index for index, page in enumerate(active) if page.key == current_key), -1)
    return next(
        (page for page in active[current_index + 1:] if page.key not in excluded_keys),
        None,
    )


def previous_page(active: tuple[Page, ...], current_key: str) -> Page | None:
    current_index = next((index for index, page in enumerate(active) if page.key == current_key), -1)
    return active[current_index - 1] if current_index > 0 else None
