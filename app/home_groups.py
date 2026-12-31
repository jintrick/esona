"""ホームのグループ（タブ）の読み書きと、最後に表示したグループの記憶。

システム課は DB に持たない固定のグループで、常に全部の項目を表示し、末尾に置く。
保存は docs/adr/0021 の共通の仕組みを使い、グループの設定全体で版を1つ持つ
（追加・並べ替え・削除は互いに影響するため、グループごとの版では競合を見逃す）。

Cookie はブラウザーが書き込み（static/js/home-group.js）、サーバーは読むだけ。
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from starlette.requests import Request

from app import db
from app.db.optimistic_lock import SaveConflict, advance_version
from app.home_items import home_items
from app.resident_targets import TARGET_KEYS

COOKIE = "esona_home_group"
SYSTEM_GROUP_ID = 0
SYSTEM_GROUP_NAME = "システム課"
# bigint に収まる桁数の番号だけを受け付ける。
ID_PATTERN = re.compile(r"[0-9]{1,18}")


@dataclass(frozen=True)
class HomeGroup:
    id: int
    name: str
    # None は全部の項目（システム課）。ほかは保存されているキー（一覧に無いキーも含む）。
    item_keys: frozenset[str] | None
    resident_target_keys: frozenset[str] | None = None


@dataclass(frozen=True)
class SubmittedGroup:
    """保存する1グループ。id が None なら追加する。"""

    id: int | None
    name: str
    item_keys: tuple[str, ...]
    resident_target_keys: tuple[str, ...] = ()


def read_groups() -> tuple[int, list[HomeGroup]]:
    """設定の版と、表示順のグループ（末尾はシステム課）。"""
    with db.app_cursor() as cur:
        # 版を先に読む。間に別の保存が入っても「古い版と新しい内容」になり、保存は競合になる。
        # 順序を逆にすると「新しい版と古い内容」になり、先の保存を上書きする。
        cur.execute("SELECT version FROM home_group_settings WHERE id = 1")
        version = cur.fetchone()["version"]
        cur.execute(
            """
            SELECT g.id, g.name, array_remove(array_agg(DISTINCT i.item_key), NULL) AS item_keys,
                   array_remove(array_agg(DISTINCT t.target_key), NULL) AS resident_target_keys
            FROM home_group g
            LEFT JOIN home_group_item i ON i.group_id = g.id
            LEFT JOIN home_group_resident_target t ON t.group_id = g.id
            GROUP BY g.id ORDER BY g.position
            """
        )
        groups = [HomeGroup(row["id"], row["name"], frozenset(row["item_keys"]),
                            frozenset(row["resident_target_keys"])) for row in cur.fetchall()]
    groups.append(HomeGroup(SYSTEM_GROUP_ID, SYSTEM_GROUP_NAME, None, None))
    return version, groups


def save_groups(submitted: Sequence[SubmittedGroup], *, expected_version: int | None) -> None:
    """表示順に並んだ全グループで置き換える。版が古ければ SaveConflict で、何も変えない。

    項目は、現在の一覧にあるキーだけを追加・削除する。一覧に無い保存済みのキーは残す。
    """
    known = [item.key for item in home_items()]
    with db.app_cursor() as cur:
        advance_version(cur, "home_group_settings", {"id": 1}, expected_version)
        kept = [group.id for group in submitted if group.id is not None]
        cur.execute("DELETE FROM home_group WHERE NOT (id = ANY(%s::bigint[]))", (kept,))
        for position, group in enumerate(submitted, start=1):
            group_id = group.id
            if group_id is None:
                cur.execute(
                    "INSERT INTO home_group (name, position) VALUES (%s, %s) RETURNING id",
                    (group.name, position),
                )
                group_id = cur.fetchone()["id"]
            else:
                cur.execute(
                    "UPDATE home_group SET name = %s, position = %s WHERE id = %s",
                    (group.name, position, group_id),
                )
                if cur.rowcount != 1:
                    raise SaveConflict
            selected = [key for key in known if key in group.item_keys]
            cur.execute(
                "DELETE FROM home_group_item WHERE group_id = %s "
                "AND item_key = ANY(%s::text[]) AND NOT (item_key = ANY(%s::text[]))",
                (group_id, known, selected),
            )
            cur.executemany(
                "INSERT INTO home_group_item (group_id, item_key) VALUES (%s, %s) "
                "ON CONFLICT (group_id, item_key) DO NOTHING",
                [(group_id, key) for key in selected],
            )
            selected_targets = [key for key in TARGET_KEYS if key in (group.resident_target_keys or ())]
            cur.execute(
                "DELETE FROM home_group_resident_target WHERE group_id = %s "
                "AND target_key = ANY(%s::text[]) AND NOT (target_key = ANY(%s::text[]))",
                (group_id, list(TARGET_KEYS), selected_targets),
            )
            cur.executemany(
                "INSERT INTO home_group_resident_target (group_id, target_key) VALUES (%s, %s) "
                "ON CONFLICT (group_id, target_key) DO NOTHING",
                [(group_id, key) for key in selected_targets],
            )


def remembered_group(request: Request, groups: Sequence[HomeGroup]) -> HomeGroup | None:
    """Cookie が指す、今もあるグループ。Cookie が無い・番号でない・削除済みなら None。"""
    raw = request.cookies.get(COOKIE, "")
    if not ID_PATTERN.fullmatch(raw):
        return None
    return next((group for group in groups if group.id == int(raw)), None)
