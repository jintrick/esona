"""デイケア休み連絡（通所リハの経過記録のうち「休み連絡」と書かれたもの）の一覧と、処理の記録。

i-MEDIC の記録は開くたびに読む。独自データ用DBの行（daycare_absence_check）と照らして、
未処理・処理済み・取り消しを決める。判定は classify だけで行い、一覧・件数・保存が同じ判定を使う。

- 処理済みにするとき、その時点の記録の内容を行に写す。i-MEDIC で本文が直されたり、記録が消されたりしても、
  取り消しの処理で元の本文を表示できるようにするため。
- 保存は docs/adr/0021 の共通の仕組み（app/db/optimistic_lock.py の advance_version・SaveConflict）に乗せる。
  行は削除しない。版が 0 に戻ると、古い画面からの操作を見逃すため。
"""
from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from app import db, importer
from app.calendars import JST
from app.db.optimistic_lock import SaveConflict, advance_version
from app.forms.printing import _clock_of, format_short_time

TABLE = "daycare_absence_check"
KEY_COLUMNS = ("kikan_cd", "ptid", "jigyosyo_no", "syurui_cd", "keikakiroku_no", "st_no")
RecordKey = tuple[str, int, str, str, int, int]

# 未処理（一覧の上・件数に入る）の状態。
PENDING_STATES = frozenset({"new", "updated", "restored", "cancelled"})
STATE_LABELS = {
    "updated": "本文が更新されました",
    "restored": "記録が元に戻されました",
    "cancelled": "取り消されました",
    "cancelled_done": "取り消されました",
}


def digest_of(body: str) -> str:
    """本文の SHA-256。画面で見た本文と i-MEDIC の現在の本文が同じかを確かめるためだけに使う。"""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def key_of(record: Mapping[str, Any]) -> RecordKey:
    return (
        str(record["kikan_cd"]), int(record["ptid"]), str(record["jigyosyo_no"]),
        str(record["syurui_cd"]), int(record["keikakiroku_no"]), int(record["st_no"]),
    )


def encode_key(key: RecordKey) -> str:
    """画面の hidden 欄に入れる記録のキー。受け取るときは decode_key で戻す。"""
    return "|".join(str(part) for part in key)


def decode_key(text: str) -> RecordKey | None:
    parts = text.split("|")
    if len(parts) != 6:
        return None
    try:
        return (parts[0], int(parts[1]), parts[2], parts[3], int(parts[4]), int(parts[5]))
    except ValueError:
        return None


@dataclass(frozen=True)
class Item:
    """一覧の1行。state は classify の結果。

    state: new（未処理）・updated（本文が更新された）・restored（取り消しの後に元に戻された）・
           cancelled（取り消された・未処理）・done（処理済み）・cancelled_done（取り消しを処理済み）。
    """

    key: RecordKey
    state: str
    version: int
    kisai_date: dt.date
    kisai_time: str | None
    body: str
    writer_name: str | None
    resident_name: str | None
    resident_number: str | None
    digest: str
    handled_by: str | None
    handled_at: dt.datetime | None

    @property
    def pending(self) -> bool:
        return self.state in PENDING_STATES

    @property
    def state_label(self) -> str:
        return STATE_LABELS.get(self.state, "")

    @property
    def time_label(self) -> str:
        return format_short_time(self.kisai_time)

    @property
    def sort_value(self) -> str:
        clock = _clock_of(self.kisai_time) if self.kisai_time else None
        if clock is None:
            return self.kisai_date.isoformat()
        return f"{self.kisai_date.isoformat()} {clock[0]:02d}:{clock[1]:02d}"

    @property
    def encoded_key(self) -> str:
        return encode_key(self.key)


def _sort_key(item: Item) -> tuple[Any, ...]:
    clock = _clock_of(item.kisai_time) if item.kisai_time else None
    return (item.kisai_date, clock is not None, clock or (0, 0), item.key[4], item.key[5])


def _content(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "kisai_date": record["kisai_date"],
        "kisai_time": record["kisai_time"],
        "body": record["body"],
        "writer_name": record["writer_name"],
        "resident_name": record["resident_name"],
        "resident_number": record["resident_number"],
    }


def classify(current: Sequence[Mapping[str, Any]], stored: Mapping[RecordKey, Mapping[str, Any]]) -> list[Item]:
    """i-MEDIC の現在の記録と、独自DBの行から、一覧の行を作る。

    - 行が無い・checked_at が NULL（未処理に戻した） → 未処理（new）。
    - checked_at があり、取り消しの処理が無く、本文が処理時と同じ → 処理済み（done）。違う → 本文が更新された（updated）。
    - 取り消しを処理したあとに記録が現れた → 記録が元に戻された（restored）。
    - 記録が現在の一覧に無く、checked_at があり、取り消しの処理が無い → 取り消された（cancelled）。
      元の本文は行の内容から表示する。
    - 記録が無く、取り消しを処理済み → 履歴の取り消し（cancelled_done）。
    """
    items: list[Item] = []
    present: set[RecordKey] = set()
    for record in current:
        key = key_of(record)
        present.add(key)
        row = stored.get(key)
        body = record["body"]
        if row is None or row["checked_at"] is None:
            state = "new"
        elif row["cancel_checked_at"] is not None:
            state = "restored"
        elif row["body"] != body:
            state = "updated"
        else:
            state = "done"
        handled_by = row["operator_name"] if state == "done" else None
        handled_at = row["checked_at"] if state == "done" else None
        items.append(Item(
            key=key, state=state, version=row["version"] if row else 0,
            kisai_date=record["kisai_date"], kisai_time=record["kisai_time"], body=body,
            writer_name=record["writer_name"], resident_name=record["resident_name"],
            resident_number=record["resident_number"], digest=digest_of(body),
            handled_by=handled_by, handled_at=_jst(handled_at),
        ))
    for key, row in stored.items():
        if key in present or row["checked_at"] is None:
            continue
        if row["cancel_checked_at"] is None:
            state, handled_by, handled_at = "cancelled", None, None
        else:
            state = "cancelled_done"
            handled_by, handled_at = row["cancel_operator_name"], _jst(row["cancel_checked_at"])
        items.append(Item(
            key=key, state=state, version=row["version"], kisai_date=row["kisai_date"],
            kisai_time=row["kisai_time"], body=row["body"], writer_name=row["writer_name"],
            resident_name=row["resident_name"], resident_number=row["resident_number"], digest="",
            handled_by=handled_by, handled_at=handled_at,
        ))
    return items


def _jst(value: dt.datetime | None) -> dt.datetime | None:
    return value.astimezone(JST) if value is not None else None


def _load_rows(cur: Any) -> dict[RecordKey, dict[str, Any]]:
    cur.execute(f"SELECT * FROM {TABLE}")
    return {
        (row["kikan_cd"], row["ptid"], row["jigyosyo_no"], row["syurui_cd"],
         row["keikakiroku_no"], row["st_no"]): dict(row)
        for row in cur.fetchall()
    }


def read_items() -> list[Item]:
    """i-MEDIC と独自DBを読み、すべての行を返す。読めなければ psycopg2 の例外。"""
    current = importer.fetch_daycare_absences()
    with db.app_cursor() as cur:
        stored = _load_rows(cur)
    return classify(current, stored)


def pending_items(items: Sequence[Item]) -> list[Item]:
    return sorted((item for item in items if item.pending), key=_sort_key, reverse=True)


def history_items(items: Sequence[Item], year: int, month: int) -> list[Item]:
    """処理済みの履歴。記載日の月で絞る。"""
    return sorted(
        (item for item in items
         if not item.pending and (item.kisai_date.year, item.kisai_date.month) == (year, month)),
        key=_sort_key, reverse=True,
    )


def _key_columns(key: RecordKey) -> dict[str, Any]:
    return dict(zip(KEY_COLUMNS, key))


def _lock_row(cur: Any, key: RecordKey) -> dict[str, Any] | None:
    cur.execute(
        f"SELECT * FROM {TABLE} WHERE kikan_cd = %s AND ptid = %s AND jigyosyo_no = %s "
        "AND syurui_cd = %s AND keikakiroku_no = %s AND st_no = %s FOR UPDATE",
        key,
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _operator_values(operator: Mapping[str, Any] | None) -> tuple[str | None, str | None]:
    if not operator:
        return None, None
    return operator.get("operator_id"), operator.get("display_name")


def _current_record(key: RecordKey) -> dict[str, Any] | None:
    """i-MEDIC の今の記録のうち、key の記録。無ければ None（消された・休み連絡が無くなった）。"""
    return next((r for r in importer.fetch_daycare_absences() if key_of(r) == key), None)


def _seen_digest_of(current: Mapping[str, Any] | None) -> str:
    """画面で見た状態と比べる本文の SHA-256。記録が無いときは空文字（取り消された記録を画面で見たときと同じ）。"""
    return digest_of(current["body"]) if current is not None else ""


def check_record(key: RecordKey, expected_version: int, seen_digest: str,
                 operator: Mapping[str, Any] | None) -> str:
    """処理済みにする。画面で見た本文（seen_digest）と i-MEDIC の今の記録が違えば、何も保存せず "changed" を返す。

    版（expected_version）が古いときは保存せず、SaveConflict を送出する（呼び出し側は何もせず一覧へ戻す）。
    """
    current = _current_record(key)
    current_digest = _seen_digest_of(current)
    operator_id, operator_name = _operator_values(operator)
    with db.app_cursor() as cur:
        row = _lock_row(cur, key)
        if seen_digest != current_digest:
            return "changed"
        if current is None:
            # 取り消しの処理。処理済みの記録が i-MEDIC から無くなったときだけ。
            if row is None or row["checked_at"] is None or row["cancel_checked_at"] is not None:
                return "changed"
            advance_version(cur, TABLE, _key_columns(key), expected_version)
            cur.execute(
                f"UPDATE {TABLE} SET cancel_checked_at = now(), cancel_operator_id = %s, cancel_operator_name = %s "
                "WHERE kikan_cd = %s AND ptid = %s AND jigyosyo_no = %s AND syurui_cd = %s "
                "AND keikakiroku_no = %s AND st_no = %s",
                (operator_id, operator_name, *key),
            )
            return "ok"
        content = _content(current)
        if row is None:
            if expected_version != 0:
                raise SaveConflict
            cur.execute(
                f"INSERT INTO {TABLE} (kikan_cd, ptid, jigyosyo_no, syurui_cd, keikakiroku_no, st_no, version, "
                "kisai_date, kisai_time, body, writer_name, resident_name, resident_number, "
                "checked_at, operator_id, operator_name) "
                "VALUES (%s, %s, %s, %s, %s, %s, 1, %s, %s, %s, %s, %s, %s, now(), %s, %s) "
                "ON CONFLICT (kikan_cd, ptid, jigyosyo_no, syurui_cd, keikakiroku_no, st_no) DO NOTHING",
                (*key, content["kisai_date"], content["kisai_time"], content["body"], content["writer_name"],
                 content["resident_name"], content["resident_number"], operator_id, operator_name),
            )
            if cur.rowcount != 1:
                raise SaveConflict
            return "ok"
        advance_version(cur, TABLE, _key_columns(key), expected_version)
        cur.execute(
            f"UPDATE {TABLE} SET kisai_date = %s, kisai_time = %s, body = %s, writer_name = %s, "
            "resident_name = %s, resident_number = %s, checked_at = now(), operator_id = %s, operator_name = %s, "
            "cancel_checked_at = NULL, cancel_operator_id = NULL, cancel_operator_name = NULL "
            "WHERE kikan_cd = %s AND ptid = %s AND jigyosyo_no = %s AND syurui_cd = %s "
            "AND keikakiroku_no = %s AND st_no = %s",
            (content["kisai_date"], content["kisai_time"], content["body"], content["writer_name"],
             content["resident_name"], content["resident_number"], operator_id, operator_name, *key),
        )
        return "ok"


def uncheck_record(key: RecordKey, expected_version: int, seen_digest: str) -> str:
    """処理を戻す。取り消しを処理していれば取り消しを戻し、そうでなければ手配の処理を戻す。

    画面で見た状態（seen_digest）と i-MEDIC の今の記録が違えば、何も保存せず "changed" を返す。
    版が古ければ SaveConflict を送出する。行が無ければ何もしない。
    """
    current_digest = _seen_digest_of(_current_record(key))
    if seen_digest != current_digest:
        return "changed"
    with db.app_cursor() as cur:
        row = _lock_row(cur, key)
        if row is None:
            return "ok"
        advance_version(cur, TABLE, _key_columns(key), expected_version)
        if row["cancel_checked_at"] is not None:
            cur.execute(
                f"UPDATE {TABLE} SET cancel_checked_at = NULL, cancel_operator_id = NULL, cancel_operator_name = NULL "
                "WHERE kikan_cd = %s AND ptid = %s AND jigyosyo_no = %s AND syurui_cd = %s "
                "AND keikakiroku_no = %s AND st_no = %s",
                key,
            )
        elif row["checked_at"] is not None:
            cur.execute(
                f"UPDATE {TABLE} SET checked_at = NULL, operator_id = NULL, operator_name = NULL "
                "WHERE kikan_cd = %s AND ptid = %s AND jigyosyo_no = %s AND syurui_cd = %s "
                "AND keikakiroku_no = %s AND st_no = %s",
                key,
            )
    return "ok"
