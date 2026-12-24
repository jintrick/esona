"""Access「日次レポート」の列と施設業務日誌の項目の対応表（ADR 0015。移行の仕組みは共通）。

人数の列は i-MEDIC から数え直さず、Access に保存されていた値をそのまま移す。
介護度加重合計・一人当たり・件数は、同じ入力から同じ式で求め直すので対応表に入れない。
"""
from __future__ import annotations

from app.forms.access_migration import (
    AccessColumn,
    AccessDuplicateRule,
    AccessLookup,
    AccessMigration,
    AccessRows,
    AccessTable,
)

# 項目キー → Access の列名（人数）
_COUNT_COLUMNS = {
    "total": "入所者総数",
    "admit_male": "入所者数_入所_男", "admit_female": "入所者数_入所_女",
    "stay_male": "入所者数_SS_男", "stay_female": "入所者数_SS_女",
    "care_support1": "入所者数_要支援1", "care_support2": "入所者数_要支援2",
    "care_level1": "入所者数_要介護1", "care_level2": "入所者数_要介護2", "care_level3": "入所者数_要介護3",
    "care_level4": "入所者数_要介護4", "care_level5": "入所者数_要介護5", "care_applying": "入所者数_申請中",
    "moved_in_facility": "入退所等人数_入所", "moved_out_facility": "入退所等人数_退所",
    "transfer_in": "入退所等人数_転入", "transfer_out": "入退所等人数_転出",
    "rescue_stretcher": "救護区分_担送", "rescue_wheelchair": "救護区分_護送", "rescue_walking": "救護区分_独歩",
    "bedridden_j1": "寝たきり度_J1", "bedridden_j2": "寝たきり度_J2", "bedridden_a1": "寝たきり度_A1",
    "bedridden_a2": "寝たきり度_A2", "bedridden_b1": "寝たきり度_B1", "bedridden_b2": "寝たきり度_B2",
    "bedridden_c1": "寝たきり度_C1", "bedridden_c2": "寝たきり度_C2",
    "dementia_none": "認知度_なし", "dementia_1": "認知度_I", "dementia_2a": "認知度_IIa",
    "dementia_2b": "認知度_IIb", "dementia_3a": "認知度_IIIa", "dementia_3b": "認知度_IIIb",
    "dementia_4": "認知度_IV", "dementia_m": "認知度_M",
}
# 看護処置の項目番号（app/nursing_care_schedule.PROCEDURES）→ Access の列名の末尾
_PROCEDURE_COLUMNS = {
    1: "点滴", 2: "褥瘡処置", 3: "皮膚剥離処置", 4: "胃ろう", 5: "腎膀胱瘻", 6: "インシュリン", 7: "血糖チェック",
    8: "人工肛門", 9: "酸素吸入", 10: "吸引", 11: "ペースメーカー", 12: "骨折治療中", 13: "尿道カテーテル留置",
}
_ROW_COLUMNS = {
    "visit": ("受診状況", {"kind": "定期臨時", "room": "居室", "resident": "利用者",
                         "hospital": "受診医療機関", "department": "診療科", "result": "結果"}),
    "outing": ("外出外泊", {"kind": "外出外泊", "room": "居室", "resident": "利用者", "period": "期間"}),
    "transfer": ("転入転出", {"kind": "転入転出", "room": "居室", "resident": "利用者", "destination": "転入転出先"}),
}
# Excel の印刷マクロ（定期臨時チェック）と同じく、「定」「臨」を含む文字を直す。
_KIND_FIXES = {
    "kind": {
        "visit": (("定", "定期"), ("臨", "臨時")),
        "outing": (("外出", "外出"), ("外泊", "外泊")),
        "transfer": (("転入", "転入"), ("転出", "転出")),
    },
}

_COLUMNS = (
    AccessColumn("フロア", "floor", required=True),
    AccessColumn("日付", "log_date", converter="date", required=True),
    AccessColumn("責任者_介護", "manager_care"),
    AccessColumn("責任者_看護", "manager_nursing"),
    AccessColumn("負担度_看護スタッフ数", "nurse_staff", converter="number"),
    AccessColumn("負担度_介護スタッフ数", "care_staff", converter="number"),
    AccessColumn("レクリエーション他", "recreation"),
    *(AccessColumn(column, key, converter="number") for key, column in _COUNT_COLUMNS.items()),
    *(AccessColumn(f"看護処置等_{name}", f"procedure_{number}", converter="number")
      for number, name in _PROCEDURE_COLUMNS.items()),
)
# Access は区分ごとに5組の列を持つ。
_ROW_GROUPS = tuple(
    AccessRows(prefix, rows=tuple(
        tuple(
            AccessColumn(
                f"{access_prefix}_{row}_{column}", field,
                converter="choice" if field == "kind" else "text", unknown_choice="clear",
                choice_containing=_KIND_FIXES["kind"][prefix] if field == "kind" else (),
            )
            for field, column in columns.items()
        )
        for row in range(1, 6)
    ))
    for prefix, (access_prefix, columns) in _ROW_COLUMNS.items()
)
_SOURCE_COLUMNS = tuple(dict.fromkeys((
    "レポートID", *(column.column for column in _COLUMNS),
    *(column.column for group in _ROW_GROUPS for row in group.rows for column in row),
)))

ACCESS_MIGRATION = AccessMigration(
    primary_table="日次レポート",
    patient_number_column="",
    access_id_column="レポートID",
    access_id_type="integer",
    tables=(AccessTable("日次レポート", _SOURCE_COLUMNS, _SOURCE_COLUMNS),),
    columns=_COLUMNS,
    row_groups=_ROW_GROUPS,
    duplicate_rule=AccessDuplicateRule(
        fields=("floor", "log_date"), mode="reject_all", reason="同じフロア・同じ日付が複数ある",
    ),
    lookup=AccessLookup(kind="floor_day", floor_field="floor", date_field="log_date"),
    clear_unreadable_optional=True,
    source_label="Access 日次レポート",
)
