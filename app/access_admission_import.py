"""Windows-only migration from legacy Access admission records."""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from app import access_import, db, importer, store
from app.doctype.admission.admission import FORM
from app.forms.records import imported_source, restore_calculated_fields, snapshot
from app.importer import Imported

TABLE = "入所"
RIDES_TABLE = "送迎"
FORM_TYPE = "admission"
SCHEMA_COLUMNS = (
    "ID", "last_update", "利用者ID", "入所日時", "待機", "キャンセル", "キャンセル理由",
    "到着時刻", "抗原検査", "入所時送迎", "退所時送迎", "持参薬", "備考",
    "加算_常時喀痰吸引", "加算_人工呼吸器", "加算_中心静脈注射", "加算_人工腎臓",
    "加算_常時モニター", "加算_ストーマ処置", "加算_胃ろう等", "加算_褥そう治療",
    "加算_気管切開",
)
SELECT_COLUMNS = SCHEMA_COLUMNS
RIDE_COLUMNS = (
    "ID", "入所ID", "last_update", "出発日時_迎", "出発日時_送", "車椅子_迎", "車椅子_送",
    "行き先_迎", "行き先_送", "同乗者_迎", "同乗者_送", "備考_迎", "備考_送",
)
ADDITION_FIELDS = {
    "加算_常時喀痰吸引": "sputum_suction",
    "加算_人工呼吸器": "ventilator",
    "加算_中心静脈注射": "central_venous_injection",
    "加算_人工腎臓": "artificial_dialysis",
    "加算_常時モニター": "constant_monitoring",
    "加算_ストーマ処置": "stoma_care",
    "加算_胃ろう等": "gastrostomy",
    "加算_褥そう治療": "bedsore_treatment",
    "加算_気管切開": "tracheotomy",
}
RIDE_FIELDS = {
    "迎": {
        "departure": "pickup_departure",
        "wheelchair": "pickup_wheelchair",
        "destination": "pickup_destination",
        "companions": "pickup_companions",
        "notes": "pickup_notes",
        "transport": "admission_transport",
    },
    "送": {
        "departure": "dropoff_departure",
        "wheelchair": "dropoff_wheelchair",
        "destination": "dropoff_destination",
        "companions": "dropoff_companions",
        "notes": "dropoff_notes",
        "transport": "discharge_transport",
    },
}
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
    updated_at = _optional_timestamp(row.get("last_update"), "最終更新日時")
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
        "written_on": updated_at.date().isoformat() if updated_at else None,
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
        "created_at": updated_at,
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
) -> dict[str, Any]:
    rides_by_access_id: dict[int, dict[str, Any]] = {}
    for ride in rides:
        raw_access_id = ride.get("入所ID")
        if isinstance(raw_access_id, bool) or not isinstance(raw_access_id, int):
            continue
        previous = rides_by_access_id.get(raw_access_id)
        timestamp = ride.get("last_update")
        previous_timestamp = previous.get("last_update") if previous else None
        if previous is None or (timestamp is not None and (previous_timestamp is None or timestamp > previous_timestamp)):
            rides_by_access_id[raw_access_id] = ride

    rejects: Counter[str] = Counter()
    waiting = 0
    normalized: list[dict[str, Any]] = []
    for row in rows:
        try:
            if access_import._boolean_value(row.get("待機"), "待機") is True:
                waiting += 1
                continue
            access_id = _access_id(row.get("ID"))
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

    grouped: dict[tuple[int, dt.date], list[dict[str, Any]]] = defaultdict(list)
    for row in normalized:
        grouped[(row["ptid"], row["admission_date"])].append(row)
    selected: list[dict[str, Any]] = []
    duplicate_count = 0
    for group in grouped.values():
        winner = max(
            group,
            key=lambda row: (
                row["updated_at"] or dt.datetime.min.replace(tzinfo=JST),
                row["access_id"],
            ),
        )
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
) -> dict[str, Any]:
    rejects: Counter[str] = Counter(plan["rejects"])
    already_imported = 0
    invalid_times: Counter[str] = Counter()
    import_rows: list[dict[str, Any]] = []
    for row in plan["records"]:
        record_ids = candidates.get(row["record_key"], [])
        if not record_ids:
            rejects["i-MEDICに結び付かない"] += 1
            continue
        if len(record_ids) != 1:
            rejects["i-MEDICの候補が1件に決まらない"] += 1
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


def _read_access_tables(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    specs = [
        {
            "table": TABLE,
            "schema_columns": list(SCHEMA_COLUMNS),
            "select_columns": list(SELECT_COLUMNS),
        },
        {
            "table": RIDES_TABLE,
            "schema_columns": list(RIDE_COLUMNS),
            "select_columns": list(RIDE_COLUMNS),
        },
    ]
    records, rides = access_import.access_reader.read_tables(path, specs)
    return records, rides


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
        result[key].append(str(record["record_id"]))
    return dict(result)


def _print_preview(result: dict[str, Any]) -> None:
    print(f"Accessの入所行数: {result['total']}件")
    print(f"待機（対象外）: {result['waiting']}件")
    print(f"移行候補: {len(result['rows'])}件")
    print(f"既に移行済み: {result['already_imported']}件")
    excluded = sum(result["rejects"].values())
    print(f"移行しない行: {excluded}件")
    for reason, count in sorted(result["rejects"].items()):
        print(f"  {reason}: {count}件")
    for field, count in sorted(result["invalid_times"].items()):
        print(f"時刻として読めない{field}: {count}件（空欄で移行）")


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


def run(path: Path, input_fn=input) -> int:
    source_rows, rides = _read_access_tables(path)

    try:
        patient_matches = importer.fetch_access_patient_matches(access_import.patient_numbers(source_rows))
    except Exception as error:
        raise RuntimeError(
            "i-MEDICの利用者番号変換表（tbl_ptcnv）を読み取れませんでした。"
            "権限と接続を確認してください。何も書き込みません。"
        ) from error
    plan = _plan_access_rows(source_rows, rides, patient_matches)
    try:
        candidate_rows = importer.fetch_admission_import_candidates(plan["records"])
        candidates = _candidate_map(candidate_rows)
    except Exception as error:
        raise RuntimeError("i-MEDICの入所・SS予定を確認できませんでした。何も書き込みません。") from error
    unique_record_keys = {
        (row["ptid"], record_ids[0])
        for row in plan["records"]
        if len(record_ids := candidates.get(row["record_key"], [])) == 1
    }
    source_ids = [row["source_id"] for row in plan["records"]]
    try:
        existing_source_ids = store.access_source_ids(source_ids)
        existing_record_keys = store.existing_external_record_keys(FORM_TYPE, list(unique_record_keys))
    except Exception as error:
        raise RuntimeError("独自データ用DBで移行履歴を確認できませんでした。先にアプリを起動してください。") from error
    preview = prepare_import(plan, candidates, existing_source_ids, existing_record_keys)
    _print_preview(preview)
    if not preview["rows"]:
        print("新しく移行できる行がありません。データベースは変更していません。")
        return 0

    if input_fn("表示した件数と理由を確認したら「内容確認済み」と入力: ").strip() != "内容確認済み":
        print("確認されなかったため、データベースは変更していません。")
        return 2
    if input_fn("独自データ用DBへ入所連絡票として移行するには「移行実行」と入力: ").strip() != "移行実行":
        print("実行されなかったため、データベースは変更していません。")
        return 2

    try:
        refreshed_patient_matches = importer.fetch_access_patient_matches(
            access_import.patient_numbers(source_rows),
        )
    except Exception as error:
        raise RuntimeError(
            "i-MEDICの利用者番号変換表（tbl_ptcnv）を読み取れませんでした。"
            "権限と接続を確認してください。何も書き込みません。"
        ) from error
    if any(
        refreshed_patient_matches.get(row["access_patient_number"]) != [row["ptid"]]
        for row in preview["rows"]
    ):
        raise RuntimeError("確認中に利用者番号の対応が変わりました。最初から再実行してください。")

    try:
        refreshed_candidates = _candidate_map(importer.fetch_admission_import_candidates(plan["records"]))
        if any(refreshed_candidates.get(row["record_key"]) != candidates.get(row["record_key"])
               for row in preview["rows"]):
            raise RuntimeError("確認中にi-MEDICの予定が変わりました。最初から再実行してください。")
        db.init_app_db()
        refreshed_source_ids = store.access_source_ids([row["source_id"] for row in preview["rows"]])
        refreshed_record_keys = store.existing_external_record_keys(
            FORM_TYPE, [(row["ptid"], row["external_record_id"]) for row in preview["rows"]],
        )
        to_import = [
            row for row in preview["rows"]
            if row["source_id"] not in refreshed_source_ids
            and (row["ptid"], row["external_record_id"]) not in refreshed_record_keys
        ]
        imported_rows = []
        for row in to_import:
            imp = FORM.fetch_external_import(row["ptid"], row["external_record_id"])
            if bool(imp.external_state.get("cancelled")) is not row["cancelled"]:
                raise RuntimeError("確認中にi-MEDICの予定状態が変わりました。最初から再実行してください。")
            imported_rows.append(_form_import_row(row, imp))
        imported_count = store.import_access_rows(
            imported_rows, FORM_TYPE, conflict_target="all_unique_constraints",
        )
    except RuntimeError:
        raise
    except Exception as error:
        raise RuntimeError("i-MEDICの予定を読み取るか、独自データ用DBへ一括移行できませんでした。保存は開始していません。") from error
    skipped_after_confirmation = len(preview["rows"]) - len(to_import) + len(to_import) - imported_count
    print(f"移行完了: 新規{imported_count}件、確認後に別処理で登録済み{skipped_after_confirmation}件。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Accessの入所記録を入所連絡票へ一方向に移行します")
    parser.add_argument("--path", type=Path, help="Accessファイル。省略時はファイル選択画面を開く")
    args = parser.parse_args(argv)
    path = args.path or access_import._choose_file(TABLE)
    if path is None:
        print("キャンセルしました。データベースは変更していません。")
        return 0
    if not path.is_file():
        print("選択したAccessファイルが見つかりません。")
        return 2
    try:
        return run(path)
    except (RuntimeError, OSError) as error:
        print(f"[エラー] {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
