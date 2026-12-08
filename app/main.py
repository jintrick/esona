"""帳票アプリ本体（FastAPI）。

起動:  .venv\\Scripts\\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import datetime as dt
import json
import math
import secrets
import unicodedata
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
import psycopg2

from app import (
    config,
    db,
    importer,
    store,
)
from app.calendars import CALENDARS, CalendarDefinition, ImedicCalendarDefinition, calendar_month
from app.doctype import FORM_DEFINITIONS, FORM_SLUGS, SLUG_OF
from app.db.migrations import LEGACY_BLOOD_PRESSURE_FIELD_KEYS, LEGACY_BLOOD_PRESSURE_RAW_KEY
from app.forms import input_layout, population, print_layout
from app.forms.definition import FormDefinition, FormHooks
from app.forms.errors import FormErrors
from app.forms import wizard as form_wizard
from app.forms.form_schema import ALL_DAY_TIME_SLOTS, FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section, ValueCondition
from app.forms.print_layout import PrintNode
from app.forms.provenance import format_source_for_field
from app.forms.records import (
    imported_source as _imported_source,
    restore_calculated_fields as _restore_calculated_fields,
    snapshot as _snapshot,
)
from app.forms.printing import _ymd, display, format_print_date, format_short_time, wareki
from app import wizard_store

BASE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_app_db()
    yield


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
templates.env.filters["onset"] = _onset
templates.env.filters["nl2br"] = _nl2br


def _form(key: str) -> FormDefinition:
    if key not in FORM_DEFINITIONS:
        raise HTTPException(404, "帳票の種類が不明です。")
    return FORM_DEFINITIONS[key]


def _parse(
    form: FormDefinition,
    data,
    *,
    include_validation: bool = True,
    excluded_keys: set[str] | None = None,
    only_keys: set[str] | None = None,
    prepare_input: bool = True,
    retain_invalid_values: bool = False,
) -> tuple[dict[str, Any], FormErrors]:
    """送信された入力値を項目定義に照らして検証し、保存用の値にする。"""
    values: dict[str, Any] = {}
    errors = FormErrors()
    for f in form.schema.all_fields.values():
        if only_keys is not None and f.key not in only_keys:
            continue
        if excluded_keys and f.key in excluded_keys:
            if f.kind == "multi":
                values[f.key] = []
            elif f.kind == "check":
                values[f.key] = False
            else:
                values[f.key] = None
            continue
        if f.kind == "calculated":
            continue
        if f.kind == "multi":
            picked = [x for x in data.getlist(f.key) if x in f.options]
            values[f.key] = picked
            continue
        if f.kind == "check":
            values[f.key] = data.get(f.key) == "1"
            continue
        if f.kind == "time" and f.time_toggle_label and data.get(f"{f.key}_enabled") != "1":
            values[f.key] = None
            continue
        raw = (data.get(f.key) or "").replace("\r\n", "\n").strip()
        if f.kind == "choice" and f.allow_custom_choice and raw == "__custom__":
            custom = (data.get(f"{f.key}_custom") or "").strip()
            if f.maxlen and len(custom) > f.maxlen:
                errors.add_error(f.key, f"{f.maxlen}字以内で入力してください（現在 {len(custom)}字）。")
            values[f.key] = custom or None
            continue
        if raw == "":
            values[f.key] = None
            continue
        if f.kind == "choice":
            if raw not in f.options:
                values[f.key] = raw if retain_invalid_values else None
                errors.add_error(f.key, "選択肢にない値です。")
                continue
            values[f.key] = raw
        elif f.kind == "number":
            try:
                num = float(raw)
                if not math.isfinite(num):
                    raise ValueError
            except ValueError:
                values[f.key] = raw if retain_invalid_values else None
                errors.add_error(f.key, "数値で入力してください。")
                continue
            values[f.key] = int(num) if num.is_integer() else num
        elif f.kind == "date":
            try:
                values[f.key] = dt.date.fromisoformat(raw).isoformat()
            except ValueError:
                values[f.key] = raw if retain_invalid_values else None
                errors.add_error(f.key, "日付の形式が正しくありません。")
        elif f.kind == "month":
            try:
                parsed = dt.date.fromisoformat(f"{raw}-01")
                values[f.key] = parsed.strftime("%Y-%m")
            except ValueError:
                values[f.key] = raw if retain_invalid_values else None
                errors.add_error(f.key, "年月の形式が正しくありません。")
        elif f.kind == "time":
            try:
                values[f.key] = dt.time.fromisoformat(raw).strftime("%H:%M")
            except ValueError:
                values[f.key] = raw if retain_invalid_values else None
                errors.add_error(f.key, "時刻の形式が正しくありません。")
        else:
            if f.maxlen and len(raw) > f.maxlen:
                errors.add_error(f.key, f"{f.maxlen}字以内で入力してください（現在 {len(raw)}字）。")
            values[f.key] = raw
    if prepare_input:
        values = form.prepare_input(values)
    if include_validation:
        errors.extend(form.validate(values))
    return values, errors


def _resolved_input_layout(form: FormDefinition) -> input_layout.InputForm:
    return input_layout.resolve(
        form.schema,
        form.input_sections,
        show_diseases=form.show_diseases,
        show_resident_basic=form.show_resident_basic,
        note=form.input_note,
        scripts=form.input_scripts,
        wizard=form.wizard,
    )


def _step_groups(layout: input_layout.InputForm) -> dict[str, list[input_layout.InputGroup]]:
    groups: dict[str, list[input_layout.InputGroup]] = {}
    for section in layout.sections:
        for group in section.groups:
            if group.step:
                groups.setdefault(group.step, []).append(group)
    return groups


def _visible_group(group: input_layout.InputGroup, values: dict[str, Any]) -> bool:
    return group.visible_when is None or group.visible_when(values)


def _active_step_keys(
    layout: input_layout.InputForm, values: dict[str, Any],
) -> list[str]:
    return [
        key for key, groups in _step_groups(layout).items()
        if any(_visible_group(group, values) for group in groups)
    ]


def _step_field_keys(
    groups: list[input_layout.InputGroup], values: dict[str, Any],
    *, inactive_fields: set[str] | None = None, hidden_fields: set[str] | None = None,
) -> set[str]:
    inactive_fields = inactive_fields or set()
    hidden_fields = hidden_fields or set()
    return {
        field.key
        for group in groups if _visible_group(group, values)
        for field in group.fields
        if field.key not in inactive_fields and field.key not in hidden_fields
        and (field.visible_when is None or field.visible_when(values))
    }


def _validate_step_request(
    request: Request,
    layout: input_layout.InputForm,
    values: dict[str, Any],
) -> tuple[str | None, list[str], str]:
    params = request.query_params
    current = params.get("form_step")
    pending = params.getlist("form_steps")
    flow = params.get("form_step_flow", "")
    has_step_data = current is not None or bool(pending) or bool(flow)
    if not has_step_data:
        return None, [], ""
    if params.get("calendar_dialog") != "1" or not current or flow not in {"initial", "edit"}:
        raise HTTPException(404, "入力ステップが見つかりません。")

    groups = _step_groups(layout)
    configured_order = list(groups)
    if (
        not pending or pending[0] != current or len(pending) != len(set(pending))
        or any(key not in groups for key in pending)
    ):
        raise HTTPException(404, "入力ステップが見つかりません。")
    pending_positions = [configured_order.index(key) for key in pending]
    if pending_positions != sorted(pending_positions):
        raise HTTPException(404, "入力ステップが見つかりません。")
    active = set(_active_step_keys(layout, values))
    if any(key not in active for key in pending):
        raise HTTPException(404, "この入力ステップは現在利用できません。")
    return current, pending, flow


def _newly_activated_empty_steps(
    layout: input_layout.InputForm,
    previous_values: dict[str, Any],
    values: dict[str, Any],
) -> list[str]:
    groups_by_step = _step_groups(layout)
    newly_activated = []
    for key, groups in groups_by_step.items():
        previous_visible = any(_visible_group(group, previous_values) for group in groups)
        visible = [group for group in groups if _visible_group(group, values)]
        if previous_visible or not visible:
            continue
        fields = [field for group in visible for field in group.fields]
        if fields and all(_empty_value(field, values.get(field.key)) for field in fields):
            newly_activated.append(key)
    return newly_activated


def _step_url(edit_url: str, step_keys: list[str], flow: str) -> str:
    if not step_keys:
        return edit_url
    separator = "&" if "?" in edit_url else "?"
    params = [
        ("calendar_dialog", "1"),
        ("form_step", step_keys[0]),
        ("form_step_flow", flow),
    ]
    params.extend(("form_steps", key) for key in step_keys)
    return f"{edit_url}{separator}{urlencode(params)}"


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
        if field.kind == "multi":
            return list(value or [])
        return None if value == "" else value

    for field in form.fields:
        entry = state.get(field.key)
        if not isinstance(entry, dict) or not isinstance(entry.get("provenance"), dict):
            continue
        if field.key in errors.field_errors:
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


def _render_form(request: Request, form: FormDefinition, ptid: int, values: dict[str, Any], errors: FormErrors | dict[str, str], *,
                 imp: importer.Imported | None = None, summary: dict[str, Any] | None = None,
                 origin: dict[str, str] | None = None, offers: dict[str, str] | None = None,
                 provenance: dict[str, dict[str, Any]] | None = None,
                 base: dict[str, Any] | None = None, has_previous: bool = False,
                 extra_refs: dict[str, str] | None = None,
                 provenance_baseline: dict[str, Any] | None = None,
                 external_calendar_key: str | None = None,
                 external_record_id: str | None = None,
                 external_state: dict[str, Any] | None = None,
                 step_key: str | None = None,
                 wizard_state: dict[str, Any] | None = None) -> HTMLResponse:
    """入力画面。新規作成は取り込んだ最新値（imp）を、既存の編集は保存時点の控え（summary）を表示する。"""
    if isinstance(errors, dict):
        errors = FormErrors.from_mapping(errors)
    resolved_form = _resolved_input_layout(form)
    if imp is not None:
        basic, diseases = imp.basic, imp.diseases
        refs = {}
    else:
        snap = summary["imedic_snapshot"]
        basic, diseases, refs = snap.get("basic", {}), snap.get("diseases", []), {}
    values = form.prepare_values(values)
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
    hide_step_groups = calendar_dialog and summary is None and step_key is None
    groups_by_step = _step_groups(resolved_form)
    step_label = next((
        group.label for group in groups_by_step.get(step_key or "", ())
        if _visible_group(group, values)
    ), "")
    if wizard_state is not None:
        step_label = "入力内容の確認" if wizard_state.get("stage") == "review" else (
            wizard_state.get("page").group.label if wizard_state.get("page") else ""
        )
    external_state = external_state or {}
    external_cancelled = bool(external_state.get("cancelled"))
    layout_values = {**values, "_is_cancelled": external_cancelled}
    hidden_fields = {
        key for key, field in resolved_form.all_fields.items()
        if field.visible_when and not field.visible_when(layout_values)
    }
    rendered_field_keys = set()
    if wizard_state is not None:
        current_page = wizard_state.get("page")
        if current_page is not None:
            rendered_field_keys.update(field.key for field in current_page.group.fields)
        if calendar_dialog:
            rendered_field_keys.update(
                field.key for section in resolved_form.sections for group in section.groups if group.header
                for field in group.fields
            )
    else:
        for section in resolved_form.sections:
            for group in section.groups:
                if step_key is not None:
                    include_group = group.step == step_key or (calendar_dialog and group.header)
                else:
                    include_group = not hide_step_groups or not group.step
                if include_group:
                    rendered_field_keys.update(
                        field.key for field in group.fields if field.key not in hidden_fields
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
    copy_message_view = form.build_copy_message_view(
        copy_values, external_state, has_saved_record=summary is not None,
    )
    template_name = "form_fragment.html" if calendar_dialog else "form.html"
    form_action = ""
    if calendar_dialog:
        form_action_path = request.url.path if wizard_state and wizard_state.get("demo") else (
            summary_url(form.key, ptid)
            if summary is None and step_key is None and external_calendar_key is None
            else request.url.path
        )
        form_action = form_action_path + (f"?{request.url.query}" if request.url.query else "")
    context = {
        "form": resolved_form, "ptid": ptid, "basic": basic, "diseases": diseases,
        "form_printable": form.printable,
        "values": values, "errors": errors, "warnings": warnings, "refs": refs, "summary": summary,
        "copy_message": copy_message_view.message,
        "copy_message_notice": copy_message_view.notice,
        "copy_message_title": form.copy_message_title or "連絡文",
        "copy_message_note": form.copy_message_note,
        "copy_message_byte_limit": form.copy_message_byte_limit,
        "basic_warnings": basic_warnings, "disease_warnings": disease_warnings,
        "origin": origin or {}, "offers": offers or {}, "base": base, "has_previous": has_previous,
        "provenance": provenance,
        "provenance_state": _provenance_state(form, values, provenance, provenance_baseline),
        "labels": {key: f.label for key, f in form.schema.all_fields.items()},   # 誤りのまとめに出す項目名
        "suggestions": {}, "suggestion_maps": {},
        "calendar_dialog": calendar_dialog, "calendar_key": calendar_key,
        "form_action": form_action,
        "step_key": step_key or "", "step_label": step_label,
        "is_step_form": step_key is not None,
        "hide_step_groups": hide_step_groups,
        "rendered_field_keys": rendered_field_keys,
        "dialog_title": form.hooks.dialog_title(values) if calendar_dialog and form.hooks.dialog_title else form.title,
        "calendar_delete_url": f"/calendars/{calendar_key}/documents/{summary['id']}/delete"
                               if calendar_dialog and summary and (
                                   isinstance(calendar_definition, CalendarDefinition)
                                   or isinstance(calendar_definition, ImedicCalendarDefinition)
                                   and calendar_definition.waiting_list_form_key == form.key
                               ) else "",
        "calendar_can_print": (
            isinstance(calendar_definition, (CalendarDefinition, ImedicCalendarDefinition))
            and form.printable and not external_cancelled
        ),
        "external_record_id": external_record_id if external_form else None,
        "external_cancelled": external_cancelled,
        "external_record_guidance": (
            form.external_record_guidance
            if external_form and not external_cancelled and step_key is None else ()
        ),
        "inactive_fields": form.inactive_fields(values),
        "hidden_fields": hidden_fields,
        "wizard_enabled": wizard_state is not None,
        "wizard_id": wizard_state.get("id", "") if wizard_state else "",
        "wizard_current_page": wizard_state.get("page") if wizard_state else None,
        "wizard_review": wizard_state.get("stage") == "review" if wizard_state else False,
        "wizard_review_groups": wizard_state.get("review_groups", ()) if wizard_state else (),
        "wizard_dirty": wizard_state.get("dirty", False) if wizard_state else False,
        "wizard_action": wizard_state.get("action", "next") if wizard_state else "next",
        "first_wizard_page_key": (
            form_wizard.pages(resolved_form)[0].key
            if wizard_state is not None and form_wizard.pages(resolved_form) else ""
        ),
    }
    if imp is not None or form.hooks.input_context is not None:
        try:
            context.update(form.input_context())
        except psycopg2.Error:
            # 保存済み帳票は、候補マスタが読めないときも自由入力で修正できる。
            if imp is not None:
                raise
    context["errors_by_field"] = errors.field_errors
    return templates.TemplateResponse(request, template_name, context, status_code=422 if errors else 200)


def _render_print(request: Request, form: FormDefinition, summary: dict[str, Any], values: dict[str, Any],
                  basic: dict[str, Any], diseases: list[dict[str, Any]],
                  provenance: dict[str, dict[str, Any]] | None = None) -> HTMLResponse:
    """帳票の印刷配置と内容を解決して共通の印刷テンプレートで表示する。"""
    resolved_form = print_layout.resolve(
        form.schema,
        form.print_sections,
        print_title=form.print_title,
        print_title_field=form.print_title_field,
        print_callout_field=form.print_callout_field,
        past_history_note_field=form.past_history_note_field,
        choice_groups=form.print_choice_groups,
        show_address=form.show_address,
        show_diseases=form.show_diseases,
        show_keyperson=form.show_keyperson,
        show_writer=form.show_writer,
        show_resident_basic=form.show_resident_basic,
        stylesheets=form.print_stylesheets,
    )
    print_context = {}
    if form.print_document_identifier:
        print_context = {
            "basic.name": basic.get("name") or "",
            "basic.kana": basic.get("kana") or "",
            "basic.ptid": basic.get("ptid") or summary.get("ptid") or "",
            "basic.birth_date": format_print_date(basic.get("birth_date")),
            "basic.care_level": basic.get("care_level") or "",
            "facility.name": config.facility_name(),
            "facility.tel": config.facility_tel(),
            "facility.fax": config.facility_fax(),
        }
    print_doc = form.build_print_document(resolved_form, values, provenance or {}, print_context)
    return templates.TemplateResponse(request, "print.html", {
        "form": resolved_form, "summary": summary, "values": values,
        "basic": basic, "diseases": diseases,
        "print_doc": print_doc,
    })


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    """総合案内。各画面への入口を並べる。"""
    entry_forms = [{"title": form.schema.title, "href": f"/{form.slug}/"}
                   for key, form in FORM_DEFINITIONS.items()
                   if form.show_in_dashboard and form.fetch_external_import is None]
    return templates.TemplateResponse(request, "dashboard.html", {
        "calendars": CALENDARS.values(), "entry_forms": entry_forms,
    })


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
        "summary_forms": summary_forms,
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
    ptid: int,
    summary_id: int | None,
    external_calendar_key: str | None,
    external_record_id: str | None,
    demo: bool = False,
) -> dict[str, Any]:
    return {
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


def _render_wizard(
    request: Request,
    form: FormDefinition,
    wizard_id: str,
    payload: dict[str, Any],
    errors: FormErrors | None = None,
    *,
    invalid_values: dict[str, Any] | None = None,
) -> HTMLResponse:
    layout = _resolved_input_layout(form)
    active = form_wizard.active_pages(layout, payload["values"])
    visible_values = form_wizard.active_values(layout, payload["values"], active)
    visible_errors = form_wizard.errors_for_active_pages(errors or FormErrors(), active)
    current_page = None
    if payload["stage"] == "page":
        current_page = next((page for page in active if page.key == payload.get("current_page")), None)
        if current_page is None:
            return _wizard_conflict()
    current_invalid_values = invalid_values if invalid_values is not None else payload.get("invalid_values", {})
    visible_values.update(form_wizard.restrict_answers(layout, current_invalid_values, active))
    review_groups = []
    if payload["stage"] == "review":
        for page in active:
            group_fields = [
                (field.label, _wizard_display_value(field.definition, visible_values.get(field.key)))
                for field in page.group.fields if field.key in page.field_keys
            ]
            review_groups.append({"key": page.key, "label": page.group.label, "fields": group_fields})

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
    external_state = payload.get("external_state", {})
    origin = payload.get("origin", {})
    render_state = {
        "id": wizard_id,
        "stage": payload["stage"],
        "page": current_page,
        "review_groups": review_groups,
        "dirty": bool(payload.get("modified")),
        "action": "confirm" if payload["stage"] == "review" else "next",
        "demo": bool(payload["target"].get("demo")),
    }
    return _render_form(
        request, form, payload["target"]["ptid"], visible_values, visible_errors,
        imp=imported, summary=summary, origin=origin, offers=payload.get("offers", {}),
        provenance=payload.get("provenance", {}), base=base,
        has_previous=bool(payload.get("has_previous")), extra_refs=payload.get("extra_refs", {}),
        provenance_baseline=payload.get("baseline_values", {}),
        external_calendar_key=payload["target"].get("external_calendar_key"),
        external_record_id=payload["target"].get("external_record_id"),
        external_state=external_state,
        wizard_state=render_state,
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
    demo: bool = False,
    start_at_review: bool = False,
) -> HTMLResponse:
    layout = _resolved_input_layout(form)
    active = form_wizard.active_pages(layout, values)
    if not active:
        raise ValueError(f"ウィザードに通過可能な入力ページがありません: {form.key}")
    values = form_wizard.active_values(layout, values, active)
    saved = summary is not None or start_at_review
    provenance = provenance or {}
    payload = {
        "target": _wizard_target(ptid, summary["id"] if summary else None,
                                 external_calendar_key, external_record_id, demo),
        "stage": "review" if saved else "page",
        "current_page": None if saved else active[0].key,
        "flow": "normal",
        "original_active": [page.key for page in active],
        "asked_new": [],
        "values": values,
        "baseline_values": values,
        "provenance_state": _provenance_state(form, values, provenance, values),
        "provenance": provenance,
        "origin": origin or {},
        "offers": offers or {},
        "extra_refs": extra_refs or {},
        "snapshot": summary["imedic_snapshot"] if summary else (_snapshot(imp) if imp else {}),
        "import": ({
            "basic": imp.basic,
            "diseases": imp.diseases,
            "warnings": imp.warnings,
            "basic_warnings": imp.basic_warnings,
            "disease_warnings": imp.disease_warnings,
        } if imp else {}),
        "external_state": external_state or {},
        "base_summary_id": base["id"] if base else None,
        "has_previous": has_previous,
        "modified": False,
    }
    browser_id = request.cookies.get(_WIZARD_COOKIE) or secrets.token_urlsafe(32)
    wizard_id = wizard_store.create(browser_id, form.key, payload)
    response = _render_wizard(request, form, wizard_id, payload)
    return _set_wizard_browser_cookie(response, browser_id)


# ---------------------------------------------------------------------------
# 帳票ごとのURL
#   /ns_summary/                      利用者を選ぶ（看護サマリーの新規作成用の入口）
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


def calendar_record_url(calendar_key: str, ptid: int, record_id: str | int) -> str:
    return f"/calendars/{calendar_key}/records/{ptid}/{quote(str(record_id), safe='')}"


def _calendar_definition(key: str) -> CalendarDefinition | ImedicCalendarDefinition:
    if key not in CALENDARS:
        raise HTTPException(404, "カレンダーが見つかりません。")
    definition = CALENDARS[key]
    if isinstance(definition, CalendarDefinition):
        form = _form(definition.form_key)
        for field_key in (definition.date_field, definition.planned_month_field, definition.order_field, *definition.display_fields):
            if field_key not in form.schema.all_fields:
                raise HTTPException(500, "カレンダー項目の設定に誤りがあります。")
    elif definition.form_key:
        form = _form(definition.form_key)
        if not definition.record_id_field or form.fetch_external_import is None:
            raise HTTPException(500, "外部予定の帳票設定に誤りがあります。")
    return definition


def _calendar_data(
    definition: CalendarDefinition | ImedicCalendarDefinition,
    month_text: str,
) -> dict[str, Any]:
    try:
        month_start = dt.date.fromisoformat(f"{month_text}-01")
    except ValueError as error:
        raise HTTPException(400, "年月の形式が正しくありません。") from error
    if len(month_text) != 7 or month_start.strftime("%Y-%m") != month_text:
        raise HTTPException(400, "年月の形式が正しくありません。")
    next_month = (month_start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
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
        rows = importer.fetch_admission_calendar(month_start, next_month)
        for row in rows:
            row["calendar_parts"] = [
                f"[{row['admission_category']}]",
                *([row["room_name"]] if row.get("room_name") else []),
                *([row["resident_name"]] if row.get("resident_name") else []),
            ]
            row["calendar_edit_url"] = calendar_record_url(
                definition.key, int(row["ptid"]), row[definition.record_id_field],
            ) if definition.form_key else None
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


def _calendar_today_month() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m")


@app.get("/calendars/", response_class=HTMLResponse)
def calendar_index(request: Request):
    """カレンダーの一覧。各カレンダーへの入口。"""
    return templates.TemplateResponse(request, "calendar_index.html", {"calendars": CALENDARS.values()})


@app.get("/calendars/{calendar_key}", response_class=HTMLResponse)
def calendar_page(request: Request, calendar_key: str):
    definition = _calendar_definition(calendar_key)
    month = _calendar_data(definition, _calendar_today_month())
    return templates.TemplateResponse(request, "calendar.html", {
        "calendar": definition, "month": month,
    })


@app.get("/calendars/{calendar_key}/month", response_class=HTMLResponse)
def calendar_month_fragment(request: Request, calendar_key: str, month: str):
    definition = _calendar_definition(calendar_key)
    return templates.TemplateResponse(request, "_calendar_grid.html", {
        "calendar": definition, "month": _calendar_data(definition, month),
    })


def _picker_values(request: Request, people: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    wards: list[dict[str, Any]] = []
    for person in people:
        name = person.get("ward_name") or ""
        if not person["in_residence"] or not name:
            continue
        if wards and wards[-1]["name"] == name:
            wards[-1]["count"] += 1
        else:
            wards.append({"name": name, "count": 1})
    operator = _operator(request)
    default_ward = ""
    if operator and operator.get("default_ward"):
        wanted = unicodedata.normalize("NFKC", operator["default_ward"])
        default_ward = next((ward["name"] for ward in wards if unicodedata.normalize("NFKC", ward["name"]) == wanted), "")
    return wards, default_ward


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
    people = importer.fetch_resident_directory()
    wards, default_ward = _picker_values(request, people)
    return templates.TemplateResponse(request, "dialog_picker.html", {
        "calendar": definition, "people": people, "wards": wards,
        "default_ward": default_ward, "on": on or "",
    })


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
def delete_calendar_document(calendar_key: str, summary_id: int):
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
            raise HTTPException(403, "予定の取り消しは i-MEDIC から行ってください。")
    else:
        raise HTTPException(403, "予定の取り消しは i-MEDIC から行ってください。")
    if not store.delete(summary_id, form_key):
        message = "予定が見つかりません。" if isinstance(definition, CalendarDefinition) else "帳票が見つかりません。"
        raise HTTPException(404, message)
    return JSONResponse({"deleted": True})


def _picker(request: Request, *, title: str, crumb: str, lead: str, href_base: str,
            extra_label: str = "", extra: dict[int, Any] | None = None) -> HTMLResponse:
    """利用者選択のページ。入口ごとに、選んだ後の行き先（href_base）と、足す列（extra）だけが違う。"""
    people = importer.fetch_resident_directory()
    wards, default_ward = _picker_values(request, people)
    return templates.TemplateResponse(request, "picker.html", {
        "title": title, "crumb": crumb, "lead": lead, "href_base": href_base,
        "people": people, "wards": wards, "default_ward": default_ward,
        "extra_label": extra_label, "extra": extra or {},
    })


@app.get("/residents/", response_class=HTMLResponse)
def pick_resident(request: Request):
    """利用者を選ぶ。選ぶと、その方のページ（サマリーの履歴）へ進む。"""
    return _picker(request, title="利用者を選ぶ", crumb="利用者一覧", lead="選ぶと、その方のサマリーの履歴を開きます",
                   href_base="/residents/")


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
        target = _wizard_target(ptid, None, external_calendar_key, external_record_id)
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
                        ) if external_record_id is not None else None)


def _owned(f: FormDefinition, ptid: int, summary_id: int) -> dict[str, Any] | None:
    """そのサマリーが、URLの利用者・帳票のものであれば返す。違えば None（呼び出し側は利用者のページへ送る）。"""
    s = store.get(summary_id)
    if not s or s["ptid"] != ptid or s["form_type"] != f.key:
        return None
    return s


def _to_resident(ptid: int) -> RedirectResponse:
    return RedirectResponse(f"/residents/{ptid}", status_code=303)


def _external_calendar_form(calendar_key: str) -> tuple[ImedicCalendarDefinition, FormDefinition]:
    definition = _calendar_definition(calendar_key)
    if not isinstance(definition, ImedicCalendarDefinition) or not definition.form_key:
        raise HTTPException(404, "このカレンダーには外部予定の帳票がありません。")
    form = _form(definition.form_key)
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
    if cursor is None:
        store.update(summary_id, values, snapshot, provenance)
    else:
        store.update(summary_id, values, snapshot, provenance, cursor=cursor)
    return summary_id


def _saved_record_response(
    request: Request,
    form: FormDefinition,
    ptid: int,
    summary_id: int,
    *,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
    next_steps: list[str] | None = None,
    flow: str = "initial",
):
    if request.query_params.get("calendar_dialog") == "1":
        edit_url = (
            calendar_record_url(external_calendar_key, ptid, external_record_id)
            if external_calendar_key is not None and external_record_id is not None
            else summary_url(form.key, ptid, summary_id)
        )
        print_url = "" if external_record_id is not None or not form.printable else summary_url(
            form.key, ptid, summary_id, "print",
        )
        next_url = _step_url(edit_url, next_steps or [], flow) if next_steps else ""
        return JSONResponse({
            "summary_id": summary_id,
            "edit_url": edit_url,
            "print_url": print_url,
            **({"next_url": next_url} if next_url else {}),
        })
    destination = summary_url(form.key, ptid, summary_id, "print") if form.printable else summary_url(
        form.key, ptid, summary_id,
    )
    return RedirectResponse(destination, status_code=303)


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

    target = _wizard_target(ptid, summary_id, external_calendar_key, external_record_id, demo)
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
        if external_record_id is not None and summary_id is not None else {}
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
            if external_state:
                payload["external_state"] = external_state
            action = data.get("_wizard_action", "next")
            active = form_wizard.active_pages(layout, payload["values"])
            payload["values"] = form_wizard.active_values(layout, payload["values"], active)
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
                payload["original_active"] = [item.key for item in active]
                payload["asked_new"] = []
                payload["invalid_values"] = {}
                save_session(cur, payload)
            elif action == "back" and payload.get("stage") == "page":
                current_key = payload.get("current_page")
                page = active_by_key.get(current_key)
                current_index = next((i for i, item in enumerate(active) if item.key == current_key), None)
                if page is None or current_index is None:
                    return _wizard_conflict()
                if current_index > 0:
                    payload["current_page"] = active[current_index - 1].key
                payload["invalid_values"] = {}
                save_session(cur, payload)
            elif action == "next" and payload.get("stage") == "page":
                current_key = payload.get("current_page")
                page = active_by_key.get(current_key)
                if page is None:
                    return _wizard_conflict()
                parsed_values, parse_errors = _parse(
                    form,
                    data,
                    include_validation=False,
                    only_keys=set(page.input_keys),
                    prepare_input=False,
                    retain_invalid_values=True,
                )
                candidate_values = form_wizard.active_values(layout, payload["values"], active)
                candidate_values.update(parsed_values)
                candidate_values = form.prepare_input(candidate_values)
                external_values = payload.get("external_state", {})
                candidate_values = form.prepare_external_input(candidate_values, external_values)
                summary = store.get(summary_id) if summary_id is not None else None
                if summary_id is not None and summary is None:
                    return _wizard_conflict()
                imported_context = payload.get("import", {})
                imported = importer.Imported(
                    basic=imported_context.get("basic", {}),
                    diseases=imported_context.get("diseases", []),
                    warnings=imported_context.get("warnings", {}),
                    basic_warnings=imported_context.get("basic_warnings", {}),
                    disease_warnings=imported_context.get("disease_warnings", {}),
                ) if summary is None else None
                active_after = form_wizard.active_pages(layout, candidate_values)
                candidate_values = form_wizard.active_values(layout, candidate_values, active_after)
                page_after = next(item for item in active_after if item.key == page.key)
                parse_errors = form_wizard.errors_for_active_pages(parse_errors, active_after)
                validation_errors = form.validate(candidate_values)
                parse_errors.extend(
                    form_wizard.errors_for_active_pages(validation_errors, active_after)
                )
                trusted_provenance = _restore_calculated_fields(
                    form, candidate_values, imp=imported, summary=summary,
                )
                index = next(i for i, item in enumerate(active_after) if item.key == page.key)
                page_errors = form_wizard.errors_for_page(
                    parse_errors, page_after, tuple(active_after[index + 1:]),
                )
                payload["values"] = candidate_values
                payload["invalid_values"] = form_wizard.restrict_answers(
                    layout, parsed_values, active_after,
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
                    payload["modified"] = payload.get("modified", False) or candidate_values != payload.get("baseline_values", {})
                    payload["invalid_values"] = {}
                    if payload.get("flow") == "change":
                        asked = set(payload.get("asked_new", []))
                        if page.key not in payload.get("original_active", []):
                            asked.add(page.key)
                        next_page = next((item for item in active_after
                                          if item.key not in payload.get("original_active", [])
                                          and item.key not in asked), None)
                        payload["asked_new"] = list(asked)
                    else:
                        current_index = next(i for i, item in enumerate(active_after) if item.key == page.key)
                        next_page = active_after[current_index + 1] if current_index + 1 < len(active_after) else None
                    payload["stage"] = "page" if next_page else "review"
                    payload["current_page"] = next_page.key if next_page else None
                    save_session(cur, payload)
            elif action == "confirm" and payload.get("stage") == "review":
                saved_active = form_wizard.active_pages(layout, payload["values"])
                saved_values = form_wizard.active_values(layout, payload["values"], saved_active)
                summary = store.get(summary_id) if summary_id is not None else None
                if summary_id is not None and summary is None:
                    return _wizard_conflict()
                imported_context = payload.get("import", {})
                imported = importer.Imported(
                    basic=imported_context.get("basic", {}),
                    diseases=imported_context.get("diseases", []),
                    warnings=imported_context.get("warnings", {}),
                    basic_warnings=imported_context.get("basic_warnings", {}),
                    disease_warnings=imported_context.get("disease_warnings", {}),
                ) if summary is None else None
                page_field_keys = {key for page in form_wizard.pages(layout) for key in page.all_keys}
                values = {key: value for key, value in saved_values.items() if key not in page_field_keys}
                answers = form_wizard.form_data(layout, form_wizard.raw_values(layout, saved_values))
                trusted_provenance: dict[str, Any] = {}
                confirm_errors = FormErrors()
                first_error_page = None
                for original_page in form_wizard.pages(layout):
                    active_before = form_wizard.active_pages(layout, values)
                    page = next((item for item in active_before if item.key == original_page.key), None)
                    if page is None:
                        continue
                    parsed_values, parse_errors = _parse(
                        form, answers, include_validation=False,
                        only_keys=set(page.input_keys), prepare_input=False,
                        retain_invalid_values=True,
                    )
                    candidate_values = dict(values)
                    candidate_values.update(parsed_values)
                    candidate_values = form.prepare_input(candidate_values)
                    candidate_values = form.prepare_external_input(
                        candidate_values, payload.get("external_state", {}),
                    )
                    active_after = form_wizard.active_pages(layout, candidate_values)
                    candidate_values = form_wizard.active_values(layout, candidate_values, active_after)
                    page_errors = form_wizard.errors_for_active_pages(parse_errors, active_after)
                    page_errors.extend(
                        form_wizard.errors_for_active_pages(form.validate(candidate_values), active_after)
                    )
                    trusted_provenance.update(_restore_calculated_fields(
                        form, candidate_values, imp=imported, summary=summary,
                    ))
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
                        current_active = form_wizard.active_pages(layout, current_values)
                        payload["values"] = form_wizard.active_values(layout, current_values, current_active)
                        payload["stage"] = "page"
                        payload["current_page"] = error_page.key
                        payload["flow"] = "normal"
                        payload["invalid_values"] = form_wizard.restrict_answers(
                            layout,
                            parsed_values if error_page.key == page.key and page_errors else {},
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
                    values = form_wizard.active_values(layout, candidate_values, active_after)
                    confirm_errors = page_errors

                if first_error_page is None:
                    active = form_wizard.active_pages(layout, values)
                    if confirm_errors:
                        payload["values"] = values
                        save_session(cur, payload)
                        render_errors = confirm_errors
                    else:
                        active_values = form_wizard.active_values(layout, values, active)
                        if summary is None:
                            provenance = _matching_provenance(
                                form, active_values, payload.get("provenance_state", {}),
                                recorded_on=active_values.get("written_on"),
                            )
                            snapshot = payload["snapshot"]
                        else:
                            provenance = _saved_provenance(form, active_values, summary)
                            snapshot = summary["imedic_snapshot"]
                        provenance.update(trusted_provenance)
                        baseline_values = payload.get("baseline_values", {}) if summary is None else summary["field_values"]
                        active_keys = set(active_values)
                        provenance = {key: item for key, item in provenance.items() if key in active_keys}
                        _preserve_unknown_checks(form, active_values, provenance, baseline_values)
                        if demo:
                            demo_answers = [
                                (field.label, _wizard_display_value(field, active_values.get(field.key)))
                                for page in active
                                for field in page.group.fields if field.key in page.field_keys
                            ]
                        else:
                            try:
                                saved_id = _persist_form_record(
                                    form, ptid, active_values, snapshot, provenance,
                                    summary_id=summary_id, external_record_id=external_record_id, cursor=cur,
                                )
                            except store.ExternalRecordExists:
                                return PlainTextResponse(
                                    "この予定の帳票は別の入力で保存されました。閉じて予定を開き直してください。",
                                    status_code=409,
                                )
                        wizard_store.delete(cur, wizard_id, browser_id)
                        was_saved = True
            else:
                return _wizard_conflict()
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
    ptid: int,
    *,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
):
    """共通の新規作成経路。外部予定は識別子と取得元だけを追加する。"""
    data = await request.form()
    if form.wizard:
        return _wizard_post(
            request, form, ptid, None, data,
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
        )
    resolved_form = _resolved_input_layout(form)
    if request.query_params.get("calendar_dialog") == "1":
        step_key, _, _ = _validate_step_request(request, resolved_form, {})
        if step_key is not None:
            raise HTTPException(404, "保存済みの帳票がありません。")
    try:
        imp = (
            _fetch_for_form(form, ptid, external_record_id=external_record_id)
            if external_record_id is not None else _fetch_for_form(form, ptid)
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except psycopg2.Error:
        return PlainTextResponse(
            "i-MEDIC から予定の情報を取得できませんでした。入力内容は保持されています。"
            "接続を確認して、もう一度保存してください。",
            status_code=503,
        )

    excluded_step_fields = {
        field.key
        for groups in _step_groups(resolved_form).values()
        for group in groups for field in group.fields
    } if request.query_params.get("calendar_dialog") == "1" else set()
    values, errors = _parse(
        form, data, include_validation=False, excluded_keys=excluded_step_fields,
    )
    external_state = (
        _external_record_state(form, ptid, external_record_id, imported=imp)
        if external_record_id is not None else {}
    )
    values = form.prepare_external_input(values, external_state)
    submitted_state = _decode_provenance_state(data.get("_provenance_state"))
    trusted_provenance = _restore_calculated_fields(
        form, values, imp=imp,
    )
    errors.extend(form.validate(values))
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
    if errors:
        extra_refs = _prefill_writer(request, {}, {}, form=form)
        return _render_form(
            request, form, ptid, values, errors, imp=imp, origin=origin,
            provenance=provenance, extra_refs=extra_refs,
            provenance_baseline=baseline_values,
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
            external_state=external_state,
        )

    try:
        summary_id = _persist_form_record(
            form, ptid, values, _snapshot(imp), provenance,
            external_record_id=external_record_id,
        )
    except store.ExternalRecordExists:
        return PlainTextResponse(
            "この予定の帳票は別の入力で保存されました。閉じて予定を開き直してください。",
            status_code=409,
        )
    next_steps = _active_step_keys(resolved_form, values) if request.query_params.get("calendar_dialog") == "1" else None
    return _saved_record_response(
        request, form, ptid, summary_id,
        external_calendar_key=external_calendar_key, external_record_id=external_record_id,
        next_steps=next_steps,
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
        target = _wizard_target(ptid, summary_id, external_calendar_key, external_record_id)
        session = _wizard_session(request, form, target)
        return _render_wizard(request, form, *session) if session else _wizard_conflict()
    step_key, _, _ = _validate_step_request(request, _resolved_input_layout(form), values)
    provenance = dict(s.get("field_provenance") or {})
    provenance.update(_restore_calculated_fields(form, values, summary=s))
    origin = {key: item.get("origin", "") for key, item in provenance.items()}
    if form.wizard:
        return _start_wizard(
            request, form, ptid, values, summary=s, origin=origin, provenance=provenance,
            external_calendar_key=external_calendar_key, external_record_id=external_record_id,
            external_state=external_state,
        )
    return _render_form(
        request, form, ptid, values, FormErrors(), summary=s, origin=origin,
        provenance=provenance, external_calendar_key=external_calendar_key,
        external_record_id=external_record_id,
        external_state=external_state,
        step_key=step_key,
    )


async def _update_form_record(
    request: Request,
    form: FormDefinition,
    ptid: int,
    summary_id: int,
    *,
    external_calendar_key: str | None = None,
    external_record_id: str | None = None,
):
    s = _owned(form, ptid, summary_id)
    if external_record_id is not None and (
        not s or s.get("external_record_ptid") != ptid or s.get("external_record_id") != external_record_id
    ):
        raise HTTPException(404, "帳票が見つかりません。")
    if not s:
        return _to_resident(ptid)

    data = await request.form()
    if form.wizard:
        return _wizard_post(
            request, form, ptid, summary_id, data,
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
        )
    resolved_form = _resolved_input_layout(form)
    previous_values = dict(s["field_values"])
    step_key, pending_steps, step_flow = _validate_step_request(
        request, resolved_form, previous_values,
    )
    external_state = (
        _read_external_record_state(form, ptid, external_record_id)
        if external_record_id is not None else {}
    )
    if step_key is None:
        values, errors = _parse(form, data, include_validation=False)
    else:
        layout_values = {**previous_values, "_is_cancelled": bool(external_state.get("cancelled"))}
        hidden_fields = {
            key for key, field in resolved_form.all_fields.items()
            if field.visible_when and not field.visible_when(layout_values)
        }
        stage_fields = _step_field_keys(
            _step_groups(resolved_form)[step_key], layout_values,
            inactive_fields=form.inactive_fields(previous_values),
            hidden_fields=hidden_fields,
        )
        submitted, errors = _parse(
            form, data, include_validation=False, only_keys=stage_fields, prepare_input=False,
        )
        values = dict(previous_values)
        values.update(submitted)
        values = form.prepare_input(values)
    values = form.prepare_external_input(values, external_state)
    trusted_provenance = _restore_calculated_fields(form, values, summary=s)
    errors.extend(form.validate(values))
    provenance = _saved_provenance(form, values, s, errors)
    provenance.update(trusted_provenance)
    _preserve_unknown_checks(form, values, provenance, s["field_values"])
    origin = {key: item.get("origin", "") for key, item in provenance.items()}
    if errors:
        return _render_form(
            request, form, ptid, values, errors, summary=s, origin=origin,
            provenance=provenance, provenance_baseline=s["field_values"],
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
            external_state=external_state,
            step_key=step_key,
        )

    active_steps = _active_step_keys(resolved_form, values)
    if step_key is not None and step_key not in active_steps:
        raise HTTPException(409, "予定の状態が変わったため、入力ステップを保存できませんでした。")

    # 基本情報・病名・表示専用項目は作成時点の控えを保つ。
    _persist_form_record(form, ptid, values, s["imedic_snapshot"], provenance, summary_id=summary_id)
    if request.query_params.get("calendar_dialog") == "1":
        if step_key is not None:
            next_steps = [key for key in pending_steps[1:] if key in active_steps]
            flow = step_flow
        else:
            next_steps = _newly_activated_empty_steps(resolved_form, previous_values, values)
            flow = "edit"
    else:
        next_steps = None
        flow = "initial"
    return _saved_record_response(
        request, form, ptid, summary_id,
        external_calendar_key=external_calendar_key, external_record_id=external_record_id,
        next_steps=next_steps, flow=flow,
    )


@app.api_route(
    "/calendars/{calendar_key}/records/{ptid}/{record_id}",
    methods=["GET", "POST"],
    response_class=HTMLResponse,
)
async def calendar_external_record(request: Request, calendar_key: str, ptid: int, record_id: str):
    if request.query_params.get("calendar_dialog") != "1":
        raise HTTPException(404, "外部予定の帳票はカレンダーから開いてください。")
    _, form = _external_calendar_form(calendar_key)
    existing = store.by_external_key(form.key, ptid, record_id)
    if request.method == "GET":
        if existing:
            external_state = _read_external_record_state(form, ptid, record_id)
            return _edit_form_record(
                request, form, ptid, existing["id"], external_calendar_key=calendar_key,
                external_record_id=record_id, external_state=external_state,
            )
        _validate_step_request(request, _resolved_input_layout(form), {})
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
    if existing:
        return PlainTextResponse(
            "この予定の帳票は別の入力で保存されました。閉じて予定を開き直してください。",
            status_code=409,
        )
    return await _create_form_record(
        request, form, ptid, external_calendar_key=calendar_key,
        external_record_id=record_id,
    )


def _register_form_routes(slug: str, form_key: str) -> None:
    f = FORM_DEFINITIONS[form_key]

    def pick(request: Request):
        return _picker(request, title=f"{f.title} 新規作成", crumb=f.title, lead="利用者を選ぶと、入力画面を開きます",
                       href_base=f"/{slug}/", extra_label="前回の記載日", extra=store.last_written(form_key))

    def new(request: Request, ptid: int, base: int | None = None, blank: bool = False):
        return _new_summary(request, f, ptid, base, blank)

    async def create(request: Request, ptid: int):
        if f.calendar_only_creation and request.query_params.get("calendar_dialog") != "1":
            raise HTTPException(404, "この帳票はカレンダーから登録してください。")
        return await _create_form_record(request, f, ptid)

    def edit(request: Request, ptid: int, summary_id: int):
        return _edit_form_record(request, f, ptid, summary_id)

    async def update(request: Request, ptid: int, summary_id: int):
        return await _update_form_record(request, f, ptid, summary_id)

    def show(request: Request, ptid: int, summary_id: int):
        s = _owned(f, ptid, summary_id)
        if not s:
            return _to_resident(ptid)
        external_record_id = s.get("external_record_id")
        if external_record_id is not None and f.fetch_external_state is not None:
            external_state = _read_external_record_state(f, ptid, external_record_id)
            if external_state.get("cancelled"):
                raise HTTPException(409, "取消された入所・SS の予定は印刷できません。")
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

    if f.fetch_external_import is not None:
        if f.printable:
            app.add_api_route(
                f"/{slug}/{{ptid}}/{{summary_id}}/print", show, methods=["GET"],
                response_class=HTMLResponse, name=f"{slug}_print",
            )
        return

    if not f.calendar_only_creation:
        app.add_api_route(f"/{slug}/", pick, methods=["GET"], response_class=HTMLResponse, name=f"{slug}_pick")
        app.add_api_route(f"/{slug}/{{ptid}}", new, methods=["GET"], response_class=HTMLResponse, name=f"{slug}_new")
    app.add_api_route(f"/{slug}/{{ptid}}", create, methods=["POST"], name=f"{slug}_create")
    app.add_api_route(f"/{slug}/{{ptid}}/{{summary_id}}", edit, methods=["GET"], response_class=HTMLResponse, name=f"{slug}_edit")
    app.add_api_route(f"/{slug}/{{ptid}}/{{summary_id}}", update, methods=["POST"], name=f"{slug}_update")
    if f.printable:
        app.add_api_route(f"/{slug}/{{ptid}}/{{summary_id}}/print", show, methods=["GET"], response_class=HTMLResponse, name=f"{slug}_print")


for _slug, _form_key in FORM_SLUGS.items():
    _register_form_routes(_slug, _form_key)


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
    target = _wizard_target(0, None, None, None, True)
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


@app.get("/styleguide", response_class=HTMLResponse)
def styleguide(request: Request):
    """色・文字・部品の見本。新しいページはここにある部品で組み立てる。"""
    example = PrintNode(
        "admission-notes",
        label="備考：",
        value_key="notes",
    )
    return templates.TemplateResponse(request, "styleguide.html", {
        "tokens": _design_tokens(),
        "print_example": example,
        "print_example_values": {"notes": "印刷項目の値"},
    })
