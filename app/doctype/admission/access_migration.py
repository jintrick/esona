"""Access table mapping for admission forms."""

from __future__ import annotations

from typing import Any

from app.forms.access_migration import (
    AccessDuplicateRule, AccessExclusion, AccessJoin, AccessMigration, AccessTable,
)

TABLE = "入所"
RIDES_TABLE = "送迎"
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
ACCESS_FIELD_OPTIONS = {
    TABLE: {
        "入所時送迎": {"公用車", "家族", "タクシー", "その他"},
        "退所時送迎": {"公用車", "家族", "タクシー", "その他"},
    },
    RIDES_TABLE: {
        "車椅子_迎": {"普通", "リクライニング", "なし", "ストレッチャー"},
        "車椅子_送": {"普通", "リクライニング", "なし", "ストレッチャー"},
    },
}
ACCESS_KEY_REFERENCES = {(RIDES_TABLE, "入所ID"): (TABLE, "ID")}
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


def _plan_rows(
    rows: list[dict[str, Any]], related: dict[str, list[dict[str, Any]]],
    patient_matches: dict[int, list[int]],
) -> dict[str, Any]:
    from app import access_admission_import

    exclusion = MIGRATION.exclusions[0]
    join = MIGRATION.joins[0]
    duplicates = MIGRATION.duplicate_rule
    return access_admission_import._plan_access_rows(
        rows,
        related[join.table],
        patient_matches,
        waiting_column=exclusion.column,
        waiting_value=exclusion.value,
        ride_source_key=join.source_key,
        ride_related_key=join.related_key,
        ride_latest_by=join.latest_by,
        duplicate_fields=duplicates.fields,
        duplicate_order=duplicates.order_by,
        duplicate_mode=duplicates.mode,
    )


def _resolve_imedic(plan: dict[str, Any], _patient_matches: dict[int, list[int]]) -> dict[Any, Any]:
    from app import access_admission_import, importer

    try:
        rows = importer.fetch_admission_import_candidates(plan["records"])
    except Exception as error:
        raise RuntimeError("i-MEDICの入所・SS予定を確認できませんでした。何も書き込みません。") from error
    return {
        "candidates": access_admission_import._candidate_map(rows),
        "reasons": access_admission_import._candidate_reasons(rows),
    }


def _existing_source_ids(plan: dict[str, Any], _rows: list[dict[str, Any]]) -> list[str]:
    return [row["source_id"] for row in plan["records"]]


def _existing_external_keys(
    plan: dict[str, Any], lookup: dict[str, Any],
) -> list[tuple[int, str]]:
    candidates = lookup["candidates"]
    keys = {
        (row["ptid"], record_ids[0])
        for row in plan["records"]
        if len(record_ids := candidates.get(row["record_key"], [])) == 1
    }
    return sorted(keys)


def _prepare_rows(
    plan: dict[str, Any], candidates: dict[Any, list[str]], existing_source_ids: set[str],
    existing_external_keys: set[tuple[int, str]],
) -> dict[str, Any]:
    from app.access_admission_import import prepare_import

    return prepare_import(
        plan,
        candidates["candidates"],
        existing_source_ids,
        existing_external_keys,
        candidates["reasons"],
    )


def _saved_rows(preview: dict[str, Any]) -> list[dict[str, Any]]:
    from app.doctype.admission.admission import FORM
    from app.access_admission_import import _form_import_row

    imported_rows = []
    for row in preview["rows"]:
        imported = FORM.fetch_external_import(row["ptid"], row["external_record_id"])
        if bool(imported.external_state.get("cancelled")) is not row["cancelled"]:
            raise RuntimeError("移行中にi-MEDICの予定状態が変わりました。最初から再実行してください。")
        imported_rows.append(_form_import_row(row, imported))
    return imported_rows


MIGRATION = AccessMigration(
    form_type="admission",
    primary_table=TABLE,
    patient_number_column="利用者ID",
    access_id_column="ID",
    tables=(
        AccessTable(TABLE, SCHEMA_COLUMNS, SELECT_COLUMNS),
        AccessTable(RIDES_TABLE, RIDE_COLUMNS, RIDE_COLUMNS),
    ),
    exclusions=(AccessExclusion("待機", True, "待機（対象外）"),),
    joins=(AccessJoin(RIDES_TABLE, "ID", "入所ID", "last_update"),),
    duplicate_rule=AccessDuplicateRule(
        fields=("ptid", "admission_date"),
        order_by=("updated_at", "access_id"),
        mode="keep_latest",
    ),
    migrated_by=("access_source_id", "external_record_ptid", "external_record_id"),
    created_at_column="last_update",
    updated_at_column="last_update",
    written_on_column="last_update",
    conflict_target="all_unique_constraints",
    plan_rows=_plan_rows,
    resolve_imedic=_resolve_imedic,
    existing_source_ids=_existing_source_ids,
    existing_external_keys=_existing_external_keys,
    prepare_rows=_prepare_rows,
    saved_rows=_saved_rows,
    description="入所記録",
)
