import datetime as dt
from dataclasses import dataclass, replace
from typing import Callable

from app import importer, store

by_floor = "by_floor"


@dataclass(frozen=True)
class NavigateTo:
    url_for: Callable[[int], str]


@dataclass(frozen=True)
class ContinueInDialog:
    url_for: Callable[[int, dt.date | None], str]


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


def bind_button(picker: Picker, picker_url: str) -> Picker:
    return replace(picker, picker_url=picker_url)


def page(*, heading: str, choice: str, after: NavigateTo) -> Picker:
    return Picker("", heading, choice, after)


def values(picker: Picker, request, floor_values, *, url_ward=None, people=None,
           wards=None, default_ward="", floor_memory=True, url_param="", on: dt.date | None = None,
           extra=None):
    if people is None:
        people = importer.fetch_resident_directory()
        wards, default_ward = floor_values(request, people, url_ward)
    if extra is None:
        extra = store.last_written(picker.extra_column.form_key) if picker.extra_column else {}
    rows = []
    for person in people:
        if isinstance(picker.after, ContinueInDialog):
            href = picker.after.url_for(person["ptid"], on)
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
