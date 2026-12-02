"""Access field conversion helpers and compatibility entry point for the shared migration."""
from __future__ import annotations

import datetime as dt
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from app import access_reader, batch_log, config
from app.doctype.visit.visit import FORM
from app.importer import Imported

UNMATCHED_PATIENT_NUMBER = "i-MEDIC利用者番号が見つからない"
AMBIGUOUS_PATIENT_NUMBER = "i-MEDIC利用者番号が複数人に該当"
JST = dt.timezone(dt.timedelta(hours=9))
from app.doctype.admission.access_migration import ACCESS_FIELD_OPTIONS as ADMISSION_FIELD_OPTIONS
from app.doctype.admission.access_migration import ACCESS_KEY_REFERENCES
from app.doctype.visit.access_migration import ACCESS_FIELDS, SCHEMA_COLUMNS, SELECT_COLUMNS, TABLE, TEXT_FIELDS

FIELD_SOURCE_KEYS = FORM.source_keys
ACCESS_FIELD_OPTIONS = {
    TABLE: {column: choices for column, (_, choices) in ACCESS_FIELDS.items()},
    **ADMISSION_FIELD_OPTIONS,
}


class RowRejected(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _clean_text(raw: Any, label: str, max_length: int | None) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise RowRejected(f"{label}の形式不正")
    value = raw.strip()
    if not value:
        return None
    if max_length is not None and len(value) > max_length:
        raise RowRejected(f"{label}が帳票の上限超過")
    return value


def _date_value(raw: Any, label: str) -> str | None:
    if raw is None:
        return None
    value = raw.date() if isinstance(raw, dt.datetime) else raw
    if not isinstance(value, dt.date):
        raise RowRejected(f"{label}の形式不正")
    return value.isoformat()


def _time_value(raw: Any, label: str) -> str | None:
    if raw is None:
        return None
    value = raw.time() if isinstance(raw, dt.datetime) else raw
    if not isinstance(value, dt.time):
        raise RowRejected(f"{label}の形式不正")
    if value.second or value.microsecond:
        raise RowRejected(f"{label}に分単位で扱えない値")
    return value.strftime("%H:%M")


def normalize_time_text(raw: Any) -> str | None:
    """Return a valid minute-resolution time without exposing malformed source text."""
    if raw is None:
        return None
    if isinstance(raw, dt.datetime):
        raw = raw.time()
    if isinstance(raw, dt.time):
        return raw.strftime("%H:%M") if not raw.second and not raw.microsecond else None
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not re.fullmatch(r"\d{1,2}:\d{2}", text):
        return None
    try:
        value = dt.time.fromisoformat(text.zfill(5))
    except ValueError:
        return None
    return value.strftime("%H:%M")


def allowed_values(table: str, column: str) -> set[str]:
    return ACCESS_FIELD_OPTIONS.get(table, {}).get(column, set())


def _month_value(raw: Any) -> str | None:
    text = _date_value(raw, "予定月")
    return text[:7] if text else None


def _boolean_value(raw: Any, label: str) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    raise RowRejected(f"{label}の形式不正")


def _source_id(raw: Any, table: str = TABLE) -> str:
    if raw is None:
        raise RowRejected("Access IDなし")
    if not isinstance(raw, str):
        raise RowRejected("Access ID形式不正")
    value = str(raw).strip()
    if not value:
        raise RowRejected("Access IDなし")
    return f"legacy:{table}:{value}"


def _source_identifier(raw: Any) -> str:
    return "(空欄)" if raw is None or not str(raw).strip() else str(raw).strip()


def _local_timestamp(raw: Any, label: str) -> dt.datetime:
    if isinstance(raw, dt.date) and not isinstance(raw, dt.datetime):
        raw = dt.datetime.combine(raw, dt.time.min)
    if not isinstance(raw, dt.datetime):
        raise RowRejected(f"{label}なしまたは形式不正")
    if raw.tzinfo is None:
        return raw.replace(tzinfo=JST)
    return raw.astimezone(JST)


def _ptid(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise RowRejected("利用者ID不正")
    return raw


def normalize_access_row(row: dict[str, Any]) -> dict[str, Any]:
    """明示した列だけを帳票値へ変換し、未対応値は理由付きで拒否する。"""
    source_id = _source_id(row.get("ID"))
    visit_date = _date_value(row.get("受診日"), "受診日")
    planned_month = _month_value(row.get("予定月"))
    if visit_date:
        planned_month = None
    elif not planned_month:
        raise RowRejected("受診日・予定月なし")

    values: dict[str, Any] = {
        "resident_id": None, "resident_name": None, "resident_floor": None,
        "visit_date": visit_date, "planned_month": planned_month,
        "departure_time": _time_value(row.get("出発時間"), "出発時間"),
        "appointment_time": _time_value(row.get("予約時間"), "予約時間"),
        "public_car_arranged": _boolean_value(row.get("公用車手配"), "公用車手配"),
        "written_on": None,
    }
    for column, (key, choices) in ACCESS_FIELDS.items():
        value = _clean_text(row.get(column), FORM.schema.all_fields[key].label, 255)
        if value is not None and value not in choices:
            raise RowRejected(f"{FORM.schema.all_fields[key].label}に未対応の値")
        values[key] = value
    for column, (key, max_length) in TEXT_FIELDS.items():
        values[key] = _clean_text(row.get(column), FORM.schema.all_fields[key].label, max_length)

    # 受診日がある場合は帳票と同じく予定月を消し、受診日を優先する。入力画面用の決まりでは断らない。
    errors = FORM.validate(values, include_input=False)
    if errors:
        raise RowRejected("日付項目不正")
    from app.doctype import FORM_DEFINITIONS

    migration = FORM_DEFINITIONS["visit"].access_migration
    if migration is None:
        raise RuntimeError("受診予定のAccess移行対応表が登録されていません。")
    created_at = _local_timestamp(row.get(migration.created_at_column), "作成日時")
    updated_at = _local_timestamp(row.get(migration.updated_at_column), "最終更新日時")
    if created_at > updated_at:
        raise RowRejected("作成日時と最終更新日時の順序不正")
    written_at = _local_timestamp(row.get(migration.written_on_column), "記載日時")
    values["written_on"] = written_at.date().isoformat()
    return {
        "source_id": source_id,
        "source_identifier": _source_identifier(row.get("ID")),
        "access_patient_number": _ptid(row.get("利用者ID")),
        "values": values,
        "created_at": created_at,
        "updated_at": updated_at,
    }


def patient_numbers(rows: Iterable[dict[str, Any]]) -> list[int]:
    """Access行から形式が正しい利用者番号だけを重複なく集める。"""
    access_ids = set()
    for row in rows:
        try:
            access_ids.add(_ptid(row.get("利用者ID")))
        except RowRejected:
            continue
    return sorted(access_ids)


def prepare_import(rows: Iterable[dict[str, Any]], patient_matches: dict[int, list[int]],
                   residents: dict[int, Imported],
                   existing_ids: set[str] | None = None,
                   duplicate_id_column: str = "ID",
                   duplicate_mode: str = "reject_all") -> dict[str, Any]:
    """事前確認用に変換し、理由別の拒否行と重複取込済み件数をまとめる。"""
    source_rows = list(rows)
    if duplicate_mode != "reject_all":
        raise ValueError("受診予定の重複ID処理が対応表と一致しません。")
    counts = Counter(_source_identifier(row.get(duplicate_id_column)) for row in source_rows)
    duplicate_ids = {identifier for identifier, count in counts.items() if count > 1}
    rejects: dict[str, list[str]] = defaultdict(list)
    import_rows: list[dict[str, Any]] = []
    already_imported = 0
    existing_ids = existing_ids or set()

    for source in source_rows:
        identifier = _source_identifier(source.get(duplicate_id_column))
        if identifier in duplicate_ids:
            rejects["Access ID重複"].append(identifier)
            continue
        try:
            item = normalize_access_row(source)
        except RowRejected as error:
            rejects[error.reason].append(identifier)
            continue
        matched_ptids = patient_matches.get(item["access_patient_number"], [])
        if not matched_ptids:
            rejects[UNMATCHED_PATIENT_NUMBER].append(identifier)
            continue
        if len(matched_ptids) > 1:
            rejects[AMBIGUOUS_PATIENT_NUMBER].append(identifier)
            continue
        item["ptid"] = matched_ptids[0]
        imported = residents.get(item["ptid"])
        if imported is None:
            rejects["i-MEDIC利用者ID不一致"].append(identifier)
            continue
        if item["source_id"] in existing_ids:
            already_imported += 1
            continue

        provenance = {}
        for key, source_key in FIELD_SOURCE_KEYS.items():
            source_value = imported.items.get(source_key)
            if source_value is None:
                continue
            item["values"][key] = source_value.value
            provenance[key] = {
                "origin": "imedic", "recorded_on": source_value.recorded_on,
                "source_label": source_value.source_label, "date_kind": source_value.date_kind,
                "status": source_value.status, "note": "",
            }
        recorded_on = item["created_at"].date().isoformat()
        for field in FORM.fields:
            if field.key in provenance or field.key == "written_on":
                continue
            value = item["values"].get(field.key)
            provenance[field.key] = {
                "origin": "access", "recorded_on": recorded_on,
                "source_label": "Access 受診予定", "date_kind": "記録日",
                "status": "empty" if value is None else "present", "note": "",
            }
        item.update({
            "snapshot": {
                "basic": imported.basic, "diseases": [],
                "fetched_at": dt.datetime.now(JST).isoformat(timespec="seconds"),
            },
            "provenance": provenance,
        })
        import_rows.append(item)

    return {
        "total": len(source_rows), "rows": import_rows, "already_imported": already_imported,
        "rejects": dict(rejects),
    }


def _odbc_quote(value: str) -> str:
    return "{" + value.replace("}", "}}") + "}"


def load_pyodbc() -> Any:
    try:
        import pyodbc
    except ImportError as error:
        raise RuntimeError("pyodbcがありません。新しい配布一式でtrial_start.batを実行してください。") from error
    return pyodbc


def access_driver(pyodbc: Any) -> str:
    installed = set(pyodbc.drivers())
    drivers = [driver for driver in access_reader.ACCESS_DRIVERS if driver in installed]
    if not drivers:
        raise RuntimeError("Microsoft Access ODBCドライバーがありません。Accessドライバー導入後に再実行してください。")
    return drivers[0]


def access_connection_string(driver: str, path: Path) -> str:
    return f"DRIVER={_odbc_quote(driver)};DBQ={path.resolve()};"


def connect_access(path: Path, *, readonly: bool, pyodbc: Any | None = None) -> Any:
    driver_module = pyodbc or load_pyodbc()
    driver = access_driver(driver_module)
    return driver_module.connect(
        access_connection_string(driver, path), readonly=readonly, timeout=10,
    )


def choose_access_file(title: str = "Accessデータベースを選んでください") -> Path | None:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            selected = filedialog.askopenfilename(
                title=title,
                filetypes=(("Accessデータベース", "*.mdb *.accdb"), ("すべてのファイル", "*.*")),
                initialfile=config.access_database_name(),
            )
        finally:
            root.destroy()
    except Exception as error:
        raise RuntimeError("ファイル選択画面を開けませんでした。Windowsの画面からバッチを実行してください。") from error
    return Path(selected) if selected else None


def run(path: Path, log: batch_log.BatchLogger | None = None) -> int:
    from app.access_migration import run as run_shared_migration
    from app.doctype import FORM_DEFINITIONS

    mapping = FORM_DEFINITIONS["visit"].access_migration
    if mapping is None:
        raise RuntimeError("受診予定のAccess移行対応表が登録されていません。")
    return run_shared_migration(path, log, migrations=(mapping,))


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    from app.access_migration import main as run_shared_batch

    return run_shared_batch(argv, log_path=log_path)

if __name__ == "__main__":
    sys.exit(main())
