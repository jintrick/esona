"""アプリ用DBの名前を resona_app_trial から esona_app_trial に変え、.env を合わせる。

DB名だけ、または .env だけが変わった状態で trial_start.bat を動かすと空の DB が作られるので、
両方を1回で変え、途中で失敗したら元に戻す。何度実行してもよい。rename_app_db.bat から実行する。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import psycopg2
from dotenv import dotenv_values
from psycopg2 import sql

_SCRIPT_DIR = Path(__file__).resolve().parent
HERE = _SCRIPT_DIR if (_SCRIPT_DIR / "app").is_dir() else _SCRIPT_DIR.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from app.batch_log import BatchLogger, default_log_path  # noqa: E402

OLD_NAME = "resona_app_trial"
NEW_NAME = "esona_app_trial"


class Stop(RuntimeError):
    """変更せずに止める理由。文はそのまま画面に出す。"""


def _connect(env: dict, dbname: str):
    conn = psycopg2.connect(
        host=env["APP_DB_HOST"], port=int(env["APP_DB_PORT"]), user=env["APP_DB_USER"],
        password=env.get("APP_DB_PASSWORD") or "", dbname=dbname, connect_timeout=10,
    )
    conn.autocommit = True
    return conn


def _rename(cur, source: str, target: str) -> None:
    cur.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
        sql.Identifier(source), sql.Identifier(target)))


def _write_name(env_path: Path, name: str) -> None:
    text = env_path.read_bytes()
    replaced, count = re.subn(
        rb"(?m)^([ \t]*APP_DB_NAME[ \t]*=)[^\r\n]*", rb"\g<1>" + name.encode(), text,
    )
    if count != 1:
        raise Stop(".env の APP_DB_NAME の行を特定できません。何も変更していません。")
    staged = env_path.with_name(".env.new")
    staged.write_bytes(replaced)
    os.replace(staged, env_path)


def rename(env_path: Path, say, old: str = OLD_NAME, new: str = NEW_NAME) -> None:
    if not env_path.is_file():
        raise Stop(f"設定ファイルがありません: {env_path}")
    env = dotenv_values(env_path, encoding="utf-8", interpolate=False)
    configured = env.get("APP_DB_NAME")
    if configured not in (old, new):
        raise Stop(f".env のアプリ用DBの名前が {configured} です。{old} ではないので、何も変更していません。")

    admin = _connect(env, "postgres")
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT datname FROM pg_database WHERE datname = ANY(%s)", ([old, new],))
            existing = {row[0] for row in cur.fetchall()}
            if existing == {old, new}:
                raise Stop(f"{old} と {new} の両方があります。何も変更していません。開発担当に連絡してください。")
            if not existing:
                raise Stop(f"{old} も {new} もありません。何も変更していません。開発担当に連絡してください。")
            if existing == {new} and configured == new:
                _connect(env, new).close()
                say(f"すでに {new} になっています。することはありません。")
                return
            if existing == {old} and configured == new:
                raise Stop(f".env は {new} ですが、データベースは {old} のままです。何も変更していません。開発担当に連絡してください。")

            renamed_here = False
            if existing == {old}:
                cur.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = %s", (old,))
                if cur.fetchone()[0]:
                    raise Stop("アプリ用DBが使用中です。esona のターミナルを閉じてから、もう一度実行してください。何も変更していません。")
                _rename(cur, old, new)
                renamed_here = True
                say(f"データベースの名前を {old} から {new} に変えました。")
            original = env_path.read_bytes()
            try:
                if configured != new:
                    _write_name(env_path, new)
                    say(".env を書き換えました。")
                _connect({**env, "APP_DB_NAME": new}, new).close()
            except BaseException:
                env_path.write_bytes(original)
                if renamed_here:
                    _rename(cur, new, old)
                say("途中で失敗したため、元に戻しました。")
                raise
            say(f"{new} に接続できることを確かめました。完了です。")
    finally:
        admin.close()


def main() -> int:
    with BatchLogger("アプリ用DB名の変更", default_log_path(), app_root=HERE) as log:
        try:
            rename(HERE / ".env", log.say)
            return 0
        except Stop as reason:
            log.say(str(reason))
            return 1
        except Exception as error:  # noqa: BLE001
            log.record_failure(error)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
