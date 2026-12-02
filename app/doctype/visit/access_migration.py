"""Access table mapping for visit forms."""

from __future__ import annotations

from typing import Any

from app.forms.access_migration import AccessDuplicateRule, AccessMigration, AccessTable

TABLE = "受診予定"
SCHEMA_COLUMNS = (
    "ID", "last_update", "利用者ID", "フロア", "氏名", "定期か緊急", "病院名", "科",
    "受診日", "予定月", "受診内容", "診療情報提供書", "予約時間", "出発時間", "送迎方法",
    "車椅子", "公用車手配", "家族待合せ場所", "備考", "入力者名", "create_date",
)
# Accessの氏名・フロアは個人情報の二重化を防ぐためSELECT対象にしない。
SELECT_COLUMNS = tuple(column for column in SCHEMA_COLUMNS if column not in {"氏名", "フロア"})
ACCESS_FIELDS = {
    "定期か緊急": ("schedule_type", {"定期", "緊急"}),
    "送迎方法": ("transport", {"公用車あり", "自家用車", "介護タクシー", "救急車", "家族送迎", "その他"}),
    "家族待合せ場所": ("family_meeting_place", {"施設", "病院", "その他"}),
    "車椅子": ("wheelchair", {"車椅子", "リクライニング車椅子", "ストレッチャー"}),
}
TEXT_FIELDS = {
    "病院名": ("hospital", 255), "科": ("department", 255),
    "受診内容": ("visit_reason", 255), "備考": ("notes", 255), "入力者名": ("writer", 255),
}


def _plan_rows(
    rows: list[dict[str, Any]], _related: dict[str, list[dict[str, Any]]],
    patient_matches: dict[int, list[int]],
) -> dict[str, Any]:
    return {"rows": rows, "patient_matches": patient_matches}


def _resolve_imedic(plan: dict[str, Any], patient_matches: dict[int, list[int]]) -> dict[int, Any]:
    from app import access_import, importer

    access_numbers = access_import.patient_numbers(plan["rows"])
    ptids = sorted({
        patient_matches[number][0]
        for number in access_numbers
        if len(patient_matches.get(number, [])) == 1
    })
    try:
        return importer.fetch_visit_residents(ptids)
    except Exception as error:
        raise RuntimeError("i-MEDICから利用者情報を確認できませんでした。何も書き込みません。") from error


def _existing_source_ids(_plan: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    from app.access_import import RowRejected, _source_id

    identifiers = []
    for row in rows:
        try:
            identifiers.append(_source_id(row.get("ID")))
        except RowRejected:
            continue
    return identifiers


def _prepare_rows(
    plan: dict[str, Any], residents: dict[int, Any], existing_source_ids: set[str],
    _external_keys: set[tuple[int, str]],
) -> dict[str, Any]:
    from app.access_import import prepare_import

    duplicate_column = MIGRATION.duplicate_rule.fields[0]
    duplicate_mode = MIGRATION.duplicate_rule.mode
    return prepare_import(
        plan["rows"], plan["patient_matches"], residents, existing_source_ids,
        duplicate_id_column=duplicate_column,
        duplicate_mode=duplicate_mode,
    )


def _saved_rows(preview: dict[str, Any]) -> list[dict[str, Any]]:
    return preview["rows"]


MIGRATION = AccessMigration(
    form_type="visit",
    primary_table=TABLE,
    patient_number_column="利用者ID",
    access_id_column="ID",
    tables=(AccessTable(TABLE, SCHEMA_COLUMNS, SELECT_COLUMNS),),
    exclusions=(),
    joins=(),
    duplicate_rule=AccessDuplicateRule(fields=("ID",)),
    migrated_by=("access_source_id",),
    created_at_column="create_date",
    updated_at_column="last_update",
    written_on_column="create_date",
    conflict_target="access_source_id",
    plan_rows=_plan_rows,
    resolve_imedic=_resolve_imedic,
    existing_source_ids=_existing_source_ids,
    existing_external_keys=lambda _plan, _lookup: [],
    prepare_rows=_prepare_rows,
    saved_rows=_saved_rows,
    description="受診予定",
)
