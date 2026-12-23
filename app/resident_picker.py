"""利用者選択のコンポーネント。選び方・見出し・追加の列・行き先を `button()` で1回指定して使う（docs/adr/0031）。

使い方は docs/ui-guidelines.md 6.1。一覧の取得先は `register_route()` が1つだけ登録し、
ブラウザーは登録済みの定義を指す key と起動ごとの引数だけを送る。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import inspect
from collections.abc import Callable
from dataclasses import dataclass, fields
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from app import importer, store

Person = dict[str, Any]


@dataclass(frozen=True)
class Choice:
    """選び方。対象・順序・列などは成り立つ組でだけ使うので、画面から個別には指定させない。"""

    listed: Callable[[Person], bool]              # 欄が空のときに並べる人
    searched: Callable[[Person], bool]            # 欄で探せる人
    order: Callable[[list[Person]], list[Person]]
    columns: tuple[str, ...]
    floors: bool                                  # フロアの切り替えを出すか
    page_size: int                                # 0 はページを区切らない
    faded: Callable[[Person], bool]               # 文字を薄くする人
    search_note: str


def _everyone(person: Person) -> bool:
    return True


def _nobody(person: Person) -> bool:
    return False


def _in_residence(person: Person) -> bool:
    return bool(person["in_residence"])


def _not_in_residence(person: Person) -> bool:
    return not person["in_residence"]


def _directory_order(people: list[Person]) -> list[Person]:
    return list(people)


def _newest_registration_first(people: list[Person]) -> list[Person]:
    """登録日の新しい順。同じ日は利用者ID の大きい順。登録日が無い人は最後で、その中も ID の大きい順。"""
    def key(person: Person) -> tuple[str, int]:
        number = person.get("resident_number") or ""
        return person.get("registration_date") or "", int(number) if number.isdigit() else -1

    return sorted(people, key=key, reverse=True)


# 在所中の人をフロア別に並べる。探すのは全員。
by_floor = Choice(
    listed=_in_residence, searched=_everyone, order=_directory_order,
    columns=("ward", "room", "id", "name", "kana", "age", "sex", "admission"),
    floors=True, page_size=0, faded=_not_in_residence,
    search_note="全フロアと退所済みの方から探しています。選ぶには、行を押してください。",
)

# 在所中でない人を、i-MEDIC に登録された順（新しい順）に10名ずつ並べる。探すのは全員。
by_registration = Choice(
    listed=_not_in_residence, searched=_everyone, order=_newest_registration_first,
    columns=("registration", "id", "name", "kana", "age", "sex"),
    floors=False, page_size=10, faded=_nobody,
    search_note="在所中の方も含めた全員から探しています。選ぶには、行を押してください。",
)


@dataclass(frozen=True)
class ExtraColumn:
    header: str
    form_key: str
    fetch: Callable[[str], dict[int, dt.date]]


def last_written(form_key: str) -> ExtraColumn:
    """帳票の「前回の記載日」の列。"""
    return ExtraColumn("前回の記載日", form_key, store.last_written)


@dataclass(frozen=True)
class NavigateTo:
    """選んだら、ページを移る。url_for(ptid, *, 起動ごとの日付) が行き先の URL を返す。"""

    url_for: Callable[..., str]


@dataclass(frozen=True)
class ContinueInDialog:
    """選んだら、同じポップアップで url_for の返す HTML 断片を表示する。"""

    url_for: Callable[..., str]


def _launch_values(url_for: Callable[..., str], values: dict[str, Any]) -> dict[str, dt.date]:
    """起動ごとの引数を検証する。受け付けるのは url_for のキーワード専用引数だけで、値は日付。"""
    accepted = {
        name: parameter for name, parameter in inspect.signature(url_for).parameters.items()
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY
    }
    unknown = set(values) - set(accepted)
    if unknown:
        raise ValueError(f"利用者選択に渡せない引数です: {', '.join(sorted(unknown))}")
    result: dict[str, dt.date] = {}
    for name, value in values.items():
        if value is None:
            continue
        result[name] = value if isinstance(value, dt.date) else dt.date.fromisoformat(value)
    missing = [name for name, parameter in accepted.items()
               if parameter.default is inspect.Parameter.empty and name not in result]
    if missing:
        raise ValueError(f"利用者選択に必要な引数がありません: {', '.join(missing)}")
    return result


@dataclass(frozen=True)
class Picker:
    key: str
    label: str
    heading: str
    choice: Choice
    after: NavigateTo | ContinueInDialog
    extra_column: ExtraColumn | None

    def __call__(self, **launch: Any) -> Markup:
        """起動するボタンを描く。テンプレートで `{{ some_button() }}` と置く。"""
        if _templates is None:
            raise RuntimeError("利用者選択の取得先が登録されていません。")
        query = urlencode({name: value.isoformat()
                           for name, value in _launch_values(self.after.url_for, launch).items()})
        url = f"/resident-pickers/{self.key}" + (f"?{query}" if query else "")
        ui = _templates.env.get_template("_ui.html").module
        return Markup(ui.button(self.label, kind="secondary", data_attrs={"resident-picker-url": url}))


_pickers: dict[str, Picker] = {}
_templates: Jinja2Templates | None = None


def _identity(value: Any) -> str:
    """定義の値を、再起動しても変わらない文字列にする（関数はアドレスでなく名前で表す）。"""
    if callable(value):
        return f"{value.__module__}.{value.__qualname__}"
    return repr(value)


def button(
    *, label: str, heading: str, choice: Choice, after: NavigateTo | ContinueInDialog,
    extra_column: ExtraColumn | None = None,
) -> Picker:
    """利用者選択のボタンを定義して登録する。モジュールの読み込み時に1回だけ呼ぶ。"""
    identity = [
        label, heading,
        *(_identity(getattr(choice, field.name)) for field in fields(choice)),
        type(after).__name__, _identity(after.url_for),
        extra_column.form_key if extra_column else "",
    ]
    key = hashlib.sha256("\0".join(identity).encode()).hexdigest()[:16]
    if key in _pickers:
        raise ValueError(f"同じ利用者選択が定義済みです。定義した変数を使い回してください: {label}")
    picker = Picker(key, label, heading, choice, after, extra_column)
    _pickers[key] = picker
    return picker


def build_rows(people: list[Person], choice: Choice, href_for: Callable[[int], str]) -> list[Person]:
    """探せる人を選び方の順に並べ、行き先と、欄が空のときに並べるかを付ける。"""
    return [
        {**person, "href": href_for(person["ptid"]),
         "listed": choice.listed(person), "faded": choice.faded(person)}
        for person in choice.order(people) if choice.searched(person)
    ]


def register_route(
    app: FastAPI,
    templates: Jinja2Templates,
    floor_values: Callable[[Request, list[Person]], tuple[list[dict[str, Any]], str]],
) -> None:
    """一覧の取得先を登録する。floor_values は病棟の一覧と、最初に選ぶフロアを返す。"""
    global _templates
    _templates = templates

    def fragment(request: Request, key: str):
        picker = _pickers.get(key)
        if picker is None:
            raise HTTPException(404, "利用者選択が見つかりません。画面を読み込み直してください。")
        try:
            launch = _launch_values(picker.after.url_for, dict(request.query_params))
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        choice = picker.choice
        people = importer.fetch_resident_directory()
        wards, default_ward = floor_values(request, people) if choice.floors else ([], "")
        extra = picker.extra_column
        return templates.TemplateResponse(request, "_resident_picker.html", {
            "heading": picker.heading, "choice": choice,
            "rows": build_rows(people, choice, lambda ptid: picker.after.url_for(ptid, **launch)),
            "wards": wards, "default_ward": default_ward,
            "extra_header": extra.header if extra else "",
            "extra": extra.fetch(extra.form_key) if extra else {},
            "continues": isinstance(picker.after, ContinueInDialog),
        })

    app.add_api_route("/resident-pickers/{key}", fragment, methods=["GET"], response_class=HTMLResponse)
