"""Copy values from another saved form when a new form is created.

A form declares only which of its fields come from which fields of another form
(``SavedFormCopy``). The shared creation path calls ``copy_latest_saved_values``
for a new form only. Saved forms keep the copied values: reopening, editing and
printing never read the source form again (``.claude/rules/form-records.md``),
and the Access migration does not call this module, so migrated records keep
these fields empty.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app import store
from app.forms.printing import display

if TYPE_CHECKING:
    from app.forms.definition import FormDefinition


ORIGIN = "saved_form"


@dataclass(frozen=True)
class SavedFormCopy:
    """Fields copied from the latest saved record of another form."""

    source_form: str
    # (写し先の項目キー, 写し元の項目キー)
    fields: tuple[tuple[str, str], ...]


def _iso_date(value: Any) -> str | None:
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if value:
        return str(value)[:10]
    return None


def copy_latest_saved_values(
    form: FormDefinition,
    ptid: int,
    values: dict[str, Any],
    forms: Mapping[str, FormDefinition],
) -> dict[str, dict[str, Any]]:
    """Overwrite every declared target field from the latest saved source record.

    The source record is ``store.latest``: the same resident's non-deleted record of
    the source form with the newest written date (then the largest id). Values are
    stored as the source form's display text, because the targets are read-only
    (calculated) fields shown as text. Returns the provenance of every target field.
    """
    copy = form.saved_form_copy
    if copy is None:
        return {}
    source_form = forms[copy.source_form]
    record = store.latest(ptid, copy.source_form)
    base = {
        "origin": ORIGIN,
        "source_form": copy.source_form,
        "source_label": source_form.title,
        "date_kind": "記載日",
        "note": "",
    }
    provenance: dict[str, dict[str, Any]] = {}
    if record is None:
        for target, _source in copy.fields:
            values[target] = None
            provenance[target] = {
                **base, "source_record_id": None, "recorded_on": None, "status": "missing",
            }
        return provenance

    saved_values = record.get("field_values") or {}
    recorded_on = _iso_date(record.get("written_on")) or _iso_date(record.get("created_at"))
    for target, source in copy.fields:
        text = display(source_form.schema.all_fields[source], saved_values.get(source))
        values[target] = text or None
        provenance[target] = {
            **base,
            "source_record_id": record["id"],
            "recorded_on": recorded_on,
            "status": "present" if text else "empty",
        }
    return provenance


def saved_form_copy_notice(
    form: FormDefinition,
    provenance: Mapping[str, Mapping[str, Any]] | None,
    forms: Mapping[str, FormDefinition],
) -> str:
    """One line telling staff which saved record the copied fields came from."""
    copy = form.saved_form_copy
    if copy is None or not copy.fields:
        return ""
    label = forms[copy.source_form].title
    source = (provenance or {}).get(copy.fields[0][0]) or {}
    if source.get("origin") != ORIGIN:
        return f"{label}から写した値はありません。"
    if source.get("status") == "missing":
        return f"保存済みの{label}が無いため、{label}から写す項目は空です。"
    date_text = ""
    recorded_on = source.get("recorded_on")
    if recorded_on:
        try:
            parsed = dt.date.fromisoformat(str(recorded_on)[:10])
            date_text = f"（記載日 {parsed.year}/{parsed.month}/{parsed.day}）"
        except ValueError:
            date_text = ""
    return f"{label}{date_text}から写しています。この画面では直せません。直すときは{label}で直してください。"


def validate_saved_form_copies(definitions: Mapping[str, FormDefinition]) -> None:
    """Reject copy declarations that cannot work, so the application does not start."""
    for key, form in definitions.items():
        copy = form.saved_form_copy
        if copy is None:
            continue
        if form.wizard:
            raise ValueError(f"ウィザードの帳票では、ほかの帳票から写せません: {key}")
        source_form = definitions.get(copy.source_form)
        if source_form is None:
            raise ValueError(f"写し元の帳票が登録されていません: {key} ← {copy.source_form}")
        targets: set[str] = set()
        for target, source in copy.fields:
            if source not in source_form.schema.all_fields:
                raise ValueError(f"写し元の項目がありません: {key}.{target} ← {copy.source_form}.{source}")
            field = form.schema.all_fields.get(target)
            if field is None:
                raise ValueError(f"写し先の項目がありません: {key}.{target}")
            if field.kind != "calculated":
                raise ValueError(f"写し先の項目は計算欄（calculated）にしてください: {key}.{target}")
            if target in form.source_keys:
                raise ValueError(f"写し先の項目に i-MEDIC の取り込み元があります: {key}.{target}")
            if target in targets:
                raise ValueError(f"写し先の項目が重複しています: {key}.{target}")
            targets.add(target)
