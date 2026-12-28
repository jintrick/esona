"""サマリーの保存と読み出し（独自データ用DB）。

- 新規作成のたびに1件増える。
- 既存の1件を直すときは上書きし、上書き前の内容を summary_revision に控える。
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from psycopg2.extras import Json, execute_values

from app import db
from app.db.optimistic_lock import SaveConflict, advance_version

_COLS = "id, form_type, ptid, written_on, writer, field_values, field_provenance, imedic_snapshot, origin, access_source_id, external_record_ptid, external_record_id, subject_floor, subject_date, created_at, updated_at, version"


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


def _record_columns(form_type: str, values: dict[str, Any], snapshot: dict[str, Any],
                    provenance: dict[str, Any] | None, origin: str,
                    created_at: dt.datetime | None, updated_at: dt.datetime | None) -> dict[str, Any]:
    """新しい記録の、対象以外の列。created_at・updated_at は None なら now()。"""
    return {
        "form_type": form_type, "written_on": _written_on(values), "writer": _writer(values),
        "field_values": Json(_empty_strings_to_none(values)), "field_provenance": Json(provenance or {}),
        "imedic_snapshot": Json(_empty_strings_to_none(snapshot)), "origin": origin,
        "created_at": created_at, "updated_at": updated_at,
    }


def _insert_or_none(cur: Any, columns: dict[str, Any], conflict_clause: str) -> int | None:
    """INSERT ... ON CONFLICT DO NOTHING RETURNING id。競合して行が作られなければ None を返す。

    columns の created_at・updated_at が None のときは now()。conflict_clause は呼び出し側が決める固定の文字列。
    """
    names = list(columns)
    placeholders = [
        f"COALESCE(%s, now())" if name in ("created_at", "updated_at") else "%s" for name in names
    ]
    cur.execute(
        f"INSERT INTO summary ({', '.join(names)}) VALUES ({', '.join(placeholders)}) "
        f"{conflict_clause} RETURNING id",
        [columns[name] for name in names],
    )
    row = cur.fetchone()
    return row["id"] if row is not None else None


def create(form_type: str, ptid: int, values: dict[str, Any], snapshot: dict[str, Any],
           provenance: dict[str, Any] | None = None, *, origin: str = "app",
           access_source_id: str | None = None, created_at: dt.datetime | None = None,
           updated_at: dt.datetime | None = None,
           external_record_id: str | None = None, cursor: Any | None = None) -> int:
    """記録を1件作る。同じ予定（external_record_id）の記録が既にあれば SaveConflict(既存の id) を投げる。

    重複の判定は一意インデックス（summary_external_record_idx）の ON CONFLICT に任せる。
    競合したら、同じトランザクションの次の文で先の行の id を引く。READ COMMITTED では、
    ON CONFLICT が待った相手の行は、次の文から見える。
    """
    columns = _record_columns(form_type, values, snapshot, provenance, origin, created_at, updated_at)
    columns["ptid"] = ptid
    with db.app_cursor(cursor) as cur:
        if external_record_id is not None:
            summary_id = _insert_or_none(
                cur, {**columns, "external_record_ptid": ptid, "external_record_id": external_record_id},
                "ON CONFLICT (form_type, external_record_ptid, external_record_id) "
                "WHERE external_record_ptid IS NOT NULL AND external_record_id IS NOT NULL DO NOTHING",
            )
            if summary_id is None:
                # インデックスと同じ条件（削除済みも含む）で引く。
                cur.execute(
                    "SELECT id FROM summary WHERE form_type = %s AND external_record_ptid = %s "
                    "AND external_record_id = %s",
                    (form_type, ptid, external_record_id),
                )
                raise SaveConflict(cur.fetchone()["id"])
            return summary_id
        columns["access_source_id"] = access_source_id
        summary_id = _insert_or_none(
            cur, columns, "ON CONFLICT (access_source_id) WHERE access_source_id IS NOT NULL DO NOTHING",
        )
        if summary_id is None:
            cur.execute("SELECT id FROM summary WHERE access_source_id = %s", (access_source_id,))
            return cur.fetchone()["id"]
        return summary_id


def create_floor_day(form_type: str, floor: str, target_date: dt.date, values: dict[str, Any],
                     snapshot: dict[str, Any], provenance: dict[str, Any] | None = None, *,
                     cursor: Any | None = None) -> int:
    """フロアと日付の記録を作る。同じ帳票・フロア・日付の記録があれば SaveConflict(既存の id) を投げる。"""
    columns = _record_columns(form_type, values, snapshot, provenance, "app", None, None)
    columns.update({"ptid": None, "subject_floor": floor, "subject_date": target_date})
    with db.app_cursor(cursor) as cur:
        summary_id = _insert_or_none(
            cur, columns,
            "ON CONFLICT (form_type, subject_floor, subject_date) "
            "WHERE subject_floor IS NOT NULL AND deleted_at IS NULL DO NOTHING",
        )
        if summary_id is None:
            # インデックスと同じ条件（削除済みを除く）で引く。
            cur.execute(
                "SELECT id FROM summary WHERE form_type = %s AND subject_floor = %s "
                "AND subject_date = %s AND deleted_at IS NULL",
                (form_type, floor, target_date),
            )
            raise SaveConflict(cur.fetchone()["id"])
        return summary_id


def by_floor_day(form_type: str, floor: str, target_date: dt.date) -> dict[str, Any] | None:
    with db.app_cursor() as cur:
        cur.execute(
            f"SELECT {_COLS} FROM summary WHERE form_type = %s AND subject_floor = %s "
            "AND subject_date = %s AND deleted_at IS NULL",
            (form_type, floor, target_date),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def list_floor_day(form_type: str, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
    """subject_date が [start, end) のフロアと日付の記録。日付の新しい順、同じ日はフロア名順。"""
    with db.app_cursor() as cur:
        cur.execute(
            f"SELECT {_COLS}, (SELECT count(*) FROM summary_revision r WHERE r.summary_id = s.id) AS revisions "
            "FROM summary s WHERE form_type = %s AND subject_date >= %s AND subject_date < %s "
            "AND deleted_at IS NULL ORDER BY subject_date DESC, subject_floor, id",
            (form_type, start, end),
        )
        return [dict(r) for r in cur.fetchall()]


def existing_floor_day_keys(form_type: str, keys: list[tuple[str, dt.date]]) -> set[tuple[str, dt.date]]:
    """記録のあるフロアと日付（削除済みを除く）。"""
    if not keys:
        return set()
    floors, days = zip(*keys, strict=True)
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT s.subject_floor, s.subject_date FROM summary s "
            "JOIN unnest(%s::text[], %s::date[]) AS requested(floor, day) "
            "ON requested.floor = s.subject_floor AND requested.day = s.subject_date "
            "WHERE s.form_type = %s AND s.deleted_at IS NULL",
            (list(floors), list(days), form_type),
        )
        return {(row["subject_floor"], row["subject_date"]) for row in cur.fetchall()}


def update(summary_id: int, values: dict[str, Any], snapshot: dict[str, Any],
           provenance: dict[str, Any] | None = None, *,
           expected_version: int | None, cursor: Any | None = None) -> None:
    """上書き保存。更新前の内容を控えに残してから書き換える（同一トランザクション）。"""
    with db.app_cursor(cursor) as cur:
        advance_version(cur, "summary", {"id": summary_id, "deleted_at": None}, expected_version)
        cur.execute(
            "INSERT INTO summary_revision (summary_id, written_on, writer, field_values, field_provenance, imedic_snapshot, valid_from) "
            "SELECT id, written_on, writer, field_values, field_provenance, imedic_snapshot, updated_at "
            "FROM summary WHERE id = %s",
            (summary_id,),
        )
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


def list_by_date_field(form_type: str, match_key: str, match_value: str, date_key: str,
                       start_date: dt.date, end_date: dt.date) -> list[dict[str, Any]]:
    """field_values の match_key が match_value で、date_key の日付が [start_date, end_date) の未削除の記録。"""
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT id, ptid, external_record_ptid, external_record_id, field_values "
            "FROM summary WHERE form_type = %s AND deleted_at IS NULL AND field_values ->> %s = %s "
            "AND field_values ->> %s >= %s AND field_values ->> %s < %s ORDER BY id",
            (form_type, match_key, match_value, date_key, start_date.isoformat(),
             date_key, end_date.isoformat()),
        )
        return [dict(row) for row in cur.fetchall()]


def list_by_external_keys(form_types: list[str], keys: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """keys（利用者ID と予定の ID の組）の予定に結び付いた、未削除の記録。"""
    if not keys:
        return []
    ptids, record_ids = zip(*keys, strict=True)
    with db.app_cursor() as cur:
        cur.execute(
            "SELECT s.id, s.form_type, s.ptid, s.external_record_ptid, s.external_record_id, s.field_values "
            "FROM summary s "
            "JOIN unnest(%s::bigint[], %s::text[]) AS requested(ptid, record_id) "
            "ON requested.ptid = s.external_record_ptid "
            "AND requested.record_id = s.external_record_id "
            "WHERE s.form_type = ANY(%s) AND s.deleted_at IS NULL ORDER BY s.id",
            (list(ptids), list(record_ids), form_types),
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


def delete(summary_id: int, form_type: str, *, expected_version: int | None) -> bool:
    """帳票種別を確かめて論理削除する。移行元IDは行に残して再取込を防ぐ。"""
    with db.app_cursor() as cur:
        advance_version(
            cur, "summary", {"id": summary_id, "form_type": form_type, "deleted_at": None}, expected_version,
        )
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
    form_type: str, record_keys: list[tuple[int, str]], *, include_deleted: bool = True,
) -> set[tuple[int, str]]:
    """Return the record keys that have a linked form.

    include_deleted=True counts logically deleted forms too, so that migration does not
    recreate them.
    """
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
            "WHERE s.form_type = %s AND (%s OR s.deleted_at IS NULL)",
            (list(ptids), list(record_ids), form_type, include_deleted),
        )
        return {
            (int(row["external_record_ptid"]), row["external_record_id"])
            for row in cur.fetchall()
        }


def import_access_rows(
    rows: list[dict[str, Any]],
    form_type: str = "visit",
    *,
    conflict_target: Literal["access_source_id", "all_unique_constraints", "floor_day"] = "access_source_id",
) -> int:
    """Access由来の帳票を一つのトランザクションで追加し、再取込は無視する。

    floor_day は、利用者ではなくフロアと日付の記録（行に subject_floor・subject_date が要る）。
    """
    if not rows:
        return 0
    if conflict_target not in {"access_source_id", "all_unique_constraints", "floor_day"}:
        raise ValueError("Access帳票の競合先が不正です。")
    link_external_records = conflict_target == "all_unique_constraints"
    floor_day = conflict_target == "floor_day"
    if link_external_records and any(row.get("external_record_id") is None for row in rows):
        raise ValueError("外部予定に結び付けるAccess帳票には予定IDが必要です。")
    if not link_external_records and any(row.get("external_record_id") is not None for row in rows):
        raise ValueError("外部予定に結び付ける帳票はlink_external_recordsを指定してください。")
    if floor_day and any(row.get("subject_floor") is None or row.get("subject_date") is None for row in rows):
        raise ValueError("フロアと日付の記録にはフロアと日付が必要です。")
    base = (
        "form_type, ptid, written_on, writer, field_values, field_provenance, imedic_snapshot, "
        "origin, access_source_id"
    )
    if link_external_records:
        columns = base + ", external_record_ptid, external_record_id, created_at, updated_at"
        template = "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()))"
    elif floor_day:
        columns = base + ", subject_floor, subject_date, created_at, updated_at"
        template = "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()))"
    else:
        columns = base + ", created_at, updated_at"
        template = "(%s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()))"
    conflict_clause = "ON CONFLICT DO NOTHING" if (link_external_records or floor_day) else (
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
                    form_type, row.get("ptid"), row["values"].get("written_on"), _writer(row["values"]),
                    Json(_empty_strings_to_none(row["values"])), Json(row["provenance"]),
                    Json(_empty_strings_to_none(row["snapshot"])), "access", row["source_id"],
                ) + (
                    (row["ptid"], row["external_record_id"])
                    if link_external_records else
                    (row["subject_floor"], row["subject_date"]) if floor_day else ()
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
