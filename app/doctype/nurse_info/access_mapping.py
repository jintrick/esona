"""Access columns for the historical nurse information letter (表「看護師情報提供書」)."""

from dataclasses import replace

from app.forms.access_migration import (
    AccessChoiceGroup,
    AccessColumn,
    AccessDuplicateRule,
    AccessMigration,
    AccessSplitColumn,
    AccessTable,
    AccessTimeParts,
)


ACCESS_COLUMNS = (
    AccessColumn("記載日", "written_on", converter="date_text", required=True),
    AccessColumn("記載者", "writer"),
    AccessColumn("身長", "height", converter="number"),
    AccessColumn("体重", "weight", converter="number"),
    AccessColumn("受診先_病院名", "hospital"),
    AccessColumn("受診先_診療科", "department"),
    AccessColumn("受診日", "visit_date", converter="date"),
    AccessColumn("経過", "keika"),
    AccessColumn("最終バイタル_測定日", "vital_date", converter="date"),
    AccessColumn("最終バイタル_BT", "vital_bt", converter="number"),
    AccessColumn("最終バイタル_P", "vital_p", converter="number"),
    AccessColumn("最終バイタル_SPO2", "vital_spo2", converter="number"),
    AccessColumn("視覚障害_備考", "shiryoku_note"),
    AccessColumn("聴覚障害_備考", "choryoku_note"),
    AccessColumn("言語障害_備考", "gengo_note"),
)

# あり／なし が2列に分かれている欄は1つの選択肢にまとめる。両方とも立っていない行は空、
# 両方とも立っている行は共通の規則で先頭（あり）を採用し、警告として数える。
ACCESS_CHOICE_GROUPS = (
    AccessChoiceGroup(
        "writer_floor",
        tuple((f"記載者_フロア_{floor}", floor) for floor in ("1F", "2F", "3F", "4F")),
    ),
    AccessChoiceGroup("shiryoku", (("視覚障害_あり", "あり"), ("視覚障害_なし", "なし"))),
    AccessChoiceGroup("choryoku", (("聴覚障害_あり", "あり"), ("聴覚障害_なし", "なし"))),
    AccessChoiceGroup("gengo", (("言語障害_あり", "あり"), ("言語障害_なし", "なし"))),
)

ACCESS_MIGRATION = AccessMigration(
    clear_unreadable_optional=True,
    primary_table="看護師情報提供書",
    patient_number_column="利用者ID",
    access_id_column="ID",
    access_id_type="integer",
    tables=(AccessTable("看護師情報提供書", (), ()),),
    columns=ACCESS_COLUMNS,
    choice_groups=ACCESS_CHOICE_GROUPS,
    split_columns=(AccessSplitColumn(
        "最終バイタル_BP",
        ("vital_bp_systolic", "vital_bp_diastolic"),
        invalid_reason="血圧を読めず空にした",
    ),),
    time_parts=(AccessTimeParts(
        "最終バイタル_測定時",
        "最終バイタル_測定分",
        "vital_time",
        invalid_reason="測定時刻を読めず空にした",
    ),),
    duplicate_rule=AccessDuplicateRule(
        fields=("access_id",), mode="reject_all", phase="source", reason="Access ID重複",
    ),
    created_at_column="last_update",
    updated_at_column="last_update",
    source_label="Access 看護師情報提供書",
)
ACCESS_MIGRATION = replace(
    ACCESS_MIGRATION,
    tables=(AccessTable(
        "看護師情報提供書",
        ACCESS_MIGRATION.source_columns,
        ACCESS_MIGRATION.source_columns,
    ),),
)
