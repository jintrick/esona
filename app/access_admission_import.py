"""Admission field conversion helpers and compatibility entry point for the shared migration."""
from __future__ import annotations

import datetime as dt
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from app import access_import, batch_log
from app.doctype.admission.admission import FORM
from app.doctype.admission.access_migration import (
    ADDITION_FIELDS, RIDE_FIELDS, RIDE_COLUMNS, RIDES_TABLE, SCHEMA_COLUMNS, SELECT_COLUMNS, TABLE,
)
from app.forms.records import restore_calculated_fields, snapshot

FORM_TYPE = "admission"
JST = access_import.JST


def _access_id(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise access_import.RowRejected("Access IDなしまたは形式不正")
    return raw


def _optional_timestamp(raw: Any, label: str) -> dt.datetime | None:
    if raw is None:
        return None
    return access_import._local_timestamp(raw, label)


def _time(raw: Any, label: str) -> tuple[str | None, bool]:
    if raw is None or isinstance(raw, str) and not raw.strip():
        return None, False
    value = access_import.normalize_time_text(raw)
    if value is None:
        return None, True
    return value, False


def _transport(raw: Any, label: str) -> tuple[str | None, str | None]:
    value = access_import._clean_text(raw, label, 255)
    if value is None:
        return None, None
    if value in FORM.schema.all_fields[
        "admission_transport" if label == "入所時送迎" else "discharge_transport"
    ].options:
        return value, None
    return "その他", value


def _ride_fields(ride: dict[str, Any] | None) -> dict[str, Any]:
    values: dict[str, Any] = {}
    if ride is None:
        return values
    for direction, suffix in (("迎", "pickup"), ("送", "dropoff")):
        fields = RIDE_FIELDS[direction]
        departure = _optional_timestamp(ride.get(f"出発日時_{direction}"), f"出発日時_{direction}")
        values[f"{suffix}_departure_date"] = departure.date().isoformat() if departure else None
        values[f"{suffix}_departure_time"] = departure.strftime("%H:%M") if departure else None
        wheelchair = access_import._clean_text(ride.get(f"車椅子_{direction}"), "車椅子", 255)
        values[fields["wheelchair"]] = (
            wheelchair if wheelchair in FORM.schema.all_fields[fields["wheelchair"]].options else None
        )
        values[fields["destination"]] = access_import._clean_text(
            ride.get(f"行き先_{direction}"), "行き先", 255,
        )
        values[fields["companions"]] = access_import._clean_text(
            ride.get(f"同乗者_{direction}"), "同乗者", 255,
        )
        values[fields["notes"]] = access_import._clean_text(
            ride.get(f"備考_{direction}"), "送迎備考", 255,
        )
    return values


def normalize_access_row(
    row: dict[str, Any], ride: dict[str, Any] | None = None,
) -> dict[str, Any]:
    access_id = _access_id(row.get("ID"))
    ptid = access_import._ptid(row.get("利用者ID"))
    admission_date = access_import._date_value(row.get("入所日時"), "入所日時")
    if admission_date is None:
        raise access_import.RowRejected("入所日時なし")
    cancelled = access_import._boolean_value(row.get("キャンセル"), "キャンセル")
    if cancelled is None:
        raise access_import.RowRejected("キャンセルの形式不正")
    from app.doctype import FORM_DEFINITIONS

    migration = FORM_DEFINITIONS["admission"].access_migration
    if migration is None:
        raise RuntimeError("入所記録のAccess移行対応表が登録されていません。")
    created_at = _optional_timestamp(row.get(migration.created_at_column), "作成日時")
    updated_at = _optional_timestamp(row.get(migration.updated_at_column), "最終更新日時")
    arrival_time, arrival_invalid = _time(row.get("到着時刻"), "到着時刻")
    antigen_time, antigen_invalid = _time(row.get("抗原検査"), "抗原検査")
    admission_transport, admission_transport_note = _transport(
        row.get("入所時送迎"), "入所時送迎",
    )
    discharge_transport, discharge_transport_note = _transport(
        row.get("退所時送迎"), "退所時送迎",
    )

    values: dict[str, Any] = {field.key: None for field in FORM.fields}
    values.update({
        "admission_transport": admission_transport,
        "admission_transport_note": admission_transport_note,
        "discharge_transport": discharge_transport,
        "discharge_transport_note": discharge_transport_note,
        "arrival_time": arrival_time,
        "antigen_test_time": antigen_time,
        "medication": access_import._clean_text(row.get("持参薬"), "持参薬", 255),
        "notes": access_import._clean_text(row.get("備考"), "備考", None),
        "cancel_reason": access_import._clean_text(row.get("キャンセル理由"), "キャンセル理由", 255),
        "written_on": (
            _optional_timestamp(row.get(migration.written_on_column), "記載日時").date().isoformat()
            if row.get(migration.written_on_column) is not None else None
        ),
    })
    for column, field_key in ADDITION_FIELDS.items():
        values[field_key] = access_import._boolean_value(row.get(column), column)
    values.update(_ride_fields(ride))
    values = FORM.prepare_external_input(values, {"cancelled": cancelled})
    values = FORM.prepare_input(values)

    return {
        "source_id": access_import._source_id(str(access_id), TABLE),
        "access_patient_number": ptid,
        "admission_date": dt.date.fromisoformat(admission_date),
        "cancelled": cancelled,
        "access_id": access_id,
        "values": values,
        "created_at": created_at,
        "updated_at": updated_at,
        "invalid_times": {
            key for key, invalid in (
                ("到着時刻", arrival_invalid), ("抗原検査", antigen_invalid),
            ) if invalid
        },
    }


def _plan_access_rows(
    rows: list[dict[str, Any]], rides: list[dict[str, Any]],
    patient_matches: dict[int, list[int]],
    *,
    waiting_column: str = "待機",
    waiting_value: Any = True,
    ride_source_key: str = "ID",
    ride_related_key: str = "入所ID",
    ride_latest_by: str = "last_update",
    duplicate_fields: tuple[str, ...] = ("ptid", "admission_date"),
    duplicate_order: tuple[str, ...] = ("updated_at", "access_id"),
    duplicate_mode: str = "keep_latest",
) -> dict[str, Any]:
    rides_by_access_id: dict[int, dict[str, Any]] = {}
    for ride in rides:
        raw_access_id = ride.get(ride_related_key)
        if isinstance(raw_access_id, bool) or not isinstance(raw_access_id, int):
            continue
        previous = rides_by_access_id.get(raw_access_id)
        timestamp = ride.get(ride_latest_by)
        previous_timestamp = previous.get(ride_latest_by) if previous else None
        if previous is None or (timestamp is not None and (previous_timestamp is None or timestamp > previous_timestamp)):
            rides_by_access_id[raw_access_id] = ride

    rejects: Counter[str] = Counter()
    waiting = 0
    normalized: list[dict[str, Any]] = []
    for row in rows:
        try:
            if access_import._boolean_value(row.get(waiting_column), waiting_column) is waiting_value:
                waiting += 1
                continue
            access_id = _access_id(row.get(ride_source_key))
            normalized_row = normalize_access_row(row, rides_by_access_id.get(access_id))
        except access_import.RowRejected as error:
            rejects[error.reason] += 1
            continue
        matched_ptids = patient_matches.get(normalized_row["access_patient_number"], [])
        if not matched_ptids:
            rejects[access_import.UNMATCHED_PATIENT_NUMBER] += 1
            continue
        if len(matched_ptids) > 1:
            rejects[access_import.AMBIGUOUS_PATIENT_NUMBER] += 1
            continue
        normalized_row["ptid"] = matched_ptids[0]
        normalized_row["record_key"] = (
            normalized_row["ptid"], normalized_row["admission_date"], normalized_row["cancelled"],
        )
        normalized.append(normalized_row)

    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in normalized:
        grouped[tuple(row[field] for field in duplicate_fields)].append(row)
    selected: list[dict[str, Any]] = []
    duplicate_count = 0
    for group in grouped.values():
        if duplicate_mode == "reject_all":
            duplicate_count += len(group)
            continue
        if duplicate_mode != "keep_latest":
            raise ValueError("入所記録の重複処理が対応表と一致しません。")

        def sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
            return tuple(
                row[field] if row[field] is not None or not field.endswith("_at")
                else dt.datetime.min.replace(tzinfo=JST)
                for field in duplicate_order
            )

        winner = max(group, key=sort_key)
        selected.append(winner)
        duplicate_count += len(group) - 1
    if duplicate_count:
        rejects["重複で古い方"] += duplicate_count
    return {
        "total": len(rows),
        "waiting": waiting,
        "records": selected,
        "rejects": rejects,
    }


def prepare_import(
    plan: dict[str, Any],
    candidates: dict[tuple[int, dt.date, bool], list[str]],
    existing_source_ids: set[str],
    existing_record_keys: set[tuple[int, str]],
    candidate_reasons: dict[tuple[int, dt.date, bool], str] | None = None,
) -> dict[str, Any]:
    rejects: Counter[str] = Counter(plan["rejects"])
    already_imported = 0
    invalid_times: Counter[str] = Counter()
    import_rows: list[dict[str, Any]] = []
    for row in plan["records"]:
        record_ids = candidates.get(row["record_key"], [])
        if not record_ids:
            reason = (candidate_reasons or {}).get(
                row["record_key"], "i-MEDICに結び付かない",
            )
            rejects[reason] += 1
            continue
        if len(record_ids) != 1:
            reason = (candidate_reasons or {}).get(
                row["record_key"], "i-MEDICの候補が1件に決まらない",
            )
            rejects[reason] += 1
            continue
        record_key = (row["ptid"], record_ids[0])
        if row["source_id"] in existing_source_ids:
            already_imported += 1
            continue
        if record_key in existing_record_keys:
            rejects["アプリに既に入所連絡票がある"] += 1
            continue
        row["external_record_id"] = record_ids[0]
        import_rows.append(row)
        invalid_times.update(row["invalid_times"])
    return {
        "total": plan["total"],
        "waiting": plan["waiting"],
        "rows": import_rows,
        "already_imported": already_imported,
        "rejects": rejects,
        "invalid_times": invalid_times,
        "duplicate_count": rejects["重複で古い方"],
    }


def _candidate_map(records: list[dict[str, Any]]) -> dict[tuple[int, dt.date, bool], list[str]]:
    result: dict[tuple[int, dt.date, bool], list[str]] = defaultdict(list)
    for record in records:
        raw_date = record["admission_date"]
        admission_date = raw_date.date() if isinstance(raw_date, dt.datetime) else raw_date
        key = (
            int(record["ptid"]),
            admission_date if isinstance(admission_date, dt.date)
            else dt.date.fromisoformat(str(admission_date)),
            bool(record["is_cancelled"]),
        )
        if record.get("record_ids") is not None:
            result[key].extend(str(record_id) for record_id in record["record_ids"])
        elif record.get("record_id") is not None:
            result[key].append(str(record["record_id"]))
    return dict(result)


_CANDIDATE_REASONS = {
    "no_same_day_record": "利用者はいるがその日の予定が無い",
    "unsupported_record_type": "予定の種類が対象外",
    "cancellation_state_mismatch": "取消の状態が合わない",
    "multiple_candidates": "候補が複数ある",
}


def _candidate_reasons(records: list[dict[str, Any]]) -> dict[tuple[int, dt.date, bool], str]:
    reasons = {}
    for record in records:
        if record.get("match_status") in _CANDIDATE_REASONS:
            raw_date = record["admission_date"]
            admission_date = raw_date.date() if isinstance(raw_date, dt.datetime) else raw_date
            key = (
                int(record["ptid"]),
                admission_date if isinstance(admission_date, dt.date)
                else dt.date.fromisoformat(str(admission_date)),
                bool(record["is_cancelled"]),
            )
            reasons[key] = _CANDIDATE_REASONS[record["match_status"]]
    return reasons


def _form_import_row(row: dict[str, Any], imp: Imported) -> dict[str, Any]:
    values = dict(row["values"])
    provenance = restore_calculated_fields(FORM, values, imp=imp)
    recorded_on = values.get("written_on")
    for field in FORM.fields:
        if field.key in provenance or field.key == "written_on":
            continue
        value = values.get(field.key)
        provenance[field.key] = {
            "origin": "access",
            "recorded_on": recorded_on,
            "source_label": "Access 入所記録",
            "date_kind": "記録日",
            "status": "empty" if value is None else "present",
            "note": "",
        }
    return {
        "source_id": row["source_id"],
        "ptid": row["ptid"],
        "external_record_id": row["external_record_id"],
        "values": values,
        "provenance": provenance,
        "snapshot": snapshot(imp),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def run(path: Path, log: batch_log.BatchLogger | None = None) -> int:
    from app.access_migration import run as run_shared_migration
    from app.doctype import FORM_DEFINITIONS

    mapping = FORM_DEFINITIONS["admission"].access_migration
    if mapping is None:
        raise RuntimeError("入所記録のAccess移行対応表が登録されていません。")
    return run_shared_migration(path, log, migrations=(mapping,))


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    from app.access_migration import main as run_shared_batch

    return run_shared_batch(argv, log_path=log_path)

if __name__ == "__main__":
    sys.exit(main())
