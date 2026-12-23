"""選んだフロアを、ブラウザーの Cookie に覚えておき、画面が最初に選ぶフロアを決める（docs/ui-guidelines.md 6）。

書くのはブラウザーだけ（static/js/floor-memory.js）。サーバーは Cookie を読むだけで、Set-Cookie はしない。
Cookie が無いこと（まだ何も覚えていない）と、値が空であること（「すべて」を選んだ）は別の状態として扱う。
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from urllib.parse import unquote
import unicodedata
from typing import Any

from app import config, importer

from starlette.requests import Request

COOKIE = "esona_floor"


def remembered(request: Request) -> str | None:
    """覚えた病棟名。Cookie が無ければ None、「すべて」を覚えていれば空文字。"""
    raw = request.cookies.get(COOKIE)
    return None if raw is None else unquote(raw)


def initial_floor(
    request: Request, url_value: str | None, choices: Mapping[str, Collection[str]], fallback: str,
) -> str:
    """最初に選ばれているフロアの値を返す。

    choices: 画面の選択肢の値 → その選択肢が表す病棟名の並び。「すべて」は値 "" で、病棟名の並びは使わない。
    順序は、URL の指定 → 覚えたフロア → fallback（職員の初期表示フロアなど）。
    URL の指定や覚えた値が、この画面の選択肢に無いときは、次の順へ進む。
    """
    if url_value is not None and url_value in choices:
        return url_value
    saved = remembered(request)
    if saved is not None:
        if saved == "" and "" in choices:
            return ""
        for value, wards in choices.items():
            if value and saved in wards:
                return value
    return fallback


def current_operator(request: Request) -> dict[str, Any] | None:
    """端末の直近の職員。ログを読めない場合は初期値を使わない。"""
    client_ip = config.client_ip_override() or (request.client.host if request.client else None)
    try:
        return importer.current_operator(client_ip, config.operator_max_age_hours())
    except Exception:
        return None


def operator_ward_match(request: Request, candidates: list[str]) -> str | None:
    """職員の初期フロアと正規化後に一致する候補を返す。"""
    operator = current_operator(request)
    if not operator or not operator.get("default_ward"):
        return None
    wanted = unicodedata.normalize("NFKC", operator["default_ward"])
    return next((name for name in candidates if unicodedata.normalize("NFKC", name) == wanted), None)


def resident_picker_floors(
    request: Request, people: list[dict[str, Any]], url_ward: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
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
    choices = {"": tuple(names), **{name: (name,) for name in names}}
    fallback = operator_ward_match(request, names) or ""
    return wards, initial_floor(request, url_ward, choices, fallback)
