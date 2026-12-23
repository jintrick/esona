"""退所時指導書の項目・並び・看護サマリーから写す項目の宣言。

上半分は職員が入力する。下半分は、新規作成のときに最新の保存済みの看護サマリーから
共通の仕組み（app/forms/saved_form_copy.py）で写す表示専用の項目で、この画面では直さない。
区分と並びは legacy/excel/療養録.xls のシート「退所時指導書」（印刷範囲 AG3:CI82）による。
"""
from __future__ import annotations

from app.doctype.discharge_guidance.access_mapping import ACCESS_MIGRATION
from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import named_print_list, PrintPart, group_part, resident_part, value_part
from app.forms.saved_form_copy import SavedFormCopy


def _copied(key: str, label: str) -> FieldDefinition:
    return FieldDefinition(key, label, "calculated")


_JUSHIN = tuple(
    _copied(f"kango_jushin_{n}_{part}", f"次回受診{mark} {label}")
    for n, mark in ((1, "①"), (2, "②"), (3, "③"), (4, "④"))
    for part, label in (("date", "日付"), ("hospital", "病院名"), ("dept", "診療科"), ("reason", "理由"))
)

SCHEMA = FormSchema(
    key="discharge_guidance",
    title="退所時指導書",
    revised="2023年9月1日",
    fields=(
        FieldDefinition("written_on", "記載日", "date"),
        FieldDefinition("writer", "記載者", maxlen=40),
        FieldDefinition("医師名", "医師名", maxlen=255),
        FieldDefinition("薬剤師名", "薬剤師名", maxlen=255),
        FieldDefinition("指導内容_医師薬剤師", "指導内容（病状・服薬における注意点）", "textarea", maxlen=2000),
        _copied("kango_writer", "記載者（看護サマリー）"),
        _copied("kango_kazoku_shido", "家族指導"),
        FieldDefinition("相談員名", "相談員名", maxlen=255),
        FieldDefinition("指導内容_相談員", "相談員 指導内容", "textarea", maxlen=255),
        FieldDefinition("指導内容_介護支援専門員", "介護支援専門員 指導内容", "textarea", maxlen=255),
        _copied("kango_inf_hbs", "感染症 HBs抗原"),
        _copied("kango_inf_hcv", "感染症 HCV"),
        _copied("kango_inf_wa", "感染症 W氏"),
        _copied("kango_inf_mrsa", "感染症 MRSA"),
        _copied("kango_allergy_drug", "薬剤アレルギー"),
        _copied("kango_allergy_food", "食物アレルギー"),
        _copied("kango_vac_corona_count", "コロナワクチン 回数"),
        _copied("kango_vac_corona_date", "コロナワクチン 接種日"),
        _copied("kango_vac_haien_date", "肺炎球菌ワクチン 接種日"),
        *_JUSHIN,
        _copied("kango_fukuyaku", "服薬方法"),
        _copied("kango_fukuyaku_other", "服薬方法 その他の内容"),
        _copied("kango_shochi", "処置内容"),
        _copied("kango_gezai_pico", "ピコスルファートNa 使用"),
        _copied("kango_gezai_pico_drops", "ピコスルファートNa 量"),
        _copied("kango_gezai_pico_days", "ピコスルファートNa －日で内服"),
        _copied("kango_gezai_senno", "センノシド 使用"),
        _copied("kango_gezai_senno_tabs", "センノシド 量"),
        _copied("kango_gezai_senno_days", "センノシド －日で内服"),
        _copied("kango_gezai_mg", "酸化マグネシウム 使用"),
        _copied("kango_gezai_mg_mg", "酸化マグネシウム 量"),
        _copied("kango_gezai_mg_days", "酸化マグネシウム －日で内服"),
        _copied("kango_gezai_zayaku", "坐薬 使用"),
        _copied("kango_gezai_zayaku_days", "坐薬 －日で使用"),
    ),
)

# 写し先の項目 → 看護サマリーの項目。写し先は表示専用で、値は写し元と同じ形で保存する。
SAVED_FORM_COPY = SavedFormCopy(
    source_form="kango",
    fields=(
        ("kango_writer", "writer"),
        ("kango_kazoku_shido", "kazoku_shido"),
        ("kango_inf_hbs", "inf_hbs"),
        ("kango_inf_hcv", "inf_hcv"),
        ("kango_inf_wa", "inf_wa"),
        ("kango_inf_mrsa", "inf_mrsa"),
        ("kango_allergy_drug", "allergy_drug"),
        ("kango_allergy_food", "allergy_food"),
        ("kango_vac_corona_count", "vac_corona_count"),
        ("kango_vac_corona_date", "vac_corona_date"),
        ("kango_vac_haien_date", "vac_haien_date"),
        *(
            (f"kango_jushin_{n}_{part}", f"jushin_{n}_{part}")
            for n in (1, 2, 3, 4)
            for part in ("date", "hospital", "dept", "reason")
        ),
        ("kango_fukuyaku", "fukuyaku"),
        ("kango_fukuyaku_other", "fukuyaku_other"),
        ("kango_shochi", "shochi"),
        ("kango_gezai_pico", "gezai_pico"),
        ("kango_gezai_pico_drops", "gezai_pico_drops"),
        ("kango_gezai_pico_days", "gezai_pico_days"),
        ("kango_gezai_senno", "gezai_senno"),
        ("kango_gezai_senno_tabs", "gezai_senno_tabs"),
        ("kango_gezai_senno_days", "gezai_senno_days"),
        ("kango_gezai_mg", "gezai_mg"),
        ("kango_gezai_mg_mg", "gezai_mg_mg"),
        ("kango_gezai_mg_days", "gezai_mg_days"),
        ("kango_gezai_zayaku", "gezai_zayaku"),
        ("kango_gezai_zayaku_days", "gezai_zayaku_days"),
    ),
)

_MARKS = {1: "①", 2: "②", 3: "③", 4: "④"}
_JUSHIN_PARTS = (("date", "日付"), ("hospital", "病院名"), ("dept", "診療科"), ("reason", "理由"))
_GEZAI = (
    ("pico", "ピコスルファートNa", (("kango_gezai_pico", "使用", "presence"), ("kango_gezai_pico_drops", "量", "amount"), ("kango_gezai_pico_days", "－日で内服", "days"))),
    ("senno", "センノシド", (("kango_gezai_senno", "使用", "presence"), ("kango_gezai_senno_tabs", "量", "amount"), ("kango_gezai_senno_days", "－日で内服", "days"))),
    ("mg", "酸化マグネシウム", (("kango_gezai_mg", "使用", "presence"), ("kango_gezai_mg_mg", "量", "amount"), ("kango_gezai_mg_days", "－日で内服", "days"))),
    ("zayaku", "坐薬", (("kango_gezai_zayaku", "使用", "presence"), ("kango_gezai_zayaku_days", "－日で使用", "days"))),
)

INPUT_LAYOUT = (
    Section("記載", (
        Group("記載日", (Control("written_on"),), key="written-on"),
        Group("記載者", (Control("writer"),), key="writer"),
    ), key="written"),
    Section("医師・薬剤師", (
        Group("医師名", (Control("医師名"),), key="doctor"),
        Group("薬剤師名", (Control("薬剤師名"),), key="pharmacist"),
        Group("指導内容（病状・服薬における注意点）", (Control("指導内容_医師薬剤師"),), key="medical-cautions"),
    ), key="doctor-and-pharmacist"),
    Section("看護師", (
        Group("記載者（看護サマリー）", (Control("kango_writer"),), key="nursing-writer"),
        Group("家族指導", (Control("kango_kazoku_shido"),), key="nursing-family-guidance"),
    ), key="nursing"),
    Section("相談員", (
        Group("相談員名", (Control("相談員名"),), key="counselor-name"),
        Group("指導内容", (Control("指導内容_相談員"),), key="counselor-guidance"),
    ), key="counseling"),
    Section("介護支援専門員", (
        Group("指導内容", (Control("指導内容_介護支援専門員"),), key="care-manager-guidance"),
    ), key="care-management"),
    Section("看護サマリーより", (
        Group("感染症", (
            Control("kango_inf_hbs", short="HBs抗原"),
            Control("kango_inf_hcv", short="HCV"),
            Control("kango_inf_wa", short="W氏"),
            Control("kango_inf_mrsa", short="MRSA"),
        ), key="infections"),
        Group("薬剤アレルギー", (Control("kango_allergy_drug"),), key="drug-allergy"),
        Group("食物アレルギー", (Control("kango_allergy_food"),), key="food-allergy"),
        Group("コロナワクチン", (
            Control("kango_vac_corona_count", short="回数"),
            Control("kango_vac_corona_date", short="接種日"),
        ), key="corona-vaccine"),
        Group("肺炎球菌ワクチン", (Control("kango_vac_haien_date", short="接種日"),), key="pneumococcal-vaccine"),
        *(
            Group(f"次回受診{_MARKS[n]}", tuple(
                Control(f"kango_jushin_{n}_{part}", short=label) for part, label in _JUSHIN_PARTS
            ), key=f"visit-{n}")
            for n in (1, 2, 3, 4)
        ),
        Group("服薬方法", (
            Control("kango_fukuyaku", short="方法"),
            Control("kango_fukuyaku_other", short="その他の内容"),
        ), key="medication-method"),
        Group("処置内容", (Control("kango_shochi"),), key="treatment-details"),
        *(
            Group(f"使用下剤 {name}", tuple(Control(key, short=label) for key, label, _role in controls),
                  key=f"laxative-{laxative_key}")
            for laxative_key, name, controls in _GEZAI
        ),
    ), key="from-nursing-summary"),
)

PRINT_LAYOUT = (
    resident_part(show_address=True),
    group_part("doctor-and-pharmacist", "医師・薬剤師", value_part("医師名", "医師"),
               value_part("薬剤師名", "薬剤師"), value_part("指導内容_医師薬剤師", "病状・服薬における注意点")),
    group_part("nursing", "看護師", value_part("kango_writer", "記載者"),
               value_part("kango_kazoku_shido", "家族指導")),
    group_part("counseling", "相談員", value_part("相談員名", "氏名"), value_part("指導内容_相談員", "指導内容")),
    value_part("指導内容_介護支援専門員", "介護支援専門員"),
    group_part(
        "from-nursing-summary", "看護サマリーより",
        value_part("guidance-notes", "注記", external=True, literal=(
            "※食事、リハビリ、介護については別紙書類をご覧いただきますよう、お願いいたします。",
            "※何かご不便なことがございましたら、相談員またはケアマネジャーまでご連絡下さい。",
        )),
        group_part("infections", "感染症", *(
            value_part(key, label) for key, label in (
                ("kango_inf_hbs", "HBs抗原"), ("kango_inf_hcv", "HCV"),
                ("kango_inf_wa", "W氏"), ("kango_inf_mrsa", "MRSA"),
            )
        )),
        value_part("kango_allergy_drug", "薬剤アレルギー"),
        value_part("kango_allergy_food", "食物アレルギー"),
        group_part("corona-vaccine", "コロナワクチン", value_part("kango_vac_corona_count", "回数"),
                   value_part("kango_vac_corona_date", "接種日")),
        value_part("kango_vac_haien_date", "肺炎球菌ワクチン"),
        PrintPart("next-visits", "次回受診", records=tuple(
            tuple(value_part(f"kango_jushin_{number}_{key}", label, part=key) for key, label in _JUSHIN_PARTS)
            for number in (1, 2, 3, 4)
        )),
        group_part("medication-method", "服薬方法", value_part("kango_fukuyaku", "方法"),
                   value_part("kango_fukuyaku_other", "その他の内容")),
        value_part("kango_shochi", "処置内容"),
        named_print_list("laxative", *(group_part(
            f"laxative-{laxative_key}", name,
            *(value_part(key, label, part=role) for key, label, role in controls),
            part="laxative",
        ) for laxative_key, name, controls in _GEZAI)),
    ),
)
FORM = FormDefinition(
    schema=SCHEMA,
    slug="discharge_guidance",
    input_sections=INPUT_LAYOUT,
    print_sections=PRINT_LAYOUT,
    print_stylesheets=("css/pages/print-discharge_guidance.css",),
    carry_overrides={"written_on": "none", "writer": "none"},
    show_writer=True,
    access_migration=ACCESS_MIGRATION,
    saved_form_copy=SAVED_FORM_COPY,
)
