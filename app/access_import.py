"""Windows-only, one-way importer for the legacy Access appointment table."""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from app import access_reader, config, db, importer, store
from app.doctype.visit.visit import FORM
from app.importer import ImportKey, Imported

TABLE = "受診予定"
UNMATCHED_PATIENT_NUMBER = "i-MEDIC利用者番号が見つからない"
AMBIGUOUS_PATIENT_NUMBER = "i-MEDIC利用者番号が複数人に該当"
SCHEMA_COLUMNS = (
    "ID", "last_update", "利用者ID", "フロア", "氏名", "定期か緊急", "病院名", "科",
    "受診日", "予定月", "受診内容", "診療情報提供書", "予約時間", "出発時間", "送迎方法",
    "車椅子", "公用車手配", "家族待合せ場所", "備考", "入力者名", "create_date",
)
# Accessの氏名・フロアは個人情報の二重化を防ぐためSELECT対象にしない。
SELECT_COLUMNS = tuple(column for column in SCHEMA_COLUMNS if column not in {"氏名", "フロア"})
JST = dt.timezone(dt.timedelta(hours=9))
FIELD_SOURCE_KEYS = FORM.source_keys
ACCESS_FIELDS = {
    "定期か緊急": ("schedule_type", {"定期", "緊急"}),
    "送迎方法": ("transport", {"公用車あり", "自家用車", "介護タクシー", "救急車", "家族送迎", "その他"}),   # 使わなくなった古い選択肢も、そのままの文字で取り込む
    "家族待合せ場所": ("family_meeting_place", {"施設", "病院", "その他"}),
    "車椅子": ("wheelchair", {"車椅子", "リクライニング車椅子", "ストレッチャー"}),
}
ACCESS_FIELD_OPTIONS = {
    TABLE: {column: choices for column, (_, choices) in ACCESS_FIELDS.items()},
    "入所": {
        "入所時送迎": {"公用車", "家族", "タクシー", "その他"},
        "退所時送迎": {"公用車", "家族", "タクシー", "その他"},
    },
    "送迎": {
        "車椅子_迎": {"普通", "リクライニング", "なし", "ストレッチャー"},
        "車椅子_送": {"普通", "リクライニング", "なし", "ストレッチャー"},
    },
}
ACCESS_KEY_REFERENCES = {("送迎", "入所ID"): ("入所", "ID")}
TEXT_FIELDS = {
    "病院名": ("hospital", 255), "科": ("department", 255),
    "受診内容": ("visit_reason", 255), "備考": ("notes", 255), "入力者名": ("writer", 255),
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
    created_at = _local_timestamp(row.get("create_date"), "作成日時")
    updated_at = _local_timestamp(row.get("last_update"), "最終更新日時")
    if created_at > updated_at:
        raise RowRejected("作成日時と最終更新日時の順序不正")
    values["written_on"] = created_at.date().isoformat()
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
                   existing_ids: set[str] | None = None) -> dict[str, Any]:
    """事前確認用に変換し、理由別の拒否行と重複取込済み件数をまとめる。"""
    source_rows = list(rows)
    counts = Counter(_source_identifier(row.get("ID")) for row in source_rows)
    duplicate_ids = {identifier for identifier, count in counts.items() if count > 1}
    rejects: dict[str, list[str]] = defaultdict(list)
    import_rows: list[dict[str, Any]] = []
    already_imported = 0
    existing_ids = existing_ids or set()

    for source in source_rows:
        identifier = _source_identifier(source.get("ID"))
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
        raise RuntimeError("pyodbcがありません。新しい配布一式でtrial_setup.batを実行してください。") from error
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


def _read_access_table(
    path: Path,
    table: str = TABLE,
    schema_columns: tuple[str, ...] = SCHEMA_COLUMNS,
    select_columns: tuple[str, ...] = SELECT_COLUMNS,
) -> list[dict[str, Any]]:
    spec = {
        "table": table,
        "schema_columns": list(schema_columns),
        "select_columns": list(select_columns),
    }
    return access_reader.read_tables(path, [spec])[0]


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


def _choose_file(table: str = TABLE) -> Path | None:
    titles = {
        TABLE: "受診予定が入ったAccessファイルを選んでください",
        "入所": "入所記録が入ったAccessファイルを選んでください",
    }
    return choose_access_file(titles.get(table, f"{table}が入ったAccessファイルを選んでください"))


def _print_preview(result: dict[str, Any], matched_count: int, access_ids: set[int]) -> None:
    print(f"Accessの行数: {result['total']}")
    print(f"Access 利用者番号: {len(access_ids)}人")
    print(f"i-MEDIC利用者番号から一意に引けた: {matched_count}/{len(access_ids)}人")
    print(f"新規取込候補: {len(result['rows'])}件")
    print(f"取込済み（再実行のため対象外）: {result['already_imported']}件")
    rejected_count = sum(len(identifiers) for identifiers in result["rejects"].values())
    print(f"取込対象外: {rejected_count}件")
    for reason, identifiers in sorted(result["rejects"].items()):
        print(f"  {reason}: {len(identifiers)}件")


def run(path: Path, input_fn=input) -> int:
    source_rows = _read_access_table(path)

    access_ids = set(patient_numbers(source_rows))
    try:
        patient_matches = importer.fetch_access_patient_matches(sorted(access_ids))
    except Exception as error:
        raise RuntimeError(
            "i-MEDICの利用者番号変換表（tbl_ptcnv）を読み取れませんでした。"
            "権限と接続を確認してください。何も書き込みません。"
        ) from error
    resident_ptids = sorted({
        ptids[0] for ptids in patient_matches.values() if len(ptids) == 1
    })
    try:
        residents = importer.fetch_visit_residents(resident_ptids)
    except Exception as error:
        raise RuntimeError("i-MEDICから利用者情報を確認できませんでした。何も書き込みません。") from error
    # 値が不正な行も含め、同じAccess IDの既取込状況を事前表示する。
    source_ids = []
    for row in source_rows:
        try:
            source_ids.append(_source_id(row.get("ID")))
        except RowRejected:
            continue
    try:
        existing = store.access_source_ids(source_ids)
    except Exception as error:
        raise RuntimeError("独自データ用DBで取込履歴を確認できませんでした。先に新しいアプリを一度起動してください。") from error
    preview = prepare_import(source_rows, patient_matches, residents, existing)
    matched = sum(1 for ptids in patient_matches.values() if len(ptids) == 1)
    _print_preview(preview, matched, access_ids)
    if not preview["rows"]:
        print("新規に取り込める行がありません。データベースは変更していません。")
        return 0

    confirmation = input_fn("利用者IDが同じ番号体系だと施設で確認済みなら「同番号体系を確認」と入力: ").strip()
    if confirmation != "同番号体系を確認":
        print("確認されなかったため、データベースは変更していません。")
        return 2
    confirmation = input_fn("表示した内容で独自データ用DBへ一方向に取り込むには「取込実行」と入力: ").strip()
    if confirmation != "取込実行":
        print("実行されなかったため、データベースは変更していません。")
        return 2

    try:
        refreshed_patient_matches = importer.fetch_access_patient_matches(sorted(access_ids))
        if any(
            refreshed_patient_matches.get(row["access_patient_number"]) != [row["ptid"]]
            for row in preview["rows"]
        ):
            raise RuntimeError("確認中に利用者番号の対応が変わりました。最初から再実行してください。")
    except RuntimeError:
        raise
    except Exception as error:
        raise RuntimeError(
            "i-MEDICの利用者番号変換表（tbl_ptcnv）を読み取れませんでした。"
            "権限と接続を確認してください。何も書き込みません。"
        ) from error
    try:
        db.init_app_db()
    except Exception as error:
        raise RuntimeError("独自データ用DBを準備できませんでした。取り込みは開始していません。") from error
    # 事前確認後に別プロセスが先に取り込んだ場合も、最新の台帳で重複を除く。
    try:
        existing_after_confirmation = store.access_source_ids([row["source_id"] for row in preview["rows"]])
        to_import = [row for row in preview["rows"] if row["source_id"] not in existing_after_confirmation]
        imported_count = store.import_access_rows(to_import)
    except Exception as error:
        raise RuntimeError("独自データ用DBへの一括取り込みに失敗しました。全件を取り消しました。") from error
    print(f"取込完了: 新規{imported_count}件、実行確認後に別処理で取込済み{len(to_import) - imported_count}件。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Accessの受診予定を帳票へ一方向に取り込みます")
    parser.add_argument("--path", type=Path, help="Accessファイル。省略時はファイル選択画面を開く")
    args = parser.parse_args(argv)
    path = args.path or _choose_file()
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
