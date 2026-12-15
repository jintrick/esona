"""Copy values from another saved form when a new form is created.

A form declares only which of its fields come from which fields of another form
(``SavedFormCopy``). Two ways are declared the same way:

- Without ``choice``, the shared creation path copies from the latest saved source
  record into read-only (calculated) fields, and reads that record again on save
  (``copy_latest_saved_values``).
- With ``choice`` (``SavedRecordChoice``), staff pick one of the resident's saved
  source records on the new form; picking fills ordinary input fields, which staff
  may still change. Saving keeps the submitted values as they are.

Saved forms keep the copied values: reopening, editing and printing never read the
source form again (``.claude/rules/form-records.md``), and the Access migration does
not call this module, so migrated records keep these fields as Access had them.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

from app import store
from app.forms.printing import display

if TYPE_CHECKING:
    from app.forms.definition import FormDefinition


ORIGIN = "saved_form"
# 新規作成の画面で、選んだ写し元の記録の ID を送る radio の name。
CHOICE_INPUT_NAME = "_saved_record_choice"


@dataclass(frozen=True)
class SavedRecordChoice:
    """Staff pick the source record on the new form instead of always using the latest one."""

    # 写し元の帳票の日付項目（kind="date"）。候補の絞り込み・並び・表示に使う。
    date_field: str
    # 選べる記録と、最初に選んでおく記録の決め方。今は次の1種類だけ:
    # "nearest_before_and_after_today" … 今日以降でいちばん近い記録1件と、今日より前でいちばん近い記録1件
    # （多くて2件。日付の無い記録は出さない）。最初は今日以降の方、無ければ今日より前の方、どちらも無ければ「選ばない」。
    candidates: Literal["nearest_before_and_after_today"]


@dataclass(frozen=True)
class SavedFormCopy:
    """Fields copied from a saved record of another form."""

    source_form: str
    # (写し先の項目キー, 写し元の項目キー)
    fields: tuple[tuple[str, str], ...]
    # None なら最新の保存済みの記録から表示専用の欄へ写す。指定すると職員が記録を選ぶ。
    choice: SavedRecordChoice | None = None


# 写し先と写し元で種類が違っても、文字のまま写せる項目の種類。
_TEXT_KINDS = frozenset(("text", "suggest"))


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
    copied in their stored form. Returns the provenance of every target field.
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
        value = saved_values.get(source)
        values[target] = value
        provenance[target] = {
            **base,
            "source_record_id": record["id"],
            "recorded_on": recorded_on,
            "status": "empty" if value is None or value == "" or value == [] else "present",
        }
    return provenance


def copied_display_values(
    form: FormDefinition, values: Mapping[str, Any], forms: Mapping[str, FormDefinition],
) -> dict[str, Any]:
    """Format copied read-only values without changing their saved representation."""
    result = dict(values)
    copy = form.saved_form_copy
    if copy is None or copy.choice is not None:
        return result
    fields = forms[copy.source_form].schema.all_fields
    for target, source in copy.fields:
        value = values.get(target)
        field = fields[source]
        if isinstance(value, str) and field.kind in {"multi", "check", "number"}:
            result[target] = value
        elif isinstance(value, str) and value and field.kind == "date":
            try:
                canonical = dt.date.fromisoformat(value).isoformat() == value
            except ValueError:
                canonical = False
            result[target] = display(field, value) if canonical else value
        else:
            result[target] = display(field, value)
    return result


def copied_print_schema(
    form: FormDefinition, values: Mapping[str, Any], forms: Mapping[str, FormDefinition],
):
    """Use the source field's print semantics for copied read-only values."""
    copy = form.saved_form_copy
    if copy is None or copy.choice is not None:
        return form.schema
    source_form = forms[copy.source_form]
    controls = {
        control.key: control
        for section in source_form.print_sections
        for group in section.groups
        for control in group.fields
    }
    targets = dict(copy.fields)
    fields = []
    for target in form.schema.fields:
        source_key = targets.get(target.key)
        if source_key is None:
            fields.append(target)
            continue
        source = source_form.schema.all_fields[source_key]
        value = values.get(target.key)
        legacy_text = isinstance(value, str) and source.kind in {"multi", "check", "number"}
        if isinstance(value, str) and value and source.kind == "date":
            try:
                legacy_text = dt.date.fromisoformat(value).isoformat() != value
            except ValueError:
                legacy_text = True
        if legacy_text:
            fields.append(target)
            continue
        control = controls.get(source_key)
        unit = control.unit if control and control.unit else source.unit
        fields.append(replace(source, key=target.key, label=target.label, unit=unit))
    return replace(form.schema, fields=tuple(fields))


def _source_records(ptid: int, source_form: str) -> list[dict[str, Any]]:
    """The resident's non-deleted records of the source form (``store.list_for_resident``)."""
    return [row for row in store.list_for_resident(ptid) if row["form_type"] == source_form]


def _record_date(record: Mapping[str, Any], date_field: str) -> dt.date | None:
    value = (record.get("field_values") or {}).get(date_field)
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not value:
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _nearest_records(
    records: list[dict[str, Any]], choice: SavedRecordChoice, today: dt.date,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(the nearest record on or after today, the nearest record before today); the same date: the larger id."""
    dated = [
        (date, record) for record in records
        if (date := _record_date(record, choice.date_field)) is not None
    ]
    upcoming = [(date, record) for date, record in dated if date >= today]
    past = [(date, record) for date, record in dated if date < today]
    nearest_upcoming = min(upcoming, key=lambda item: (item[0], -item[1]["id"]), default=None)
    nearest_past = max(past, key=lambda item: (item[0], item[1]["id"]), default=None)
    return (
        nearest_upcoming[1] if nearest_upcoming is not None else None,
        nearest_past[1] if nearest_past is not None else None,
    )


def _choice_records(
    records: list[dict[str, Any]], choice: SavedRecordChoice, today: dt.date,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """(the records staff can pick, newest date first; the record selected first) by ``choice.candidates``."""
    upcoming, past = _nearest_records(records, choice, today)
    return [record for record in (upcoming, past) if record is not None], upcoming or past


def _copy_value(value: Any) -> Any:
    """The saved source value as an input value (dates as ISO text, empty as None)."""
    if isinstance(value, (dt.date, dt.datetime)):
        return _iso_date(value)
    if value is None or value == "" or value == []:
        return None
    return value


def copy_saved_values_for_new_form(
    form: FormDefinition,
    ptid: int,
    values: dict[str, Any],
    forms: Mapping[str, FormDefinition],
    *,
    today: dt.date,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Fill the declared target fields when a new form is opened.

    Returns (provenance of the copied fields, what the form shows for picking a record).
    Without ``choice`` this is ``copy_latest_saved_values`` and there is nothing to pick.
    With ``choice`` the source records are read once, and that one result gives both the
    target fields (the saved values of the record selected first, or empty) and the
    choices with the same record selected, so the two cannot disagree. No provenance is
    returned: the targets are ordinary input fields staff may change.
    """
    copy = form.saved_form_copy
    if copy is None:
        return {}, None
    if copy.choice is None:
        return copy_latest_saved_values(form, ptid, values, forms), None
    records, record = _choice_records(_source_records(ptid, copy.source_form), copy.choice, today)
    saved_values = (record.get("field_values") or {}) if record is not None else {}
    for target, source in copy.fields:
        values[target] = _copy_value(saved_values.get(source))
    return {}, _choice_view(form, forms, records, str(record["id"]) if record is not None else "")


def _same_input_value(submitted: Any, saved: Any) -> bool:
    submitted, saved = _copy_value(submitted), _copy_value(saved)
    if submitted is None or saved is None:
        return submitted is None and saved is None
    return str(submitted) == str(saved)


def restore_copied_values_on_save(
    form: FormDefinition,
    ptid: int,
    values: dict[str, Any],
    forms: Mapping[str, FormDefinition],
    submitted_choice: Any,
) -> dict[str, dict[str, Any]]:
    """Copied values and their provenance when a new form is saved.

    Without ``choice`` the submitted values are discarded and read again from the latest
    saved source record (``copy_latest_saved_values``). With ``choice`` the submitted
    values are kept as staff left them; only the target fields still equal to the chosen
    record's values get that record as their provenance. A choice that is empty, not a
    number, or not a non-deleted source record of this resident gives no provenance.
    """
    copy = form.saved_form_copy
    if copy is None:
        return {}
    if copy.choice is None:
        return copy_latest_saved_values(form, ptid, values, forms)
    try:
        record_id = int(str(submitted_choice or "").strip())
    except ValueError:
        return {}
    record = store.get(record_id)
    if record is None or record["ptid"] != ptid or record["form_type"] != copy.source_form:
        return {}
    saved_values = record.get("field_values") or {}
    recorded_on = _iso_date(record.get("written_on")) or _iso_date(record.get("created_at"))
    provenance: dict[str, dict[str, Any]] = {}
    for target, source in copy.fields:
        saved = saved_values.get(source)
        if not _same_input_value(values.get(target), saved):
            continue
        provenance[target] = {
            "origin": ORIGIN,
            "source_form": copy.source_form,
            "source_label": forms[copy.source_form].title,
            "source_record_id": record["id"],
            "recorded_on": recorded_on,
            "date_kind": "記載日",
            "status": "present" if _copy_value(saved) is not None else "empty",
            "note": "",
        }
    return provenance


def saved_record_choice_view(
    form: FormDefinition,
    ptid: int,
    forms: Mapping[str, FormDefinition],
    *,
    today: dt.date,
    selected: str,
) -> dict[str, Any] | None:
    """The choices shown again after a new form is submitted with an error (None: the form has no choice).

    The records offered are narrowed by the declared ``candidates`` rule. ``selected`` is the
    submitted text: the matching offered record is selected, or "選ばない" for empty text or a
    record that is not offered. The first display uses ``copy_saved_values_for_new_form``.
    """
    copy = form.saved_form_copy
    if copy is None or copy.choice is None:
        return None
    records, _initial = _choice_records(_source_records(ptid, copy.source_form), copy.choice, today)
    selected_id = selected if any(str(record["id"]) == selected for record in records) else ""
    return _choice_view(form, forms, records, selected_id)


def _choice_view(
    form: FormDefinition,
    forms: Mapping[str, FormDefinition],
    records: list[dict[str, Any]],
    selected_id: str,
) -> dict[str, Any]:
    """The choices for the given offered records, with ``selected_id`` (empty: "選ばない") selected."""
    copy = form.saved_form_copy
    if copy is None or copy.choice is None:
        raise ValueError(f"職員が選んで写す宣言がない帳票です: {form.key}")
    source_form = forms[copy.source_form]
    source_fields = source_form.schema.all_fields
    date_field = copy.choice.date_field
    options = []
    for record in records:
        saved_values = record.get("field_values") or {}
        date_text = display(source_fields[date_field], saved_values.get(date_field))
        parts = [date_text]
        parts.extend(
            text for _target, source in copy.fields
            if source != date_field and (text := display(source_fields[source], saved_values.get(source)))
        )
        options.append({
            "value": str(record["id"]),
            "label": " ".join(parts),
            "copy_values": {
                target: str(value) if (value := _copy_value(saved_values.get(source))) is not None else ""
                for target, source in copy.fields
            },
            "checked": str(record["id"]) == selected_id,
        })
    target_fields = form.schema.all_fields
    return {
        "name": CHOICE_INPUT_NAME,
        "label": f"{source_form.title}から写す",
        "source_title": source_form.title,
        "target_keys": tuple(target for target, _source in copy.fields),
        "target_labels": tuple(target_fields[target].label for target, _source in copy.fields),
        "options": options,
        "none_option": {
            "label": "選ばない",
            "copy_values": {target: "" for target, _source in copy.fields},
            "checked": selected_id == "",
        },
    }


def saved_form_copy_notice(
    form: FormDefinition,
    provenance: Mapping[str, Mapping[str, Any]] | None,
    forms: Mapping[str, FormDefinition],
) -> str:
    """One line telling staff which saved record the copied fields came from."""
    copy = form.saved_form_copy
    if copy is None or not copy.fields or copy.choice is not None:
        # 職員が選ぶ帳票では、案内は選ぶ欄に添える（saved_record_choice_view）。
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
            if copy.choice is None and field.kind != "calculated":
                raise ValueError(f"写し先の項目は計算欄（calculated）にしてください: {key}.{target}")
            if copy.choice is not None:
                if field.kind == "calculated":
                    raise ValueError(f"職員が選んで写す項目は入力欄にしてください: {key}.{target}")
                source_kind = source_form.schema.all_fields[source].kind
                if field.kind != source_kind and {field.kind, source_kind} - _TEXT_KINDS:
                    raise ValueError(
                        f"写し先と写し元の項目の種類が違います: {key}.{target}（{field.kind}） ← "
                        f"{copy.source_form}.{source}（{source_kind}）"
                    )
            if target in form.source_keys:
                raise ValueError(f"写し先の項目に i-MEDIC の取り込み元があります: {key}.{target}")
            if target in targets:
                raise ValueError(f"写し先の項目が重複しています: {key}.{target}")
            targets.add(target)
        if copy.choice is not None:
            date_definition = source_form.schema.all_fields.get(copy.choice.date_field)
            if date_definition is None or date_definition.kind != "date":
                raise ValueError(
                    f"写し元の記録を選ぶ日付の項目がありません（kind='date'）: {key} ← "
                    f"{copy.source_form}.{copy.choice.date_field}"
                )
