"""Shared page flow and answer encoding for form wizards."""

from __future__ import annotations

import json
from dataclasses import dataclass
from collections.abc import Callable, Iterable
from typing import Any, Literal

from starlette.datastructures import FormData

from app.forms.input_layout import InputField, InputForm, InputGroup
from app.forms.errors import FormError


@dataclass(frozen=True)
class Page:
    key: str
    group: InputGroup
    field_keys: frozenset[str]


@dataclass(frozen=True)
class Resolved:
    answers: dict[str, Any]
    values: dict[str, Any]
    active: tuple[Page, ...]
    dropped_fields: frozenset[str]
    errors: tuple[FormError, ...]


@dataclass(frozen=True)
class WizardState:
    answers: dict[str, Any]
    baseline: dict[str, Any]
    reviewed: tuple[str, ...]
    visited: tuple[str, ...]


@dataclass(frozen=True)
class Outcome:
    view: Literal["page", "review", "save"]
    state: WizardState
    page: Page | None
    resolved: Resolved
    page_errors: tuple[FormError, ...] = ()
    review_errors: tuple[FormError, ...] = ()


def pages(layout: InputForm) -> tuple[Page, ...]:
    """Return wizard groups in declared order with their explicit stable keys."""
    result: list[Page] = []
    for section in layout.sections:
        for group in section.groups:
            if group.header:
                continue
            field_keys = frozenset(
                field.key for field in group.fields
                if field.kind != "calculated" and field.input_visible
            )
            result.append(Page(group.key, group, field_keys))
    return tuple(result)


def raw_values(layout: InputForm, values: dict[str, Any]) -> dict[str, Any]:
    """Encode saved values as the same strings and repeated entries used by controls."""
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


def normalize_raw_values(layout: InputForm, raw: Any) -> dict[str, Any]:
    """Keep only form controls and coerce their posted values to safe scalar shapes."""
    if not isinstance(raw, dict):
        return raw_values(layout, {})
    allowed = {
        field.key for field in layout.schema.fields
        if field.kind != "calculated" and field.input_visible
    }
    allowed.update(f"{key}_custom" for key, field in layout.schema.all_fields.items()
                   if field.kind != "calculated" and field.input_visible
                   and field.kind == "choice" and field.allow_custom_choice)
    allowed.update(f"{key}_enabled" for key, field in layout.schema.all_fields.items()
                   if field.kind != "calculated" and field.input_visible
                   and field.kind == "time" and field.time_toggle_label)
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
        if field.kind == "calculated" or not field.input_visible:
            continue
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


def merge_page(
    layout: InputForm,
    answers: dict[str, Any],
    page: Page,
    posted: FormData,
) -> dict[str, Any]:
    """Replace the current page's answers with exactly the controls it submitted."""
    result = dict(answers)
    names: set[str] = set()
    page_fields = [field for field in page.group.fields if field.key in page.field_keys]
    for field in page_fields:
        names.add(field.key)
        if field.kind == "choice" and field.allow_custom_choice:
            names.add(f"{field.key}_custom")
        if field.kind == "time" and field.time_toggle_label:
            names.add(f"{field.key}_enabled")
    for name in names:
        result.pop(name, None)
    for field in page_fields:
        if field.kind == "multi":
            selected = posted.getlist(field.key)
            if selected:
                result[field.key] = selected
        elif field.kind == "check":
            if posted.get(field.key) == "1":
                result[field.key] = "1"
        elif field.kind == "time" and field.time_toggle_label:
            if posted.get(f"{field.key}_enabled") == "1":
                value = posted.get(field.key, "")
                if value:
                    result[field.key] = value
                    result[f"{field.key}_enabled"] = "1"
        elif field.kind == "choice" and field.allow_custom_choice:
            selected = posted.get(field.key, "")
            if selected:
                result[field.key] = selected
                if selected == "__custom__":
                    custom = posted.get(f"{field.key}_custom", "")
                    if custom:
                        result[f"{field.key}_custom"] = custom
        else:
            value = posted.get(field.key, "")
            if value:
                result[field.key] = value
    return result


def _page_control_names(page: Page) -> set[str]:
    names: set[str] = set()
    for field in page.group.fields:
        if field.key not in page.field_keys:
            continue
        names.update(_field_control_names(field))
    return names


def _field_control_names(field: InputField) -> set[str]:
    names = {field.key}
    if field.kind == "choice" and field.allow_custom_choice:
        names.add(f"{field.key}_custom")
    if field.kind == "time" and field.time_toggle_label:
        names.add(f"{field.key}_enabled")
    return names


def _without_dropped(
    answers: dict[str, Any],
    layout: InputForm,
    all_pages: tuple[Page, ...],
    dropped_page_keys: set[str],
    dropped_field_keys: set[str],
) -> dict[str, Any]:
    dropped = set().union(*(
        _page_control_names(page) for page in all_pages if page.key in dropped_page_keys
    )) if dropped_page_keys else set()
    for key in dropped_field_keys:
        field = layout.all_fields.get(key)
        if field is not None:
            dropped.update(_field_control_names(field))
    return {key: value for key, value in answers.items() if key not in dropped}


def _dropped_page_fields(all_pages: tuple[Page, ...], dropped_page_keys: set[str]) -> set[str]:
    return set().union(*(
        page.field_keys for page in all_pages if page.key in dropped_page_keys
    )) if dropped_page_keys else set()


def _empty_dropped_values(
    values: dict[str, Any], layout: InputForm, dropped_fields: Iterable[str],
) -> None:
    for key in dropped_fields:
        field = layout.all_fields.get(key)
        if field is None:
            continue
        values[key] = [] if field.kind == "multi" else False if field.kind == "check" else None


def resolve(
    form,
    layout: InputForm,
    answers: dict[str, Any],
    *,
    compose: Callable[[dict[str, Any]], tuple[dict[str, Any], list[FormError]]],
    context: dict[str, Any] | None = None,
) -> Resolved:
    all_pages = pages(layout)
    dropped_keys: set[str] = set()
    dropped_field_keys: set[str] = set()
    extra_context = context or {}
    while True:
        current_answers = _without_dropped(
            answers, layout, all_pages, dropped_keys, dropped_field_keys,
        )
        values, _ = compose(current_answers)
        current_dropped_fields = _dropped_page_fields(all_pages, dropped_keys) | dropped_field_keys
        _empty_dropped_values(values, layout, current_dropped_fields)
        state = {**values, **extra_context}
        newly_dropped = {
            page.key for page in all_pages
            if page.key not in dropped_keys
            and page.group.visible_when is not None
            and not page.group.visible_when(state)
        }
        if newly_dropped:
            dropped_keys.update(newly_dropped)
            continue
        newly_hidden = {
            field.key
            for page in all_pages if page.key not in dropped_keys
            for field in page.group.fields
            if field.key in page.field_keys
            and field.visible_when is not None
            and not field.visible_when(state)
            and field.key not in dropped_field_keys
        }
        if not newly_hidden:
            break
        dropped_field_keys.update(newly_hidden)

    final_answers = _without_dropped(
        answers, layout, all_pages, dropped_keys, dropped_field_keys,
    )
    values, parse_errors = compose(final_answers)
    dropped_fields = frozenset(
        _dropped_page_fields(all_pages, dropped_keys) | dropped_field_keys
    )
    _empty_dropped_values(values, layout, dropped_fields)
    errors = list(parse_errors)
    errors.extend(form.validate(values))
    filtered: list[FormError] = []
    for error in errors:
        if not error.fields:
            filtered.append(error)
            continue
        fields = tuple(field for field in error.fields if field not in dropped_fields)
        if fields:
            filtered.append(FormError(error.message, fields))

    active = tuple(page for page in all_pages if page.key not in dropped_keys)
    for error in parse_errors:
        for key in error.fields:
            if key in dropped_fields or key not in final_answers or key not in layout.all_fields:
                continue
            field = layout.all_fields[key]
            raw_value = final_answers[key]
            if field.kind == "choice" and field.allow_custom_choice and raw_value == "__custom__":
                raw_value = final_answers.get(f"{key}_custom") or None
            elif field.kind == "check":
                raw_value = raw_value == "1"
            elif field.kind == "multi":
                raw_value = raw_value if isinstance(raw_value, list) else []
            values[key] = raw_value
    return Resolved(final_answers, values, active, dropped_fields, tuple(filtered))


def errors_for_page(
    errors: Iterable[FormError],
    current: Page,
    remaining: Iterable[Page],
) -> tuple[FormError, ...]:
    current_fields = current.field_keys
    remaining_fields = set().union(*(page.field_keys for page in remaining))
    return tuple(
        error for error in errors
        if error.fields
        and current_fields.intersection(error.fields)
        and not remaining_fields.intersection(error.fields)
    )


def advance(
    form,
    layout: InputForm,
    state: WizardState,
    action: str,
    posted: FormData,
    *,
    compose: Callable[[dict[str, Any]], tuple[dict[str, Any], list[FormError]]],
    context: dict[str, Any] | None = None,
) -> Outcome:
    all_pages = pages(layout)
    by_key = {page.key: page for page in all_pages}
    known = set(by_key)
    if any(key not in known for key in (*state.reviewed, *state.visited)):
        raise ValueError("unknown wizard page key")

    if action.startswith("change:"):
        target_key = action.removeprefix("change:")
        if target_key not in known:
            raise ValueError("unknown wizard page key")
        resolved = resolve(form, layout, state.answers, compose=compose, context=context)
        active_keys = {page.key for page in resolved.active}
        if target_key not in active_keys:
            raise ValueError("inactive wizard page key")
        next_state = WizardState(
            resolved.answers, state.baseline,
            tuple(page.key for page in resolved.active), (target_key,),
        )
        return Outcome("page", next_state, by_key[target_key], resolved)

    if action not in {"next", "back", "confirm"}:
        raise ValueError("invalid wizard action")

    if action in {"next", "back"}:
        if not state.visited:
            raise ValueError("wizard has no current page")
        current_key = state.visited[-1]
        current = by_key.get(current_key)
        if current is None:
            raise ValueError("unknown wizard page key")
        answers = merge_page(layout, state.answers, current, posted)
    else:
        answers = state.answers

    resolved = resolve(form, layout, answers, compose=compose, context=context)
    active_keys = {page.key for page in resolved.active}
    if action == "confirm":
        if resolved.errors:
            next_state = WizardState(resolved.answers, state.baseline, (), ())
            return Outcome("review", next_state, None, resolved, review_errors=resolved.errors)
        return Outcome("save", WizardState(resolved.answers, state.baseline, (), ()), None, resolved)

    if current_key not in active_keys:
        raise ValueError("inactive wizard page key")

    if action == "back":
        visited = tuple(key for key in state.visited[:-1] if key in active_keys)
        if visited:
            target = by_key[visited[-1]]
            next_state = WizardState(resolved.answers, state.baseline, state.reviewed, visited)
            return Outcome("page", next_state, target, resolved)
        if state.reviewed:
            next_state = WizardState(resolved.answers, state.baseline, state.reviewed, ())
            return Outcome("review", next_state, None, resolved)
        target = resolved.active[0] if resolved.active else None
        visited = (target.key,) if target else ()
        next_state = WizardState(resolved.answers, state.baseline, (), visited)
        return Outcome("page" if target else "review", next_state, target, resolved)

    remaining = tuple(
        page for page in resolved.active
        if page.key not in state.reviewed and page.key not in state.visited
    )
    page_errors = errors_for_page(resolved.errors, current, remaining)
    if page_errors:
        next_state = WizardState(resolved.answers, state.baseline, state.reviewed, state.visited)
        return Outcome("page", next_state, current, resolved, page_errors=page_errors)
    if remaining:
        target = remaining[0]
        visited = (*state.visited, target.key)
        next_state = WizardState(resolved.answers, state.baseline, state.reviewed, visited)
        return Outcome("page", next_state, target, resolved)
    next_state = WizardState(resolved.answers, state.baseline, (), ())
    return Outcome("review", next_state, None, resolved)
