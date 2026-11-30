"""Build initial form values and their shared provenance."""

from __future__ import annotations

import datetime as dt
from typing import Any

from app import importer
from app.forms.copy_policy import carry_mode
from app.forms.definition import FormDefinition


def _has_value(definition, value: Any) -> bool:
    if value is None or value == "":
        return False
    if isinstance(value, list) and not value:
        return False
    return True


def _base_date(base: dict[str, Any] | None) -> str | None:
    if not base:
        return None
    written_on = base.get("written_on")
    if written_on:
        return written_on.isoformat() if isinstance(written_on, dt.date) else str(written_on)[:10]
    created_at = base.get("created_at")
    if isinstance(created_at, dt.datetime):
        return created_at.date().isoformat()
    return None


def initial_values(
    form: FormDefinition, imp: importer.Imported, base: dict[str, Any] | None
) -> tuple[dict[str, Any], dict[str, str], dict[str, str], dict[str, dict[str, Any]]]:
    """取り込み日と前回記載日を共通規則で比べ、値と出どころを組み立てる。"""
    previous = base.get("field_values", {}) if base else {}
    previous_provenance = base.get("field_provenance", {}) if base else {}
    previous_date = _base_date(base)
    values: dict[str, Any] = {}
    origin: dict[str, str] = {}
    offers: dict[str, str] = {}
    provenance: dict[str, dict[str, Any]] = {}

    def previous_source(key: str, item: importer.ImportedValue | None = None) -> dict[str, Any]:
        saved = dict(previous_provenance.get(key) or {})
        if not saved:
            saved = {
                "origin": "prev", "recorded_on": previous_date,
                "source_label": "前回サマリー", "date_kind": "記載日",
                "status": "present" if _has_value(form.schema.all_fields[key], previous.get(key)) else "empty",
                "note": "",
            }
        if item and item.status == "reference_only" and item.reference_value is not None:
            saved["reference_value"] = item.reference_value
        return saved

    def use_previous(key: str, item: importer.ImportedValue | None = None) -> None:
        source = previous_source(key, item)
        if key in previous:
            values[key] = previous[key]
        origin[key] = str(source.get("origin") or "prev")
        provenance[key] = source

    def imported_source(item: importer.ImportedValue) -> dict[str, Any]:
        source: dict[str, Any] = {
            "origin": "imedic",
            "recorded_on": item.recorded_on,
            "source_label": item.source_label,
            "date_kind": item.date_kind,
            "status": item.status,
            "note": "",
        }
        if item.reference_value is not None:
            source["reference_value"] = item.reference_value
        return source

    for definition in form.fields:
        key = definition.key
        source = form.source_keys.get(key)
        item = imp.items.get(source) if source else None
        prev = previous.get(key)
        mode = carry_mode(form, definition)
        source_backed = source is not None
        prev_is_saved = key in previous or key in previous_provenance
        prev_is_empty = not _has_value(definition, prev)

        reference_is_form_value = bool(
            item and item.status == "reference_only"
            and definition.kind == "choice" and item.reference_value in definition.options
        )
        import_has_value_state = bool(
            item and (
                item.status in ("present", "empty", "unreadable", "partial")
                or reference_is_form_value
            )
        )
        choose_import = bool(
            import_has_value_state
            and (
                not prev_is_saved
                or (not source_backed and mode == "none")
                or (item.recorded_on is not None and previous_date is not None and item.recorded_on > previous_date)
            )
        )
        if choose_import and item is not None:
            if item.status == "partial" and item.partial is not None:
                present, absent = item.partial
                kept = [value for value in (prev or []) if value not in present | absent]
                merged = [option for option in definition.options if option in kept or option in present]
                if merged:
                    values[key] = merged
                origin[key] = "imedic" if present else "prev"
                previous_options = (previous_provenance.get(key) or {}).get("selections", {})
                selections = {
                    option: imported_source(item) if option in present
                    else previous_options.get(option) or previous_source(key)
                    for option in merged
                }
                provenance[key] = {
                    **imported_source(item),
                    "origin": "mixed" if present and kept else origin[key],
                    "selections": selections,
                }
                continue
            elif item.status == "present":
                values[key] = item.value
                origin[key] = "imedic"
            elif reference_is_form_value:
                values[key] = item.reference_value
                origin[key] = "imedic"
            elif item.status in ("empty", "unreadable"):
                values[key] = None
                origin[key] = "imedic"
            provenance[key] = imported_source(item)
            continue

        if source_backed and item and item.status in ("missing", "reference_only"):
            if prev_is_saved:
                use_previous(key, item)
            elif item.status == "missing":
                origin[key] = "imedic"
                provenance[key] = imported_source(item)
            continue

        if source_backed and import_has_value_state and prev_is_saved:
            # A source-backed field follows the same date comparison even when its
            # usual carry policy would only offer, or omit, the previous value.
            use_previous(key, item)
            continue

        if item and item.status == "partial" and item.partial is not None and mode == "copy":
            # The source date is not newer. The prior selection already represents
            # the winning summary as a whole.
            if not prev_is_empty:
                use_previous(key, item)
            continue

        if item and item.status not in ("missing", "reference_only") and item.recorded_on is None:
            # Without a comparison date, retain the previous usable value.
            if prev_is_saved and not prev_is_empty and mode == "copy":
                use_previous(key, item)
            continue

        if prev_is_empty:
            if key in previous_provenance and mode == "copy":
                use_previous(key, item)
            if item and item.status == "reference_only":
                origin[key] = "imedic"
                provenance[key] = {
                    **imported_source(item),
                }
            continue
        if mode == "copy":
            use_previous(key, item)
        elif mode == "offer":
            offers[key] = str(prev)

        if item and item.status == "reference_only" and key not in provenance:
            origin[key] = "imedic"
            provenance[key] = {
                **imported_source(item),
            }

    values["written_on"] = dt.date.today().isoformat()
    return values, origin, offers, provenance
