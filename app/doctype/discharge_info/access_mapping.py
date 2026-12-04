"""退所時情報提供書 Access 表からの宣言対応表。"""
from app.forms.access_migration import (
    AccessChoiceGroup, AccessColumn, AccessDuplicateRule, AccessMigration, AccessTable,
)
from app.doctype.discharge_info.schema import CHECK_GROUPS, FIELD_BY_KEY


CHOICE_GROUPS = tuple(
    AccessChoiceGroup(key, checks, multiple=multiple)
    for key, _label, _kind, _options, checks, multiple in CHECK_GROUPS
)

ALIASES = {
    "記載日": ("written_on", "date"),
    "記載者": ("writer", "text"),
}
CHECK_COLUMNS = {column for _key, _label, _kind, _options, checks, _multiple in CHECK_GROUPS for column, _value in checks}
# The legacy discharge table has no columns for these fields.
NON_ACCESS_FIELDS = frozenset({
    "care_level_from", "care_level_until", "writer_floor", "担当者名",
    "netakiri", "ninchi", "adl_documents", "adl_other_document",
    "reference_documents", "reference_other_document",
})

ACCESS_COLUMNS = [
    AccessColumn(column, field, converter=converter)
    for column, (field, converter) in ALIASES.items()
]
for field in FIELD_BY_KEY.values():
    if (field.key in NON_ACCESS_FIELDS or field.key in {"written_on", "writer"}
            or field.key in {key for key, *_ in CHECK_GROUPS}):
        continue
    if field.key in CHECK_COLUMNS or field.key in {"要介護度_申請中", "要介護度_区変中", "ターミナルケア_意向の話し合い", "ターミナルケア_意向_別紙参照"}:
        continue
    converter = {
        "date": "date", "number": "number", "check": "boolean", "choice": "choice",
    }.get(field.kind, "text")
    ACCESS_COLUMNS.append(AccessColumn(field.key, field.key, converter=converter))

ACCESS_MIGRATION = AccessMigration(
    primary_table="退所時情報提供書",
    patient_number_column="利用者ID",
    access_id_column="ID",
    access_id_type="integer",
    tables=(AccessTable("退所時情報提供書", (), ()),),
    columns=tuple(ACCESS_COLUMNS),
    choice_groups=CHOICE_GROUPS,
    duplicate_rule=AccessDuplicateRule(
        fields=("access_id",), mode="reject_all", phase="source", reason="Access ID重複",
    ),
    created_at_column="last_update",
    updated_at_column="last_update",
    source_label="Access 退所時情報提供書",
    clear_unreadable_optional=True,
)
