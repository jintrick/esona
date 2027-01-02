"""帳票アプリ本体（FastAPI）。

起動:  .venv\\Scripts\\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import secrets
import unicodedata
from collections import Counter
from collections.abc import Iterable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
import re
from urllib.parse import quote, urlencode

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
import psycopg2

from app import (
    config,
    daycare_absence,
    db,
    home_groups,
    home_intro,
    rehab_transport,
    home_items,
    importer,
    nursing_care_schedule,
    page_icons,
    prescription_timeline,
    resident_targets,
    resident_picker,
    store,
    transport_schedule,
    ryoyoroku,
    weight_list,
)
from app.calendars import (
    CALENDARS, AnyCalendarDefinition, CalendarDefinition, DaysCalendarDefinition, ImedicCalendarDefinition,
    calendar_month, month_navigation, next_month_start, japan_today, parse_month, parse_start, today_month,
)
from app.doctype import FORM_DEFINITIONS, FORM_SLUGS, SLUG_OF
from app.db.migrations import LEGACY_BLOOD_PRESSURE_FIELD_KEYS, LEGACY_BLOOD_PRESSURE_RAW_KEY
from app.db.optimistic_lock import SaveConflict
from app.forms import input_layout, population, print_layout, saved_form_copy
from app.forms.definition import FormDefinition, FormHooks
from app.forms.errors import FormErrors
from app.forms.external_refresh import ExternalChange, imedic_fields_differ, refresh_external_values
from app.forms.input import bind_input, resolve_layout as _resolved_input_layout, visible_values
from app.forms import wizard as form_wizard
from app.forms.form_rows import FormRow, FormRows
from app.forms.row_values import input_rows
from app.forms.form_schema import ALL_DAY_TIME_SLOTS, FieldDefinition, FormSchema, parse_row_error_key
from app.forms.input_layout import Control, Group, Section, ValueCondition
from app.forms.print_layout import PrintNode
from app.forms.provenance import format_source_for_field
from app.forms.records import (
    imported_source as _imported_source,
    restore_calculated_fields as _restore_calculated_fields,
    snapshot as _snapshot,
)
from app.forms.printing import _ymd, display, format_print_date, format_short_time, resident_print_context, wareki
from app import backup, floor_choice, floor_vitals, renal_dose, wizard_store

BASE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_app_db()
    stop_backup = backup.start_in_background()
    try:
        yield
    finally:
        stop_backup()


app = FastAPI(title="esona", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


def _onset(d: dict[str, Any]) -> str:
    """病名の発症時期。i-MEDIC の番兵日付は取り込み時に状態へ変換される。"""
    if d.get("kind") == "past":
        return d.get("onset_text") or ""
    if d.get("onset_unknown"):
        return "発症日不詳"
    iso = d.get("onset_date")
    if not iso:
        return ""
    date = dt.date.fromisoformat(str(iso)[:10])
    return f"{date.year}/{date.month}"


def _nl2br(value: Any) -> Markup:
    """HTML エスケープを保ったまま、改行文字だけを <br> に置き換える。"""
    text = "" if value is None else str(value)
    return escape(text).replace("\r\n", "\n").replace("\n", Markup("<br>"))


templates.env.filters["wareki"] = wareki
templates.env.filters["ymd"] = _ymd
templates.env.filters["short_time"] = format_short_time
templates.env.filters["onset"] = _onset
templates.env.filters["nl2br"] = _nl2br


def _form(key: str) -> FormDefinition:
    if key not in FORM_DEFINITIONS:
        raise HTTPException(404, "帳票の種類が不明です。")
    return FORM_DEFINITIONS[key]


def _fetch_for_form(
    form: FormDefinition, ptid: int, *, external_record_id: str | None = None,
) -> importer.Imported:
    if external_record_id is not None:
        if form.fetch_external_import is None:
            raise LookupError("この帳票は外部予定から開けません。")
        return form.fetch_external_import(ptid, external_record_id)
    if (form.fetch_import_event_date is None) != (form.fetch_import_at_date is None):
        raise RuntimeError(f"{form.key}: 出来事日と基準日付き取り込み関数は両方指定してください。")
    if form.fetch_import_event_date is not None and form.fetch_import_at_date is not None:
        event_date = form.fetch_import_event_date(ptid)
        import_date = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
        as_of_date = event_date if event_date is not None and event_date <= import_date else import_date
        return form.fetch_import_at_date(ptid, event_date, as_of_date)
    return form.fetch_import(ptid) if form.fetch_import is not None else importer.fetch(ptid)


def _resident_display_basic(basic: dict[str, Any], ptid: int | None) -> dict[str, Any]:
    """Resolve the staff-facing identifier while leaving the saved snapshot intact."""
    result = dict(basic)
    if "resident_number" not in result:
        result["resident_number"] = None
        if ptid is not None:
            try:
                result["resident_number"] = importer.fetch_resident_display_number(ptid)
            except (psycopg2.Error, LookupError):
                pass
    return result


def _set_resident_display_values(
    form: FormDefinition, values: dict[str, Any], resident_number: str | None,
) -> None:
    for key, source in form.source_keys.items():
        field = form.schema.all_fields.get(key)
        if field is not None and field.kind == "calculated" and source in importer.RESIDENT_ID_IMPORT_KEYS:
            values[key] = resident_number or ""


def _external_record_state(
    form: FormDefinition,
    ptid: int,
    record_id: str,
    imported: importer.Imported | None = None,
) -> dict[str, Any]:
    if imported is not None and imported.external_state:
        return imported.external_state
    if form.fetch_external_state is None:
        return {}
    return form.fetch_external_state(ptid, record_id)


def _read_external_record_state(form: FormDefinition, ptid: int, record_id: str) -> dict[str, Any]:
    try:
        return _external_record_state(form, ptid, record_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except psycopg2.Error as error:
        raise HTTPException(503, "i-MEDIC から予定の状態を確認できませんでした。") from error


def _read_external_import(form: FormDefinition, ptid: int, record_id: str) -> importer.Imported:
    try:
        return _fetch_for_form(form, ptid, external_record_id=record_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except psycopg2.Error as error:
        raise HTTPException(503, "i-MEDIC から予定の情報を取得できませんでした。") from error


def _source_text(item: dict[str, Any], value: Any, kind: str) -> str:
    return format_source_for_field(item, value, kind)


def _input_source_refs(
    form: FormDefinition, values: dict[str, Any], provenance: dict[str, dict[str, Any]]
) -> dict[str, str]:
    """入力画面の出どころ表示を、帳票・項目共通の規則で組み立てる。"""
    refs = {
        key: _source_text(item, values.get(key), form.schema.all_fields[key].kind)
        for key, item in provenance.items()
        if key in form.schema.all_fields
    }
    return {key: text for key, text in refs.items() if text}


def _provenance_state(form: FormDefinition, values: dict[str, Any],
                      provenance: dict[str, dict[str, Any]],
                      baseline_values: dict[str, Any] | None = None) -> dict[str, Any]:
    baseline_values = baseline_values or {}
    initial = {
        field.key: {"value": baseline_values.get(
                        field.key, values.get(field.key, False if field.kind == "check" else None)),
                    "provenance": provenance[field.key]}
        for field in form.fields if field.key in provenance
    }
    return initial


def _decode_provenance_state(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    try:
        state = raw if isinstance(raw, dict) else json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _empty_value(field: FieldDefinition, value: Any) -> bool:
    if field.kind == "check":
        return value is False or value is None
    if field.kind == "multi":
        return not value
    return value is None or value == "" or value == []


def _error_labels(form: FormDefinition, errors: FormErrors) -> dict[str, str]:
    """誤りのまとめに出す項目名。可変行の欄は「項目名 欄名」（画面に行番号は出ないので付けない）。"""
    labels = {key: f.label for key, f in form.schema.all_fields.items()}
    for key in errors.field_errors:
        parsed = parse_row_error_key(key)
        definition = form.schema.field_for_error(key)
        if parsed and definition and definition.kind == "rows":
            labels[key] = f"{definition.label} {definition.row_field(parsed[2]).label}"
    return labels


def _preserve_unknown_checks(
    form: FormDefinition,
    values: dict[str, Any],
    provenance: dict[str, dict[str, Any]],
    baseline_values: dict[str, Any],
) -> None:
    for field in form.fields:
        source = provenance.get(field.key)
        if field.kind != "check" or source is None or values.get(field.key) is not False:
            continue
        if source.get("status") in {"missing", "empty", "unreadable"} and baseline_values.get(field.key) is None:
            values[field.key] = None


def _matching_provenance(
    form: FormDefinition,
    values: dict[str, Any],
    raw: str | dict[str, Any] | None,
    *,
    errors: FormErrors | None = None,
    recorded_on: Any = None,
) -> dict[str, dict[str, Any]]:
    state = _decode_provenance_state(raw)
    provenance: dict[str, dict[str, Any]] = {}
    errors = errors or FormErrors()
    if isinstance(recorded_on, dt.date):
        recorded_on = recorded_on.isoformat()
    elif recorded_on:
        recorded_on = str(recorded_on)[:10]

    def comparable(field, value):
        if field.kind == "check":
            return bool(value)
        if field.kind in ("multi", "rows"):
            return list(value or [])
        return None if value == "" else value

    # 可変行の欄の誤りは、その可変行の項目の誤りとする。
    error_fields = {
        definition.key for key in errors.field_errors
        if (definition := form.schema.field_for_error(key)) is not None
    }

    for field in form.fields:
        entry = state.get(field.key)
        if not isinstance(entry, dict) or not isinstance(entry.get("provenance"), dict):
            continue
        if field.key in error_fields:
            provenance[field.key] = entry["provenance"]
            continue
        submitted = values.get(field.key, False if field.kind == "check" else None)
        initial = entry.get("value", False if field.kind == "check" else None)
        if comparable(field, submitted) == comparable(field, initial):
            provenance[field.key] = entry["provenance"]
        elif _empty_value(field, submitted):
            provenance[field.key] = {
                "origin": "prev",
                "recorded_on": recorded_on,
                "source_label": "前回サマリー",
                "date_kind": "記載日",
                "status": "present" if field.kind == "check" else "empty",
                "note": "",
            }
    return provenance


def _saved_provenance(form: FormDefinition, values: dict[str, Any],
                      summary: dict[str, Any],
                      errors: FormErrors | None = None) -> dict[str, dict[str, Any]]:
    saved = summary.get("field_provenance") or {}
    state = {
        field.key: {"value": summary["field_values"].get(field.key, False if field.kind == "check" else None),
                    "provenance": saved[field.key]}
        for field in form.fields if field.key in saved
    }
    return _matching_provenance(
        form, values, state, errors=errors,
        recorded_on=values.get("written_on") or summary.get("written_on"),
    )


def _parse_save_version(value: Any) -> int | None:
    if type(value) is int:
        version = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        version = int(value)
    else:
        return None
    return version if 0 <= version <= 2**63 - 1 else None


_SAVE_CONFLICT_HEADER = {"X-Save-Conflict": "1"}


def _save_conflict_url(form: FormDefinition, ptid: int | None, floor_day: dict[str, Any] | None,
                       conflict_record_id: int | None, summary: dict[str, Any] | None) -> str:
    """保存の競合の案内の行き先。先に保存された記録（新規作成の競合）か、修正している記録。無ければ空。"""
    record_id = conflict_record_id if conflict_record_id is not None else (summary["id"] if summary else None)
    if record_id is None:
        return ""
    return daily_log_url(record_id) if floor_day else summary_url(form.key, ptid, record_id)


def _render_form(request: Request, form: FormDefinition, ptid: int | None, values: dict[str, Any], errors: FormErrors | dict[str, str], *,
                 imp: importer.Imported | None = None, summary: dict[str, Any] | None = None,
                 origin: dict[str, str] | None = None, offers: dict[str, str] | None = None,
                 provenance: dict[str, dict[str, Any]] | None = None,
                 base: dict[str, Any] | None = None, has_previous: bool = False,
                 extra_refs: dict[str, str] | None = None,
                 provenance_baseline: dict[str, Any] | None = None,
                 external_calendar_key: str | None = None,
                 external_record_id: str | None = None,
                 external_state: dict[str, Any] | None = None,
                 external_changes: tuple[ExternalChange, ...] = (),
                 wizard_state: dict[str, Any] | None = None,
                 display_values: dict[str, Any] | None = None,
                 saved_record_choice: dict[str, Any] | None = None,
                 submitted_version: str | None = None,
                 save_conflict: bool = False,
                 floor_day: dict[str, Any] | None = None,
                 conflict_record_id: int | None = None) -> HTMLResponse:
    """入力画面。新規作成は取り込んだ最新値（imp）を、既存の編集は保存時点の控え（summary）を表示する。

    saved_record_choice は、ほかの帳票の保存済みの記録を選んで写す欄（新規作成の画面にだけ渡す）。
    floor_day は、フロアと日付の帳票（利用者に結びつかない）の画面の枠（フロア・日付・一覧のURL）。
    """
    if isinstance(errors, dict):
        errors = FormErrors.from_mapping(errors)
    resolved_form = _resolved_input_layout(form)
    external_state = external_state or {}
    external_cancelled = bool(external_state.get("cancelled"))
    if imp is not None:
        basic, diseases = dict(imp.basic), imp.diseases
        refs = {}
    else:
        snap = summary["imedic_snapshot"]
        basic, diseases, refs = dict(snap.get("basic", {})), snap.get("diseases", []), {}
    basic = _resident_display_basic(basic, ptid)
    values = form.prepare_values(values)
    rendered_values = saved_form_copy.copied_display_values(form, values, FORM_DEFINITIONS)
    rendered_values.update(display_values or {})
    _set_resident_display_values(form, rendered_values, basic.get("resident_number"))
    if form.wizard or external_state:
        rendered_values["_is_cancelled"] = external_cancelled
    provenance = provenance or {}
    refs = _input_source_refs(form, values, form.apply_source_display_policy(provenance))
    refs = {**refs, **(extra_refs or {})}
    warnings: dict[str, str] = {}
    basic_warnings: dict[str, str] = {}
    disease_warnings: dict[str, str] = {}
    if imp is not None:
        for field_key, source_key in form.source_keys.items():
            if source_key in imp.warnings:
                warnings[field_key] = imp.warnings[source_key]
        basic_labels = {"basic.sex": "性別", "basic.birth_date": "生年月日", "basic.age": "年齢"}
        basic_warnings = {
            basic_labels[key]: message
            for key, message in imp.basic_warnings.items()
            if key in basic_labels
        }
        disease_warnings = {
            key.removeprefix("diseases."): message
            for key, message in imp.disease_warnings.items()
        }
    if summary is not None:
        legacy_bp = summary["field_values"].get(LEGACY_BLOOD_PRESSURE_RAW_KEY)
        if legacy_bp is not None:
            message = (
                "以前の血圧を最高・最低に分けられませんでした。確認して入力してください。"
                f"以前の入力: {legacy_bp!r}"
            )
            for field_key in LEGACY_BLOOD_PRESSURE_FIELD_KEYS:
                if field_key in form.schema.all_fields:
                    warnings[field_key] = message
    calendar_dialog = request.query_params.get("calendar_dialog") == "1"
    wizard_page_title = ""
    if wizard_state is not None:
        # 見直すページは帯に帳票名だけを出し、「入力内容の確認」は本文の区分の見出しにする。
        page = wizard_state.get("page")
        wizard_page_title = page.group.label if page and wizard_state.get("stage") != "review" else ""
    layout_values = {**values, "_is_cancelled": external_cancelled}
    hidden_fields = {
        key for key, field in resolved_form.all_fields.items()
        if field.visible_when and not field.visible_when(layout_values)
    }
    rendered_field_keys = set()
    if wizard_state is not None:
        current_page = wizard_state.get("page")
        if current_page is not None:
            rendered_field_keys.update(current_page.field_keys)
        rendered_field_keys.update(
            field.key for section in resolved_form.sections for group in section.groups
            if group.header for field in group.fields
            if field.kind != "calculated" and field.input_visible
        )
    else:
        for section in resolved_form.sections:
            for group in section.groups:
                rendered_field_keys.update(
                    field.key for field in group.fields
                    if field.key not in hidden_fields and field.kind != "calculated" and field.input_visible
                )
    calendar_key = next((
        key for key, definition in CALENDARS.items()
        if (isinstance(definition, CalendarDefinition) and definition.form_key == form.key)
        or (isinstance(definition, ImedicCalendarDefinition)
            and definition.waiting_list_form_key == form.key)
    ), "")
    if external_calendar_key is not None:
        calendar_key = external_calendar_key
    external_form = external_calendar_key is not None and external_record_id is not None
    calendar_definition = CALENDARS.get(calendar_key)
    copy_values = dict(summary["field_values"]) if summary is not None else dict(values)
    if summary is not None:
        _restore_calculated_fields(form, copy_values, summary=summary)
    _set_resident_display_values(form, copy_values, basic.get("resident_number"))
    copy_message_view = form.build_copy_message_view(
        copy_values, external_state, has_saved_record=summary is not None,
    )
    copy_message_text = None if external_changes else copy_message_view.message
    template_name = "form_fragment.html" if calendar_dialog else form.input_template
    form_action = ""
    if calendar_dialog:
        form_action_path = request.url.path if wizard_state and wizard_state.get("demo") else (
            summary_url(form.key, ptid)
            if summary is None and external_calendar_key is None
            else request.url.path
        )
        form_action = form_action_path + (f"?{request.url.query}" if request.url.query else "")
    context = {
        "form": resolved_form, "ptid": ptid, "basic": basic, "diseases": diseases,
        "form_printable": form.printable,
        "values": rendered_values, "errors": errors, "warnings": warnings, "refs": refs, "summary": summary,
        "copy_message": copy_message_text,
        "copy_message_available": bool(form.hooks.copy_message or form.hooks.copy_message_view),
        "copy_message_notice": copy_message_view.notice,
        "copy_message_title": form.copy_message_title or "連絡文",
        "copy_message_note": form.copy_message_note,
        "copy_message_byte_limit": form.copy_message_byte_limit,
        "basic_warnings": basic_warnings, "disease_warnings": disease_warnings,
        "origin": origin or {}, "offers": offers or {}, "base": base, "has_previous": has_previous,
        "provenance": provenance,
        "provenance_state": _provenance_state(form, values, provenance, provenance_baseline),
        "saved_form_copy_notice": saved_form_copy.saved_form_copy_notice(form, provenance, FORM_DEFINITIONS),
        "saved_record_choice": saved_record_choice,
        "labels": _error_labels(form, errors),
        # 可変行の項目ごとの、ui.form_rows に渡す行。
        "row_sets": {
            key: input_rows(key, field.columns, rendered_values.get(key), errors.field_errors)
            for key, field in resolved_form.all_fields.items() if field.kind == "rows"
        },
        "suggestions": {}, "suggestion_maps": {},
        "calendar_dialog": calendar_dialog, "calendar_key": calendar_key,
        "form_action": form_action,
        "save_version": submitted_version if submitted_version is not None else summary["version"] if summary else None,
        "floor_day": floor_day,
        "nursing_care_url": _nursing_care_schedule_url(floor_day),
        "save_conflict_url": _save_conflict_url(form, ptid, floor_day, conflict_record_id, summary) if save_conflict else "",
        "save_version_missing": summary is not None and _parse_save_version(submitted_version) is None,
        "wizard_page_title": wizard_page_title,
        "rendered_field_keys": rendered_field_keys,
        "form_heading": form.hooks.dialog_title(values) if form.hooks.dialog_title else form.title,
        "calendar_delete_url": f"/calendars/{calendar_key}/documents/{summary['id']}/delete"
                               if calendar_dialog and summary and (
                                   isinstance(calendar_definition, CalendarDefinition)
                                   or isinstance(calendar_definition, ImedicCalendarDefinition)
                                   and calendar_definition.waiting_list_form_key == form.key
                               ) else "",
        # 予定に結びついた記録は、全画面の修正でも見直すページから印刷できる。
        "calendar_can_print": (
            (isinstance(calendar_definition, (CalendarDefinition, ImedicCalendarDefinition))
             or external_record_id is not None)
            and form.printable and not external_cancelled and not external_changes
        ),
        "external_record_id": external_record_id if external_form else None,
        "external_cancelled": external_cancelled,
        "external_changes": external_changes,
        # 予定の操作の案内は、予定に結びついた記録なら、ポップアップでも全画面でも出す。
        "external_record_guidance": (
            form.external_record_guidance
            if external_record_id is not None and not external_cancelled else ()
        ),
        "inactive_fields": form.inactive_fields(values),
        "disabled_options": form.disabled_options(values),
        "hidden_fields": hidden_fields,
        "wizard_enabled": wizard_state is not None,
        "wizard_id": wizard_state.get("id", "") if wizard_state else "",
        "wizard_current_page": wizard_state.get("page") if wizard_state else None,
        "wizard_review": wizard_state.get("stage") == "review" if wizard_state else False,
        "wizard_review_groups": wizard_state.get("review_groups", ()) if wizard_state else (),
        "wizard_imported_groups": wizard_state.get("imported_groups", ()) if wizard_state else (),
        "wizard_dirty": wizard_state.get("dirty", False) if wizard_state else False,
        "wizard_action": wizard_state.get("action", "next") if wizard_state else "next",
        "wizard_next_label": wizard_state.get("next_label", "次へ") if wizard_state else "次へ",
        "wizard_back_available": wizard_state.get("back_available", False) if wizard_state else False,
    }
    if imp is not None or form.hooks.input_context is not None:
        try:
            context.update(form.input_context())
        except psycopg2.Error:
            # 保存済み帳票は、候補マスタが読めないときも自由入力で修正できる。
            if imp is not None:
                raise
    context["errors_by_field"] = errors.field_errors
    return templates.TemplateResponse(
        request, template_name, context,
        status_code=409 if save_conflict else 422 if errors else 200,
        headers=_SAVE_CONFLICT_HEADER if save_conflict else None,
    )


def _render_print(request: Request, form: FormDefinition, summary: dict[str, Any], values: dict[str, Any],
                  basic: dict[str, Any], diseases: list[dict[str, Any]],
                  provenance: dict[str, dict[str, Any]] | None = None, *,
                  floor_day: dict[str, Any] | None = None) -> HTMLResponse:
    """帳票の印刷配置と内容を解決して共通の印刷テンプレートで表示する。"""
    basic = _resident_display_basic(basic, summary.get("ptid"))
    values = dict(values)
    _set_resident_display_values(form, values, basic.get("resident_number"))
    saved_values = dict(values)
    saved_provenance = provenance or {}
    input_form = _resolved_input_layout(form)
    values = visible_values(input_form, values, wizard=form.wizard)
    provenance = {key: item for key, item in (provenance or {}).items() if key in values}
    resolved_form = print_layout.resolve(
        saved_form_copy.copied_print_schema(
            form, saved_values if form.print_sections else values, FORM_DEFINITIONS,
        ),
        form.print_sections,
        print_title=form.print_title,
        print_title_field=form.print_title_field,
        print_callout_field=form.print_callout_field,
        show_writer=form.show_writer,
        show_resident_basic=form.show_resident_basic,
        stylesheets=form.print_stylesheets,
    )
    updated_at = summary.get("updated_at")
    if isinstance(updated_at, dt.datetime):
        japan = dt.timezone(dt.timedelta(hours=9))
        updated_date = updated_at.astimezone(japan).date() if updated_at.tzinfo else updated_at.date()
    elif isinstance(updated_at, dt.date):
        updated_date = updated_at
    else:
        updated_date = None

    print_context = {
        "record_updated_on": format_print_date(updated_date, "ymd"),
    }
    if form.print_document_identifier:
        print_context.update({
            "basic.name": basic.get("name") or "",
            "basic.kana": basic.get("kana") or "",
            "basic.resident_number": basic.get("resident_number") or "",
            "basic.birth_date": format_print_date(basic.get("birth_date")),
            "basic.care_level": basic.get("care_level") or "",
            "facility.name": config.facility_name(),
            "facility.tel": config.facility_tel(),
            "facility.fax": config.facility_fax(),
        })
    if resolved_form.sections:
        print_context = resident_print_context(basic, diseases, _onset)
        print_context["_print_hidden_fields"] = set(saved_values) - set(values)
        values = saved_values
        provenance = saved_provenance
    print_doc = form.build_print_document(resolved_form, values, provenance, print_context)
    return templates.TemplateResponse(request, "print.html", {
        "form": resolved_form, "summary": summary, "values": values,
        "basic": basic, "diseases": diseases,
        "print_doc": print_doc, "floor_day": floor_day,
    })


def _page_icon(page_key: str) -> dict[str, Any] | None:
    """base.html に渡すアイコン。設定されていなければ None。"""
    meta = page_icons.get_icon_metadata(page_key)
    if not meta:
        return None
    return {"key": page_key, "version": meta["version"], "is_svg": meta["is_svg"]}


@app.get("/", response_class=HTMLResponse)
@app.get("/home/", response_class=HTMLResponse)
def home(request: Request):
    """最後に表示したグループのページへ移る。覚えたグループが無ければ、グループを選ぶページ。"""
    _version, groups = home_groups.read_groups()
    _, intro_description = home_intro.read_description()
    group = home_groups.remembered_group(request, groups)
    if group is not None:
        return RedirectResponse(f"/home/{group.id}", status_code=303)
    return templates.TemplateResponse(request, "home_select.html", {
        "groups": groups, "page_icon": _page_icon(page_icons.HOME_PAGE_KEY),
        "home_intro_description": intro_description,
    })


@app.get("/home/{group_id}", response_class=HTMLResponse)
def home_group_page(request: Request, group_id: int):
    """グループのページ。無い番号（削除したグループ）は / へ移る。"""
    _version, groups = home_groups.read_groups()
    group = next((group for group in groups if group.id == group_id), None)
    if group is None:
        return RedirectResponse("/", status_code=303)
    return _render_home(request, group, groups)


_HOME_GROUP_FIELD = re.compile(r"groups-(\d+)-\w+")


def _home_group_form_rows(rows: list[FormRow]) -> FormRows:
    items = home_items.home_items()
    target_options = tuple(target.key for target in resident_targets.TARGETS)
    fields = (
        FieldDefinition("name", "グループ名"),
        FieldDefinition(
            "items", "表示する項目", "multi",
            options=tuple(item.key for item in items),
            option_labels=tuple((item.key, item.title) for item in items),
        ),
        FieldDefinition(
            "resident_targets", "利用者一覧に表示する対象", "multi",
            options=target_options,
            option_labels=tuple((target.key, target.label) for target in resident_targets.TARGETS),
        ),
    )
    return FormRows("groups", fields, tuple(rows), hidden_keys=("id",), movable=True, restorable=True)


def _render_home(
    request: Request, group: home_groups.HomeGroup, groups: list[home_groups.HomeGroup],
) -> HTMLResponse:
    _, intro_description = home_intro.read_description()
    return templates.TemplateResponse(request, "dashboard.html", {
        "group": group,
        "groups": groups,
        "sections": home_items.sections_for(group.item_keys),
        "page_icon": _page_icon(page_icons.HOME_PAGE_KEY),
        "home_intro_description": intro_description,
    })


def _render_settings_home_groups(
    request: Request, *, version: int | str | None, rows: list[FormRow],
    errors: dict[str, list[str]] | None = None, save_conflict: bool = False, status_code: int = 200,
) -> HTMLResponse:
    """rows・errors は、保存できなかったときに送られた内容を残すためのもの。"""
    errors = errors or {}
    return templates.TemplateResponse(
        request, "settings_home_groups.html", {
            "group_rows": _home_group_form_rows(rows),
            "errors": errors,
            "labels": {key: "グループ名" for key in errors},
            "save_version": version,
            "save_conflict": save_conflict,
            "save_version_missing": _parse_save_version(version) is None,
        },
        status_code=status_code,
        headers=_SAVE_CONFLICT_HEADER if save_conflict else None,
    )


@app.get("/settings/home-groups", response_class=HTMLResponse)
def settings_home_groups(request: Request):
    version, groups = home_groups.read_groups()
    rows = [
        FormRow({"id": saved.id, "name": saved.name, "items": sorted(saved.item_keys),
                 "resident_targets": sorted(saved.resident_target_keys or ())})
        for saved in groups if saved.item_keys is not None
    ]
    return _render_settings_home_groups(request, version=version, rows=rows)


@app.post("/settings/home-groups", response_class=HTMLResponse)
async def save_home_groups(request: Request):
    """グループの設定を、まとめて保存する。"""
    form = await request.form()
    numbers = sorted({int(match[1]) for name in form if (match := _HOME_GROUP_FIELD.fullmatch(name))})
    rows: list[FormRow] = []
    submitted: list[home_groups.SubmittedGroup] = []
    errors: dict[str, list[str]] = {}
    seen: set[int] = set()
    for number in numbers:
        raw_id = str(form.get(f"groups-{number}-id", ""))
        name = str(form.get(f"groups-{number}-name", "")).strip()
        item_keys = [str(value) for value in form.getlist(f"groups-{number}-items")]
        target_keys = [str(value) for value in form.getlist(f"groups-{number}-resident_targets")]
        if not raw_id and not name and not item_keys and not target_keys:
            continue          # 追加しただけで何も入れていない行
        group_id = None
        if raw_id:
            if not home_groups.ID_PATTERN.fullmatch(raw_id) or int(raw_id) in seen:
                raise HTTPException(422, "グループの指定が正しくありません。")
            group_id = int(raw_id)
            seen.add(group_id)
        row_errors = {}
        if not name:
            row_errors["name"] = ["グループ名を入力してください。"]
            errors[f"groups-{len(rows)}-name"] = row_errors["name"]
        rows.append(FormRow({"id": raw_id, "name": name, "items": item_keys,
                             "resident_targets": target_keys}, row_errors))
        submitted.append(home_groups.SubmittedGroup(group_id, name, tuple(item_keys), tuple(target_keys)))
    raw_version = str(form.get("_save_version", ""))
    status_code = 422
    if not errors:
        try:
            home_groups.save_groups(submitted, expected_version=_parse_save_version(raw_version))
        except SaveConflict:
            status_code = 409
        else:
            return RedirectResponse("/settings/home-groups#saved", status_code=303)
    # フォームは送られた内容を表示する。版も送られたものを残し、再送で上書きさせない。
    return _render_settings_home_groups(
        request, version=raw_version, rows=rows, errors=errors,
        save_conflict=status_code == 409, status_code=status_code,
    )


_REHAB_TRANSPORT_FIELD = re.compile(r"transports-(\d+)-\w+")
_REHAB_TRANSPORT_FIELDS = (
    FieldDefinition(
        "weekday", "曜日", "choice",
        options=tuple(str(number) for number in nursing_care_schedule.WEEKDAYS),
        option_labels=tuple((str(number), f"{name}曜日") for number, name in nursing_care_schedule.WEEKDAYS.items()),
    ),
    FieldDefinition("departure_time", "出発時刻", "time"),
    FieldDefinition("purpose", "目的", "choice", options=rehab_transport.PURPOSES),
    FieldDefinition("resident_text", "利用者の欄に表示する文"),
)


def _render_settings_rehab_transport(
    request: Request, *, version: int | str | None, rows: list[FormRow],
    errors: dict[str, list[str]] | None = None, save_conflict: bool = False, status_code: int = 200,
) -> HTMLResponse:
    """rows・errors は、保存できなかったときに送られた内容を残すためのもの。"""
    errors = errors or {}
    labels = {field.key: field.label for field in _REHAB_TRANSPORT_FIELDS}
    return templates.TemplateResponse(
        request, "settings_rehab_transport.html", {
            "transport_rows": FormRows(
                "transports", _REHAB_TRANSPORT_FIELDS, tuple(rows), hidden_keys=("saved",), restorable=True,
            ),
            "errors": errors,
            "labels": {key: labels[key.rsplit("-", 1)[1]] for key in errors},
            "save_version": version,
            "save_conflict": save_conflict,
            "save_version_missing": _parse_save_version(version) is None,
        },
        status_code=status_code,
        headers=_SAVE_CONFLICT_HEADER if save_conflict else None,
    )


@app.get("/settings/rehab-transport", response_class=HTMLResponse)
def settings_rehab_transport(request: Request):
    version, settings = rehab_transport.read_settings()
    rows = [
        FormRow({
            "saved": "1", "weekday": str(item.weekday), "departure_time": item.departure_time.strftime("%H:%M"),
            "purpose": item.purpose, "resident_text": item.resident_text,
        })
        for item in settings
    ]
    return _render_settings_rehab_transport(request, version=version, rows=rows)


def _parse_departure_time(text: str) -> dt.time | None:
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", text):
        return None
    try:
        return dt.time.fromisoformat(text)
    except ValueError:
        return None


@app.post("/settings/rehab-transport", response_class=HTMLResponse)
async def save_rehab_transport(request: Request):
    """リハ送迎の設定を、まとめて保存する。"""
    form = await request.form()
    numbers = sorted({int(match[1]) for name in form if (match := _REHAB_TRANSPORT_FIELD.fullmatch(name))})
    rows: list[FormRow] = []
    submitted: list[rehab_transport.RehabTransport] = []
    errors: dict[str, list[str]] = {}
    for number in numbers:
        values = {
            key: str(form.get(f"transports-{number}-{key}", "")).strip()
            for key in ("saved", *(field.key for field in _REHAB_TRANSPORT_FIELDS))
        }
        if not any(values.values()):
            continue          # 追加しただけで何も入れていない行
        weekday = next((day for day in nursing_care_schedule.WEEKDAYS if str(day) == values["weekday"]), None)
        departure_time = _parse_departure_time(values["departure_time"])
        row_errors = {}
        if weekday is None:
            row_errors["weekday"] = ["曜日を選択してください。"]
        if departure_time is None:
            row_errors["departure_time"] = ["出発時刻を選択してください。"]
        if values["purpose"] not in rehab_transport.PURPOSES:
            row_errors["purpose"] = ["目的を選択してください。"]
        errors.update({f"transports-{len(rows)}-{key}": messages for key, messages in row_errors.items()})
        rows.append(FormRow(values, row_errors))
        if not row_errors:
            submitted.append(rehab_transport.RehabTransport(
                weekday, departure_time, values["purpose"], values["resident_text"] or None,
            ))
    raw_version = str(form.get("_save_version", ""))
    status_code = 422
    if not errors:
        try:
            rehab_transport.save_settings(submitted, expected_version=_parse_save_version(raw_version))
        except SaveConflict:
            status_code = 409
        else:
            return RedirectResponse("/settings/rehab-transport#saved", status_code=303)
    # フォームは送られた内容を表示する。版も送られたものを残し、再送で上書きさせない。
    return _render_settings_rehab_transport(
        request, version=raw_version, rows=rows, errors=errors,
        save_conflict=status_code == 409, status_code=status_code,
    )


@app.get("/settings/home-intro", response_class=HTMLResponse)
def settings_home_intro(request: Request):
    version, description = home_intro.read_description()
    return templates.TemplateResponse(request, "settings_home_intro.html", {
        "save_version": version, "description": description, "save_conflict": False,
        "save_version_missing": False,
    })


@app.post("/settings/home-intro", response_class=HTMLResponse)
async def save_home_intro(request: Request):
    form = await request.form()
    raw_version = str(form.get("_save_version", ""))
    description = str(form.get("description", ""))
    conflict = False
    try:
        home_intro.save_description(description, expected_version=_parse_save_version(raw_version))
    except SaveConflict:
        conflict = True
    else:
        return RedirectResponse("/settings/home-intro#saved", status_code=303)
    return templates.TemplateResponse(request, "settings_home_intro.html", {
        "save_version": raw_version, "description": description, "save_conflict": conflict,
        "save_version_missing": _parse_save_version(raw_version) is None,
    }, status_code=409, headers=_SAVE_CONFLICT_HEADER)


@app.get("/residents/{ptid}", response_class=HTMLResponse)
def resident(request: Request, ptid: int):
    try:
        basic = importer.fetch_basic(ptid)
    except LookupError as e:
        raise HTTPException(404, str(e))
    summary_forms = {
        key: form for key, form in FORM_DEFINITIONS.items()
        if form.fetch_external_import is None
    }
    forms = {
        key: form for key, form in summary_forms.items()
        if form.show_in_resident
    }
    summaries = [row for row in store.list_for_resident(ptid) if row["form_type"] in summary_forms]
    return templates.TemplateResponse(request, "resident.html", {
        "ptid": ptid, "basic": basic, "summaries": summaries, "forms": forms,
        "family_contacts": importer.fetch_family_contacts(ptid),
        "summary_forms": summary_forms,
    })


@app.get("/residents/{ptid}/renal-dose-notice", response_class=HTMLResponse)
def resident_renal_dose_notice(request: Request, ptid: int):
    """利用者のページの「お知らせ」に差し込む断片（ページではない）。読めないときは 503 を返す。"""
    today = dt.date.today()
    try:
        ccr = importer.fetch_latest_ccr(ptid)
        prescriptions, unreadable = importer.fetch_prescriptions(ptid, today)
    except psycopg2.Error:
        logger.exception("腎機能低下による用量の注意の確認に失敗しました (ptid=%s)", ptid)
        return templates.TemplateResponse(
            request, "_renal_dose_notice.html", {"unreadable": True, "result": None}, status_code=503,
        )
    result = renal_dose.evaluate_warnings(ccr, prescriptions, unreadable, today)
    if result is None:
        return HTMLResponse("")
    return templates.TemplateResponse(
        request, "_renal_dose_notice.html", {"unreadable": False, "result": result},
    )


@app.get("/renal-dose-guide/", response_class=HTMLResponse)
def renal_dose_guide(request: Request):
    """腎機能低下時の抗菌薬・抗ウイルス薬の用法用量一覧（根拠のページ）。"""
    return templates.TemplateResponse(request, "renal_dose_guide.html", {
        "main_title": renal_dose.MAIN_GUIDE_TITLE,
        "main_rows": renal_dose.MAIN_GUIDE_ROWS,
        "main_notes": renal_dose.MAIN_GUIDE_NOTES,
        "peramivir_title": renal_dose.PERAMIVIR_GUIDE_TITLE,
        "peramivir_rows": renal_dose.PERAMIVIR_GUIDE_ROWS,
        "peramivir_notes": renal_dose.PERAMIVIR_GUIDE_NOTES,
    })


def _operator(request: Request) -> dict[str, Any] | None:
    """アクセス元の端末で i-MEDIC を最後に操作した職員（と、その初期表示フロア）。分からなければ None。

    本人確認ではない。初期値を親切に選んでおく用途にだけ使う。操作ログが読めなくても画面は止めない。
    """
    client_ip = config.client_ip_override() or (request.client.host if request.client else None)
    try:
        return importer.current_operator(client_ip, config.operator_max_age_hours())
    except Exception:
        return None


def _operator_ward_match(request: Request, candidates: list[str]) -> str | None:
    """アクセス元の職員の初期表示フロアに（全角半角の違いを無視して）合う候補。無ければ None。"""
    operator = _operator(request)
    if not operator or not operator.get("default_ward"):
        return None
    wanted = unicodedata.normalize("NFKC", operator["default_ward"])
    return next((name for name in candidates if unicodedata.normalize("NFKC", name) == wanted), None)


_OPERATOR_UNSET = object()


def _prefill_writer(request: Request, values: dict[str, Any], origin: dict[str, str], operator=_OPERATOR_UNSET,
                    form: FormDefinition | None = None) -> dict[str, str]:
    """記載者とそのフロアの初期値に、アクセス元の端末で i-MEDIC を最後に操作した職員と、
    その職員の「初期表示フロア」（職員マスタ）を入れる。新規作成のときだけ呼ぶ。

    本人確認ではない（その端末で最後に操作した人）。画面で直せる初期値として扱い、
    どの端末のいつの操作から判断したかを項目の横に示す。分からなければ何もしない。
    """
    op = _operator(request) if operator is _OPERATOR_UNSET else operator
    if not op:
        return {}          # 分からないとき（操作ログが読めないときを含む）は、何も入れない
    client_ip = config.client_ip_override() or (request.client.host if request.client else None)
    values["writer"] = op["display_name"]
    origin["writer"] = "imedic"
    when = str(op.get("occurred_at") or "")[:16].replace("T", " ")
    refs = {"writer": f"この端末（{op.get('terminal_name') or client_ip}）で i-MEDIC を最後に操作した職員です（{when}）。違う場合は直してください"}
    floor = importer.ward_to_floor(op.get("default_ward"))
    if floor and (form is None or "writer_floor" in form.schema.all_fields):   # 記載者のフロア欄がない帳票には入れない
        values["writer_floor"] = floor
        origin["writer_floor"] = "imedic"
        refs["writer_floor"] = f"職員マスタの初期表示フロア（{op.get('default_ward')}）"
    return refs


_WIZARD_COOKIE = "esona_browser_session"


def _wizard_conflict() -> PlainTextResponse:
    return PlainTextResponse(
        "入力の有効期限が切れたか、このブラウザーから開いた入力ではありません。帳票を開き直してください。",
        status_code=409,
    )


def _wizard_target(
    form_key: str,
    ptid: int,
    summary_id: int | None,
    external_calendar_key: str | None,
    external_record_id: str | None,
    demo: bool = False,
) -> dict[str, Any]:
    return {
        "form_key": form_key,
        "ptid": ptid,
        "summary_id": summary_id,
        "external_calendar_key": external_calendar_key,
        "external_record_id": external_record_id,
        "demo": demo,
    }


def _wizard_session(
    request: Request,
    form: FormDefinition,
    target: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    wizard_id = request.query_params.get("wizard_id")
    browser_id = request.cookies.get(_WIZARD_COOKIE)
    if not wizard_id or not browser_id:
        return None
    row = wizard_store.get_readonly(wizard_id, browser_id, form.key)
    if row is None or row["payload"].get("target") != target:
        return None
    return wizard_id, row["payload"]


def _wizard_display_value(field: FieldDefinition, value: Any) -> str:
    if field.kind == "choice" and value not in (None, ""):
        return field.option_label(str(value))
    if field.kind == "multi" and value:
        return "、".join(field.option_label(str(item)) for item in value)
    return display(field, value)


def _set_wizard_browser_cookie(response: Response, browser_id: str) -> Response:
    response.set_cookie(
        _WIZARD_COOKIE,
        browser_id,
        max_age=wizard_store.SESSION_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


def _next_new_page(
    active: tuple[form_wizard.Page, ...],
    asked_fields: set[str],
    current_key: str,
) -> tuple[form_wizard.Page | None, set[str]]:
    """変更から開いたページの次に尋ねるページと、尋ね終えた入力欄の集合。

    次に尋ねるのは、まだ尋ねていない入力欄が見えているページ。
    「次へ」を押したあとの行き先と、ボタンの言葉（次があれば「次へ」、無ければ「完了」）が
    同じ規則を使うよう、1か所にまとめている。
    """
    asked = set(asked_fields)
    for page in active:
        if page.key == current_key:
            asked.update(page.field_keys)
    next_page = next((page for page in active if page.field_keys - asked), None)
    return next_page, asked


def _asked_fields(payload: dict[str, Any], active: tuple[form_wizard.Page, ...]) -> set[str]:
    """尋ね終えた入力欄。記録の無いセッションは、見えている欄をすべて尋ね終えたものとする。"""
    if "asked_fields" in payload:
        return set(payload["asked_fields"])
    return {key for page in active for key in page.field_keys}


def _render_wizard(
    request: Request,
    form: FormDefinition,
    wizard_id: str,
    payload: dict[str, Any],
    errors: FormErrors | None = None,
    *,
    invalid_values: dict[str, Any] | None = None,
    save_conflict: bool = False,
    conflict_record_id: int | None = None,
) -> HTMLResponse:
    layout = _resolved_input_layout(form)
    external_state = payload.get("external_state", {})
    active = form_wizard.active_pages(
        layout, payload["values"], external_state=external_state,
    )
    visible_form_values = form_wizard.visible_values(layout, payload["values"], active)
    visible_errors = form_wizard.errors_for_active_pages(errors or FormErrors(), active)
    current_page = None
    if payload["stage"] == "page":
        current_page = next((page for page in active if page.key == payload.get("current_page")), None)
        if current_page is None:
            return _wizard_conflict()
    current_invalid_values = invalid_values if invalid_values is not None else payload.get("invalid_values", {})
    display_values = form_wizard.restrict_answers(layout, current_invalid_values, active)
    visible_form_values.update(display_values)
    review_groups = []
    imported_groups = []
    if payload["stage"] == "review":
        for page in active:
            group_fields = [
                (field.key, field.label, _wizard_display_value(field.definition, visible_form_values.get(field.key)))
                for field in page.group.fields if field.key in page.field_keys
            ]
            review_groups.append({
                "key": page.key, "label": page.group.label, "fields": group_fields,
                "warnings": [
                    (field.label, field.empty_warning) for field in page.group.fields
                    if field.key in page.field_keys and field.empty_warning
                    and not visible_form_values.get(field.key)
                ],
                "changeable": True,
            })
        display_fields = form_wizard.review_fields(layout, visible_form_values, external_state)
        display_keys = {field.key for field in display_fields}
        for section in layout.sections:
            for group in section.groups:
                if group.header:   # 帯に出すので、一覧には重ねて出さない
                    continue
                # 取り込んだ値は、入力画面と同じ部品で描くので、定義のまま渡す。
                group_fields = [field for field in group.fields if field.key in display_keys]
                if group_fields:
                    imported_groups.append((group, group_fields))

    summary_id = payload["target"].get("summary_id")
    summary = store.get(summary_id) if summary_id is not None else None
    if summary_id is not None and summary is None:
        return _wizard_conflict()
    imported = None
    if summary is None:
        imported_values = payload.get("import", {})
        imported = importer.Imported(
            basic=imported_values.get("basic", {}),
            diseases=imported_values.get("diseases", []),
            warnings=imported_values.get("warnings", {}),
            basic_warnings=imported_values.get("basic_warnings", {}),
            disease_warnings=imported_values.get("disease_warnings", {}),
        )
    base = store.get(payload["base_summary_id"]) if payload.get("base_summary_id") else None
    origin = payload.get("origin", {})
    next_label = "次へ"
    back_available = current_page is not None and current_page.key != active[0].key
    if current_page is not None and payload.get("flow") == "change":
        # 「変更」から開いたページ。戻る先は見直すページ（または直前に通ったページ）なので、最初のページでも出す。
        next_new, _ = _next_new_page(active, _asked_fields(payload, active), current_page.key)
        next_label = "次へ" if next_new is not None else "完了"
        back_available = True
    render_state = {
        "id": wizard_id,
        "stage": payload["stage"],
        "page": current_page,
        "review_groups": review_groups,
        "imported_groups": imported_groups,
        "dirty": bool(payload.get("modified")),
        "action": "confirm" if payload["stage"] == "review" else "next",
        "next_label": next_label,
        "back_available": back_available,
        "demo": bool(payload["target"].get("demo")),
    }
    return _render_form(
        request, form, payload["target"]["ptid"], payload["values"], visible_errors,
        imp=imported, summary=summary, origin=origin, offers=payload.get("offers", {}),
        provenance=payload.get("provenance", {}), base=base,
        has_previous=bool(payload.get("has_previous")), extra_refs=payload.get("extra_refs", {}),
        provenance_baseline=payload.get("baseline_values", {}),
        external_calendar_key=payload["target"].get("external_calendar_key"),
        external_record_id=payload["target"].get("external_record_id"),
        external_state=external_state,
        external_changes=tuple(ExternalChange(**item) for item in payload.get("external_changes", ())),
        wizard_state=render_state,
        display_values=display_values,
        submitted_version=str(payload.get("version") if payload.get("version") is not None else ""),
        save_conflict=save_conflict,
        conflict_record_id=conflict_record_id,
    )


def _start_wizard(
    request: Request,
    form: FormDefinition,
    ptid: int,
    values: dict[str, Any],
    *,
    summary: dict[str, Any] | None = None,
    imp: importer.Imported | None = None,
    origin: dict[str, str] | None = None,
    offers: dict[str, str] | None = None,
    provenance: dict[str, dict[str, Any]] | None = None,
    base: dict[str, Any] | None = None,
    has_previous: bool = False,
    extra_refs: dict[str, str] | None = None,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
    external_state: dict[str, Any] | None = None,
    external_changes: tuple[ExternalChange, ...] = (),
    demo: bool = False,
    start_at_review: bool = False,
) -> HTMLResponse:
    layout = _resolved_input_layout(form)
    external_state = external_state or {}
    active = form_wizard.active_pages(layout, values, external_state=external_state)
    if not active:
        raise ValueError(f"ウィザードに通過可能な入力ページがありません: {form.key}")
    saved = summary is not None or start_at_review
    provenance = provenance or {}
    payload = {
        "target": _wizard_target(form.key, ptid, summary["id"] if summary else None,
                                 external_calendar_key, external_record_id, demo),
        "stage": "review" if saved else "page",
        "version": summary["version"] if summary else None,
        "current_page": None if saved else active[0].key,
        "flow": "normal",
        "values": values,
        "baseline_values": values,
        "provenance_state": _provenance_state(form, values, provenance, values),
        "provenance": provenance,
        "origin": origin or {},
        "offers": offers or {},
        "extra_refs": extra_refs or {},
        "snapshot": _snapshot(imp) if imp else (summary["imedic_snapshot"] if summary else {}),
        "import": ({
            "basic": imp.basic,
            "diseases": imp.diseases,
            "warnings": imp.warnings,
            "basic_warnings": imp.basic_warnings,
            "disease_warnings": imp.disease_warnings,
        } if imp else {}),
        "external_state": external_state or {},
        "external_changes": [asdict(change) for change in external_changes],
        "base_summary_id": base["id"] if base else None,
        "has_previous": has_previous,
        "modified": bool(external_changes),
    }
    browser_id = request.cookies.get(_WIZARD_COOKIE) or secrets.token_urlsafe(32)
    wizard_id = wizard_store.create(browser_id, form.key, payload)
    response = _render_wizard(request, form, wizard_id, payload)
    return _set_wizard_browser_cookie(response, browser_id)


# ---------------------------------------------------------------------------
# 帳票ごとのURL
#   /residents/{利用者ID}/ns_summary  その利用者の看護サマリーの一覧（新規作成と、既存の記録への入口）
#   /ns_summary/pick                  利用者選択の HTML 断片（ダッシュボードのポップアップに入れる。ページではない）
#   /ns_summary/{利用者ID}            新規作成
#   /ns_summary/{利用者ID}/{ID}       修正
#   /ns_summary/{利用者ID}/{ID}/print 表示・印刷
#   /cw_summary/...                   介護サマリー（同じ形）
# 帳票は app/doctype/__init__.py の共通登録へ加える。
# ---------------------------------------------------------------------------
def summary_url(form_key: str, ptid: int, summary_id: int | None = None, action: str = "") -> str:
    """帳票のURL。summary_id が無ければ新規作成、あれば修正。action="print" で表示・印刷。"""
    url = f"/{SLUG_OF[form_key]}/{ptid}"
    if summary_id is not None:
        url += f"/{summary_id}"
    return f"{url}/{action}" if action else url


templates.env.globals["summary_url"] = summary_url


def form_records_url(form_key: str, ptid: int) -> str | None:
    """その利用者のその帳票の一覧のURL。帳票の画面のパンくずと「戻る」の行き先。

    一覧は登録された全帳票にある。None になるのは、登録されていない見本の帳票（wizard_demo）だけ。
    """
    form = FORM_DEFINITIONS.get(form_key)
    if form is None:
        return None
    return f"/residents/{ptid}/{form.slug}"


templates.env.globals["form_records_url"] = form_records_url


def calendar_record_url(
    calendar_key: str,
    ptid: int,
    record_id: str | int,
    event_type: str | None = None,
) -> str:
    url = f"/calendars/{calendar_key}/records/{ptid}/{quote(str(record_id), safe='')}"
    if event_type:
        url = f"{url}?event_type={quote(event_type, safe='')}"
    return url


def _calendar_definition(key: str) -> AnyCalendarDefinition:
    if key not in CALENDARS:
        raise HTTPException(404, "カレンダーが見つかりません。")
    definition = CALENDARS[key]
    if isinstance(definition, DaysCalendarDefinition):
        return definition
    if isinstance(definition, CalendarDefinition):
        form = _form(definition.form_key)
        for field_key in (definition.date_field, definition.planned_month_field, definition.order_field, *definition.display_fields):
            if field_key not in form.schema.all_fields:
                raise HTTPException(500, "カレンダー項目の設定に誤りがあります。")
    else:
        for fk in definition.all_form_keys():
            form = _form(fk)
            if not definition.record_id_field or form.fetch_external_import is None:
                raise HTTPException(500, "外部予定の帳票設定に誤りがあります。")
    return definition


def _calendar_data(
    definition: CalendarDefinition | ImedicCalendarDefinition,
    month_text: str,
) -> dict[str, Any]:
    try:
        month_start = parse_month(month_text)
    except ValueError as error:
        raise HTTPException(400, "年月の形式が正しくありません。") from error
    next_month = next_month_start(month_start)
    if isinstance(definition, CalendarDefinition):
        rows = store.list_for_calendar(
            definition.form_key, definition.date_field, definition.planned_month_field,
            month_start, next_month, month_text, definition.order_field,
        )
        form = _form(definition.form_key)
        for row in rows:
            values = row.get("field_values") or {}
            row["calendar_date"] = values.get(definition.date_field)
            row["calendar_planned_month"] = values.get(definition.planned_month_field)
            row["calendar_parts"] = [
                (format_short_time(value) if form.schema.all_fields[key].kind == "time" else display(form.schema.all_fields[key], value))
                for key in definition.display_fields
                if (value := values.get(key)) not in (None, "", [])
            ]
            row["calendar_edit_url"] = summary_url(definition.form_key, row["ptid"], row["id"])
    else:
        if definition.key == "admissions":
            rows = importer.fetch_admission_calendar(month_start, next_month)
            for row in rows:
                row["calendar_parts"] = [
                    f"[{row['admission_category']}]",
                    *([row["room_name"]] if row.get("room_name") else []),
                    *([row["resident_name"]] if row.get("resident_name") else []),
                ]
        elif definition.key == "discharges":
            rows = importer.fetch_discharge_calendar(month_start, next_month)
            for row in rows:
                discharge_time = format_short_time(row.get("discharge_time"))
                row["calendar_parts"] = [
                    *([row["resident_name"]] if row.get("resident_name") else []),
                    *([discharge_time] if discharge_time else []),
                ]
        elif definition.key == "daycare":
            rows = importer.fetch_daycare_calendar(month_start, next_month)
            for row in rows:
                kind = "開始" if row.get("event_type") == "start" else "終了"
                row["calendar_parts"] = [
                    f"[{kind}]",
                    *([row["resident_name"]] if row.get("resident_name") else []),
                ]
        else:
            raise HTTPException(500, "カレンダーの取得先が未定義です。")
        rows_by_form_key: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            row_form_key = definition.form_key_for_event(row.get("event_type"))
            event_type = row.get("event_type") if definition.event_form_keys else None
            row["calendar_edit_url"] = (
                calendar_record_url(
                    definition.key, int(row["ptid"]), row[definition.record_id_field],
                    event_type=event_type,
                )
                if row_form_key else None
            )
            if row_form_key:
                rows_by_form_key.setdefault(row_form_key, []).append(row)
        for row_form_key, group_rows in rows_by_form_key.items():
            keys = [(int(row["ptid"]), str(row[definition.record_id_field])) for row in group_rows]
            saved = store.existing_external_record_keys(
                row_form_key, keys, include_deleted=False,
            )
            for row, key in zip(group_rows, keys, strict=True):
                row["is_unsaved"] = key not in saved
    waiting_list_rows: list[dict[str, Any]] = []
    if isinstance(definition, ImedicCalendarDefinition) and definition.waiting_list_form_key:
        records = store.list_waiting_list(definition.waiting_list_form_key)
        schedule_dates = importer.fetch_waiting_list_schedule_dates(
            [int(record["ptid"]) for record in records],
        )
        japan = dt.timezone(dt.timedelta(hours=9))
        for record in records:
            created_at = record["created_at"]
            if isinstance(created_at, dt.datetime):
                created_date = (
                    created_at.astimezone(japan).date()
                    if created_at.tzinfo else created_at.date()
                )
            else:
                created_date = dt.date.fromisoformat(str(created_at)[:10])
            scheduled_date = schedule_dates.get(int(record["ptid"]))
            if scheduled_date is not None and scheduled_date >= created_date:
                continue
            values = record.get("field_values") or {}
            record["calendar_parts"] = [
                f"[{values.get('admission_category') or ''}]",
                str(values.get("resident_name") or ""),
            ]
            record["calendar_edit_url"] = (
                f"{summary_url(definition.waiting_list_form_key, int(record['ptid']), int(record['id']))}"
                "?calendar_dialog=1"
            )
            waiting_list_rows.append(record)
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    return calendar_month(
        rows, definition, month_start.year, month_start.month, today,
        waiting_list=waiting_list_rows,
    )




def _transport_entry_url(record: transport_schedule.TransportRecord) -> str:
    """予定の元の帳票を開く URL。i-MEDIC の予定に結び付く帳票は、そのカレンダーの経路で開く。"""
    calendar_key = next((
        key for key, definition in CALENDARS.items()
        if isinstance(definition, ImedicCalendarDefinition) and record.form_key in definition.all_form_keys()
    ), None)
    if calendar_key is None:
        return summary_url(record.form_key, record.ptid, record.summary_id)
    return calendar_record_url(calendar_key, record.ptid, record.external_record_id)


def _days_data(definition: DaysCalendarDefinition, start_text: str | None) -> dict[str, Any]:
    today = japan_today()
    try:
        start = parse_start(start_text, today, definition.day_count)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    days = [
        {
            "date": day,
            "weekday": format_print_date(day.isoformat(), "weekday"),
            "is_today": day == today,
            "entries": [
                {"entry": entry, "url": _transport_entry_url(entry.record) if entry.record else None}
                for entry in entries
            ],
        }
        for day, entries in transport_schedule.read_days(start, definition.day_count)
    ]
    return {
        "days": days,
        # 今日から表示しているときは空にし、読み直すたびに、その時点の今日から表示する。
        "value": "" if start == today else start.isoformat(),
        "next": (start + dt.timedelta(days=1)).isoformat(),
    }


@app.get("/calendars/", response_class=HTMLResponse)
def calendar_index(request: Request):
    """カレンダーの一覧。各カレンダーへの入口。"""
    return templates.TemplateResponse(request, "calendar_index.html", {"calendars": CALENDARS.values()})


@app.get("/calendars/{calendar_key}", response_class=HTMLResponse)
def calendar_page(request: Request, calendar_key: str):
    definition = _calendar_definition(calendar_key)
    if isinstance(definition, DaysCalendarDefinition):
        view = {"days_view": _days_data(definition, None)}
    else:
        view = {"month": _calendar_data(definition, today_month())}
    page_icon = _page_icon(page_icons.calendar_page_key(definition.key))
    return templates.TemplateResponse(request, "calendar.html", {
        "calendar": definition, "page_icon": page_icon, **view,
    })


def _render_settings_icons(
    request: Request,
    *,
    errors: dict[str, str] | None = None,
    save_conflict_url: str = "",
    save_version_missing: bool = False,
    status_code: int = 200,
) -> HTMLResponse:
    targets = page_icons.list_targets()
    metadata = page_icons.list_icon_metadata()
    rows = [
        {
            "target": target,
            "version": metadata[target.key]["version"] if target.key in metadata else 0,
            "is_svg": metadata[target.key]["is_svg"] if target.key in metadata else False,
        }
        for target in targets
    ]
    labels = {target.key: target.title for target in targets}
    return templates.TemplateResponse(
        request,
        "settings_icons.html",
        {
            "rows": rows,
            "errors": errors or {},
            "labels": labels,
            "save_conflict_url": save_conflict_url,
            "save_version_missing": save_version_missing,
        },
        status_code=status_code,
    )


@app.get("/settings/icons", response_class=HTMLResponse)
def settings_icons(request: Request):
    return _render_settings_icons(request)


@app.post("/settings/icons/{page_key}", response_class=HTMLResponse)
async def save_settings_icon(
    request: Request,
    page_key: str,
    icon_file: UploadFile = File(...),
    version: str = Form(""),
):
    if page_icons.get_target(page_key) is None:
        raise HTTPException(404, "指定されたページは見つかりません。")
    try:
        expected_version: int | None = int(version)
    except ValueError:
        expected_version = None
    data = await icon_file.read()
    try:
        page_icons.save_icon(page_key, data, expected_version=expected_version)
    except page_icons.InvalidIconError as exc:
        return _render_settings_icons(
            request, errors={page_key: str(exc)}, status_code=422,
        )
    except SaveConflict:
        return _render_settings_icons(
            request,
            errors={page_key: "ほかの職員が先に保存しました。画面を開き直してから保存してください。"},
            save_conflict_url="/settings/icons",
            save_version_missing=(expected_version is None),
            status_code=409,
        )
    return RedirectResponse("/settings/icons#saved", status_code=303)


@app.get("/page-icons/{page_key}/icon-{size}.png")
def get_page_icon_png(page_key: str, size: int):
    if page_icons.get_target(page_key) is None:
        raise HTTPException(404, "指定されたページは見つかりません。")
    data = page_icons.get_icon_binary(page_key, size)
    if data is None:
        raise HTTPException(404, "アイコンは設定されていません。")
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/page-icons/{page_key}/icon.svg")
def get_page_icon_svg(page_key: str):
    if page_icons.get_target(page_key) is None:
        raise HTTPException(404, "指定されたページは見つかりません。")
    data = page_icons.get_svg_icon_binary(page_key)
    if data is None:
        raise HTTPException(404, "アイコンは設定されていません。")
    return Response(
        content=data,
        media_type="image/svg+xml",
        headers={
            "Cache-Control": "no-cache",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/page-icons/{page_key}/manifest.webmanifest")
def get_page_icon_manifest(page_key: str):
    target = page_icons.get_target(page_key)
    if target is None:
        raise HTTPException(404, "指定されたページは見つかりません。")
    meta = page_icons.get_icon_metadata(page_key)
    if meta is None:
        raise HTTPException(404, "アイコンは設定されていません。")
    v = meta["version"]
    if meta["is_svg"]:
        icons = [
            {"src": f"/page-icons/{target.key}/icon.svg?v={v}", "sizes": "any", "type": "image/svg+xml"},
        ]
    else:
        icons = [
            {"src": f"/page-icons/{target.key}/icon-192.png?v={v}", "sizes": "192x192", "type": "image/png"},
            {"src": f"/page-icons/{target.key}/icon-512.png?v={v}", "sizes": "512x512", "type": "image/png"},
        ]
    manifest = {
        "id": target.start_url,
        "name": target.title,
        "short_name": target.title,
        "start_url": target.start_url,
        "scope": target.scope,
        "display": "standalone",
        "icons": icons,
    }
    return JSONResponse(
        content=manifest,
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/calendars/{calendar_key}/month", response_class=HTMLResponse)
def calendar_month_fragment(request: Request, calendar_key: str, month: str):
    definition = _calendar_definition(calendar_key)
    if isinstance(definition, DaysCalendarDefinition):
        raise HTTPException(404, "このカレンダーは月の表示がありません。")
    return templates.TemplateResponse(request, "_calendar_grid.html", {
        "calendar": definition, "month": _calendar_data(definition, month),
    })


@app.get("/calendars/{calendar_key}/days", response_class=HTMLResponse)
def calendar_days_fragment(request: Request, calendar_key: str, start: str | None = None):
    definition = _calendar_definition(calendar_key)
    if not isinstance(definition, DaysCalendarDefinition):
        raise HTTPException(404, "このカレンダーは日ごとの表示がありません。")
    try:
        view = _days_data(definition, start)
    except HTTPException as error:
        # 本文は calendar.js がそのまま画面に表示する。
        return PlainTextResponse(str(error.detail), status_code=error.status_code)
    return templates.TemplateResponse(request, "_calendar_days.html", {"days_view": view})


def _picker_values(
    request: Request, people: list[dict[str, Any]], url_ward: str | None = None, *, use_operator: bool = True,
    extra_values: Iterable[str] = (), show_residents: bool = True, fallback_value: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """利用者選択の病棟一覧と、最初に選ぶフロア（「すべて」は ""）。URL の ward・覚えたフロア・職員の初期表示フロアの順。
    use_operator が偽なら職員の初期表示フロアを読まない（i-MEDIC を読まない見本など）。
    extra_values は、フロアのほかに URL で指定できる選択肢の値。"""
    wards: list[dict[str, Any]] = []
    for person in people:
        name = person.get("ward_name") or ""
        if not person["in_residence"] or not name:
            continue
        if wards and wards[-1]["name"] == name:
            wards[-1]["count"] += 1
        else:
            wards.append({"name": name, "count": 1})
    names = [ward["name"] for ward in wards]
    choices: dict[str, tuple[str, ...]] = {
        **({"": tuple(names)} if show_residents else {}),
        **({name: (name,) for name in names} if show_residents else {}),
        **{value: () for value in extra_values},
    }
    operator_ward = _operator_ward_match(request, names) if use_operator and show_residents else None
    fallback = operator_ward or fallback_value
    return wards, floor_choice.initial_floor(request, url_ward, choices, fallback)


def render_resident_choice(request: Request, choice: resident_picker.Choice, *, extra_columns=(), people=None,
                           href=None, extra_groups=(), url_param="", floor_group_title="入所",
                           fallback_value=""):
    """利用者選択のコンポーネントを描く。people を渡すと、その人たちを使い、i-MEDIC を読まない（見本）。
    ほかの引数は resident_picker.render と同じ。"""
    def floor_values(request_: Request, listed: list[dict[str, Any]]):
        return _picker_values(
            request_, listed, request_.query_params.get(url_param) if url_param else None,
            use_operator=people is None,
            extra_values=[option.value for group in extra_groups for option in group.options],
            show_residents=floor_group_title is not None,
            fallback_value=fallback_value,
        )
    return resident_picker.render(
        request, choice, templates=templates, floor_values=floor_values,
        extra_columns=extra_columns, people=people,
        href=href, extra_groups=extra_groups, url_param=url_param,
        floor_group_title=floor_group_title,
    )


_PICKER_UNREADABLE = "利用者の一覧を読み込めませんでした。接続を確認して、もう一度開いてください。"


def _nursing_care_floor_options(people: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, tuple[str, ...]]]:
    """看護処置状況の「フロア」の選択肢と人数。フロアは施設業務日誌と同じ設定（DAILY_LOG_FLOORS）から読む。"""
    floors = config.daily_log_floors()
    options = [
        {"value": name, "label": name, "count": len(nursing_care_schedule.residents_on_floor(people, wards))}
        for name, wards in floors.items()
    ]
    return options, floors


@app.get("/nursing-care-schedule/", response_class=HTMLResponse)
def edit_nursing_care_schedule(request: Request, weekday: int | None = None, floor: str | None = None,
                               dialog: str | None = None):
    if dialog == "1":
        return _edit_nursing_care_dialog(request, weekday, floor)
    if weekday is None:
        weekday = dt.date.today().isoweekday()
    if weekday not in nursing_care_schedule.WEEKDAYS:
        raise HTTPException(422, "曜日を選び直してください。")

    people = importer.fetch_resident_directory()
    options, floors = _nursing_care_floor_options(people)
    # 看護処置状況には「すべて」が無い。URL の floor・覚えたフロア・職員の初期表示フロアの順で、フロアを選ぶ。
    operator_ward = _operator_ward_match(request, [ward for wards in floors.values() for ward in wards])
    fallback = next((name for name, wards in floors.items() if operator_ward in wards), "")
    floor = floor_choice.initial_floor(request, floor, floors, fallback)
    residents = nursing_care_schedule.residents_on_floor(people, floors[floor]) if floor else []
    version, assignments = nursing_care_schedule.read_assignments(weekday, floor, {r["ptid"] for r in residents})
    return _render_nursing_care_schedule(request, weekday, floor, options, floors, residents, assignments, version)


def _edit_nursing_care_dialog(request: Request, weekday: int | None, floor: str | None):
    """施設業務日誌の「看護処置状況を開く」が読み込む断片。曜日とフロアは日誌のものを使い、選び直させない。"""
    floors = config.daily_log_floors()
    if weekday not in nursing_care_schedule.WEEKDAYS or floor not in floors:
        raise HTTPException(422, "曜日とフロアを選んでください。")
    people = importer.fetch_resident_directory()
    residents = nursing_care_schedule.residents_on_floor(people, floors[floor])
    version, assignments = nursing_care_schedule.read_assignments(weekday, floor, {r["ptid"] for r in residents})
    return _render_nursing_care_schedule(
        request, weekday, floor, [], floors, residents, assignments, version, dialog=True,
    )


def _nursing_care_url(request: Request, weekday: int, floor: str) -> str:
    url = request.url_for("edit_nursing_care_schedule").path
    return f"{url}?{urlencode({'weekday': weekday, 'floor': floor})}"


def _render_nursing_care_schedule(
    request: Request, weekday: int, floor: str | None, options: list[dict[str, Any]],
    floors: dict[str, tuple[str, ...]], residents: list[dict[str, Any]],
    assignments: nursing_care_schedule.Assignments, version: int | None, *, save_conflict: bool = False,
    dialog: bool = False,
):
    return templates.TemplateResponse(request, "nursing_care_schedule_fragment.html" if dialog else "nursing_care_schedule.html", {
        "weekday": weekday,
        "weekday_name": nursing_care_schedule.WEEKDAYS[weekday],
        "weekday_options": [
            {"value": day, "label": label} for day, label in nursing_care_schedule.WEEKDAYS.items()
        ],
        "floor": floor,
        "floor_options": options,
        "floor_wards": {name: list(wards) for name, wards in floors.items()},
        "residents": residents,
        "procedures": nursing_care_schedule.PROCEDURES,
        "assignments": assignments,
        "counts": Counter(procedure for _, procedure in assignments),
        "save_version": version,
        "save_conflict_url": _nursing_care_url(request, weekday, floor or "") if save_conflict else "",
        "save_version_missing": version is None,
        "dialog": dialog,
    }, status_code=409 if save_conflict else 200, headers=_SAVE_CONFLICT_HEADER if save_conflict else None)


def _parse_nursing_care_assignments(values: list[str] | None) -> nursing_care_schedule.Assignments:
    assignments: nursing_care_schedule.Assignments = set()
    for value in values or ():
        try:
            resident, procedure = map(int, value.split(":"))
        except ValueError as error:
            raise HTTPException(422, "処置の割り当てが正しくありません。") from error
        if procedure not in nursing_care_schedule.PROCEDURES:
            raise HTTPException(422, "処置の割り当てが正しくありません。")
        assignments.add((resident, procedure))
    return assignments


# 保存していないと分かる失敗（保存の前に読めなかった）。ポップアップはこのヘッダーのときだけ、文言を表示する。
_NOT_SAVED_HEADER = {"X-Save-Result": "not-saved"}


@app.post("/nursing-care-schedule/")
def save_nursing_care_schedule(
    request: Request,
    weekday: int = Form(),
    floor: str = Form(),
    resident: list[int] = Form(),
    selected: list[str] | None = Form(None),
    save_version: str | None = Form(None, alias="_save_version"),
    dialog: str | None = None,
):
    """保存する。dialog=1 は施設業務日誌のポップアップからの保存で、保存の後のフロアの人数（JSON）を返す。"""
    dialog_view = dialog == "1"
    try:
        people = importer.fetch_resident_directory()
        options, floors = _nursing_care_floor_options(people)
        if weekday not in nursing_care_schedule.WEEKDAYS or floor not in floors:
            raise HTTPException(422, "曜日とフロアを選んでください。")
        selected_assignments = _parse_nursing_care_assignments(selected)
        current_residents = {r["ptid"] for r in nursing_care_schedule.residents_on_floor(people, floors[floor])}
        target_residents = current_residents.intersection(resident)
        target_selection = {pair for pair in selected_assignments if pair[0] in target_residents}
        # ポップアップの人数は、送られなかった在所者の割り当てを保存の前に読んで合わせる。
        # 保存の後に読むと、読めなかったときに「保存できたか分からない」状態を作ってしまうため。
        others_assignments = (
            nursing_care_schedule.read_assignments(weekday, floor, current_residents - target_residents)[1]
            if dialog_view else set()
        )
    except psycopg2.Error:
        if not dialog_view:
            raise
        return PlainTextResponse(
            "看護処置状況を読めませんでした。保存していません。接続を確認して、もう一度保存してください。",
            status_code=503, headers=_NOT_SAVED_HEADER,
        )
    expected_version = _parse_save_version(save_version)
    try:
        nursing_care_schedule.save_assignments(
            weekday, floor, target_residents, target_selection, expected_version=expected_version,
        )
    except SaveConflict:
        by_id = {person["ptid"]: person for person in people}
        displayed = [by_id.get(ptid, {"ptid": ptid, "name": "", "room": ""}) for ptid in dict.fromkeys(resident)]
        displayed_ids = set(resident)
        return _render_nursing_care_schedule(
            request, weekday, floor, options, floors, displayed,
            {pair for pair in selected_assignments if pair[0] in displayed_ids},
            expected_version, save_conflict=True, dialog=dialog_view,
        )
    if dialog_view:
        counts = Counter(procedure for _, procedure in target_selection | others_assignments)
        return JSONResponse({"counts": {str(number): counts.get(number, 0) for number in nursing_care_schedule.PROCEDURES}})
    return RedirectResponse(_nursing_care_url(request, weekday, floor) + "#saved", status_code=303)


@app.get("/calendars/{calendar_key}/new", response_class=HTMLResponse)
def calendar_new_picker(request: Request, calendar_key: str, on: str | None = None):
    definition = _calendar_definition(calendar_key)
    if isinstance(definition, CalendarDefinition):
        _form(definition.form_key)
    elif isinstance(definition, ImedicCalendarDefinition) and definition.waiting_list_form_key:
        _form(definition.waiting_list_form_key)
    else:
        raise HTTPException(404, "このカレンダーでは帳票を登録できません。")
    if on:
        try:
            dt.date.fromisoformat(on)
        except ValueError as error:
            raise HTTPException(400, "日付の形式が正しくありません。") from error
    try:
        picker = render_resident_choice(request, definition.resident_choice)
    except psycopg2.Error:
        logger.exception("カレンダー（%s）の利用者選択で、利用者の一覧を読み込めませんでした。", calendar_key)
        return PlainTextResponse(_PICKER_UNREADABLE, status_code=503)
    return templates.TemplateResponse(request, "dialog_picker.html", {"picker": picker})


@app.get("/calendars/{calendar_key}/new/{ptid}", response_class=HTMLResponse)
def calendar_new_form(request: Request, calendar_key: str, ptid: int, on: str | None = None):
    definition = _calendar_definition(calendar_key)
    if on:
        try:
            dt.date.fromisoformat(on)
        except ValueError as error:
            raise HTTPException(400, "日付の形式が正しくありません。") from error
    if isinstance(definition, CalendarDefinition):
        return _new_summary(
            request, _form(definition.form_key), ptid, None, True,
            calendar_date=on, calendar_date_field=definition.date_field,
        )
    if isinstance(definition, ImedicCalendarDefinition) and definition.waiting_list_form_key:
        if on:
            raise HTTPException(400, "待機者登録に日付は指定できません。")
        return _new_summary(request, _form(definition.waiting_list_form_key), ptid, None, True)
    raise HTTPException(404, "このカレンダーでは帳票を登録できません。")


@app.post("/calendars/{calendar_key}/documents/{summary_id}/delete")
def delete_calendar_document(
    calendar_key: str, summary_id: int,
    save_version: str | None = Form(None, alias="_save_version"),
):
    definition = _calendar_definition(calendar_key)
    if isinstance(definition, CalendarDefinition):
        form_key = definition.form_key
        summary = store.get(summary_id)
        if not summary or summary["form_type"] != form_key:
            raise HTTPException(404, "予定が見つかりません。")
    elif isinstance(definition, ImedicCalendarDefinition) and definition.waiting_list_form_key:
        form_key = definition.waiting_list_form_key
        summary = store.get(summary_id)
        if not summary or summary["form_type"] != form_key:
            raise HTTPException(403, "予定の削除は i-MEDIC から行ってください。")
    else:
        raise HTTPException(403, "予定の削除は i-MEDIC から行ってください。")
    expected_version = _parse_save_version(save_version)
    try:
        store.delete(summary_id, form_key, expected_version=expected_version)
    except SaveConflict:
        ui = templates.env.get_template("_ui.html").module
        return HTMLResponse(
            ui.save_conflict(summary_url(form_key, summary["ptid"], summary_id), expected_version is None),
            status_code=409, headers=_SAVE_CONFLICT_HEADER,
        )
    return JSONResponse({"deleted": True})


@app.get("/residents/", response_class=HTMLResponse)
def pick_resident(request: Request):
    """利用者一覧。選ぶと、その方のページへ進む。URL の ward は切り替えの指定（無ければ覚えたフロア）。"""
    _version, groups = home_groups.read_groups()
    group = home_groups.remembered_group(request, groups)
    selection = resident_targets.picker_selection(
        group.resident_target_keys if group is not None else None
    )
    picker = render_resident_choice(
        request, resident_picker.by_floor,
        href=lambda person: f"/residents/{person['ptid']}",
        extra_groups=selection.extra_groups,
        url_param="ward",
        floor_group_title=selection.floor_target.label if selection.floor_target else None,
        fallback_value=selection.fallback_value,
    )
    return templates.TemplateResponse(request, "picker.html", {"picker": picker})


@app.get("/weights/", response_class=HTMLResponse)
def weight_list_page(request: Request, ward: str | None = None):
    """体重推移表。在所者の最新の体重と前回との差を1人1行で並べる。打って探すと退所した人も出る（体重は在所中の人の分だけ読む）。
    開くたびに i-MEDIC から読み、結果は保持しない。"""
    unreadable = False
    people: list[dict[str, Any]] = []
    measurements: dict[int, dict[str, Any]] = {}
    try:
        people = importer.fetch_resident_directory()
        measurements = importer.fetch_body_measurements([p["ptid"] for p in people if p["in_residence"]])
    except psycopg2.Error:
        logger.exception("体重推移表の i-MEDIC の読み取りに失敗しました")
        unreadable = True
    wards, default_ward = _picker_values(request, people, ward, use_operator=not unreadable)
    rows = weight_list.build_rows(people, measurements, today=japan_today())
    in_count = sum(1 for row in rows if row["in_residence"])
    options = [{"value": "", "label": "すべて", "count": in_count}]
    options += [{"value": w["name"], "label": w["name"], "count": w["count"]} for w in wards]
    return templates.TemplateResponse(request, "weight_list.html", {
        "rows": rows, "options": options, "default_ward": default_ward, "unreadable": unreadable,
    }, status_code=503 if unreadable else 200)


def _print_ptids(raw: str) -> list[int]:
    """印刷する利用者の ptid（カンマ区切り）。重複は最初の1つにし、渡された順を保つ。数字でなければ 400。"""
    ids: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not (part.isascii() and part.isdigit()):
            raise HTTPException(400, "利用者の指定が正しくありません。")
        if int(part) not in ids:
            ids.append(int(part))
    if not ids:
        raise HTTPException(400, "利用者の指定が正しくありません。")
    return ids


@app.get("/weights/print", response_class=HTMLResponse)
def weight_print_page(request: Request, kind: str, ptids: str, period: str = "1m"):
    """体重推移表の印刷用のページ。kind は individual（個別）・all（全体）・summary（簡易全体）。
    ptids の順に並べる。期間は period（1m・3m・6m・1y・all）。開くたびに i-MEDIC から読み、結果は保持しない。"""
    if kind not in weight_list.PRINT_KINDS:
        raise HTTPException(400, "印刷の種類が正しくありません。")
    if period not in weight_list.PERIOD_KEYS:
        raise HTTPException(400, "期間が正しくありません。")
    ids = _print_ptids(ptids)
    unreadable = False
    cards: list[dict[str, Any]] = []
    try:
        directory = {p["ptid"]: p for p in importer.fetch_resident_directory()}
        people = []
        for ptid in ids:
            if ptid not in directory:
                raise HTTPException(404, "利用者が見つかりません。")
            people.append(directory[ptid])
        histories = importer.fetch_weight_histories(ids)
        heights = {ptid: m.get("height") for ptid, m in importer.fetch_body_measurements(ids).items()}
        cards = weight_list.print_cards(people, histories, heights, period=period, today=japan_today())
    except psycopg2.Error:
        logger.exception("体重推移表の印刷の i-MEDIC の読み取りに失敗しました")
        unreadable = True
    return templates.TemplateResponse(request, "weight_print.html", {
        "kind": kind, "cards": cards, "unreadable": unreadable,
        "ptids": ",".join(str(i) for i in ids),
        "ranges": [{"value": k, "label": v} for k, v in weight_list.PERIODS],
        "period_key": period,
    }, status_code=503 if unreadable else 200)


@app.get("/weights/{ptid}", response_class=HTMLResponse)
def weight_card(request: Request, ptid: int):
    """体重推移表の1人分のカード（ポップアップに入れる HTML 断片。ページではない）。開くたびに i-MEDIC から読み、結果は保持しない。"""
    try:
        people = importer.fetch_resident_directory()
        person = next((p for p in people if p["ptid"] == ptid), None)
        if person is None:
            return PlainTextResponse("利用者が見つかりません。", status_code=404)
        history = importer.fetch_weight_history(ptid)
        height = importer.fetch_body_measurements([ptid]).get(ptid, {}).get("height")
    except psycopg2.Error:
        logger.exception("体重推移表のカードの i-MEDIC の読み取りに失敗しました")
        return PlainTextResponse(
            "体重の記録を読み込めませんでした。接続を確認して、もう一度開いてください。", status_code=503,
        )
    card = weight_list.build_card(history, height)
    return templates.TemplateResponse(request, "weight_card.html", {
        "person": person, "room_bed": weight_list.room_bed(person), "card": card,
        "stale": weight_list.is_latest_stale(person, card["latest"], japan_today()),
    })


# ツールの固定の URL のページ（docs/adr/0031）。計算ごとに、タイトル・ポップアップの部品・ポップアップの呼び出し名を決める。
TOOL_PAGES = {
    "creatinine": {
        "title": "クレアチニンクリアランスの計算",
        "href": "/tools/creatinine-clearance/",
        "lead": "利用者を選ぶと、計算の画面を開きます",
        "popup_template": "_creatinine_clearance_popup.html",
        "popup_name": "CreatinineClearance",
        "page_css": ("css/pages/summary-form.css", "css/pages/calc.css"),
    },
    "bmi": {
        "title": "BMIの計算",
        "href": "/tools/bmi/",
        "lead": "利用者を選ぶと、計算の画面を開きます",
        "popup_template": "_bmi_popup.html",
        "popup_name": "Bmi",
        "page_css": ("css/pages/summary-form.css", "css/pages/calc.css"),
    },
    "prescriptions": {
        "title": "処方薬の一覧",
        "href": "/tools/prescriptions/",
        "lead": "利用者を選ぶと、処方薬の表を開きます",
        "popup_template": "_prescriptions_popup.html",
        "popup_name": "Prescriptions",
        "page_css": ("css/pages/prescriptions.css",),
    },
    "ryoyoroku": {
        "title": "療養録（完全版）の印刷",
        "href": "/tools/ryoyoroku/",
        "lead": "利用者を選ぶと、療養録を開きます",
        "popup_template": "_ryoyoroku_popup.html",
        "popup_name": "Ryoyoroku",
        "page_css": ("css/pages/ryoyoroku.css",),
    },
}


def _tool_page(request: Request, tool_key: str):
    """ツールの固定の URL のページ。本体に利用者選択を置く（行を押すとポップアップで計算を開く）。"""
    tool = TOOL_PAGES[tool_key]
    try:
        picker = render_resident_choice(request, resident_picker.by_floor)
    except psycopg2.Error:
        logger.exception("%sの利用者選択で、利用者の一覧を読み込めませんでした。", tool["title"])
        return templates.TemplateResponse(request, "tool_page.html", {
            "tool": tool, "picker": None, "unreadable": True,
        }, status_code=503)
    return templates.TemplateResponse(request, "tool_page.html", {
        "tool": tool, "picker": picker, "unreadable": False,
    })


@app.get("/tools/", response_class=HTMLResponse)
def tools_page(request: Request):
    """計算ツールの一覧ページ。"""
    return templates.TemplateResponse(request, "tools.html", {
        "tools": tuple(TOOL_PAGES.values()),
        "page_icon": _page_icon(page_icons.TOOLS_PAGE_KEY),
    })


@app.get("/tools/creatinine-clearance/", response_class=HTMLResponse)
def creatinine_clearance_page(request: Request):
    """クレアチニンクリアランスの計算の固定の URL のページ（docs/adr/0031）。"""
    return _tool_page(request, "creatinine")


def _calc_form_source(ptid: int, failure_log: str):
    """計算の断片が使う i-MEDIC の値（基本情報と、体重・身長の測定）。読めないときは、その応答を返す。
    開くたびに読み、結果は保持しない。利用者が無いときは 404、接続できないときは 503 とテキストを返す。"""
    try:
        return importer.fetch_basic(ptid), importer.fetch_body_measurements([ptid]).get(ptid, {})
    except LookupError as error:
        return PlainTextResponse(str(error), status_code=404)
    except psycopg2.Error:
        logger.exception(failure_log)
        return PlainTextResponse(
            "i-MEDIC の値を読み込めませんでした。接続を確認して、もう一度開いてください。", status_code=503,
        )


@app.get("/tools/creatinine-clearance/{ptid}", response_class=HTMLResponse)
def creatinine_clearance_form(request: Request, ptid: int):
    """計算のフォームの断片（ポップアップに読み込む HTML 断片。ページではない）。性別・生年月日・体重は開くたびに i-MEDIC から読み、結果は保持しない。
    血清クレアチニン値は医師が入力する（i-MEDIC に無い）。計算はブラウザ側で行う。"""
    source = _calc_form_source(ptid, "クレアチニンクリアランスの i-MEDIC の読み取りに失敗しました")
    if isinstance(source, PlainTextResponse):
        return source
    basic, measured = source
    weight = measured.get("weight")
    weight_date = measured.get("weight_date") or ""
    return templates.TemplateResponse(request, "creatinine_clearance_form.html", {
        "basic": basic,
        "weight": weight_list.round_weight(weight) if weight is not None else None,
        "weight_date": weight_date,
        "stale": bool(weight_date) and weight_list.is_stale(weight_date, japan_today()),
    })


@app.get("/tools/bmi/", response_class=HTMLResponse)
def bmi_page(request: Request):
    """BMIの計算の固定の URL のページ（docs/adr/0031）。"""
    return _tool_page(request, "bmi")


@app.get("/tools/bmi/{ptid}", response_class=HTMLResponse)
def bmi_form(request: Request, ptid: int):
    """BMI の計算のフォームの断片（ポップアップに読み込む HTML 断片。ページではない）。体重・身長は開くたびに i-MEDIC の最新を読み、結果は保持しない。"""
    source = _calc_form_source(ptid, "BMI の計算の i-MEDIC の読み取りに失敗しました")
    if isinstance(source, PlainTextResponse):
        return source
    basic, measured = source
    weight = measured.get("weight")
    weight_date = measured.get("weight_date") or ""
    height = measured.get("height")
    return templates.TemplateResponse(request, "bmi_form.html", {
        "basic": basic,
        "weight": weight_list.round_weight(weight) if weight is not None else None,
        "weight_date": weight_date,
        "stale": bool(weight_date) and weight_list.is_stale(weight_date, japan_today()),
        "height": height,
        "height_date": measured.get("height_date") or "",
    })


@app.get("/tools/prescriptions/", response_class=HTMLResponse)
def prescriptions_page(request: Request):
    """処方薬の一覧の固定の URL のページ（docs/adr/0031）。"""
    return _tool_page(request, "prescriptions")


def _prescriptions_view(ptid: int, page: int, as_of: str | None) -> dict[str, Any]:
    """処方薬の表の断片と印刷用のページが表示する値。開くたびに i-MEDIC を読み、結果は保持しない。
    as_of を指定すると、その日を今日とみなす。日付でなければ 422。
    利用者が無いときの LookupError と、i-MEDIC の psycopg2.Error は、呼び出し元が応答に直す。"""
    try:
        today = japan_today() if as_of is None else dt.date.fromisoformat(as_of)
        since_date = prescription_timeline.oldest_needed(today)
    except (ValueError, OverflowError):
        raise HTTPException(422, "基準日は YYYY-MM-DD で指定してください。")
    basic = importer.fetch_basic(ptid)
    prescriptions, unreadable = importer.fetch_prescriptions(ptid, since_date)
    return {
        "ptid": ptid, "basic": basic, "page": page, "unreadable": unreadable,
        "as_of": today if as_of is not None else None,
        "timeline": prescription_timeline.build(prescriptions, today, page),
    }


_PRESCRIPTIONS_PAGE = Query(0, ge=0, le=prescription_timeline.MAX_PAGE)


# "/tools/prescriptions/{ptid}" より前に登録する（後にすると print が ptid として扱われる）。
@app.get("/tools/prescriptions/print", response_class=HTMLResponse)
def prescriptions_print_page(request: Request, ptid: int, page: int = _PRESCRIPTIONS_PAGE, as_of: str | None = None):
    """処方薬の表の印刷用のページ。"""
    try:
        view = _prescriptions_view(ptid, page, as_of)
    except LookupError as error:
        raise HTTPException(404, str(error))
    except psycopg2.Error:
        logger.exception("処方薬の一覧の印刷の i-MEDIC の読み取りに失敗しました")
        return templates.TemplateResponse(request, "prescriptions_print.html", {"failed": True}, status_code=503)
    return templates.TemplateResponse(request, "prescriptions_print.html", {"failed": False, **view})


@app.get("/tools/prescriptions/{ptid}", response_class=HTMLResponse)
def prescriptions_fragment(request: Request, ptid: int, page: int = _PRESCRIPTIONS_PAGE, as_of: str | None = None):
    """処方薬の時系列の表の断片（ポップアップに読み込む）。"""
    try:
        view = _prescriptions_view(ptid, page, as_of)
    except LookupError as error:
        return PlainTextResponse(str(error), status_code=404)
    except psycopg2.Error:
        logger.exception("処方薬の一覧の i-MEDIC の読み取りに失敗しました")
        return PlainTextResponse(
            "処方を読み込めませんでした。接続を確認して、もう一度開いてください。", status_code=503,
        )
    return templates.TemplateResponse(request, "prescriptions_fragment.html", view)


@app.get("/tools/ryoyoroku/", response_class=HTMLResponse)
def ryoyoroku_page(request: Request):
    """療養録（完全版）の印刷の固定の URL のページ（docs/adr/0031）。"""
    return _tool_page(request, "ryoyoroku")


def _ryoyoroku_view(ptid: int) -> dict[str, Any]:
    """療養録の断片と印刷用のページが表示する値。開くたびに i-MEDIC を読み、結果は保持しない。
    利用者が無いときの LookupError と、i-MEDIC の psycopg2.Error は、呼び出し元が応答に直す。"""
    today = japan_today()
    return {"ptid": ptid, "doc": ryoyoroku.build(importer.fetch_ryoyoroku(ptid, today), today)}


# "/tools/ryoyoroku/{ptid}" より前に登録する（後にすると print が ptid として扱われる）。
@app.get("/tools/ryoyoroku/print", response_class=HTMLResponse)
def ryoyoroku_print_page(request: Request, ptid: int):
    """療養録（完全版）の印刷用のページ。"""
    try:
        view = _ryoyoroku_view(ptid)
    except LookupError as error:
        raise HTTPException(404, str(error))
    except psycopg2.Error:
        logger.exception("療養録の印刷の i-MEDIC の読み取りに失敗しました")
        return templates.TemplateResponse(request, "ryoyoroku_print.html", {"failed": True}, status_code=503)
    return templates.TemplateResponse(request, "ryoyoroku_print.html", {"failed": False, **view})


@app.get("/tools/ryoyoroku/{ptid}", response_class=HTMLResponse)
def ryoyoroku_fragment(request: Request, ptid: int):
    """療養録（完全版）の断片（ポップアップに読み込む）。"""
    try:
        view = _ryoyoroku_view(ptid)
    except LookupError as error:
        return PlainTextResponse(str(error), status_code=404)
    except psycopg2.Error:
        logger.exception("療養録の i-MEDIC の読み取りに失敗しました")
        return PlainTextResponse(
            "療養録の情報を読み込めませんでした。接続を確認して、もう一度開いてください。", status_code=503,
        )
    return templates.TemplateResponse(request, "ryoyoroku_fragment.html", view)


FLOOR_TOOL_PAGES = {
    "vitals": {
        "title": "検温表の印刷",
        "href": "/floor-tools/vitals/",
    },
}


@app.get("/floor-tools/", response_class=HTMLResponse)
def floor_tools_page(request: Request):
    """フロアツールの一覧ページ。"""
    return templates.TemplateResponse(request, "floor_tools.html", {
        "tools": tuple(FLOOR_TOOL_PAGES.values()),
    })


@app.get("/floor-tools/vitals/", response_class=HTMLResponse)
def floor_vitals_page(request: Request, ward: str | None = None):
    """検温表の印刷設定ページ。"""
    try:
        wards = floor_vitals.list_wards()
    except RuntimeError as error:
        logger.warning("検温表の印刷を開けません。%s", error)
        wards = ()
    ward_choices = {w: (w,) for w in wards}
    default_ward = floor_choice.initial_floor(request, ward, ward_choices, wards[0]) if wards else ""
    ward_options = [{"value": w, "label": w} for w in wards]
    format_options = [{"value": f.key, "label": f.title} for f in floor_vitals.VITAL_FORMATS.values()]
    default_format = next(iter(floor_vitals.VITAL_FORMATS))
    weekday_options = [{"value": str(k), "label": v} for k, v in floor_vitals.WEEKDAY_LABELS.items()]
    format_rules = {
        f.key: {"hasWeekdays": f.has_weekdays, "hasSpo2": f.has_spo2_option}
        for f in floor_vitals.VITAL_FORMATS.values()
    }
    return templates.TemplateResponse(request, "floor_vitals.html", {
        "wards": wards,
        "ward_options": ward_options,
        "default_ward": default_ward,
        "format_options": format_options,
        "default_format": default_format,
        "start_date": floor_vitals.default_start_date(),
        "weekday_options": weekday_options,
        "format_rules": format_rules,
    })


@app.get("/floor-tools/vitals/print", response_class=HTMLResponse)
def floor_vitals_print_page(
    request: Request,
    ward: str = "",
    format: str = "",
    start: str = "",
    weekdays: list[int] = Query(default=[]),
    spo2: str = "",
):
    """検温表・血圧測定表の印刷ページ。"""
    try:
        wards = floor_vitals.list_wards()
    except RuntimeError as error:
        return templates.TemplateResponse(request, "floor_vitals_print.html", {
            "error_message": str(error),
        }, status_code=400)

    if ward not in wards:
        return templates.TemplateResponse(request, "floor_vitals_print.html", {
            "error_message": "フロアが正しく指定されていません。",
        }, status_code=400)

    if format not in floor_vitals.VITAL_FORMATS:
        return templates.TemplateResponse(request, "floor_vitals_print.html", {
            "error_message": "形式が正しく指定されていません。",
        }, status_code=400)

    try:
        start_date = dt.date.fromisoformat(start)
    except ValueError:
        return templates.TemplateResponse(request, "floor_vitals_print.html", {
            "error_message": "開始日が正しく指定されていません。",
        }, status_code=400)

    include_spo2 = spo2 == "1"
    try:
        floor_vitals.compute_dates(format, start_date, weekdays, include_spo2)
    except ValueError as error:
        return templates.TemplateResponse(request, "floor_vitals_print.html", {
            "error_message": str(error),
        }, status_code=400)

    try:
        people = importer.fetch_resident_directory()
    except psycopg2.Error:
        logger.exception("検温表の印刷の i-MEDIC の読み取りに失敗しました")
        return templates.TemplateResponse(request, "floor_vitals_print.html", {
            "error_message": "i-MEDIC の値を読み込めませんでした。接続を確認して、もう一度開いてください。",
        }, status_code=503)

    model = floor_vitals.build_print_model(ward, format, start_date, weekdays, include_spo2, people)
    return templates.TemplateResponse(request, "floor_vitals_print.html", {
        "error_message": None,
        "model": model,
    })


_DAYCARE_VIEWS = ("pending", "done")


def _daycare_target(view: str, month: str) -> tuple[str, str]:
    """処理のあとに戻る画面。履歴の月が正しくなければ今月にする。"""
    if view != "done":
        return "pending", ""
    try:
        return "done", parse_month(month).strftime("%Y-%m")
    except ValueError:
        return "done", today_month()


def _daycare_redirect(view: str, month: str, *, changed: bool = False) -> RedirectResponse:
    query = {"view": view}
    if view == "done":
        query["month"] = month
    if changed:
        query["changed"] = "1"
    return RedirectResponse(f"/daycare-absence/?{urlencode(query)}", status_code=303)


@app.get("/daycare-absence/", response_class=HTMLResponse)
def daycare_absence_page(request: Request, view: str = "pending", month: str | None = None,
                         changed: str | None = None):
    """デイケア休み連絡。未処理（月に関係なく全部）と、処理済みの履歴（記載日の月ごと）。
    開くたびに i-MEDIC と独自DBから読み、結果は保持しない。"""
    if view not in _DAYCARE_VIEWS:
        raise HTTPException(400, "表示の指定が正しくありません。")
    month_start = None
    if view == "done":
        try:
            month_start = parse_month(month or today_month())
        except ValueError as error:
            raise HTTPException(400, "年月の指定が正しくありません。") from error
    try:
        items = daycare_absence.read_items()
    except psycopg2.Error:
        logger.exception("デイケア休み連絡の i-MEDIC または独自DBの読み取りに失敗しました")
        return templates.TemplateResponse(request, "daycare_absence.html", {
            "view": view, "rows": [], "nav": None, "month_value": month or "", "changed": False,
            "unreadable": True,
        }, status_code=503)
    rows = daycare_absence.pending_items(items) if month_start is None else daycare_absence.history_items(
        items, month_start.year, month_start.month)
    nav = month_navigation(month_start.year, month_start.month) if month_start is not None else None
    return templates.TemplateResponse(request, "daycare_absence.html", {
        "view": view, "rows": rows, "nav": nav,
        "month_value": nav["month_value"] if nav else "",
        "changed": changed == "1", "unreadable": False,
    })


@app.get("/daycare-absence/notice", response_class=HTMLResponse)
def daycare_absence_notice(request: Request):
    """ホームのお知らせに差し込む断片（ページではない）。未処理の件数。読めないときは 503 で、件数は出さない。"""
    try:
        count = sum(1 for item in daycare_absence.read_items() if item.pending)
    except psycopg2.Error:
        logger.exception("デイケア休み連絡の件数の読み取りに失敗しました")
        return templates.TemplateResponse(request, "_daycare_absence_notice.html", {"count": None},
                                          status_code=503)
    return templates.TemplateResponse(request, "_daycare_absence_notice.html", {"count": count})


def _daycare_write(request: Request, action: str, record: str, version: int, digest: str,
                   view: str, month: str) -> RedirectResponse:
    key = daycare_absence.decode_key(record)
    if key is None:
        raise HTTPException(400, "記録の指定が正しくありません。")
    redirect_view, redirect_month = _daycare_target(view, month)
    result = "ok"
    try:
        if action == "check":
            result = daycare_absence.check_record(key, version, digest, _operator(request))
        else:
            result = daycare_absence.uncheck_record(key, version, digest)
    except SaveConflict:
        # 先に別の職員が同じ操作を保存した。結果は一覧に出るので、何も表示せず一覧へ戻す。
        result = "ok"
    except psycopg2.Error as error:
        logger.exception("デイケア休み連絡の保存に失敗しました")
        raise HTTPException(503, "i-MEDIC または独自データ用DBから読めなかったため、処理済みにできませんでした。") from error
    return _daycare_redirect(redirect_view, redirect_month, changed=result == "changed")


@app.post("/daycare-absence/check")
def daycare_absence_check(request: Request, record: str = Form(...), version: int = Form(...),
                          digest: str = Form(""), view: str = Form("pending"), month: str = Form("")):
    return _daycare_write(request, "check", record, version, digest, view, month)


@app.post("/daycare-absence/uncheck")
def daycare_absence_uncheck(request: Request, record: str = Form(...), version: int = Form(...),
                            digest: str = Form(""), view: str = Form("done"), month: str = Form("")):
    return _daycare_write(request, "uncheck", record, version, digest, view, month)


def _new_summary(request: Request, f: FormDefinition, ptid: int, base: int | None, blank: bool,
                 calendar_date: str | None = None,
                 calendar_date_field: str | None = None,
                 external_calendar_key: str | None = None,
                 external_record_id: str | None = None) -> HTMLResponse:
    """新規作成。

    base : 元にするサマリーのID。省略時は同じ種類の直近のサマリー。
    blank: True なら前回の内容を引き継がない（i-MEDIC からの取り込みは行う）。
    """
    if f.wizard and request.query_params.get("wizard_id"):
        target = _wizard_target(f.key, ptid, None, external_calendar_key, external_record_id)
        session = _wizard_session(request, f, target)
        return _render_wizard(request, f, *session) if session else _wizard_conflict()
    try:
        imp = (
            _fetch_for_form(f, ptid, external_record_id=external_record_id)
            if external_record_id is not None else _fetch_for_form(f, ptid)
        )
    except LookupError as e:
        raise HTTPException(404, str(e))
    except psycopg2.Error:
        return PlainTextResponse(
            "i-MEDIC から予定の情報を取得できませんでした。接続を確認して、もう一度開いてください。",
            status_code=503,
        )
    latest = store.latest(ptid, f.key)
    base_summary = None
    if not blank:
        base_summary = store.get(base) if base is not None else latest
        if base_summary and (base_summary["ptid"] != ptid or base_summary["form_type"] != f.key):
            base_summary = latest          # 他の方・他の帳票のものは元にしない
    values, origin, offers, provenance = population.initial_values(f, imp, base_summary)
    # 新規作成の記載日（population.initial_values）と同じ「今日」で、最初に選ぶ記録を決める。
    today = dt.date.today()
    copied_provenance, saved_record_choice = saved_form_copy.copy_saved_values_for_new_form(
        f, ptid, values, FORM_DEFINITIONS, today=today,
    )
    provenance.update(copied_provenance)
    origin.update({key: saved_form_copy.ORIGIN for key in copied_provenance})
    if calendar_date and calendar_date_field in f.schema.all_fields:
        values[calendar_date_field] = calendar_date
    operator = _OPERATOR_UNSET
    if f.hooks.initialize is not None:
        operator = _operator(request)
        f.initialize(values, origin, operator)
    extra_refs = _prefill_writer(request, values, origin, operator=operator, form=f)
    if f.wizard:
        return _start_wizard(
            request, f, ptid, values, imp=imp, origin=origin, offers=offers,
            provenance=provenance, base=base_summary, has_previous=latest is not None,
            extra_refs=extra_refs, external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
            external_state=_external_record_state(f, ptid, external_record_id, imported=imp)
            if external_record_id is not None else None,
        )
    return _render_form(request, f, ptid, values, FormErrors(), imp=imp, origin=origin, offers=offers,
                        provenance=provenance,
                        base=base_summary, has_previous=latest is not None, extra_refs=extra_refs,
                        external_calendar_key=external_calendar_key,
                        external_record_id=external_record_id,
                        external_state=_external_record_state(
                            f, ptid, external_record_id, imported=imp,
                        ) if external_record_id is not None else None,
                        saved_record_choice=saved_record_choice)


def _owned(f: FormDefinition, ptid: int, summary_id: int) -> dict[str, Any] | None:
    """そのサマリーが、URLの利用者・帳票のものであれば返す。違えば None（呼び出し側は利用者のページへ送る）。"""
    s = store.get(summary_id)
    if not s or s["ptid"] != ptid or s["form_type"] != f.key:
        return None
    return s


def _owned_floor_day(f: FormDefinition, summary_id: int) -> dict[str, Any] | None:
    """そのIDの記録が、この帳票のフロアと日付の記録であれば返す。違えば None。"""
    s = store.get(summary_id)
    if not s or s["form_type"] != f.key or s.get("subject_floor") is None:
        return None
    return s


def daily_log_url(summary_id: int | None = None, action: str = "") -> str:
    if summary_id is None:
        return "/daily_log/"
    return f"/daily_log/{summary_id}/{action}" if action else f"/daily_log/{summary_id}"


def _floor_day_frame(record: dict[str, Any]) -> dict[str, Any]:
    """フロアと日付の帳票の画面の枠（パンくず・戻る先に使う）。"""
    return _floor_day_frame_for(record["subject_floor"], record["subject_date"])


logger = logging.getLogger(__name__)


def _nursing_care_schedule_url(floor_day: dict[str, Any] | None) -> str:
    """施設業務日誌の「看護処置状況を開く」が読む断片の URL（日誌と同じ曜日・フロア）。空なら、ボタンを出さない。

    入力画面を出すときだけ使う。保存済みの日誌の表示や印刷は、設定の書き方が誤りでも今のまま開けるようにする。
    """
    if not floor_day:
        return ""
    try:
        floors = config.daily_log_floors()
    except RuntimeError:
        logger.warning("看護処置状況を開くボタンを出せません。DAILY_LOG_FLOORS の書き方が正しくありません。")
        return ""
    if floor_day["floor"] not in floors:
        return ""
    query = urlencode({"weekday": floor_day["date"].isoweekday(), "floor": floor_day["floor"], "dialog": 1})
    return f"/nursing-care-schedule/?{query}"


def _floor_day_frame_for(floor: str, day: dt.date) -> dict[str, Any]:
    return {"floor": floor, "date": day, "list_url": f"/daily_log/?month={day:%Y-%m}"}


def _to_resident(ptid: int) -> RedirectResponse:
    return RedirectResponse(f"/residents/{ptid}", status_code=303)


def _external_calendar_form(
    calendar_key: str,
    event_type: str | None = None,
) -> tuple[ImedicCalendarDefinition, FormDefinition]:
    definition = _calendar_definition(calendar_key)
    if not isinstance(definition, ImedicCalendarDefinition):
        raise HTTPException(404, "このカレンダーには外部予定の帳票がありません。")
    form_key = definition.form_key_for_event(event_type)
    if not form_key:
        raise HTTPException(404, "このカレンダーには外部予定の帳票がありません。")
    form = _form(form_key)
    if form.fetch_external_import is None:
        raise HTTPException(404, "この帳票は外部予定から開けません。")
    return definition, form


def _persist_form_record(
    form: FormDefinition,
    ptid: int,
    values: dict[str, Any],
    snapshot: dict[str, Any],
    provenance: dict[str, Any],
    *,
    summary_id: int | None = None,
    expected_version: int | None = None,
    external_record_id: str | None = None,
    cursor: Any | None = None,
) -> int | None:
    if summary_id is None:
        if external_record_id is None and cursor is None:
            return store.create(form.key, ptid, values, snapshot, provenance)
        return store.create(
            form.key, ptid, values, snapshot, provenance,
            external_record_id=external_record_id, cursor=cursor,
        )
    store.update(summary_id, values, snapshot, provenance, expected_version=expected_version, cursor=cursor)
    return summary_id


def _saved_record_response(
    request: Request,
    form: FormDefinition,
    ptid: int,
    summary_id: int,
    *,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
    external_cancelled: bool = False,
):
    if request.query_params.get("calendar_dialog") == "1":
        if external_calendar_key is not None and external_record_id is not None:
            calendar_def = CALENDARS.get(external_calendar_key)
            event_type = (
                calendar_def.event_type_for_form(form.key)
                if isinstance(calendar_def, ImedicCalendarDefinition) else None
            )
            edit_url = calendar_record_url(
                external_calendar_key, ptid, external_record_id, event_type=event_type,
            )
        else:
            edit_url = summary_url(form.key, ptid, summary_id)
        print_url = "" if external_record_id is not None or not form.printable else summary_url(
            form.key, ptid, summary_id, "print",
        )
        return JSONResponse({
            "summary_id": summary_id,
            "edit_url": edit_url,
            "print_url": print_url,
        })
    destination = summary_url(form.key, ptid, summary_id)
    return RedirectResponse(destination + "#saved", status_code=303)


def _wizard_post(
    request: Request,
    form: FormDefinition,
    ptid: int,
    summary_id: int | None,
    data,
    *,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
    demo: bool = False,
):
    wizard_id = str(data.get("_wizard_id") or "")
    browser_id = request.cookies.get(_WIZARD_COOKIE)
    if not wizard_id or not browser_id:
        return _wizard_conflict()

    target = _wizard_target(form.key, ptid, summary_id, external_calendar_key, external_record_id, demo)
    layout = _resolved_input_layout(form)
    render_errors: FormErrors | None = None
    invalid_values: dict[str, Any] | None = None
    saved_id: int | None = None
    demo_answers: list[tuple[str, str]] | None = None
    was_saved = False
    session_written = False
    calendar_dialog = request.query_params.get("calendar_dialog") == "1"
    external_state = (
        _read_external_record_state(form, ptid, external_record_id)
        if external_record_id is not None else {}
    )

    def save_session(cursor, payload):
        nonlocal session_written
        wizard_store.save(cursor, wizard_id, browser_id, payload)
        session_written = True

    try:
        with db.app_cursor() as cur:
            row = wizard_store.get(cur, wizard_id, browser_id, form.key)
            if row is None:
                return _wizard_conflict()
            payload = row["payload"]
            if payload.get("target") != target:
                return _wizard_conflict()
            if external_record_id is not None:
                payload["external_state"] = external_state
            action = data.get("_wizard_action", "next")
            active = form_wizard.active_pages(
                layout, payload["values"], external_state=payload.get("external_state", {}),
            )
            payload["invalid_values"] = form_wizard.restrict_answers(
                layout, payload.get("invalid_values", {}), active,
            )
            active_by_key = {page.key: page for page in active}

            if str(action).startswith("change:") and payload.get("stage") == "review":
                change_key = str(data.get("_wizard_page") or "")
                if not change_key and str(data.get("_wizard_action", "")).startswith("change:"):
                    change_key = str(data.get("_wizard_action"))[7:]
                page = active_by_key.get(change_key)
                if page is None:
                    return _wizard_conflict()
                payload["stage"] = "page"
                payload["current_page"] = page.key
                payload["flow"] = "change"
                payload["asked_fields"] = sorted({key for item in active for key in item.field_keys})
                payload["change_trail"] = [page.key]
                payload["invalid_values"] = {}
                save_session(cur, payload)
            elif action == "back" and payload.get("stage") == "page":
                current_key = payload.get("current_page")
                page = active_by_key.get(current_key)
                current_index = next((i for i, item in enumerate(active) if item.key == current_key), None)
                if page is None or current_index is None:
                    return _wizard_conflict()
                if payload.get("flow") == "change":
                    # 変更から開いたページの「戻る」は、直前にいたページ（最初は見直すページ）へ戻す。
                    trail = [key for key in payload.get("change_trail", [current_key]) if key != current_key]
                    previous_key = trail[-1] if trail else None
                    if previous_key is not None and previous_key in active_by_key:
                        payload["current_page"] = previous_key
                        payload["change_trail"] = trail
                    else:
                        payload["stage"] = "review"
                        payload["current_page"] = None
                        payload["flow"] = "normal"
                        payload.pop("change_trail", None)
                elif current_index > 0:
                    payload["current_page"] = active[current_index - 1].key
                payload["invalid_values"] = {}
                save_session(cur, payload)
            elif action == "next" and payload.get("stage") == "page":
                current_key = payload.get("current_page")
                page = active_by_key.get(current_key)
                if page is None:
                    return _wizard_conflict()
                summary = store.get(summary_id) if summary_id is not None else None
                if summary_id is not None and summary is None:
                    return _wizard_conflict()
                use_saved_calculated = (
                    summary is not None
                    and (
                        external_record_id is None
                        or form.fetch_external_import is None
                        or bool(payload.get("external_state", {}).get("cancelled"))
                    )
                )
                bound = bind_input(
                    form, data, layout=layout, previous_values=payload["values"],
                    input_keys=set(page.input_keys), external_state=payload.get("external_state", {}),
                    restore_calculated=(
                        lambda values: _restore_calculated_fields(form, values, summary=summary)
                    ) if use_saved_calculated else None,
                    retain_invalid_for_display=True,
                )
                candidate_values = bound.values
                active_after = form_wizard.active_pages(
                    layout, candidate_values, external_state=payload.get("external_state", {}),
                )
                page_after = next(item for item in active_after if item.key == page.key)
                parse_errors = form_wizard.errors_for_active_pages(bound.errors, active_after)
                trusted_provenance = bound.trusted_provenance
                index = next(i for i, item in enumerate(active_after) if item.key == page.key)
                page_errors = form_wizard.errors_for_page(
                    parse_errors, page_after, tuple(active_after[index + 1:]),
                )
                payload["values"] = candidate_values
                payload["invalid_values"] = form_wizard.restrict_answers(
                    layout, bound.invalid_values, active_after,
                )
                if page_errors:
                    payload["modified"] = True
                    save_session(cur, payload)
                    render_errors = page_errors
                    invalid_values = payload["invalid_values"]
                else:
                    if summary is None:
                        provenance = _matching_provenance(
                            form, candidate_values, payload.get("provenance_state", {}),
                            recorded_on=candidate_values.get("written_on"),
                        )
                        baseline_values = payload.get("baseline_values", {})
                    else:
                        provenance = _saved_provenance(form, candidate_values, summary)
                        baseline_values = summary["field_values"]
                    provenance.update(trusted_provenance)
                    _preserve_unknown_checks(form, candidate_values, provenance, baseline_values)
                    payload["provenance"] = provenance
                    payload["origin"] = {key: item.get("origin", "") for key, item in provenance.items()}
                    payload["modified"] = (
                        candidate_values != payload.get("baseline_values", {})
                        or bool(payload.get("external_changes"))
                    )
                    payload["invalid_values"] = {}
                    if payload.get("flow") == "change":
                        next_page, asked = _next_new_page(
                            active_after, _asked_fields(payload, active), page.key,
                        )
                        payload["asked_fields"] = sorted(asked)
                        trail = [key for key in payload.get("change_trail", []) if key != page.key]
                        payload["change_trail"] = trail + [page.key]
                        if next_page is None:
                            payload["flow"] = "normal"
                            payload.pop("change_trail", None)
                    else:
                        current_index = next(i for i, item in enumerate(active_after) if item.key == page.key)
                        next_page = active_after[current_index + 1] if current_index + 1 < len(active_after) else None
                    payload["stage"] = "page" if next_page else "review"
                    payload["current_page"] = next_page.key if next_page else None
                    save_session(cur, payload)
            elif action == "confirm" and payload.get("stage") == "review":
                saved_values = dict(payload["values"])
                summary = store.get(summary_id) if summary_id is not None else None
                if summary_id is not None and summary is None:
                    return _wizard_conflict()
                page_field_keys = {key for page in form_wizard.pages(layout) for key in page.input_keys}
                values = {key: value for key, value in saved_values.items() if key not in page_field_keys}
                answers = form_wizard.form_data(layout, form_wizard.raw_values(layout, saved_values))
                trusted_provenance: dict[str, Any] = {}
                confirm_errors = FormErrors()
                first_error_page = None
                for original_page in form_wizard.pages(layout):
                    active_before = form_wizard.active_pages(
                        layout, values, external_state=payload.get("external_state", {}),
                    )
                    page = next((item for item in active_before if item.key == original_page.key), None)
                    if page is None:
                        continue
                    page_previous_values = dict(values)
                    page_previous_values.update({
                        key: saved_values[key]
                        for key in original_page.input_keys if key in saved_values
                    })
                    use_saved_calculated = (
                        summary is not None
                        and (
                            external_record_id is None
                            or form.fetch_external_import is None
                            or bool(payload.get("external_state", {}).get("cancelled"))
                        )
                    )
                    bound = bind_input(
                        form, answers, layout=layout, previous_values=page_previous_values,
                        input_keys=set(page.input_keys), external_state=payload.get("external_state", {}),
                        restore_calculated=(
                            lambda current_values: _restore_calculated_fields(
                                form, current_values, summary=summary,
                            )
                        ) if use_saved_calculated else None,
                        retain_invalid_for_display=True,
                    )
                    candidate_values = bound.values
                    active_after = form_wizard.active_pages(
                        layout, candidate_values, external_state=payload.get("external_state", {}),
                    )
                    page_errors = form_wizard.errors_for_active_pages(bound.errors, active_after)
                    trusted_provenance.update(bound.trusted_provenance)
                    page_index = next((
                        index for index, item in enumerate(active_after) if item.key == page.key
                    ), None)
                    if page_index is None:
                        return _wizard_conflict()
                    owner_index = next((
                        index for index, item in enumerate(active_after[:page_index + 1])
                        if set(page_errors.field_errors).intersection(item.field_keys)
                    ), None)
                    if owner_index is not None or page_errors.non_field_errors:
                        error_index = page_index if owner_index is None else owner_index
                        error_page = active_after[error_index]
                        current_values = dict(saved_values)
                        current_values.update(candidate_values)
                        current_active = form_wizard.active_pages(
                            layout, current_values, external_state=payload.get("external_state", {}),
                        )
                        payload["values"] = current_values
                        payload["stage"] = "page"
                        payload["current_page"] = error_page.key
                        payload["flow"] = "normal"
                        payload.pop("change_trail", None)
                        payload["invalid_values"] = form_wizard.restrict_answers(
                            layout,
                            bound.invalid_values if error_page.key == page.key and page_errors else {},
                            current_active,
                        )
                        save_session(cur, payload)
                        error_index = next(
                            index for index, item in enumerate(current_active) if item.key == error_page.key
                        )
                        render_errors = form_wizard.errors_for_page(
                            page_errors, error_page, tuple(current_active[error_index + 1:]),
                        )
                        first_error_page = error_page
                        confirm_errors = page_errors
                        break
                    values = candidate_values
                    confirm_errors = page_errors

                if first_error_page is None:
                    active = form_wizard.active_pages(
                        layout, values, external_state=payload.get("external_state", {}),
                    )
                    active_page_keys = {page.key for page in active}
                    values.update({
                        key: saved_values[key]
                        for page in form_wizard.pages(layout)
                        if page.key not in active_page_keys
                        for key in page.input_keys if key in saved_values
                    })
                    if confirm_errors:
                        payload["values"] = values
                        save_session(cur, payload)
                        render_errors = confirm_errors
                    else:
                        recheck_required = (
                            summary is not None
                            and external_record_id is not None
                            and form.fetch_external_import is not None
                            and not external_state.get("cancelled")
                        )
                        external_changed_again = False
                        latest_imp: importer.Imported | None = None
                        latest_refreshed = None
                        if recheck_required:
                            latest_imp = _read_external_import(form, ptid, external_record_id)
                            latest_refreshed = refresh_external_values(
                                form, summary, latest_imp, current_values=values,
                            )
                            external_changed_again = imedic_fields_differ(
                                form, payload["values"], latest_refreshed.values,
                            )
                        if external_changed_again and latest_imp is not None and latest_refreshed is not None:
                            payload["values"] = latest_refreshed.values
                            payload["baseline_values"] = latest_refreshed.values
                            payload["provenance"] = latest_refreshed.provenance
                            payload["origin"] = {
                                key: item.get("origin", "")
                                for key, item in latest_refreshed.provenance.items()
                            }
                            payload["snapshot"] = _snapshot(latest_imp)
                            payload["external_changes"] = [
                                asdict(change) for change in latest_refreshed.changes
                            ]
                            payload["stage"] = "review"
                            payload["current_page"] = None
                            payload["flow"] = "normal"
                            payload.pop("change_trail", None)
                            payload["invalid_values"] = {}
                            payload["modified"] = True
                            save_session(cur, payload)
                        else:
                            if summary is None:
                                provenance = _matching_provenance(
                                    form, values, payload.get("provenance_state", {}),
                                    recorded_on=values.get("written_on"),
                                )
                                snapshot = payload["snapshot"]
                            else:
                                provenance = _saved_provenance(form, values, summary)
                                snapshot = summary["imedic_snapshot"]
                                if latest_imp is not None and latest_refreshed is not None:
                                    values = latest_refreshed.values
                                    snapshot = _snapshot(latest_imp)
                                    for key, item in latest_refreshed.provenance.items():
                                        field_def = form.schema.all_fields.get(key)
                                        if field_def is not None and field_def.kind == "calculated":
                                            provenance[key] = item
                            provenance.update(trusted_provenance)
                            baseline_values = (
                                payload.get("baseline_values", {})
                                if summary is None else summary["field_values"]
                            )
                            _preserve_unknown_checks(form, values, provenance, baseline_values)
                            if demo:
                                demo_answers = [
                                    (field.label, _wizard_display_value(field, values.get(field.key)))
                                    for page in active
                                    for field in page.group.fields if field.key in page.field_keys
                                ]
                            else:
                                saved_id = _persist_form_record(
                                    form, ptid, values, snapshot, provenance,
                                    summary_id=summary_id, external_record_id=external_record_id, cursor=cur,
                                    expected_version=_parse_save_version(payload.get("version")),
                                )
                            wizard_store.delete(cur, wizard_id, browser_id)
                            was_saved = True
            else:
                return _wizard_conflict()
    except SaveConflict as conflict:
        # 保存は取り消され、入力はセッションに残ったまま見直す画面に戻る。
        return _render_wizard(
            request, form, wizard_id, payload, save_conflict=True, conflict_record_id=conflict.existing_id,
        )
    except LookupError:
        return _wizard_conflict()

    if was_saved and demo_answers is not None:
        template = "wizard_demo_complete_fragment.html" if calendar_dialog else "wizard_demo_complete.html"
        return templates.TemplateResponse(request, template, {"form": form, "answers": demo_answers})
    if was_saved and saved_id is not None:
        return _saved_record_response(
            request, form, ptid, saved_id,
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
            external_cancelled=bool(external_state.get("cancelled")),
        )
    if render_errors is not None or payload.get("invalid_values"):
        response = _render_wizard(
            request, form, wizard_id, payload, render_errors,
            invalid_values=invalid_values or payload.get("invalid_values"),
        )
        response = HTMLResponse(response.body, status_code=422, headers=dict(response.headers))
    else:
        next_url = str(request.url.include_query_params(wizard_id=wizard_id))
        if calendar_dialog:
            response = JSONResponse({"next_url": next_url})
        else:
            response = RedirectResponse(next_url, status_code=303)
    if session_written:
        _set_wizard_browser_cookie(response, browser_id)
    return response


async def _create_form_record(
    request: Request,
    form: FormDefinition,
    ptid: int | None,
    *,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
    floor_day: tuple[str, tuple[str, ...], dt.date] | None = None,
):
    """共通の新規作成経路。外部予定は識別子と取得元だけを追加する。

    floor_day（フロア・そのフロアの病棟名・日付）を渡すと、利用者に結びつかないフロアと日付の帳票になる（ptid は None）。
    """
    data = await request.form()
    if form.wizard:
        return _wizard_post(
            request, form, ptid, None, data,
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
        )
    resolved_form = _resolved_input_layout(form)
    frame = _floor_day_frame_for(floor_day[0], floor_day[2]) if floor_day else None
    identity = {"floor": floor_day[0], "log_date": floor_day[2].isoformat()} if floor_day else None
    try:
        if floor_day:
            imp = form.fetch_floor_day_import(*floor_day)
        else:
            imp = (
                _fetch_for_form(form, ptid, external_record_id=external_record_id)
                if external_record_id is not None else _fetch_for_form(form, ptid)
            )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except psycopg2.Error:
        return PlainTextResponse(
            ("i-MEDIC から在所の人数を取得できませんでした。" if floor_day else "i-MEDIC から予定の情報を取得できませんでした。")
            + "入力内容は保持されています。接続を確認して、もう一度保存してください。",
            status_code=503,
        )

    external_state = (
        _external_record_state(form, ptid, external_record_id, imported=imp)
        if external_record_id is not None else {}
    )
    bound = bind_input(
        form, data, layout=resolved_form,
        previous_values=identity, excluded_keys=set(identity) if identity else None,
        external_state=external_state,
        restore_calculated=lambda values: {
            **_restore_calculated_fields(form, values, imp=imp),
            # 表示専用の写す値は、送信値ではなく保存の時点の最新の保存済み記録から読み直す。
            # 職員が選んで写す値は、送信値（職員が直した値）のまま保存する。
            **({} if floor_day else saved_form_copy.restore_copied_values_on_save(
                form, ptid, values, FORM_DEFINITIONS, data.get(saved_form_copy.CHOICE_INPUT_NAME),
            )),
        },
        retain_invalid_for_display=True,
    )
    values, errors = bound.values, bound.errors
    submitted_state = _decode_provenance_state(data.get("_provenance_state"))
    trusted_provenance = bound.trusted_provenance
    provenance = _matching_provenance(
        form, values, submitted_state, errors=errors, recorded_on=values.get("written_on"),
    )
    provenance.update(trusted_provenance)
    baseline_values = {
        key: entry.get("value")
        for key, entry in submitted_state.items() if isinstance(entry, dict)
    }
    _preserve_unknown_checks(form, values, provenance, baseline_values)
    origin = {key: item.get("origin", "") for key, item in provenance.items()}
    def render_input(errors_: FormErrors, **conflict: Any) -> HTMLResponse:
        """入力を残したまま入力画面を返す。入力の誤りも保存の競合も、ここを通る。"""
        if floor_day:
            return _render_form(
                request, form, None, values, errors_, imp=imp, origin=origin, provenance=provenance,
                provenance_baseline=baseline_values, display_values=bound.invalid_values, floor_day=frame,
                **conflict,
            )
        return _render_form(
            request, form, ptid, values, errors_, imp=imp, origin=origin,
            provenance=provenance, extra_refs=_prefill_writer(request, {}, {}, form=form),
            provenance_baseline=baseline_values,
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
            external_state=external_state,
            display_values=bound.invalid_values,
            saved_record_choice=saved_form_copy.saved_record_choice_view(
                form, ptid, FORM_DEFINITIONS, today=dt.date.today(),
                selected=str(data.get(saved_form_copy.CHOICE_INPUT_NAME) or ""),
            ),
            **conflict,
        )

    if errors:
        return render_input(errors)
    try:
        if floor_day:
            summary_id = store.create_floor_day(form.key, floor_day[0], floor_day[2], values, _snapshot(imp), provenance)
        else:
            summary_id = _persist_form_record(
                form, ptid, values, _snapshot(imp), provenance,
                external_record_id=external_record_id,
            )
    except SaveConflict as conflict:
        # 先に保存された記録（同じ予定・同じフロアと日付）を開く案内を、入力を残した画面に出す。
        return render_input(FormErrors(), save_conflict=True, conflict_record_id=conflict.existing_id)
    if floor_day:
        return RedirectResponse(daily_log_url(summary_id) + "#saved", status_code=303)
    return _saved_record_response(
        request, form, ptid, summary_id,
        external_calendar_key=external_calendar_key, external_record_id=external_record_id,
    )


def _edit_form_record(
    request: Request,
    form: FormDefinition,
    ptid: int,
    summary_id: int,
    *,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
    external_state: dict[str, Any] | None = None,
):
    s = _owned(form, ptid, summary_id)
    if external_record_id is not None and (
        not s or s.get("external_record_ptid") != ptid or s.get("external_record_id") != external_record_id
    ):
        raise HTTPException(404, "帳票が見つかりません。")
    if not s:
        return _to_resident(ptid)
    values = dict(s["field_values"])
    if form.wizard and request.query_params.get("wizard_id"):
        target = _wizard_target(form.key, ptid, summary_id, external_calendar_key, external_record_id)
        session = _wizard_session(request, form, target)
        return _render_wizard(request, form, *session) if session else _wizard_conflict()
    imp: importer.Imported | None = None
    external_changes: tuple[ExternalChange, ...] = ()
    if (
        external_record_id is not None
        and form.fetch_external_import is not None
        and not (external_state or {}).get("cancelled")
    ):
        imp = _read_external_import(form, ptid, external_record_id)
        refreshed = refresh_external_values(form, s, imp)
        values = refreshed.values
        provenance = refreshed.provenance
        external_changes = refreshed.changes
    else:
        provenance = dict(s.get("field_provenance") or {})
        provenance.update(_restore_calculated_fields(form, values, summary=s))
    origin = {key: item.get("origin", "") for key, item in provenance.items()}
    if form.wizard:
        return _start_wizard(
            request, form, ptid, values, summary=s, imp=imp, origin=origin, provenance=provenance,
            external_calendar_key=external_calendar_key, external_record_id=external_record_id,
            external_state=external_state, external_changes=external_changes,
        )
    return _render_form(
        request, form, ptid, values, FormErrors(), imp=imp, summary=s, origin=origin,
        provenance=provenance, external_calendar_key=external_calendar_key,
        external_record_id=external_record_id,
        external_state=external_state,
        external_changes=external_changes,
    )


async def _update_form_record(
    request: Request,
    form: FormDefinition,
    ptid: int | None,
    summary_id: int,
    *,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
    floor_day: bool = False,
):
    """保存済みの帳票の修正。floor_day が真のときは、利用者に結びつかないフロアと日付の帳票（ptid は None）。"""
    s = _owned_floor_day(form, summary_id) if floor_day else _owned(form, ptid, summary_id)
    if external_record_id is not None and (
        not s or s.get("external_record_ptid") != ptid or s.get("external_record_id") != external_record_id
    ):
        raise HTTPException(404, "帳票が見つかりません。")
    if not s:
        return RedirectResponse("/daily_log/", status_code=303) if floor_day else _to_resident(ptid)
    frame = _floor_day_frame(s) if floor_day else None

    data = await request.form()
    if form.wizard:
        return _wizard_post(
            request, form, ptid, summary_id, data,
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
        )
    resolved_form = _resolved_input_layout(form)
    previous_values = dict(s["field_values"])
    external_state = (
        _read_external_record_state(form, ptid, external_record_id)
        if external_record_id is not None else {}
    )
    bound = bind_input(
        form, data, layout=resolved_form, previous_values=previous_values,
        external_state=external_state,
        restore_calculated=lambda values: _restore_calculated_fields(form, values, summary=s),
        retain_invalid_for_display=True,
    )
    values, errors = bound.values, bound.errors
    trusted_provenance = bound.trusted_provenance
    provenance = _saved_provenance(form, values, s, errors)
    provenance.update(trusted_provenance)
    _preserve_unknown_checks(form, values, provenance, s["field_values"])
    origin = {key: item.get("origin", "") for key, item in provenance.items()}
    expected_version = _parse_save_version(data.get("_save_version"))
    save_conflict = expected_version is None
    snapshot_to_save = s["imedic_snapshot"]
    if (
        not errors
        and not save_conflict
        and external_record_id is not None
        and form.fetch_external_import is not None
        and not external_state.get("cancelled")
    ):
        latest_imp = _read_external_import(form, ptid, external_record_id)
        latest_refreshed = refresh_external_values(form, s, latest_imp, current_values=values)
        values = latest_refreshed.values
        snapshot_to_save = _snapshot(latest_imp)
        for key, item in latest_refreshed.provenance.items():
            field_def = form.schema.all_fields.get(key)
            if field_def is not None and field_def.kind == "calculated":
                provenance[key] = item
    if not errors and not save_conflict:
        try:
            # 基本情報・病名・表示専用項目は作成時点の控えを保つ。
            _persist_form_record(
                form, ptid, values, snapshot_to_save, provenance, summary_id=summary_id,
                expected_version=expected_version,
            )
        except SaveConflict:
            save_conflict = True

    if errors or save_conflict:
        return _render_form(
            request, form, ptid, values, errors, summary=s, origin=origin,
            provenance=provenance, provenance_baseline=s["field_values"],
            external_calendar_key=external_calendar_key, external_record_id=external_record_id,
            external_state=external_state, display_values=bound.invalid_values,
            submitted_version=str(expected_version) if expected_version is not None else "",
            save_conflict=save_conflict, floor_day=frame,
        )
    if floor_day:
        return RedirectResponse(daily_log_url(summary_id) + "#saved", status_code=303)
    return _saved_record_response(
        request, form, ptid, summary_id,
        external_calendar_key=external_calendar_key, external_record_id=external_record_id,
        external_cancelled=bool(external_state.get("cancelled")),
    )


@app.api_route(
    "/calendars/{calendar_key}/records/{ptid}/{record_id}",
    methods=["GET", "POST"],
    response_class=HTMLResponse,
)
async def calendar_external_record(request: Request, calendar_key: str, ptid: int, record_id: str):
    if request.query_params.get("calendar_dialog") != "1":
        raise HTTPException(404, "外部予定の帳票はカレンダーから開いてください。")
    event_type = request.query_params.get("event_type")
    _, form = _external_calendar_form(calendar_key, event_type=event_type)
    existing = store.by_external_key(form.key, ptid, record_id)
    if request.method == "GET":
        # 作成のウィザードの途中なら、先に保存された記録があっても、そのウィザードを続ける。
        # 保存するときに SaveConflict で止まり、入力を残した画面を返す（記録を開き直すと入力が消える）。
        creating_wizard = bool(
            form.wizard and request.query_params.get("wizard_id")
            and _wizard_session(request, form, _wizard_target(form.key, ptid, None, calendar_key, record_id))
        )
        if existing and not creating_wizard:
            external_state = _read_external_record_state(form, ptid, record_id)
            return _edit_form_record(
                request, form, ptid, existing["id"], external_calendar_key=calendar_key,
                external_record_id=record_id, external_state=external_state,
            )
        return _new_summary(
            request, form, ptid, None, True,
            external_calendar_key=calendar_key, external_record_id=record_id,
        )

    data = await request.form()
    summary_id_text = str(data.get("_external_summary_id") or "").strip()
    if summary_id_text:
        try:
            summary_id = int(summary_id_text)
        except ValueError as error:
            raise HTTPException(404, "帳票が見つかりません。") from error
        return await _update_form_record(
            request, form, ptid, summary_id, external_calendar_key=calendar_key,
            external_record_id=record_id,
        )
    return await _create_form_record(
        request, form, ptid, external_calendar_key=calendar_key,
        external_record_id=record_id,
    )


def _register_form_routes(slug: str, form_key: str) -> None:
    f = FORM_DEFINITIONS[form_key]

    def pick(request: Request):
        """ダッシュボードのポップアップに入れる利用者選択（HTML 断片）。選ぶと、その利用者のこの帳票の一覧へ移る。"""
        try:
            written = {ptid: _ymd(day) for ptid, day in store.last_written(form_key).items()}
            picker = render_resident_choice(
                request, resident_picker.by_floor,
                extra_columns=(resident_picker.ExtraColumn("前回の記載日", written),),
                href=lambda person: f"/residents/{person['ptid']}/{slug}",
            )
        except psycopg2.Error:
            logger.exception("利用者選択（%s）の利用者の一覧を読み込めませんでした。", slug)
            return PlainTextResponse(_PICKER_UNREADABLE, status_code=503)
        return templates.TemplateResponse(request, "resident_picker_fragment.html", {
            "form": f, "picker": picker,
        })

    def records(request: Request, ptid: int):
        """その利用者のこの帳票の一覧。新規作成と、保存済みの記録（表示・印刷／修正／これを元に新規作成）への入口。"""
        try:
            basic = importer.fetch_basic(ptid)
        except LookupError as e:
            raise HTTPException(404, str(e))
        summaries = [row for row in store.list_for_resident(ptid) if row["form_type"] == form_key]
        return templates.TemplateResponse(request, "form_records.html", {
            "ptid": ptid, "basic": basic, "form": f, "summaries": summaries,
            "summary_forms": {form_key: f},
        })

    def new(request: Request, ptid: int, base: int | None = None, blank: bool = False):
        return _new_summary(request, f, ptid, base, blank)

    async def create(request: Request, ptid: int):
        if f.created_from_calendar and request.query_params.get("calendar_dialog") != "1":
            raise HTTPException(404, "この帳票はカレンダーから登録してください。")
        return await _create_form_record(request, f, ptid)

    def edit(request: Request, ptid: int, summary_id: int):
        return _edit_form_record(request, f, ptid, summary_id)

    async def update(request: Request, ptid: int, summary_id: int):
        return await _update_form_record(request, f, ptid, summary_id)

    def show(request: Request, ptid: int, summary_id: int):
        f = _form(form_key)
        s = _owned(f, ptid, summary_id)
        if not s:
            return _to_resident(ptid)
        external_record_id = s.get("external_record_id")
        external_state: dict[str, Any] = {}
        if external_record_id is not None and f.fetch_external_state is not None:
            external_state = _read_external_record_state(f, ptid, external_record_id)
            if external_state.get("cancelled"):
                raise HTTPException(409, "削除済みの入所・SS の予定は印刷できません。")
        if (
            external_record_id is not None
            and f.fetch_external_import is not None
            and not external_state.get("cancelled")
        ):
            imp = _read_external_import(f, ptid, external_record_id)
            if refresh_external_values(f, s, imp).changes:
                raise HTTPException(
                    409,
                    "i-MEDIC の予定が変更されています。内容を確認して保存し直してから印刷してください。",
                )
        snap = s["imedic_snapshot"]
        basic = dict(snap.get("basic", {}))
        if f.current_basic_fields:
            try:
                current = importer.fetch_basic(int(s["ptid"]))
                for field in f.current_basic_fields:
                    basic[field] = current[field]
            except (psycopg2.Error, LookupError):
                # i-MEDIC障害時も保存済みのスナップショットから帳票を表示・印刷できるようにする。
                pass
        values = f.prepare_values(s["field_values"])
        return _render_print(request, f, s, values, basic, snap.get("diseases", []),
                             s.get("field_provenance") or {})

    def external_record_of(ptid: int, summary_id: int) -> tuple[dict[str, Any] | None, str | None]:
        """i-MEDIC の予定に結びついた保存済みの記録と、その予定の ID。記録が無ければ (None, None)。"""
        f = _form(form_key)
        s = _owned(f, ptid, summary_id)
        if not s:
            return None, None
        record_id = s.get("external_record_id")
        if record_id is None:
            raise HTTPException(404, "帳票が見つかりません。")
        return s, str(record_id)

    # 予定に結びついた記録の全画面の修正。予定の ID（external_record_id）を渡すので、記録と予定の一致の検査、
    # i-MEDIC の予定の状態（取消など）の読み込み、連絡文・検証はカレンダーのポップアップと同じになる。
    # カレンダーの印（external_calendar_key）は渡さない。画面の作りはポップアップと同じで、「閉じる」だけが無い。
    def edit_external(request: Request, ptid: int, summary_id: int):
        f = _form(form_key)
        s, record_id = external_record_of(ptid, summary_id)
        if s is None:
            return _to_resident(ptid)
        external_state = _read_external_record_state(f, ptid, record_id)
        return _edit_form_record(
            request, f, ptid, summary_id, external_record_id=record_id, external_state=external_state,
        )

    async def update_external(request: Request, ptid: int, summary_id: int):
        f = _form(form_key)
        s, record_id = external_record_of(ptid, summary_id)
        if s is None:
            return _to_resident(ptid)
        return await _update_form_record(request, f, ptid, summary_id, external_record_id=record_id)

    app.add_api_route(f"/residents/{{ptid}}/{slug}", records, methods=["GET"], response_class=HTMLResponse,
                      name=f"{slug}_records")
    if f.fetch_external_import is not None:
        # 新しく作るのはカレンダーからだけ。保存済みの記録の修正と印刷は全画面でもできる。
        app.add_api_route(f"/{slug}/{{ptid}}/{{summary_id}}", edit_external, methods=["GET"],
                          response_class=HTMLResponse, name=f"{slug}_edit")
        app.add_api_route(f"/{slug}/{{ptid}}/{{summary_id}}", update_external, methods=["POST"], name=f"{slug}_update")
        if f.printable:
            app.add_api_route(
                f"/{slug}/{{ptid}}/{{summary_id}}/print", show, methods=["GET"],
                response_class=HTMLResponse, name=f"{slug}_print",
            )
        return

    if not f.created_from_calendar:
        # /{slug}/{ptid} より先に登録する（後にすると "pick" が利用者IDとして扱われ 422 になる）。
        app.add_api_route(f"/{slug}/pick", pick, methods=["GET"], response_class=HTMLResponse, name=f"{slug}_pick")
        app.add_api_route(f"/{slug}/{{ptid}}", new, methods=["GET"], response_class=HTMLResponse, name=f"{slug}_new")
    app.add_api_route(f"/{slug}/{{ptid}}", create, methods=["POST"], name=f"{slug}_create")
    app.add_api_route(f"/{slug}/{{ptid}}/{{summary_id}}", edit, methods=["GET"], response_class=HTMLResponse, name=f"{slug}_edit")
    app.add_api_route(f"/{slug}/{{ptid}}/{{summary_id}}", update, methods=["POST"], name=f"{slug}_update")
    if f.printable:
        app.add_api_route(f"/{slug}/{{ptid}}/{{summary_id}}/print", show, methods=["GET"], response_class=HTMLResponse, name=f"{slug}_print")


for _slug, _form_key in FORM_SLUGS.items():
    _register_form_routes(_slug, _form_key)


# ---------------------------------------------------------------------------
# 施設業務日誌（フロアと日付ごとの帳票）。保存・履歴・同時保存の検査・印刷は利用者の帳票と同じ仕組みで、
# 入口・一覧・画面の枠（パンくず・戻る先）だけが別（docs/adr/0022）。
# ---------------------------------------------------------------------------
_DAILY_LOG_KEY = "daily_log"
templates.env.globals["daily_log_url"] = daily_log_url


def _daily_log_form() -> FormDefinition:
    return _form(_DAILY_LOG_KEY)


def _daily_log_target(floor: str | None, date_text: str | None) -> tuple[str, tuple[str, ...], dt.date]:
    """画面のURLのフロアと日付を検査する。設定に無いフロア・日付でなければ 404。"""
    floors = config.daily_log_floors()
    if not floor or floor not in floors:
        raise HTTPException(404, "フロアと日付を選び直してください。")
    try:
        day = dt.date.fromisoformat(date_text or "")
    except ValueError:
        raise HTTPException(404, "フロアと日付を選び直してください。") from None
    return floor, floors[floor], day


@app.get("/daily_log/", response_class=HTMLResponse)
def daily_log_records(request: Request, month: str | None = None):
    form = _daily_log_form()
    try:
        month_start = parse_month(month or today_month())
    except ValueError:
        raise HTTPException(400, "年月の形式が正しくありません。") from None
    floors = config.daily_log_floors()
    records = store.list_floor_day(form.key, month_start, next_month_start(month_start))
    counts = Counter(row["subject_floor"] for row in records)
    options = [{"value": "", "label": "すべて", "count": len(records)}] + [
        {"value": name, "label": name, "count": counts.get(name, 0)} for name in floors
    ]
    # 設定から外れたフロアの記録も、一覧には出して開けるようにする。
    options += [{"value": name, "label": name, "count": count} for name, count in counts.items() if name not in floors]
    # 最初に選ぶフロア: URL の floor → 覚えたフロア（その病棟を含むフロア）→ 職員の初期表示フロア。
    # 職員の初期表示フロアは、その月に記録があるか、月が空のときだけ使う（従来どおり）。
    operator_floor = _operator_ward_match(request, list(floors)) or ""
    fallback = operator_floor if operator_floor in counts or not records else ""
    choices = {option["value"]: floors.get(option["value"], ()) for option in options}
    default_floor = floor_choice.initial_floor(request, request.query_params.get("floor"), choices, fallback)
    return templates.TemplateResponse(request, "daily_log_records.html", {
        "form": form, "records": records, "floors": list(floors), "floor_options": options,
        "floor_wards": {name: list(wards) for name, wards in floors.items()},
        "default_floor": default_floor,
        "today": japan_today(),
        **month_navigation(month_start.year, month_start.month),
    })


@app.get("/daily_log/open")
def daily_log_open(floor: str | None = None, date: str | None = None):
    """そのフロア・日付の日誌の有無と行き先を返す（JSON）。一覧のポップアップが、移る前に確かめるために使う。"""
    floor, _, day = _daily_log_target(floor, date)
    record = store.by_floor_day(_DAILY_LOG_KEY, floor, day)
    if record:
        return JSONResponse({"exists": True, "url": daily_log_url(record["id"])})
    query = urlencode({"floor": floor, "date": day.isoformat()})
    return JSONResponse({"exists": False, "url": f"/daily_log/new?{query}"})


def _fetch_daily_log_import(form: FormDefinition, floor: str, wards: tuple[str, ...], day: dt.date):
    """新規作成の取り込み。i-MEDIC の人数と、看護処置等の初期値（看護処置状況から数える）を読む。"""
    try:
        defaults = form.fetch_floor_day_defaults(wards, day) if form.fetch_floor_day_defaults else {}
        return (form.fetch_floor_day_import(floor, wards, day), defaults), None
    except psycopg2.Error:
        return None, PlainTextResponse(
            "i-MEDIC から在所の人数を取得できませんでした。接続を確認して、もう一度開いてください。",
            status_code=503,
        )


@app.get("/daily_log/new", response_class=HTMLResponse)
def daily_log_new(request: Request, floor: str | None = None, date: str | None = None):
    form = _daily_log_form()
    floor, wards, day = _daily_log_target(floor, date)
    record = store.by_floor_day(form.key, floor, day)
    if record:
        return RedirectResponse(daily_log_url(record["id"]), status_code=303)
    imported, failure = _fetch_daily_log_import(form, floor, wards, day)
    if failure:
        return failure
    imp, defaults = imported
    values, origin, offers, provenance = population.initial_values(form, imp, None)
    values.update(defaults)
    values.update({"floor": floor, "log_date": day.isoformat()})
    return _render_form(
        request, form, None, values, FormErrors(), imp=imp, origin=origin, offers=offers,
        provenance=provenance, floor_day=_floor_day_frame_for(floor, day),
    )


@app.post("/daily_log/new")
async def daily_log_create(request: Request, floor: str | None = None, date: str | None = None):
    return await _create_form_record(
        request, _daily_log_form(), None, floor_day=_daily_log_target(floor, date),
    )


def _daily_log_ward_values(floor: str):
    """日誌のフロアから始める病棟の選び方。覚えた病棟がそのフロアのものならそれ、違えばフロアの先頭の病棟。

    設定に無いフロアは、同じ名前の病棟があればそれを、無ければ「すべて」を選ぶ。
    """
    def floor_values(request: Request, people: list[dict[str, Any]]):
        wards, _ = _picker_values(request, people, use_operator=False)
        names = [ward["name"] for ward in wards]
        own = [name for name in config.daily_log_floors().get(floor, (floor,)) if name in names]
        saved = floor_choice.remembered(request)
        return wards, saved if saved in own else own[0] if own else ""

    return floor_values


@app.get("/daily_log/residents", response_class=HTMLResponse)
def daily_log_residents(request: Request, floor: str = ""):
    """日誌の行に入れる利用者を選ぶ一覧（ポップアップに読み込む断片）。"""
    try:
        html = resident_picker.render(
            request, resident_picker.by_floor, templates=templates, floor_values=_daily_log_ward_values(floor),
        )
    except psycopg2.Error:
        return PlainTextResponse(_PICKER_UNREADABLE, status_code=503)
    return HTMLResponse(html)


@app.get("/daily_log/residents/{ptid}")
def daily_log_resident(ptid: int):
    """選んだ人の氏名と居室（JSON）。在所中でなければ居室は空。前の居室が残ると別の人の居室になるため。"""
    try:
        people = importer.fetch_resident_directory()
    except psycopg2.Error:
        return PlainTextResponse(_PICKER_UNREADABLE, status_code=503)
    person = next((item for item in people if item["ptid"] == ptid), None)
    if person is None:
        raise HTTPException(404, "利用者が見つかりません。")
    room = str(person["room"] or "") if person["in_residence"] else ""
    return JSONResponse({"name": person["name"] or "", "room": room})


@app.get("/daily_log/{summary_id}", response_class=HTMLResponse)
def daily_log_edit(request: Request, summary_id: int):
    form = _daily_log_form()
    s = _owned_floor_day(form, summary_id)
    if not s:
        return RedirectResponse("/daily_log/", status_code=303)
    values = dict(s["field_values"])
    provenance = dict(s.get("field_provenance") or {})
    provenance.update(_restore_calculated_fields(form, values, summary=s))
    origin = {key: item.get("origin", "") for key, item in provenance.items()}
    return _render_form(
        request, form, None, values, FormErrors(), summary=s, origin=origin, provenance=provenance,
        floor_day=_floor_day_frame(s),
    )


@app.post("/daily_log/{summary_id}")
async def daily_log_update(request: Request, summary_id: int):
    return await _update_form_record(request, _daily_log_form(), None, summary_id, floor_day=True)


@app.get("/daily_log/{summary_id}/print", response_class=HTMLResponse)
def daily_log_print(request: Request, summary_id: int):
    form = _daily_log_form()
    s = _owned_floor_day(form, summary_id)
    if not s:
        return RedirectResponse("/daily_log/", status_code=303)
    snap = s["imedic_snapshot"]
    return _render_print(
        request, form, s, form.prepare_values(s["field_values"]), dict(snap.get("basic", {})),
        snap.get("diseases", []), s.get("field_provenance") or {}, floor_day=_floor_day_frame(s),
    )


def _validate_wizard_demo(values: dict[str, Any]) -> FormErrors:
    errors = FormErrors()
    if values.get("start_date") and values.get("end_date"):
        if str(values["end_date"]) < str(values["start_date"]):
            errors.add_error("end_date", "終了日は開始日以降の日付にしてください。")
    return errors


_WIZARD_DEMO_FORM = FormDefinition(
    schema=FormSchema(
        key="wizard_demo",
        title="入力ウィザードの見本",
        revised="2026年12月",
        fields=(
            FieldDefinition("transport", "送迎方法", "choice", ("公用車", "家族送迎")),
            FieldDefinition("pickup_point", "迎え先", maxlen=40),
            FieldDefinition("family_contact", "家族への連絡", maxlen=40),
            FieldDefinition("start_date", "開始日", "date"),
            FieldDefinition("end_date", "終了日", "date"),
            FieldDefinition("notes", "連絡事項", maxlen=30),
        ),
    ),
    slug="wizard_demo",
    printable=False,
    show_in_dashboard=False,
    show_in_resident=False,
    show_resident_basic=False,
    input_sections=(
        Section("入力", (
            Group("送迎方法", (Control("transport"),), key="transport"),
            Group("迎え", (Control("pickup_point"),),
                  visible_when=ValueCondition((("transport", ("公用車",)),)), key="pickup"),
            Group("家族への連絡", (Control("family_contact"),),
                  visible_when=ValueCondition((("transport", ("家族送迎",)),)), key="family"),
            Group("開始日", (Control("start_date"),), key="start-date"),
            Group("終了日", (Control("end_date"),), key="end-date"),
            Group("連絡事項", (Control("notes"),), key="notes"),
        )),
    ),
    wizard=True,
    hooks=FormHooks(validate_input=_validate_wizard_demo),
)


@app.api_route("/styleguide/wizard", methods=["GET", "POST"], response_class=HTMLResponse)
async def wizard_demo(request: Request):
    form = _WIZARD_DEMO_FORM
    target = _wizard_target(form.key, 0, None, None, None, True)
    if request.method == "GET":
        if request.query_params.get("wizard_id"):
            session = _wizard_session(request, form, target)
            return _render_wizard(request, form, *session) if session else _wizard_conflict()
        if request.query_params.get("calendar_dialog") != "1":
            raise HTTPException(404, "この見本はダイアログから開いてください。")
        from_saved = request.query_params.get("source") == "saved"
        values = ({
            "transport": "公用車",
            "pickup_point": "玄関前",
            "start_date": "2026-12-10",
            "end_date": "2026-12-12",
            "notes": "前回の連絡事項",
        } if from_saved else {})
        return _start_wizard(
            request, form, 0, values, demo=True, start_at_review=from_saved,
        )
    data = await request.form()
    return _wizard_post(request, form, 0, None, data, demo=True)


@app.get("/styleguide/dialog-fragment", response_class=HTMLResponse)
def dialog_demo_fragment(request: Request):
    return templates.TemplateResponse(request, "styleguide/dialog_fragment.html", {})


templates.env.globals["display"] = display
templates.env.globals["all_day_time_slots"] = ALL_DAY_TIME_SLOTS
templates.env.globals["facility_name"] = config.facility_name
templates.env.globals["facility_tel"] = config.facility_tel
templates.env.globals["facility_fax"] = config.facility_fax


# ---------------------------------------------------------------------------
# 画面の共通定義
#   見た目の規約は docs/ui-guidelines.md、部品の見本は /styleguide。
# ---------------------------------------------------------------------------
APP_NAME = "esona"
templates.env.globals["app_name"] = APP_NAME
templates.env.globals["environment_label"] = config.environment_label
templates.env.globals["backup_warning"] = backup.screen_warning


def static(path: str) -> str:
    """静的ファイル（CSS・JS）のURL。ファイルの更新時刻を付ける。

    ブラウザは、同じURLのCSSやJSを手元の写しで済ませることがある。URLに更新時刻を付けておくと、
    ファイルを変えたときはURLも変わるので、必ず新しい内容が読まれる。
    テンプレートでは "/static/..." と直接書かず、{{ static('css/base.css') }} と書くこと
    （直接書くと描画済み HTML の規約検査が失敗する）。
    """
    file = BASE / "static" / path
    return f"/static/{path}?v={int(file.stat().st_mtime)}"


templates.env.globals["static"] = static


def _design_tokens() -> dict[str, Any]:
    """static/css/tokens.css を読み、見本ページに並べる定義の一覧を作る。

    定義ファイルそのものから作るので、見本と実際の定義がずれない。
    """
    import re

    text = (BASE / "static" / "css" / "tokens.css").read_text(encoding="utf-8")
    colors: list[tuple[str, list[tuple[str, str]]]] = []
    fonts: list[tuple[str, str]] = []
    spaces: list[str] = []
    group = ""
    for line in text.splitlines():
        heading = re.match(r"\s*/\* --- (.+?) --- \*/", line)
        if heading:
            group = heading.group(1)
            continue
        m = re.match(r"\s*(--[a-z0-9-]+):\s*([^;]+);\s*(?:/\*\s*(.*?)\s*\*/)?", line)
        if not m:
            continue
        name, value, note = m.group(1), m.group(2).strip(), m.group(3) or ""
        if name.startswith(("--color-", "--source-", "--print-")):
            if not colors or colors[-1][0] != group:
                colors.append((group, []))
            colors[-1][1].append((name, note or value))
        elif name.startswith("--font-") and name != "--font-family":
            fonts.append((name, f"{value} {note}".strip()))
        elif name.startswith("--space-"):
            spaces.append(name)
    return {"colors": colors, "fonts": fonts, "spaces": spaces}


@dataclass(frozen=True)
class StyleguidePage:
    key: str
    title: str
    group: str
    template: str
    css_files: tuple[str, ...] = ("css/pages/styleguide.css",)


_SG_BASE_CSS = ("css/pages/styleguide.css",)
_SG_FORM_CSS = ("css/pages/summary-form.css", "css/pages/styleguide.css")
_SG_WIZARD_CSS = ("css/pages/summary-form.css", "css/pages/calendar.css", "css/pages/styleguide.css")
_SG_PRINT_CSS = ("css/pages/print.css", "css/pages/styleguide.css")

STYLEGUIDE_PAGES: tuple[StyleguidePage, ...] = (
    StyleguidePage("tokens-color", "色（tokens）", "基本・トークン", "styleguide/tokens-color.html", _SG_BASE_CSS),
    StyleguidePage("tokens-scale", "文字サイズ・余白（tokens）", "基本・トークン", "styleguide/tokens-scale.html", _SG_BASE_CSS),
    StyleguidePage("crumbs", "crumbs（パンくず）", "共通部品", "styleguide/crumbs.html", _SG_BASE_CSS),
    StyleguidePage("icon", "icon（アイコン）", "共通部品", "styleguide/icon.html", _SG_BASE_CSS),
    StyleguidePage("page-title", "page_title（ページの見出し）", "共通部品", "styleguide/page-title.html", _SG_BASE_CSS),
    StyleguidePage("tabs", "tabs（ページを切り替えるリンクの一覧）", "共通部品", "styleguide/tabs.html", _SG_BASE_CSS),
    StyleguidePage("button", "button・toolbar（ボタンと、ボタンを並べる帯）", "共通部品", "styleguide/button.html", _SG_BASE_CSS),
    StyleguidePage("notice", "notice（お知らせ）", "共通部品", "styleguide/notice.html", _SG_BASE_CSS),
    StyleguidePage("message", "message（入力のエラー・警告の1件）", "共通部品", "styleguide/message.html", _SG_BASE_CSS),
    StyleguidePage("error-summary", "error_summary（保存できなかったときの画面上部のまとめ）", "共通部品", "styleguide/error-summary.html", _SG_BASE_CSS),
    StyleguidePage("toast", "Toast（操作への警告・知らせをトーストで出す）", "共通部品", "styleguide/toast.html", _SG_BASE_CSS),
    StyleguidePage("dialog", "ポップアップ", "共通部品", "styleguide/dialog.html", _SG_BASE_CSS),
    StyleguidePage("badge", "badge（状態の札）", "共通部品", "styleguide/badge.html", _SG_BASE_CSS),
    StyleguidePage("stat", "stat（数値タイル。ダッシュボード用）", "共通部品", "styleguide/stat.html", _SG_BASE_CSS),
    StyleguidePage("panel", "panel（枠つきのまとまり）", "共通部品", "styleguide/panel.html", _SG_BASE_CSS),
    StyleguidePage("data-table", "data-table（一覧表）・switcher（切り替え）", "共通部品", "styleguide/data-table.html", _SG_BASE_CSS),
    StyleguidePage("incremental-input", "incremental_input（打ちながら絞り込む欄）", "共通部品", "styleguide/incremental-input.html", _SG_BASE_CSS),
    StyleguidePage("resident-picker", "resident_picker（利用者選択）", "共通部品", "styleguide/resident-picker.html", _SG_BASE_CSS),
    StyleguidePage("summary-table", "summary_table（保存済みの帳票の記録の表）", "共通部品", "styleguide/summary-table.html", _SG_BASE_CSS),
    StyleguidePage("kv-table", "kv-table（見出しと値の表）", "共通部品", "styleguide/kv-table.html", _SG_BASE_CSS),
    StyleguidePage("copy-panel", "copy_panel（連絡文をクリップボードにコピーするパネル）", "共通部品", "styleguide/copy-panel.html", _SG_BASE_CSS),
    StyleguidePage("copy-value", "copy_value（編集しない値をクリップボードにコピーする）", "共通部品", "styleguide/copy-value.html", _SG_BASE_CSS),
    StyleguidePage("copy-button", "copy_button（値を表示せずクリップボードにコピーする）", "共通部品", "styleguide/copy-button.html", _SG_BASE_CSS),
    StyleguidePage("with-unit", "with_unit（値と単位を並べて表示する）", "共通部品", "styleguide/with-unit.html", _SG_BASE_CSS),
    StyleguidePage("field-messages", "行の下に出す・FormMessages（入力行の誤りと警告）", "帳票入力部品", "styleguide/field-messages.html", _SG_FORM_CSS),
    StyleguidePage("form-controls", "入力欄・選択肢", "帳票入力部品", "styleguide/form-controls.html", _SG_FORM_CSS),
    StyleguidePage("saved-record-choice", "saved_record_choice（ほかの帳票の記録を選んで写す）", "帳票入力部品", "styleguide/saved-record-choice.html", _SG_FORM_CSS),
    StyleguidePage("source-legend", "source_legend（データの出どころ）", "帳票入力部品", "styleguide/source-legend.html", _SG_FORM_CSS),
    StyleguidePage("imported-value", "取り込んだ値の枠（i-MEDIC から取り込んだ項目）", "帳票入力部品", "styleguide/imported-value.html", _SG_FORM_CSS),
    StyleguidePage("form-rows", "form_rows（行を追加・削除できる入力欄）", "帳票入力部品", "styleguide/form-rows.html", _SG_FORM_CSS),
    StyleguidePage("form-wizard", "ウィザード（入力ページと見直し）", "ウィザード部品", "styleguide/form-wizard.html", _SG_WIZARD_CSS),
    StyleguidePage("print-node", "print_node（意味構造で組む印刷面）", "印刷部品", "styleguide/print-node.html", _SG_PRINT_CSS),
    StyleguidePage("report-callout", "report_callout（印刷帳票の左上隅の枠つき強調）", "印刷部品", "styleguide/report-callout.html", _SG_PRINT_CSS),
    StyleguidePage("report-header", "report_header・report_footer（印刷帳票のタイトル行とフッター）", "印刷部品", "styleguide/report-header.html", _SG_PRINT_CSS),
    StyleguidePage("resident-basic-info", "report_section（印刷帳票の基本情報）", "印刷部品", "styleguide/resident-basic-info.html", _SG_PRINT_CSS),
    StyleguidePage("report-section", "report_section（印刷帳票のセクション）", "印刷部品", "styleguide/report-section.html", _SG_PRINT_CSS),
    StyleguidePage("field-pair", "field_pair_dl・field_pair（印刷帳票のラベル＋値）", "印刷部品", "styleguide/field-pair.html", _SG_PRINT_CSS),
)

STYLEGUIDE_PAGES_BY_KEY: dict[str, StyleguidePage] = {page.key: page for page in STYLEGUIDE_PAGES}


def _styleguide_groups() -> list[tuple[str, list[StyleguidePage]]]:
    groups: list[tuple[str, list[StyleguidePage]]] = []
    for page in STYLEGUIDE_PAGES:
        if not groups or groups[-1][0] != page.group:
            groups.append((page.group, []))
        groups[-1][1].append(page)
    return groups


def _styleguide_context(page: StyleguidePage) -> dict[str, Any]:
    example = PrintNode(
        "cell",
        identifier="sample-notes",
        label="備考：",
        value_key="notes",
    )
    sample_part = print_layout.RenderedPrintPart
    sample_list = print_layout.RenderedNamedPrintList("example", (
        sample_part("sample-first", "項目①", state="filled", children=(
            sample_part("sample-first-value", "値", value="例1", state="filled", part="value"),
        )),
        sample_part("sample-second", "項目②", state="filled", children=(
            sample_part("sample-second-value", "値", value="例2", state="filled", part="value"),
        )),
    ))
    report_examples = (
        sample_part("sample-care", "処置", state="filled", children=(
            sample_part("sample-suction", "吸引", state="filled", children=(
                sample_part("sample-presence", "有無", value="あり", state="filled"),
                sample_part("sample-frequency", "頻度", value="2", unit="回/日", state="filled"),
            )),
            sample_part("sample-sites", "部位", value=("仙骨部", "踵部"), state="filled"),
            sample_part("sample-nested", "記録の種類", state="filled", children=(
                print_layout.RenderedNamedPrintList("nested-example", (
                    sample_part("sample-nested-first", "種類①", state="filled", children=(
                        sample_part("sample-nested-value", "値", value="例", state="filled", part="value"),
                    )),
                )),
            )),
            sample_part("sample-empty", "備考"),
        )),
        sample_part("sample-appointments", "受診予定", state="filled", records=(
            print_layout.RenderedPrintRecord("sample-appointments-1", (sample_part("sample-date-1", "日付", value="12/1", part="date", state="filled"),)),
            print_layout.RenderedPrintRecord("sample-appointments-2", (sample_part("sample-date-2", "日付", value="12/8", part="date", state="filled"),)),
        )),
        sample_part("sample-progress", "経過", value="経過を記載します。", state="filled"),
        sample_part("sample-list", "一覧", state="filled", children=(
            sample_list, sample_part("sample-list-note", "備考", value="備考の例", state="filled"),
        )),
    )
    return {
        "page": page,
        "tokens": _design_tokens(),
        "print_example": example,
        "print_example_values": {"notes": "印刷項目の値"},
        "report_examples": report_examples,
        "resident_example": sample_part("resident", "利用者", state="filled", children=(
            sample_part("resident-name", "氏名", value="見本 花子", ruby="ミホン ハナコ", suffix="様", state="filled"),
            sample_part("resident-birth-date", "生年月日", value="昭和16年4月12日", state="filled"),
            sample_part("resident-age", "年齢", value="85", unit="歳", state="filled"),
            sample_part("resident-sex", "性別", value="女", state="filled"),
            sample_part("resident-care-level", "要介護度", value="要介護4", state="filled"),
        )),
        # ui.summary_table の見本。最終更新は日時の値で描くので、テンプレートの中では作れない。
        "sg_summaries": [
            {"id": 1, "form_type": "kango", "written_on": dt.date(2026, 11, 16), "writer": "見本 記載者",
             "updated_at": dt.datetime(2026, 11, 16, 15, 30), "revisions": 2},
            {"id": 2, "form_type": "kango", "written_on": dt.date(2026, 8, 3), "writer": "見本 記載者",
             "updated_at": dt.datetime(2026, 8, 3, 10, 5), "revisions": 0},
        ],
        "sg_summary_forms": {"kango": FORM_DEFINITIONS["kango"]},
    }


@app.get("/styleguide", response_class=HTMLResponse)
def styleguide(request: Request):
    """色・文字・部品の見本目次。新しいページはここにある部品で組み立てる。"""
    return templates.TemplateResponse(request, "styleguide.html", {
        "groups": _styleguide_groups(),
    })


# 利用者選択の見本に使う、架空の方。fetch_resident_directory と同じ項目名。
_SG_RESIDENTS: list[dict[str, Any]] = [
    {"ptid": 6080, "resident_number": "123", "name": "見本 太郎", "kana": "ミホン タロウ", "age": 85, "sex": "男",
     "in_residence": True, "ward_name": "２Fフロア", "room": "201", "bed": "1", "admission_date": "2026-02-23",
     "discharge_date": None, "registration_date": "2026-02-01"},
    {"ptid": 6112, "resident_number": "456", "name": "見本 花子", "kana": "ミホン ハナコ", "age": 91, "sex": "女",
     "in_residence": True, "ward_name": "３Fフロア", "room": "305", "bed": "2", "admission_date": "2025-11-05",
     "discharge_date": None, "registration_date": "2025-10-20"},
    {"ptid": 5021, "resident_number": "789", "name": "例示 一郎", "kana": "レイジ イチロウ", "age": 88, "sex": "男",
     "in_residence": False, "ward_name": None, "room": None, "bed": None, "admission_date": None,
     "discharge_date": "2026-03-05", "registration_date": "2025-06-10"},
    {"ptid": 5007, "resident_number": None, "name": "例示 二子", "kana": "レイジ フタコ", "age": 79, "sex": "女",
     "in_residence": False, "ward_name": None, "room": None, "bed": None, "admission_date": None,
     "discharge_date": None, "registration_date": "2026-12-01"},
]


def _styleguide_form_rows() -> dict[str, Any]:
    """行を追加・削除できる入力欄の見本。欄の種類も数も違う2つの例と、同じ欄をポップアップに入れる例。"""
    loan_fields = (
        FieldDefinition("item", "品名", maxlen=40),
        FieldDefinition("quantity", "数量", kind="number", unit="個"),
        FieldDefinition("lent_on", "貸出日", kind="date"),
    )
    work_fields = (
        FieldDefinition("started_at", "開始時刻", kind="time"),
        FieldDefinition("place", "場所", kind="choice", options=("花壇", "畑", "温室")),
        FieldDefinition("tools", "使った道具", kind="multi", options=("じょうろ", "スコップ", "はさみ")),
        FieldDefinition("watered", "水やりをした", kind="check"),
        FieldDefinition("note", "様子", kind="textarea", maxlen=200),
    )
    work_rows = (FormRow({"place": "花壇", "tools": ["じょうろ"]}), FormRow({"place": "畑"}))
    error = "数字で入力してください。"
    return {
        "sg_loans": FormRows("loans", loan_fields, (
            FormRow({"item": "車いす", "quantity": "1"}),
            FormRow({"item": "杖", "quantity": "二"}, {"quantity": [error]}),
        )),
        "sg_row_errors": {"loans-1-quantity": [error]},
        "sg_works": FormRows("works", work_fields, work_rows),
        "sg_popup_works": FormRows("popup_works", work_fields, work_rows),
        "sg_movable": FormRows("boxes", (FieldDefinition("name", "箱の名前"),), (
            FormRow({"id": 1, "name": "春"}), FormRow({"id": 2, "name": "夏"}),
        ), hidden_keys=("id",), movable=True, restorable=True),
    }


@app.get("/styleguide/{key}", response_class=HTMLResponse)
def styleguide_page(request: Request, key: str):
    """部品ごとの見本ページ。その部品に必要な CSS だけを読み込む。"""
    page = STYLEGUIDE_PAGES_BY_KEY.get(key)
    if page is None:
        raise HTTPException(404, "指定された見本ページはありません。")
    context = _styleguide_context(page)
    if key == "resident-picker":
        # 利用者選択のコンポーネントの見本。架空の方を渡すので、i-MEDIC（開発用DBを含む）を読まない。
        context["sg_floor_picker"] = render_resident_choice(
            request, resident_picker.by_floor, people=_SG_RESIDENTS,
            extra_columns=(resident_picker.ExtraColumn("前回の記載日", {6080: "2026/10/3"}),),
        )
        context["sg_registration_picker"] = render_resident_choice(
            request, resident_picker.by_registration, people=_SG_RESIDENTS,
        )
        context["sg_link_picker"] = render_resident_choice(
            request, resident_picker.by_floor, people=_SG_RESIDENTS,
            href=lambda person: f"/styleguide/resident-picker#resident-{person['ptid']}",
            extra_groups=[
                resident_picker.ExtraGroup("デイケア", (
                    resident_picker.ExtraOption("daycare", "すべて", {5021, 5007}),
                    resident_picker.ExtraOption("daycare-1", "月", {5021}),
                    resident_picker.ExtraOption("daycare-2", "火", {5007}),
                )),
                resident_picker.ExtraGroup("訪問", (resident_picker.ExtraOption("visit-1", "月", {5007}),)),
            ],
        )
    if key == "form-rows":
        context.update(_styleguide_form_rows())
    return templates.TemplateResponse(request, page.template, context)
