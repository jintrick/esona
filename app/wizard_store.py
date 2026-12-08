"""Server-side storage for in-progress form wizards."""

from __future__ import annotations

import json
import secrets
from typing import Any

from psycopg2.extras import Json

from app import db

SESSION_AGE_SECONDS = 14 * 24 * 60 * 60


def _json(value: Any) -> Json:
    return Json(value, dumps=lambda item: json.dumps(item, ensure_ascii=False, default=str))


def create(browser_session_id: str, form_type: str, payload: dict[str, Any]) -> str:
    wizard_id = secrets.token_urlsafe(32)
    with db.app_cursor() as cur:
        cur.execute("DELETE FROM wizard_session WHERE expires_at <= now()")
        cur.execute(
            "INSERT INTO wizard_session (wizard_id, browser_session_id, form_type, payload, expires_at) "
            "VALUES (%s, %s, %s, %s, now() + (%s * interval '1 second'))",
            (wizard_id, browser_session_id, form_type, _json(payload), SESSION_AGE_SECONDS),
        )
    return wizard_id


def get(cursor: Any, wizard_id: str, browser_session_id: str, form_type: str) -> dict[str, Any] | None:
    cursor.execute(
        "SELECT wizard_id, browser_session_id, form_type, payload, expires_at "
        "FROM wizard_session WHERE wizard_id = %s AND browser_session_id = %s "
        "AND form_type = %s AND expires_at > now() FOR UPDATE",
        (wizard_id, browser_session_id, form_type),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def get_readonly(wizard_id: str, browser_session_id: str, form_type: str) -> dict[str, Any] | None:
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT wizard_id, browser_session_id, form_type, payload, expires_at "
            "FROM wizard_session WHERE wizard_id = %s AND browser_session_id = %s "
            "AND form_type = %s AND expires_at > now()",
            (wizard_id, browser_session_id, form_type),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def save(cursor: Any, wizard_id: str, browser_session_id: str, payload: dict[str, Any]) -> None:
    cursor.execute(
        "UPDATE wizard_session SET payload = %s, updated_at = now(), "
        "expires_at = now() + (%s * interval '1 second') "
        "WHERE wizard_id = %s AND browser_session_id = %s",
        (_json(payload), SESSION_AGE_SECONDS, wizard_id, browser_session_id),
    )
    if cursor.rowcount != 1:
        raise LookupError("ウィザードの入力期限が切れました。開き直してください。")


def delete(cursor: Any, wizard_id: str, browser_session_id: str) -> None:
    cursor.execute(
        "DELETE FROM wizard_session WHERE wizard_id = %s AND browser_session_id = %s",
        (wizard_id, browser_session_id),
    )

