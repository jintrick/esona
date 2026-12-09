"""退所時指導書 Access 表からの宣言対応表。

Access の表には、看護サマリーから写していた下半分の列が無い。移した記録の下半分は空のままにする。
"""
from app.forms.access_migration import (
    AccessColumn, AccessDuplicateRule, AccessMigration, AccessTable,
)


ACCESS_MIGRATION = AccessMigration(
    primary_table="退所時指導書",
    patient_number_column="利用者ID",
    access_id_column="ID",
    access_id_type="integer",
    tables=(AccessTable("退所時指導書", (), ()),),
    columns=(
        AccessColumn("記載日", "written_on", converter="date"),
        AccessColumn("記載者", "writer"),
        AccessColumn("医師名", "医師名"),
        AccessColumn("薬剤師名", "薬剤師名"),
        AccessColumn("指導内容_医師薬剤師", "指導内容_医師薬剤師"),
        AccessColumn("相談員名", "相談員名"),
        AccessColumn("指導内容_相談員", "指導内容_相談員"),
        AccessColumn("指導内容_介護支援専門員", "指導内容_介護支援専門員"),
    ),
    duplicate_rule=AccessDuplicateRule(
        fields=("access_id",), mode="reject_all", phase="source", reason="Access ID重複",
    ),
    created_at_column="last_update",
    updated_at_column="last_update",
    source_label="Access 退所時指導書",
    clear_unreadable_optional=True,
)
