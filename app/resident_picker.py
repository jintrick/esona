"""利用者選択の一覧を描き、選び方に応じた候補を返す。"""
from __future__ import annotations

import secrets
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from app import importer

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
    values: Mapping[int, str]


@dataclass(frozen=True)
class ExtraOption:
    """フロアのほかに足す選択肢。選ぶと、在所中かどうかにかかわらず ptids の人を並べる。

    ptids の人は、この選択肢では文字を薄くせず、居室の欄に退所日を表示しない。選んでもフロアの Cookie には覚えない。
    """

    value: str
    label: str
    ptids: Collection[int]


@dataclass(frozen=True)
class ExtraGroup:
    """足す選択肢のまとまり（デイケアの曜日など）。フロアは「入所」のまとまりになり、それぞれ見出しを付けて並べる。"""

    title: str
    options: tuple[ExtraOption, ...]


def build_rows(people: list[Person], choice: Choice, extra_groups: Sequence[ExtraGroup] = ()) -> list[Person]:
    """検索できる人を選び方の順に並べ、初期表示の対象と状態を付ける。"""
    return [
        {
            **person, "listed": choice.listed(person), "faded": choice.faded(person),
            "options": [
                option.value for group in extra_groups for option in group.options if person["ptid"] in option.ptids
            ],
        }
        for person in choice.order(people) if choice.searched(person)
    ]


def render(
    request: Request,
    choice: Choice,
    *,
    templates: Jinja2Templates,
    floor_values: Callable[[Request, list[Person]], tuple[list[dict[str, Any]], str]],
    extra_columns: Sequence[ExtraColumn] = (),
    people: list[Person] | None = None,
    href: Callable[[Person], str] | None = None,
    extra_groups: Sequence[ExtraGroup] = (),
    url_param: str = "",
    floor_group_title: str | None = "入所",
) -> Markup:
    """候補を描く。people を渡せば、その人たちを使う（i-MEDIC を読まない）。渡さなければ台帳の全員を読む。

    href: 1人分のデータから URL を返す関数。渡すと、氏名をリンクにし、行を押すとその URL を開く。
          渡さなければ、選ばれた人の ptid を resident-selected イベントで返す。
    url_param: 切り替えで選んだ値を反映する、ページの URL のパラメータ名。空なら URL を変えない。
    """
    if people is None:
        people = importer.fetch_resident_directory()
    wards, default_ward = floor_values(request, people) if choice.floors else ([], "")
    html = templates.env.get_template("_resident_picker.html").render(
        request=request,
        choice=choice,
        rows=build_rows(people, choice, extra_groups),
        href=href,
        extra_groups=extra_groups,
        floor_group_title=floor_group_title,
        url_param=url_param,
        wards=wards,
        default_ward=default_ward,
        extra_columns=extra_columns,
        floor_name=url_param or f"resident_picker_ward_{secrets.token_hex(8)}",
    )
    return Markup(html)
