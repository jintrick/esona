import datetime as dt
from dataclasses import dataclass, replace
from typing import Any, Callable

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app import floor_choice, importer, store

by_floor = "by_floor"


@dataclass(frozen=True)
class NavigateTo:
    url_for: Callable[[int], str]


@dataclass(frozen=True)
class ContinueInDialog:
    url_for: Callable[..., str]
    accepts_date: bool = False


@dataclass(frozen=True)
class LastWritten:
    form_key: str


def last_written(form_key: str) -> LastWritten:
    return LastWritten(form_key)


@dataclass(frozen=True)
class Picker:
    label: str
    heading: str
    choice: str
    after: NavigateTo | ContinueInDialog
    extra_column: LastWritten | None = None
    picker_url: str = ""


def button(*, label: str, heading: str, choice: str, after: NavigateTo | ContinueInDialog,
           extra_column: LastWritten | None = None) -> Picker:
    return Picker(label, heading, choice, after, extra_column)


_templates: Jinja2Templates | None = None


def configure_templates(templates: Jinja2Templates) -> None:
    global _templates
    _templates = templates


def register_button(
    router, key: str, *, label: str, heading: str, choice: str,
    after: NavigateTo | ContinueInDialog, extra_column: LastWritten | None = None,
    data_provider: Callable[[Request], dict[str, Any]] | None = None,
) -> Picker:
    if _templates is None:
        raise RuntimeError("利用者選択のテンプレートが設定されていません。")
    templates = _templates
    picker = replace(
        button(label=label, heading=heading, choice=choice, after=after, extra_column=extra_column),
        picker_url=f"/_resident-pickers/{key}",
    )

    def fragment(request: Request, on: str | None = None):
        selected_date = None
        if on:
            if not isinstance(after, ContinueInDialog) or not after.accepts_date:
                raise HTTPException(400, "日付は指定できません。")
            try:
                selected_date = dt.date.fromisoformat(on)
            except ValueError as error:
                raise HTTPException(400, "日付の形式が正しくありません。") from error
        options = data_provider(request) if data_provider else {}
        return templates.TemplateResponse(request, "_resident_picker_content.html", {
            "picker": values(picker, request, on=selected_date, **options),
        })

    router.add_api_route(picker.picker_url, fragment, methods=["GET"], response_class=HTMLResponse,
                         name=f"resident_picker_{key}")
    return picker


def page(*, heading: str, choice: str, after: NavigateTo) -> Picker:
    return Picker("", heading, choice, after)


def values(picker: Picker, request, *, url_ward=None, people=None,
           wards=None, default_ward="", floor_memory=True, url_param="", on: dt.date | None = None,
           extra=None):
    if people is None:
        people = importer.fetch_resident_directory()
        wards, default_ward = floor_choice.resident_picker_floors(request, people, url_ward)
    if extra is None:
        extra = store.last_written(picker.extra_column.form_key) if picker.extra_column else {}
    rows = []
    for person in people:
        if isinstance(picker.after, ContinueInDialog):
            if picker.after.accepts_date:
                href = picker.after.url_for(person["ptid"], on)
            else:
                href = picker.after.url_for(person["ptid"])
        else:
            href = picker.after.url_for(person["ptid"])
        if not href:
            raise ValueError("利用者選択の行き先が登録されていません。")
        rows.append({**person, "picker_href": href})
    return {
        "definition": picker, "people": rows, "wards": wards, "default_ward": default_ward,
        "extra": extra, "floor_memory": floor_memory, "url_param": url_param,
        "continue_in_dialog": isinstance(picker.after, ContinueInDialog),
    }
