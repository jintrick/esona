"""サマリーの保存と読み出し（独自データ用DB）。

- 新規作成のたびに1件増える。
- 既存の1件を直すときは上書きし、上書き前の内容を summary_revision に控える。
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from psycopg2.extras import Json, execute_values

from app import db

_COLS = "id, form_type, ptid, written_on, writer, field_values, field_provenance, imedic_snapshot, origin, access_source_id, external_record_ptid, external_record_id, created_at, updated_at"


class ExternalRecordExists(Exception):
    """別の入力で外部レコードの帳票が先に作成された。"""


def _empty_strings_to_none(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, list):
        return [_empty_strings_to_none(item) for item in value]
    if isinstance(value, dict):
        return {key: _empty_strings_to_none(item) for key, item in value.items()}
    return value


def _writer(values: dict[str, Any]) -> str | None:
    writer = values.get("writer")
    return writer if isinstance(writer, str) and writer.strip() else None


def _written_on(values: dict[str, Any]) -> dt.date | None:
    try:
        return dt.date.fromisoformat(values.get("written_on") or "")
    except ValueError:
        return None


def list_for_resident(ptid: int) -> list[dict[str, Any]]:
    with db.app_cursor() as cur:
        cur.execute(
            f"SELECT {_COLS}, (SELECT count(*) FROM summary_revision r WHERE r.summary_id = s.id) AS revisions "
            "FROM summary s WHERE ptid = %s AND deleted_at IS NULL "
            "ORDER BY coalesce(written_on, created_at::date) DESC, id DESC",
            (ptid,),
        )
        return [dict(r) for r in cur.fetchall()]


def get(summary_id: int) -> dict[str, Any] | None:
    with db.app_cursor() as cur:
        cur.execute(f"SELECT {_COLS} FROM summary WHERE id = %s AND deleted_at IS NULL", (summary_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def latest(ptid: int, form_type: str) -> dict[str, Any] | None:
    with db.app_cursor() as cur:
        cur.execute(
            f"SELECT {_COLS} FROM summary WHERE ptid = %s AND form_type = %s AND deleted_at IS NULL "
            "ORDER BY coalesce(written_on, created_at::date) DESC, id DESC LIMIT 1",
            (ptid, form_type),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def by_external_key(form_type: str, ptid: int, external_record_id: str) -> dict[str, Any] | None:
    with db.app_cursor() as cur:
        cur.execute(
            f"SELECT {_COLS} FROM summary "
            "WHERE form_type = %s AND external_record_ptid = %s AND external_record_id = %s "
            "AND deleted_at IS NULL",
            (form_type, ptid, external_record_id),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def create(form_type: str, ptid: int, values: dict[str, Any], snapshot: dict[str, Any],
           provenance: dict[str, Any] | None = None, *, origin: str = "app",
           access_source_id: str | None = None, created_at: dt.datetime | None = None,
           updated_at: dt.datetime | None = None,
           external_record_id: str | None = None, cursor: Any | None = None) -> int:
    with db.app_cursor(cursor) as cur:
        if external_record_id is not None:
            cur.execute(
                "INSERT INTO summary (form_type, ptid, written_on, writer, field_values, field_provenance, imedic_snapshot, "
                "origin, external_record_ptid, external_record_id, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now())) "
                "ON CONFLICT (form_type, external_record_ptid, external_record_id) "
                "WHERE external_record_ptid IS NOT NULL AND external_record_id IS NOT NULL "
                "DO NOTHING RETURNING id",
                (form_type, ptid, _written_on(values), _writer(values),
                 Json(_empty_strings_to_none(values)), Json(provenance or {}), Json(_empty_strings_to_none(snapshot)),
                 origin, ptid, external_record_id, created_at, updated_at),
            )
        else:
            cur.execute(
                "INSERT INTO summary (form_type, ptid, written_on, writer, field_values, field_provenance, imedic_snapshot, "
                "origin, access_source_id, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now())) "
                "ON CONFLICT (access_source_id) WHERE access_source_id IS NOT NULL DO NOTHING RETURNING id",
                (form_type, ptid, _written_on(values), _writer(values),
                 Json(_empty_strings_to_none(values)), Json(provenance or {}), Json(_empty_strings_to_none(snapshot)),
                 origin, access_source_id, created_at, updated_at),
            )
        row = cur.fetchone()
        if row is None:
            if external_record_id is not None:
                raise ExternalRecordExists((form_type, ptid, external_record_id))
            cur.execute("SELECT id FROM summary WHERE access_source_id = %s", (access_source_id,))
            row = cur.fetchone()
        return row["id"]


def update(summary_id: int, values: dict[str, Any], snapshot: dict[str, Any],
           provenance: dict[str, Any] | None = None, *, cursor: Any | None = None) -> None:
    """上書き保存。更新前の内容を控えに残してから書き換える（同一トランザクション）。"""
    with db.app_cursor(cursor) as cur:
        cur.execute(
            "INSERT INTO summary_revision (summary_id, written_on, writer, field_values, field_provenance, imedic_snapshot, valid_from) "
            "SELECT id, written_on, writer, field_values, field_provenance, imedic_snapshot, updated_at "
            "FROM summary WHERE id = %s AND deleted_at IS NULL FOR UPDATE",
            (summary_id,),
        )
        if cur.rowcount != 1:
            raise LookupError(f"サマリー {summary_id} が見つかりません。")
        cur.execute(
            "UPDATE summary SET written_on = %s, writer = %s, field_values = %s, field_provenance = %s, imedic_snapshot = %s, "
            "updated_at = now() WHERE id = %s",
            (_written_on(values), _writer(values), Json(_empty_strings_to_none(values)),
             Json(provenance or {}), Json(_empty_strings_to_none(snapshot)), summary_id),
        )


def last_written(form_type: str) -> dict[int, dt.date]:
    """帳票ごとの「前回の記載日」（利用者ID → その帳票で最も新しい記載日）。利用者選択の表に出す。"""
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT ptid, max(coalesce(written_on, created_at::date)) AS d FROM summary "
            "WHERE form_type = %s AND deleted_at IS NULL GROUP BY ptid",
            (form_type,),
        )
        return {int(r["ptid"]): r["d"] for r in cur.fetchall()}


def list_for_calendar(form_type: str, date_key: str, month_key: str,
                      start_date: dt.date, end_date: dt.date,
                      month_value: str, order_key: str) -> list[dict[str, Any]]:
    """対象月の予定だけを保存済み帳票から返す。"""
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT id, ptid, field_values, imedic_snapshot, created_at, updated_at "
            "FROM summary WHERE form_type = %s AND deleted_at IS NULL AND ("
            "(field_values ->> %s >= %s AND field_values ->> %s < %s) "
            "OR (field_values ->> %s = %s AND field_values ->> %s IS NULL)) "
            "ORDER BY field_values ->> %s ASC NULLS LAST, id ASC",
            (form_type, date_key, start_date.isoformat(), date_key, end_date.isoformat(),
             month_key, month_value, date_key, order_key),
        )
        return [dict(row) for row in cur.fetchall()]


def list_waiting_list(form_type: str) -> list[dict[str, Any]]:
    """未削除の待機者記録を保存日時の新しい順で返す。"""
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT id, ptid, field_values, imedic_snapshot, created_at, updated_at "
            "FROM summary WHERE form_type = %s AND deleted_at IS NULL "
            "ORDER BY created_at DESC, id DESC",
            (form_type,),
        )
        return [dict(row) for row in cur.fetchall()]


def delete(summary_id: int, form_type: str) -> bool:
    """帳票種別を確かめて論理削除する。移行元IDは行に残して再取込を防ぐ。"""
    with db.app_cursor() as cur:
        cur.execute(
            "UPDATE summary SET deleted_at = now() "
            "WHERE id = %s AND form_type = %s AND deleted_at IS NULL",
            (summary_id, form_type),
        )
        return cur.rowcount == 1


def access_source_ids(source_ids: list[str]) -> set[str]:
    """取り込み済みAccess行を削除済みも含めて返す。"""
    if not source_ids:
        return set()
    with db.app_cursor() as cur:
        cur.execute("SELECT to_regclass('summary') AS summary_table")
        if cur.fetchone()["summary_table"] is None:
            return set()
        cur.execute(
            "SELECT access_source_id FROM summary WHERE access_source_id = ANY(%s)",
            (source_ids,),
        )
        return {row["access_source_id"] for row in cur.fetchall()}


def existing_external_record_keys(
    form_type: str, record_keys: list[tuple[int, str]],
) -> set[tuple[int, str]]:
    """Return linked records even when their form has been logically deleted."""
    if not record_keys:
        return set()
    ptids, record_ids = zip(*record_keys, strict=True)
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT s.external_record_ptid, s.external_record_id "
            "FROM summary s "
            "JOIN unnest(%s::bigint[], %s::text[]) AS requested(ptid, record_id) "
            "ON requested.ptid = s.external_record_ptid "
            "AND requested.record_id = s.external_record_id "
            "WHERE s.form_type = %s",
            (list(ptids), list(record_ids), form_type),
        )
        return {
            (row["external_record_ptid"], row["external_record_id"])
            for row in cur.fetchall()
        }


def saved_external_record_keys(
    form_type: str, record_keys: list[tuple[int, str]],
) -> set[tuple[int, str]]:
    """Return the record keys that have a form which has not been logically deleted."""
    if not record_keys:
        return set()
    ptids, record_ids = zip(*record_keys, strict=True)
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT s.external_record_ptid, s.external_record_id "
            "FROM summary s "
            "JOIN unnest(%s::bigint[], %s::text[]) AS requested(ptid, record_id) "
            "ON requested.ptid = s.external_record_ptid "
            "AND requested.record_id = s.external_record_id "
            "WHERE s.form_type = %s AND s.deleted_at IS NULL",
            (list(ptids), list(record_ids), form_type),
        )
        return {
            (int(row["external_record_ptid"]), row["external_record_id"])
            for row in cur.fetchall()
        }


def import_access_rows(
    rows: list[dict[str, Any]],
    form_type: str = "visit",
    *,
    conflict_target: Literal["access_source_id", "all_unique_constraints"] = "access_source_id",
) -> int:
    """Access由来の帳票を一つのトランザクションで追加し、再取込は無視する。"""
    if not rows:
        return 0
    if conflict_target not in {"access_source_id", "all_unique_constraints"}:
        raise ValueError("Access帳票の競合先が不正です。")
    link_external_records = conflict_target == "all_unique_constraints"
    if link_external_records and any(row.get("external_record_id") is None for row in rows):
        raise ValueError("外部予定に結び付けるAccess帳票には予定IDが必要です。")
    if not link_external_records and any(row.get("external_record_id") is not None for row in rows):
        raise ValueError("外部予定に結び付ける帳票はlink_external_recordsを指定してください。")
    columns = (
        "form_type, ptid, written_on, writer, field_values, field_provenance, imedic_snapshot, "
        "origin, access_source_id, external_record_ptid, external_record_id, created_at, updated_at"
    ) if link_external_records else (
        "form_type, ptid, written_on, writer, field_values, field_provenance, imedic_snapshot, "
        "origin, access_source_id, created_at, updated_at"
    )
    template = (
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()))"
        if link_external_records else
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()))"
    )
    conflict_clause = "ON CONFLICT DO NOTHING" if link_external_records else (
        "ON CONFLICT (access_source_id) WHERE access_source_id IS NOT NULL DO NOTHING"
    )
    query = (
        f"INSERT INTO summary ({columns}) VALUES %s {conflict_clause} "
        "RETURNING access_source_id"
    )
    inserted = 0
    with db.app_cursor() as cur:
        for start in range(0, len(rows), 500):
            batch = rows[start:start + 500]
            values = [
                (
                    form_type, row["ptid"], row["values"].get("written_on"), _writer(row["values"]),
                    Json(_empty_strings_to_none(row["values"])), Json(row["provenance"]),
                    Json(_empty_strings_to_none(row["snapshot"])), "access", row["source_id"],
                ) + (
                    (row["ptid"], row["external_record_id"])
                    if link_external_records else ()
                ) + (row.get("created_at"), row.get("updated_at"))
                for row in batch
            ]
            result = execute_values(
                cur, query, values,
                template=template,
                page_size=500, fetch=True,
            )
            inserted += len(result or ())
    return inserted
