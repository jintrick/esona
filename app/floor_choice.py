"""選んだフロアを、ブラウザーの Cookie に覚えておき、画面が最初に選ぶフロアを決める（docs/ui-guidelines.md 6）。

書くのはブラウザーだけ（static/js/floor-memory.js）。サーバーは Cookie を読むだけで、Set-Cookie はしない。
Cookie が無いこと（まだ何も覚えていない）と、値が空であること（「すべて」を選んだ）は別の状態として扱う。
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from urllib.parse import unquote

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
