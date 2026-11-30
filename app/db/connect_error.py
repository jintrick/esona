"""DBに接続できなかった理由を、職員や施設担当者が読める日本語にする。

日本語版の Windows で動く PostgreSQL は、接続を断る理由（パスワードの誤りなど）を
Shift_JIS（cp932）で返す。psycopg2 はそれを UTF-8 として読もうとして UnicodeDecodeError になり、
「パスワードが違う」のか「届かない」のか分からなくなる。ここで元の文を読み直して種類を見分ける。
"""
from __future__ import annotations

from dataclasses import dataclass

PASSWORD = "password"
USER = "user"
DATABASE = "database"
NOT_ALLOWED = "not_allowed"
UNREACHABLE = "unreachable"
OTHER = "other"


@dataclass(frozen=True)
class ConnectProblem:
    kind: str
    message: str  # 利用者に見せる文（原文つき）


def server_text(e: BaseException) -> str:
    """例外から PostgreSQL の原文を取り出す。文字化けしていれば cp932 で読み直す。"""
    if isinstance(e, UnicodeDecodeError):
        raw = e.object if isinstance(e.object, (bytes, bytearray)) else bytes(e.object)
        for enc in ("cp932", "utf-8"):
            try:
                return raw.decode(enc).strip()
            except UnicodeDecodeError:
                continue
        return raw.decode("cp932", errors="replace").strip()
    return str(e).strip()


def _has(text: str, *needles: str) -> bool:
    low = text.lower()
    return any(n.lower() in low for n in needles)


def explain(e: BaseException, *, what: str, host: str, port: int, user: str, dbname: str) -> ConnectProblem:
    """接続失敗の例外を、種類と日本語の説明にする。what は「i-MEDIC」「この機械の PostgreSQL」など。"""
    text = server_text(e)
    if _has(text, "password authentication failed", "パスワード認証に失敗", "no password supplied", "パスワードが指定されていません"):
        kind, msg = PASSWORD, f"{what} のパスワードが違います（ユーザー名 {user}）。"
    elif _has(text, "role", "ロール") and _has(text, "does not exist", "存在しません"):
        kind, msg = USER, f"{what} にユーザー名 {user} がありません。ユーザー名が違います。"
    elif _has(text, "database", "データベース") and _has(text, "does not exist", "存在しません"):
        kind, msg = DATABASE, f"{what} にデータベース {dbname} がありません。データベース名が違います。"
    elif _has(text, "pg_hba.conf"):
        kind, msg = NOT_ALLOWED, f"{what}（{host}）が、この機械からの接続を許可していません。"
    elif _has(text, "could not connect", "connection refused", "timeout expired", "could not translate host",
              "接続できませんでした", "接続を拒否", "タイムアウト"):
        kind, msg = UNREACHABLE, f"{what}（{host} のポート {port}）に届きません。止まっているか、ネットワークの経路がありません。"
    else:
        kind, msg = OTHER, f"{what} に接続できません。"
    return ConnectProblem(kind, f"{msg}\n（PostgreSQL からの原文: {text}）")
