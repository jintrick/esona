"""ホームの説明文を独自 DB に保存する。"""
from app import db
from app.db.optimistic_lock import advance_version

DEFAULT_DESCRIPTION = "i-MEDIC の情報を取り込み、施設の帳票の作成・保存・印刷を行うアプリです。"


def read_description() -> tuple[int, str]:
    with db.app_cursor() as cur:
        cur.execute("SELECT version, description FROM home_intro_settings WHERE id = 1")
        row = cur.fetchone()
    return row["version"], DEFAULT_DESCRIPTION if row["description"] is None else row["description"]


def save_description(description: str, *, expected_version: int | None) -> None:
    with db.app_cursor() as cur:
        advance_version(cur, "home_intro_settings", {"id": 1}, expected_version)
        cur.execute("UPDATE home_intro_settings SET description = %s WHERE id = 1", (description,))
