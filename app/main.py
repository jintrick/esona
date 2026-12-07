"""帳票アプリ本体（FastAPI）。

起動:  .venv\\Scripts\\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import datetime as dt
import json
import math
import unicodedata
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
import psycopg2
from starlette.datastructures import FormData

from app import (
    config,
    db,
    importer,
    store,
)
from app.calendars import CALENDARS, CalendarDefinition, ImedicCalendarDefinition, calendar_month
from app.doctype import FORM_DEFINITIONS, FORM_SLUGS, SLUG_OF
from app.db.migrations import LEGACY_BLOOD_PRESSURE_FIELD_KEYS, LEGACY_BLOOD_PRESSURE_RAW_KEY
from app.forms import input_layout, population, print_layout, wizard
from app.forms.definition import FormDefinition, FormHooks
from app.forms.form_schema import ALL_DAY_TIME_SLOTS, FieldDefinition, FormSchema
from app.forms.print_layout import PrintNode
from app.forms.provenance import format_source_for_field
from app.forms.records import (
    imported_source as _imported_source,
    restore_calculated_fields as _restore_calculated_fields,
    snapshot as _snapshot,
)
from app.forms.printing import _ymd, display, format_print_date, format_short_time, wareki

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
) -> tuple[dict[str, Any], dict[str, str]]:
    """送信された入力値を項目定義に照らして検証し、保存用の値にする。"""
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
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
                errors[f.key] = f"{f.maxlen}字以内で入力してください（現在 {len(custom)}字）。"
            values[f.key] = custom or None
            continue
        if raw == "":
            values[f.key] = None
            continue
        if f.kind == "choice":
            if raw not in f.options:
                errors[f.key] = "選択肢にない値です。"
                continue
            values[f.key] = raw
        elif f.kind == "number":
            try:
                num = float(raw)
                if not math.isfinite(num):
                    raise ValueError
            except ValueError:
                errors[f.key] = "数値で入力してください。"
                continue
            values[f.key] = int(num) if num.is_integer() else num
        elif f.kind == "date":
            try:
                values[f.key] = dt.date.fromisoformat(raw).isoformat()
            except ValueError:
                errors[f.key] = "日付の形式が正しくありません。"
        elif f.kind == "month":
            try:
                parsed = dt.date.fromisoformat(f"{raw}-01")
                values[f.key] = parsed.strftime("%Y-%m")
            except ValueError:
                errors[f.key] = "年月の形式が正しくありません。"
        elif f.kind == "time":
            try:
                values[f.key] = dt.time.fromisoformat(raw).strftime("%H:%M")
            except ValueError:
                errors[f.key] = "時刻の形式が正しくありません。"
        else:
            if f.maxlen and len(raw) > f.maxlen:
                errors[f.key] = f"{f.maxlen}字以内で入力してください（現在 {len(raw)}字）。"
            values[f.key] = raw
    if prepare_input:
        values = form.prepare_input(values)
    if include_validation:
        errors.update(form.validate(values))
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


def _wizard_sample_form() -> FormDefinition:
    schema = FormSchema(
        key="wizard_sample",
        title="ウィザードの見本",
        revised="2026-12-07",
        fields=(
            FieldDefinition(
                "transport_method", "送迎方法", kind="choice", options=("家族", "公用車"),
            ),
            FieldDefinition("destination", "迎え先", maxlen=80),
        ),
    )
    def validate_sample(values: dict[str, Any]) -> dict[str, str]:
        errors: dict[str, str] = {}
        if values.get("transport_method") == "公用車" and not values.get("destination"):
            errors["destination"] = "迎え先を入力してください。"
        if values.get("destination") == "確認エラー":
            errors["transport_method"] = "送迎方法を確認してください。"
            errors["_form"] = "帳票全体を確認してください。"
        return errors

    return FormDefinition(
        schema=schema,
        show_resident_basic=False,
        input_sections=(input_layout.Section("", (
            input_layout.Group("送迎方法", (input_layout.Control("transport_method"),)),
            input_layout.Group(
                "迎え先", (input_layout.Control("destination"),),
                hint="「確認エラー」と入力すると、確定時の誤り一覧を確認できます。",
                visible_when=input_layout.ValueCondition((
                    ("transport_method", ("公用車",)),
                )),
            ),
        )),),
        hooks=FormHooks(validate_input=validate_sample),
        wizard=True,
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


def _wizard_post_state(
    form: FormDefinition,
    layout: input_layout.InputForm,
    data: FormData,
    external_state: dict[str, Any],
) -> tuple[str, dict[str, Any], dict[str, Any], str, tuple[str, ...], bool]:
    action = str(data.get("_wizard_action") or "")
    if action not in {"next", "back", "change", "confirm"}:
        raise HTTPException(400, "ウィザードの操作を確認できませんでした。")
    try:
        raw = wizard.normalize_raw_values(layout, json.loads(str(data.get("_wizard_values") or "{}")))
        baseline = wizard.normalize_raw_values(layout, json.loads(str(data.get("_wizard_baseline") or "{}")))
        old_path_data = json.loads(str(data.get("_wizard_old_path") or "{}"))
    except (TypeError, ValueError) as error:
        raise HTTPException(400, "入力内容を読み取れませんでした。") from error
    old_path = old_path_data.get("pages", []) if isinstance(old_path_data, dict) else []
    return_review = bool(old_path_data.get("return_review")) if isinstance(old_path_data, dict) else False
    page_key = str(data.get("_wizard_page") or "")
    all_pages = wizard.pages(layout)
    current_page = next((page for page in all_pages if page.key == page_key), None)
    if action in {"next", "back"}:
        if current_page is None:
            raise HTTPException(400, "入力ページを確認できませんでした。")
        seed_values, _ = _parse(form, wizard.form_data(layout, raw), include_validation=False)
        seed_values = form.prepare_external_input(seed_values, external_state)
        layout_values = {**seed_values, "_is_cancelled": bool(external_state.get("cancelled"))}
        hidden_fields = {
            key for key, field in layout.all_fields.items()
            if field.visible_when and not field.visible_when(layout_values)
        }
        raw = wizard.merge_posted_page(
            layout, raw, current_page, data,
            inactive_fields=form.inactive_fields(seed_values),
            hidden_fields=hidden_fields,
        )
    if not isinstance(old_path, list):
        old_path = []
    valid_page_keys = {page.key for page in all_pages}
    old_path = tuple(key for key in old_path if isinstance(key, str) and key in valid_page_keys)
    return action, raw, baseline, page_key, old_path, return_review


def _wizard_page_errors(
    layout: input_layout.InputForm,
    page_key: str,
    errors: dict[str, str],
) -> dict[str, str]:
    page = next((item for item in wizard.pages(layout) if item.key == page_key), None)
    if page is None:
        return {}
    keys = {field.key for field in page.group.fields}
    return {key: message for key, message in errors.items() if key in keys}


def _wizard_transition(
    layout: input_layout.InputForm,
    values: dict[str, Any],
    page_key: str,
    action: str,
    old_path: tuple[str, ...],
    return_review: bool,
    errors: dict[str, str],
    external_state: dict[str, Any] | None = None,
) -> tuple[str, tuple[str, ...], bool]:
    all_pages = wizard.pages(layout)
    layout_values = {**values, "_is_cancelled": bool((external_state or {}).get("cancelled"))}
    active = wizard.active_pages(all_pages, layout_values)
    active_keys = tuple(page.key for page in active)
    if action == "change":
        if page_key not in active_keys:
            raise HTTPException(409, "この入力ページは現在利用できません。")
        return page_key, active_keys, True
    if action == "confirm":
        return "review", active_keys, False
    if page_key not in active_keys:
        raise HTTPException(409, "この入力ページは現在利用できません。")
    if action == "back":
        previous = wizard.previous_page(active, page_key)
        return (previous.key if previous else page_key), old_path, return_review
    if errors:
        return page_key, old_path, return_review
    next_old_path = old_path
    if return_review:
        visited = set(old_path)
        visited.add(page_key)
        next_old_path = tuple(page.key for page in active if page.key in visited)
        following = next((page for page in active if page.key not in visited), None)
    else:
        following = wizard.first_page_after(active, page_key)
    return (following.key if following else "review"), next_old_path, return_review


@dataclass(frozen=True)
class WizardSubmission:
    action: str
    values: dict[str, Any]
    errors: dict[str, str]
    page_errors: dict[str, str]
    provenance: dict[str, dict[str, Any]]
    raw_values: dict[str, Any]
    baseline: dict[str, Any]
    page_key: str
    old_path: tuple[str, ...]
    return_review: bool

    @property
    def confirmed(self) -> bool:
        return self.action == "confirm"

    def render_args(self) -> dict[str, Any]:
        return {
            "wizard_page_key": self.page_key,
            "wizard_values": self.raw_values,
            "wizard_baseline": self.baseline,
            "wizard_old_path": self.old_path,
            "wizard_return_review": self.return_review,
        }


def _prepare_wizard_submission(
    form: FormDefinition,
    layout: input_layout.InputForm,
    data: FormData,
    external_state: dict[str, Any],
    *,
    imp: importer.Imported | None = None,
    summary: dict[str, Any] | None = None,
) -> WizardSubmission:
    action, raw, baseline, page_key, old_path, return_review = _wizard_post_state(
        form, layout, data, external_state,
    )
    values, errors, provenance, normalized = _prepare_wizard_values(
        form, layout, raw, data, external_state, imp=imp, summary=summary,
    )
    page_errors = errors if action == "confirm" else _wizard_page_errors(
        layout, page_key, errors,
    ) if action == "next" else {}
    target_page, next_old_path, next_return_review = _wizard_transition(
        layout, values, page_key, action, old_path, return_review, page_errors, external_state,
    )
    if action == "change":
        next_return_review = True
    return WizardSubmission(
        action=action,
        values=values,
        errors=errors,
        page_errors=page_errors,
        provenance=provenance,
        raw_values=normalized,
        baseline=baseline,
        page_key=target_page,
        old_path=next_old_path,
        return_review=next_return_review,
    )


def _wizard_review_submission(
    submission: WizardSubmission,
    form: FormDefinition,
    values: dict[str, Any],
    errors: dict[str, str],
) -> WizardSubmission:
    return WizardSubmission(
        action="confirm",
        values=values,
        errors=errors,
        page_errors=errors,
        provenance=submission.provenance,
        raw_values=wizard.raw_values(form, values),
        baseline=submission.baseline,
        page_key="review",
        old_path=submission.old_path,
        return_review=False,
    )


def _wizard_review_errors(
    layout: input_layout.InputForm,
    pages: tuple[wizard.Page, ...],
    hidden_fields: set[str],
    errors: dict[str, str],
) -> list[dict[str, str | None]]:
    page_by_field = {
        field.key: page.key
        for page in pages
        for field in page.group.fields
        if field.input_visible and field.key not in hidden_fields
    }
    pages_by_message: dict[str, set[str]] = {}
    global_messages: set[str] = set()
    for key, message in errors.items():
        page_key = page_by_field.get(key)
        if page_key is None:
            global_messages.add(message)
        else:
            pages_by_message.setdefault(message, set()).add(page_key)

    result: list[dict[str, str | None]] = []
    emitted_global: set[str] = set()
    for key, message in errors.items():
        page_key = page_by_field.get(key)
        spans_pages = len(pages_by_message.get(message, ())) > 1
        if page_key is None or spans_pages or message in global_messages:
            if message not in emitted_global:
                result.append({"key": None, "page": None, "label": None, "message": message})
                emitted_global.add(message)
            continue
        field = layout.schema.all_fields[key]
        result.append({"key": key, "page": page_key, "label": field.label, "message": message})
    return result


def _prepare_wizard_values(
    form: FormDefinition,
    layout: input_layout.InputForm,
    raw: dict[str, Any],
    data: FormData,
    external_state: dict[str, Any],
    *,
    imp: importer.Imported | None = None,
    summary: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, str], dict[str, dict[str, Any]], dict[str, Any]]:
    values, errors = _parse(form, wizard.form_data(layout, raw), include_validation=False)
    values = form.prepare_external_input(values, external_state)
    trusted = _restore_calculated_fields(form, values, imp=imp, summary=summary)
    submitted_state = _decode_provenance_state(data.get("_provenance_state"))
    if summary is None:
        for field in form.schema.fields:
            entry = submitted_state.get(field.key)
            if field.kind == "calculated" and field.key in form.source_keys and isinstance(entry, dict):
                values[field.key] = entry.get("value")
                trusted.pop(field.key, None)
    layout_values = {**values, "_is_cancelled": bool(external_state.get("cancelled"))}
    all_pages = wizard.pages(layout)
    active = wizard.active_pages(all_pages, layout_values)
    active_keys = {page.key for page in active}
    inactive_pages = tuple(page for page in all_pages if page.key not in active_keys)
    active_field_keys = {field.key for page in active for field in page.group.fields}
    inactive_field_keys = {
        field.key for page in inactive_pages for field in page.group.fields
        if field.key not in active_field_keys
    }
    wizard.clear_inactive_values(layout, inactive_pages, values)
    if summary is None:
        provenance = _matching_provenance(
            form, values, submitted_state, errors=errors, recorded_on=values.get("written_on"),
        )
        provenance.update(trusted)
        provenance_baseline = {
            key: entry.get("value")
            for key, entry in submitted_state.items() if isinstance(entry, dict)
        }
        _preserve_unknown_checks(form, values, provenance, provenance_baseline)
    else:
        provenance = _saved_provenance(form, values, summary, errors)
        provenance.update(trusted)
        _preserve_unknown_checks(form, values, provenance, summary["field_values"])
    errors.update(form.validate(values))
    errors = {key: message for key, message in errors.items() if key not in inactive_field_keys}
    for key in errors:
        if key not in raw or key not in layout.all_fields:
            continue
        field = layout.all_fields[key]
        submitted = raw[key]
        if field.kind == "multi":
            values[key] = submitted if isinstance(submitted, list) else []
        elif field.kind == "check":
            values[key] = submitted == "1"
        elif field.kind == "choice" and field.allow_custom_choice and submitted == "__custom__":
            values[key] = raw.get(f"{key}_custom") or None
        else:
            values[key] = submitted
    normalized = wizard.raw_values(layout, values)
    for key in errors:
        if key in raw:
            normalized[key] = raw[key]
            for suffix in ("_custom", "_enabled"):
                companion = f"{key}{suffix}"
                if companion in raw:
                    normalized[companion] = raw[companion]
    return values, errors, provenance, normalized


def _wizard_form_data(layout: input_layout.InputForm, raw: dict[str, Any], posted: FormData) -> FormData:
    result = FormData(list(wizard.form_data(layout, raw).multi_items()))
    provenance_state = posted.get("_provenance_state")
    if provenance_state is not None:
        return FormData([*result.multi_items(), ("_provenance_state", str(provenance_state))])
    return result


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
    errors: dict[str, str] | None = None,
    recorded_on: Any = None,
) -> dict[str, dict[str, Any]]:
    state = _decode_provenance_state(raw)
    provenance: dict[str, dict[str, Any]] = {}
    errors = errors or {}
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
        if field.key in errors:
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
                      errors: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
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


def _render_form(request: Request, form: FormDefinition, ptid: int, values: dict[str, Any], errors: dict[str, str], *,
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
                 wizard_page_key: str | None = None,
                 wizard_values: dict[str, Any] | None = None,
                 wizard_baseline: dict[str, Any] | None = None,
                 wizard_old_path: tuple[str, ...] | None = None,
                 wizard_return_review: bool = False,
                 wizard_demo: bool = False) -> HTMLResponse:
    """入力画面。新規作成は取り込んだ最新値（imp）を、既存の編集は保存時点の控え（summary）を表示する。"""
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
    wizard_demo_dialog = request.query_params.get("wizard_dialog") == "1"
    calendar_dialog = request.query_params.get("calendar_dialog") == "1" or wizard_demo_dialog
    hide_step_groups = calendar_dialog and summary is None and step_key is None
    groups_by_step = _step_groups(resolved_form)
    step_label = next((
        group.label for group in groups_by_step.get(step_key or "", ())
        if _visible_group(group, values)
    ), "")
    external_state = external_state or {}
    external_cancelled = bool(external_state.get("cancelled"))
    layout_values = {**values, "_is_cancelled": external_cancelled}
    hidden_fields = {
        key for key, field in resolved_form.all_fields.items()
        if field.visible_when and not field.visible_when(layout_values)
    }
    wizard_pages = wizard.pages(resolved_form) if resolved_form.wizard else ()
    wizard_active_pages = wizard.active_pages(wizard_pages, layout_values) if resolved_form.wizard else ()
    wizard_current_page = None
    wizard_review = False
    wizard_value_state: dict[str, Any] = {}
    wizard_baseline_state: dict[str, Any] = {}
    wizard_path = tuple(page.key for page in wizard_active_pages)
    wizard_review_groups: list[dict[str, Any]] = []
    wizard_review_error_items: list[dict[str, str | None]] = []
    if resolved_form.wizard:
        wizard_value_state = wizard_values if wizard_values is not None else wizard.raw_values(resolved_form, values)
        wizard_baseline_state = wizard_baseline if wizard_baseline is not None else dict(wizard_value_state)
        if wizard_page_key is None:
            wizard_page_key = "review" if summary is not None else (
                wizard_active_pages[0].key if wizard_active_pages else "review"
            )
        wizard_review = wizard_page_key == "review"
        wizard_current_page = next(
            (page for page in wizard_active_pages if page.key == wizard_page_key), None,
        )
        if wizard_current_page is None and not wizard_review:
            wizard_current_page = wizard_active_pages[0] if wizard_active_pages else None
            wizard_page_key = wizard_current_page.key if wizard_current_page else "review"
            wizard_review = wizard_current_page is None
        step_label = "入力内容の確認" if wizard_review else (
            wizard_current_page.group.label if wizard_current_page else "入力"
        )
        if wizard_review:
            wizard_review_error_items = _wizard_review_errors(
                resolved_form, wizard_active_pages, hidden_fields, errors,
            )
            for page in wizard_active_pages:
                shown_fields = [
                    field for field in page.group.fields
                    if field.key not in hidden_fields and field.input_visible
                    and (field.visible_when is None or field.visible_when(layout_values))
                ]
                wizard_review_groups.append({
                    "key": page.key,
                    "label": page.group.label,
                    "fields": [
                        (field.label, display(field, values.get(field.key)))
                        for field in shown_fields
                    ],
                })
    rendered_field_keys = set()
    for section in resolved_form.sections:
        for group in section.groups:
            if resolved_form.wizard:
                include_group = group is (wizard_current_page.group if wizard_current_page else None)
                include_group = include_group or (calendar_dialog and group.header)
            elif step_key is not None:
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
        form_action_path = request.url.path if wizard_demo_dialog else (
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
        "wizard_demo_dialog": wizard_demo_dialog,
        "form_action": form_action,
        "step_key": step_key or "", "step_label": step_label,
        "is_step_form": step_key is not None,
        "wizard_enabled": resolved_form.wizard,
        "wizard_page": wizard_page_key or "",
        "wizard_current_page": wizard_current_page,
        "wizard_has_previous": bool(
            wizard_current_page and wizard_active_pages.index(wizard_current_page) > 0
        ),
        "wizard_review": wizard_review,
        "wizard_review_errors": wizard_review_error_items,
        "wizard_demo": wizard_demo,
        "wizard_review_groups": wizard_review_groups,
        "wizard_values_json": wizard.json_values(wizard_value_state) if resolved_form.wizard else "",
        "wizard_baseline_json": wizard.json_values(wizard_baseline_state) if resolved_form.wizard else "",
        "wizard_old_path_json": wizard.json_values({
            "pages": wizard_old_path if wizard_old_path is not None else wizard_path,
            "return_review": wizard_return_review,
        }) if resolved_form.wizard else "",
        "wizard_return_review": wizard_return_review,
        "wizard_dirty": resolved_form.wizard and wizard_value_state != wizard_baseline_state,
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
    }
    if imp is not None or form.hooks.input_context is not None:
        try:
            context.update(form.input_context())
        except psycopg2.Error:
            # 保存済み帳票は、候補マスタが読めないときも自由入力で修正できる。
            if imp is not None:
                raise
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
    return _render_form(request, f, ptid, values, {}, imp=imp, origin=origin, offers=offers,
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
    if not resolved_form.wizard:
        values, errors = _parse(
            form, data, include_validation=False, excluded_keys=excluded_step_fields,
        )
    external_state = (
        _external_record_state(form, ptid, external_record_id, imported=imp)
        if external_record_id is not None else {}
    )
    wizard_submission: WizardSubmission | None = None
    if resolved_form.wizard:
        wizard_submission = _prepare_wizard_submission(
            form, resolved_form, data, external_state, imp=imp,
        )
        if not wizard_submission.confirmed:
            origin = {key: item.get("origin", "") for key, item in wizard_submission.provenance.items()}
            extra_refs = _prefill_writer(request, {}, {}, form=form)
            submitted_state = _decode_provenance_state(data.get("_provenance_state"))
            provenance_baseline = {
                key: item.get("value") for key, item in submitted_state.items()
                if isinstance(item, dict)
            }
            return _render_form(
                request, form, ptid, wizard_submission.values, wizard_submission.page_errors,
                imp=imp, origin=origin, provenance=wizard_submission.provenance,
                provenance_baseline=provenance_baseline,
                extra_refs=extra_refs, external_calendar_key=external_calendar_key,
                external_record_id=external_record_id, external_state=external_state,
                **wizard_submission.render_args(),
            )
        data = _wizard_form_data(resolved_form, wizard_submission.raw_values, data)
        values, errors = _parse(form, data, include_validation=False)
    values = form.prepare_external_input(values, external_state)
    submitted_state = _decode_provenance_state(data.get("_provenance_state"))
    trusted_provenance = _restore_calculated_fields(
        form, values, imp=imp,
    )
    if resolved_form.wizard:
        for field in form.schema.fields:
            submitted = submitted_state.get(field.key)
            if field.kind == "calculated" and field.key in form.source_keys and isinstance(submitted, dict):
                values[field.key] = submitted.get("value")
                trusted_provenance.pop(field.key, None)
    errors.update(form.validate(values))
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
        if wizard_submission:
            wizard_submission = _wizard_review_submission(
                wizard_submission, resolved_form, values, errors,
            )
        return _render_form(
            request, form, ptid, values, errors, imp=imp, origin=origin,
            provenance=provenance, extra_refs=extra_refs,
            provenance_baseline=baseline_values,
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
            external_state=external_state,
            **(wizard_submission.render_args() if wizard_submission else {}),
        )

    try:
        if external_record_id is None:
            summary_id = store.create(
                form.key, ptid, values, _snapshot(imp), provenance,
            )
        else:
            summary_id = store.create(
                form.key, ptid, values, _snapshot(imp), provenance,
                external_record_id=external_record_id,
            )
    except store.ExternalRecordExists:
        return PlainTextResponse(
            "この予定の帳票は別の入力で保存されました。閉じて予定を開き直してください。",
            status_code=409,
        )
    if request.query_params.get("calendar_dialog") == "1":
        edit_url = (
            calendar_record_url(external_calendar_key, ptid, external_record_id)
            if external_calendar_key is not None and external_record_id is not None
            else summary_url(form.key, ptid, summary_id)
        )
        print_url = "" if external_record_id is not None or not form.printable else summary_url(
            form.key, ptid, summary_id, "print",
        )
        next_steps = _active_step_keys(resolved_form, values)
        next_url = _step_url(edit_url, next_steps, "initial") if next_steps else ""
        return JSONResponse({
            "summary_id": summary_id, "edit_url": edit_url, "print_url": print_url,
            **({"next_url": next_url} if next_url else {}),
        })
    destination = summary_url(form.key, ptid, summary_id, "print") if form.printable else summary_url(
        form.key, ptid, summary_id,
    )
    return RedirectResponse(destination, status_code=303)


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
    step_key, _, _ = _validate_step_request(request, _resolved_input_layout(form), values)
    provenance = dict(s.get("field_provenance") or {})
    provenance.update(_restore_calculated_fields(form, values, summary=s))
    origin = {key: item.get("origin", "") for key, item in provenance.items()}
    return _render_form(
        request, form, ptid, values, {}, summary=s, origin=origin,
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

    resolved_form = _resolved_input_layout(form)
    previous_values = dict(s["field_values"])
    step_key, pending_steps, step_flow = _validate_step_request(
        request, resolved_form, previous_values,
    )
    external_state = (
        _read_external_record_state(form, ptid, external_record_id)
        if external_record_id is not None else {}
    )
    data = await request.form()
    wizard_submission: WizardSubmission | None = None
    if resolved_form.wizard:
        wizard_submission = _prepare_wizard_submission(
            form, resolved_form, data, external_state, summary=s,
        )
        if not wizard_submission.confirmed:
            origin = {key: item.get("origin", "") for key, item in wizard_submission.provenance.items()}
            return _render_form(
                request, form, ptid, wizard_submission.values, wizard_submission.page_errors,
                summary=s, origin=origin, provenance=wizard_submission.provenance,
                provenance_baseline=s["field_values"],
                external_calendar_key=external_calendar_key,
                external_record_id=external_record_id, external_state=external_state,
                **wizard_submission.render_args(),
            )
        data = _wizard_form_data(resolved_form, wizard_submission.raw_values, data)
        values, errors = _parse(form, data, include_validation=False)
    if step_key is None:
        if not resolved_form.wizard:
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
    errors.update(form.validate(values))
    provenance = _saved_provenance(form, values, s, errors)
    provenance.update(trusted_provenance)
    _preserve_unknown_checks(form, values, provenance, s["field_values"])
    origin = {key: item.get("origin", "") for key, item in provenance.items()}
    if errors:
        if wizard_submission:
            wizard_submission = _wizard_review_submission(
                wizard_submission, resolved_form, values, errors,
            )
        return _render_form(
            request, form, ptid, values, errors, summary=s, origin=origin,
            provenance=provenance, provenance_baseline=s["field_values"],
            external_calendar_key=external_calendar_key,
            external_record_id=external_record_id,
            external_state=external_state,
            step_key=step_key,
            **(wizard_submission.render_args() if wizard_submission else {}),
        )

    active_steps = _active_step_keys(resolved_form, values)
    if step_key is not None and step_key not in active_steps:
        raise HTTPException(409, "予定の状態が変わったため、入力ステップを保存できませんでした。")

    # 基本情報・病名・表示専用項目は作成時点の控えを保つ。
    store.update(summary_id, values, s["imedic_snapshot"], provenance)
    if request.query_params.get("calendar_dialog") == "1":
        edit_url = (
            calendar_record_url(external_calendar_key, ptid, external_record_id)
            if external_calendar_key is not None and external_record_id is not None
            else summary_url(form.key, ptid, summary_id)
        )
        print_url = "" if external_record_id is not None or not form.printable else summary_url(
            form.key, ptid, summary_id, "print",
        )
        if step_key is not None:
            next_steps = [key for key in pending_steps[1:] if key in active_steps]
            flow = step_flow
        else:
            next_steps = _newly_activated_empty_steps(resolved_form, previous_values, values)
            flow = "edit"
        next_url = _step_url(edit_url, next_steps, flow) if next_steps else ""
        return JSONResponse({
            "summary_id": summary_id, "edit_url": edit_url, "print_url": print_url,
            **({"next_url": next_url} if next_url else {}),
        })
    destination = summary_url(form.key, ptid, summary_id, "print") if form.printable else summary_url(
        form.key, ptid, summary_id,
    )
    return RedirectResponse(destination, status_code=303)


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


@app.api_route("/styleguide/wizard", methods=["GET", "POST"], response_class=HTMLResponse)
async def wizard_styleguide(request: Request):
    """Interactive shared wizard example without reading or writing application records."""
    form = _wizard_sample_form()
    layout = _resolved_input_layout(form)
    imp = importer.Imported(basic={}, diseases=[])
    ptid = 900000000
    if request.method == "GET":
        return _render_form(
            request, form, ptid, {"transport_method": None, "destination": None}, {}, imp=imp,
            wizard_demo=True,
        )

    data = await request.form()
    submission = _prepare_wizard_submission(
        form, layout, data, {}, imp=imp,
    )
    if submission.confirmed:
        if submission.errors:
            return _render_form(
                request, form, ptid, submission.values, submission.errors, imp=imp,
                provenance=submission.provenance, **submission.render_args(), wizard_demo=True,
            )
        answers = [
            (field.label, display(field, submission.values.get(field.key)))
            for field in form.schema.fields
        ]
        if request.query_params.get("wizard_dialog") == "1":
            return templates.TemplateResponse(request, "wizard_demo_complete_fragment.html", {
                "form": form, "answers": answers,
            })
        return templates.TemplateResponse(request, "wizard_demo_complete.html", {
            "form": form,
            "answers": answers,
        })
    return _render_form(
        request, form, ptid, submission.values, submission.page_errors, imp=imp,
        provenance=submission.provenance, **submission.render_args(), wizard_demo=True,
    )
