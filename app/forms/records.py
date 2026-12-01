"""Shared helpers for the values stored with a saved form record."""
from __future__ import annotations

import datetime as dt
from typing import Any

from app import importer
from app.forms.definition import FormDefinition


def snapshot(imp: importer.Imported) -> dict[str, Any]:
    return {
        "basic": imp.basic,
        "diseases": imp.diseases,
        "fetched_at": dt.datetime.now().isoformat(timespec="seconds"),
    }


def imported_source(item: importer.ImportedValue) -> dict[str, Any]:
    return {
        "origin": "imedic",
        "recorded_on": item.recorded_on,
        "source_label": item.source_label,
        "date_kind": item.date_kind,
        "status": item.status,
        "note": "",
    }


def restore_calculated_fields(
    form: FormDefinition,
    values: dict[str, Any],
    *,
    imp: importer.Imported | None = None,
    summary: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Restore calculated fields from the current import or the saved record."""
    provenance: dict[str, dict[str, Any]] = {}
    saved_values = (summary or {}).get("field_values", {})
    saved_provenance = (summary or {}).get("field_provenance", {})
    saved_basic = ((summary or {}).get("imedic_snapshot") or {}).get("basic") or {}
    for field in form.fields:
        source_key = form.source_keys.get(field.key)
        if field.kind != "calculated" or source_key is None:
            continue
        if imp is not None:
            item = imp.items.get(source_key)
            if item is None:
                values[field.key] = None
                continue
            values[field.key] = item.value
            provenance[field.key] = imported_source(item)
        elif field.key in saved_values:
            values[field.key] = saved_values[field.key]
            if field.key in saved_provenance:
                provenance[field.key] = saved_provenance[field.key]
        elif (basic_key := form.snapshot_basic_fallbacks.get(field.key)) in saved_basic:
            values[field.key] = saved_basic[basic_key]
    return provenance
