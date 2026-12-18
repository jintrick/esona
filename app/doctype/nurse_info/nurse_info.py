"""看護師情報提供書の項目・並び・取り込み元・受診予定から写す項目の宣言。

区分と並びは legacy/excel/療養録.xls のシート「看護師情報提供書」（印刷範囲 AH3:CJ66）による。
基本情報・身長・体重・最終バイタル・言語障害の あり／なし は i-MEDIC から、看護サマリー・
介護サマリーと同じ取り込みで読む。受診先は、新規作成の画面で同じ利用者の保存済みの受診予定を
選んで写す（共通の仕組み app/forms/saved_form_copy.py）。写した値はこの画面で直せる。
"""
from __future__ import annotations

from app.doctype.nurse_info.access_mapping import ACCESS_MIGRATION
from app.forms.definition import FormDefinition, FormHooks
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.hospital_catalog import hospital_department_suggestions
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintControl, PrintGroup, PrintSection
from app.forms.printing import format_field_pairs, format_field_summary
from app.forms.saved_form_copy import SavedFormCopy, SavedRecordChoice
from app.importer import ImportKey

_PRESENCE = ("あり", "なし")

SCHEMA = FormSchema(
    key="nurse_info",
    title="看護師情報提供書",
    revised="2025年2月4日",
    fields=(
        FieldDefinition("written_on", "記載 記載日", "date"),
        FieldDefinition("writer_floor", "記載 フロア", "choice", options=("1F", "2F", "3F", "4F")),
        FieldDefinition("writer", "記載 記載者", maxlen=255),
        FieldDefinition("height", "身長", "number", unit="cm"),
        FieldDefinition("weight", "体重", "number", unit="kg"),
        FieldDefinition("hospital", "病院名", "suggest", maxlen=255),
        FieldDefinition("department", "診療科", "suggest", maxlen=255),
        FieldDefinition("visit_date", "受診日", "date"),
        FieldDefinition("keika", "経過", "textarea", maxlen=2000),
        FieldDefinition("vital_date", "最終バイタル 測定日", "date"),
        FieldDefinition("vital_time", "最終バイタル 時刻", "time"),
        FieldDefinition("vital_bt", "最終バイタル BT", "number", unit="℃"),
        FieldDefinition("vital_bp_systolic", "最終バイタル 最高血圧", "number", unit="mmHg"),
        FieldDefinition("vital_bp_diastolic", "最終バイタル 最低血圧", "number", unit="mmHg"),
        FieldDefinition("vital_p", "最終バイタル P", "number", unit="回/分"),
        FieldDefinition("vital_spo2", "最終バイタル SPO₂", "number", unit="％"),
        FieldDefinition("shiryoku", "視力障害", "choice", options=_PRESENCE),
        FieldDefinition("shiryoku_note", "視力障害 備考", maxlen=255),
        FieldDefinition("choryoku", "聴力障害", "choice", options=_PRESENCE),
        FieldDefinition("choryoku_note", "聴力障害 備考", maxlen=255),
        FieldDefinition("gengo", "言語障害", "choice", options=_PRESENCE),
        FieldDefinition("gengo_note", "言語障害 備考", maxlen=255),
    ),
)

INPUT_LAYOUT = (
    Section("記載", (
        Group("記載", (
            Control("written_on", short="記載日"),
            Control("writer_floor", short="フロア"),
            Control("writer", short="記載者", size="m"),
        ), key="written-info"),
    ), key="written"),
    Section("基本情報", (
        Group("身長・体重", (
            Control("height", short="身長"),
            Control("weight", short="体重"),
        ), key="body-measurements"),
    ), key="basic-info"),
    Section("受診先", (
        Group("受診先", (
            Control("hospital", short="病院名", size="l"),
            Control("department", short="診療科", size="m"),
        ), key="destination"),
        Group("受診日", (Control("visit_date"),), key="destination-date"),
    ), key="visit-destination"),
    Section("経過", (
        Group("経過", (Control("keika"),), key="progress-text"),
    ), key="progress"),
    # 様式の順（BT、BP、P、SPO₂、測定日時）。
    Section("最終バイタル", (
        Group("BT", (Control("vital_bt"),), key="vital-bt"),
        Group("BP", (
            Control("vital_bp_systolic", short="最高血圧", size="s"),
            Control("vital_bp_diastolic", short="最低血圧", size="s"),
        ), key="vital-bp"),
        Group("P", (Control("vital_p"),), key="vital-p"),
        Group("SPO₂", (Control("vital_spo2"),), key="vital-spo2"),
        Group("測定日時", (
            Control("vital_date", short="測定日"),
            Control("vital_time", short="時刻"),
        ), key="vitals-measured-at"),
    ), key="latest-vitals"),
    Section("知覚・言語", tuple(
        Group(label, (
            Control(key, short="あり／なし"),
            Control(f"{key}_note", short="備考", size="l"),
        ), key=group_key)
        for key, label, group_key in (
            ("shiryoku", "視力障害", "vision-impairment"),
            ("choryoku", "聴力障害", "hearing-impairment"),
            ("gengo", "言語障害", "speech-impairment"),
        )
    ), key="perception-and-language"),
)

PRINT_LAYOUT = (
    PrintSection("基本情報", (
        PrintGroup("", (
            PrintControl("height", short="身長"),
            PrintControl("weight", short="体重"),
        ), formatter=format_field_pairs, key="body-measurements"),
    ), key="basic-info"),
    PrintSection("受診先", (
        PrintGroup("病院名", (PrintControl("hospital"),), key="destination-hospital"),
        PrintGroup("診療科", (PrintControl("department"),), key="destination-department"),
        PrintGroup("受診日", (PrintControl("visit_date"),), key="destination-date"),
    ), key="visit-destination"),
    PrintSection("経過", (
        PrintGroup("", (PrintControl("keika"),), key="progress-text"),
    ), key="progress"),
    PrintSection(
        "最終バイタル",
        # 様式の順（BT、BP、P、SPO₂、測定日時）。
        (
            PrintGroup("", (
                PrintControl("vital_bt", short="BT"),
                PrintControl("vital_bp_systolic", short="最高血圧"),
                PrintControl("vital_bp_diastolic", short="最低血圧"),
                PrintControl("vital_p", short="P"),
                PrintControl("vital_spo2", short="SPO₂"),
            ), formatter=format_field_pairs, key="vitals-values"),
            PrintGroup("測定日時", (
                PrintControl("vital_date", short="測定日"),
                PrintControl("vital_time", short="時刻"),
            ), formatter=format_field_summary, key="vitals-measured-at"),
        ),
        key="latest-vitals",
    ),
    PrintSection("知覚・言語", tuple(
        PrintGroup(label, (
            PrintControl(key, short=label),
            PrintControl(f"{key}_note", short="備考"),
        ), key=group_key)
        for key, label, group_key in (
            ("shiryoku", "視力障害", "vision-impairment"),
            ("choryoku", "聴力障害", "hearing-impairment"),
            ("gengo", "言語障害", "speech-impairment"),
        )
    ), key="perception-and-language"),
    # 様式の末尾の「看護師」「記入日」には、記載者・記載日を出す（新しい入力欄は作らない）。
    PrintSection("", (
        PrintGroup("看護師", (
            PrintControl("writer_floor", short="フロア"),
            PrintControl("writer", short="記載者"),
        ), key="signature-nurse"),
        PrintGroup("記入日", (PrintControl("written_on"),), key="signature-date"),
    ), key="nurse-signature"),
)

SOURCE_KEYS = {
    "height": ImportKey.HEIGHT,
    "weight": ImportKey.WEIGHT,
    "vital_date": ImportKey.VITAL_DATE,
    "vital_time": ImportKey.VITAL_TIME,
    "vital_bt": ImportKey.VITAL_BT,
    "vital_bp_systolic": ImportKey.VITAL_BP_SYSTOLIC,
    "vital_bp_diastolic": ImportKey.VITAL_BP_DIASTOLIC,
    "vital_p": ImportKey.VITAL_P,
    "vital_spo2": ImportKey.VITAL_SPO2,
    "gengo": ImportKey.GENGO_PRESENCE,
}

CARRY_OVERRIDES = {
    "written_on": "none",
    "writer_floor": "none",
    "writer": "none",
    "hospital": "none",
    "department": "none",
    "visit_date": "none",
}

SAVED_FORM_COPY = SavedFormCopy(
    source_form="visit",
    fields=(
        ("visit_date", "visit_date"),
        ("hospital", "hospital"),
        ("department", "department"),
    ),
    choice=SavedRecordChoice(date_field="visit_date", candidates="nearest_before_and_after_today"),
)

FORM = FormDefinition(
    schema=SCHEMA,
    slug="nurse_info",
    input_sections=INPUT_LAYOUT,
    print_sections=PRINT_LAYOUT,
    print_stylesheets=("css/pages/print-nurse_info.css",),
    print_empty_source_status=False,
    source_keys=SOURCE_KEYS,
    carry_overrides=CARRY_OVERRIDES,
    hooks=FormHooks(input_context=lambda: hospital_department_suggestions("hospital", "department")),
    access_migration=ACCESS_MIGRATION,
    saved_form_copy=SAVED_FORM_COPY,
)
