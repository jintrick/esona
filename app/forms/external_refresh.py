"""Refresh i-MEDIC schedule-backed fields when reopening or saving a saved record."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any, Mapping

from app import importer
from app.forms.definition import FormDefinition
from app.forms.printing import display
from app.forms.records import restore_calculated_fields

_TIME_RE = re.compile(r"^(\d{1,2}:\d{2})(?::\d{2})?$")


@dataclass(frozen=True)
class ExternalChange:
    key: str
    label: str
    before: str
    after: str


@dataclass(frozen=True)
class ExternalRefreshResult:
    values: dict[str, Any]
    provenance: dict[str, dict[str, Any]]
    changes: tuple[ExternalChange, ...]


def _comparable_value(field: Any, value: Any) -> Any:
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.time):
        return value.strftime("%H:%M")
    if isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value if str(item).strip() != ""]
        return tuple(items) if items else None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if field.kind == "time" or field.key.endswith("_time"):
        match = _TIME_RE.match(text)
        if match:
            hour, minute = match.group(1).split(":", 1)
            return f"{int(hour):02d}:{minute}"
    return text


def _display_change_value(field: Any, value: Any) -> str:
    text = display(field, value)
    return text if text != "" else "（なし）"


def _sanitize_staff_inputs(form: FormDefinition, values: dict[str, Any]) -> None:
    """Clear staff-entered choices or fields that became invalid after i-MEDIC changed."""
    disabled = form.disabled_options(values)
    for field in form.fields:
        blocked = disabled.get(field.key)
        if not blocked:
            continue
        current = values.get(field.key)
        if field.kind == "multi" and isinstance(current, (list, tuple)):
            values[field.key] = [item for item in current if item not in blocked]
        elif field.kind == "choice" and current in blocked:
            values[field.key] = None

    for key in form.inactive_fields(values):
        field = form.schema.all_fields.get(key)
        if field is None or field.kind == "calculated":
            continue
        if field.kind == "check":
            values[key] = False
        elif field.kind == "multi":
            values[key] = []
        else:
            values[key] = None


def imedic_fields_differ(
    form: FormDefinition,
    left_values: Mapping[str, Any],
    right_values: Mapping[str, Any],
) -> bool:
    """Return True if any visible i-MEDIC-backed calculated field differs between two value dicts."""
    for field in form.fields:
        if field.kind != "calculated" or not field.input_visible or field.key not in form.source_keys:
            continue
        if _comparable_value(field, left_values.get(field.key)) != _comparable_value(
            field, right_values.get(field.key),
        ):
            return True
    return False


def refresh_external_values(
    form: FormDefinition,
    summary: Mapping[str, Any],
    imp: importer.Imported,
    *,
    current_values: Mapping[str, Any] | None = None,
) -> ExternalRefreshResult:
    """Merge latest i-MEDIC values into saved/current values and detect changes against summary."""
    saved_raw = dict(summary.get("field_values") or {})
    saved_comparable_values = dict(saved_raw)
    restore_calculated_fields(form, saved_comparable_values, summary=dict(summary))
    saved_basic = ((summary.get("imedic_snapshot") or {}).get("basic") or {})

    refreshed_values = dict(current_values if current_values is not None else saved_raw)
    imp_provenance = restore_calculated_fields(form, refreshed_values, imp=imp)
    refreshed_provenance = dict(summary.get("field_provenance") or {})
    refreshed_provenance.update(imp_provenance)

    _sanitize_staff_inputs(form, refreshed_values)

    changes: list[ExternalChange] = []
    for field in form.fields:
        if field.kind != "calculated" or not field.input_visible or field.key not in form.source_keys:
            continue
        fallback_key = form.snapshot_basic_fallbacks.get(field.key)
        existed_in_saved = (field.key in saved_raw) or (
            fallback_key is not None and fallback_key in saved_basic
        )
        if not existed_in_saved:
            continue
        before_val = saved_comparable_values.get(field.key)
        after_val = refreshed_values.get(field.key)
        if _comparable_value(field, before_val) != _comparable_value(field, after_val):
            changes.append(ExternalChange(
                key=field.key,
                label=field.label,
                before=_display_change_value(field, before_val),
                after=_display_change_value(field, after_val),
            ))

    return ExternalRefreshResult(
        values=refreshed_values,
        provenance=refreshed_provenance,
        changes=tuple(changes),
    )
