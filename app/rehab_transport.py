"""毎週固定のリハ送迎の設定の読み書き。帳票ではなく、独自データ用DBの設定である。

保存は docs/adr/0021 の共通の仕組みを使い、設定全体で版を1つ持つ。
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass

from app import db
from app.db.optimistic_lock import advance_version

PURPOSES = ("リハ迎え", "リハ送り")


@dataclass(frozen=True)
class RehabTransport:
    # ISO の曜日番号（1 が月曜）
    weekday: int
    departure_time: dt.time
    purpose: str
    resident_text: str | None


def read_settings() -> tuple[int, list[RehabTransport]]:
    """設定の版と、曜日・出発時刻・登録の順に並べた設定。"""
    with db.app_cursor() as cur:
        # 版を先に読む理由は home_groups.read_groups と同じ（間に別の保存が入ったら競合にする）。
        cur.execute("SELECT version FROM rehab_transport_settings WHERE id = 1")
        version = cur.fetchone()["version"]
        cur.execute(
            "SELECT weekday, departure_time, purpose, resident_text FROM rehab_transport "
            "ORDER BY weekday, departure_time, id"
        )
        return version, [RehabTransport(**row) for row in cur.fetchall()]


def save_settings(settings: Sequence[RehabTransport], *, expected_version: int | None) -> None:
    """全部の設定を置き換える。版が古ければ SaveConflict で、何も変えない。"""
    with db.app_cursor() as cur:
        advance_version(cur, "rehab_transport_settings", {"id": 1}, expected_version)
        cur.execute("DELETE FROM rehab_transport")
        cur.executemany(
            "INSERT INTO rehab_transport (weekday, departure_time, purpose, resident_text) "
            "VALUES (%s, %s, %s, %s)",
            [(item.weekday, item.departure_time, item.purpose, item.resident_text) for item in settings],
        )
