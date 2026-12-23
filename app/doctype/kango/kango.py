"""One form definition with its form-specific presentation and business rules."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from typing import Any

from app.doctype.kango.access_mapping import ACCESS_MIGRATION
from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintPart, group_part as _group, value_part as _value

KANGO = FormSchema(
    key="kango",
    title="看護サマリー",
    revised="2024年12月5日",
    fields=(
        FieldDefinition(key="written_on", label="記載 記載日", kind="date"),
        FieldDefinition(
            key="writer_floor",
            label="記載 フロア",
            kind="choice",
            options=("1F", "2F", "3F", "4F"),
        ),
        FieldDefinition(key="writer", label="記載 記載者", maxlen=40),
        FieldDefinition(key="stay_from", label="入所期間 開始", kind="date"),
        FieldDefinition(key="stay_to", label="入所期間 終了", kind="date"),
        FieldDefinition(
            key="inf_hbs", label="感染症 HBs抗原", kind="choice", options=("＋", "－")
        ),
        FieldDefinition(
            key="inf_hcv", label="感染症 HCV", kind="choice", options=("＋", "－")
        ),
        FieldDefinition(
            key="inf_wa", label="感染症 W氏", kind="choice", options=("＋", "－")
        ),
        FieldDefinition(
            key="inf_mrsa", label="感染症 MRSA", kind="choice", options=("＋", "－")
        ),
        FieldDefinition(key="allergy_drug", label="薬剤アレルギー", maxlen=255),
        FieldDefinition(key="allergy_food", label="食物アレルギー", maxlen=255),
        FieldDefinition(
            key="netakiri",
            label="寝たきり度（障害自立度）",
            kind="choice",
            options=("自立", "J1", "J2", "A1", "A2", "B1", "B2", "C1", "C2"),
        ),
        FieldDefinition(
            key="ninchi",
            label="認知度（認知症自立度）",
            kind="choice",
            options=("なし", "Ⅰ", "Ⅱa", "Ⅱb", "Ⅲa", "Ⅲb", "Ⅳ", "M"),
        ),
        FieldDefinition(key="hdsr", label="長谷川式 点数", kind="number", unit="/30点"),
        FieldDefinition(key="hdsr_date", label="長谷川式 評価日", kind="date"),
        FieldDefinition(
            key="height", label="身長・体重 身長", kind="number", unit="cm"
        ),
        FieldDefinition(
            key="weight", label="身長・体重 体重", kind="number", unit="kg"
        ),
        FieldDefinition(key="vac_corona_none", label="コロナ 未接種", kind="check"),
        FieldDefinition(
            key="vac_corona_count", label="コロナ 回数", kind="number", unit="回目"
        ),
        FieldDefinition(key="vac_corona_date", label="コロナ 接種日", kind="date"),
        FieldDefinition(key="vac_corona_when", label="コロナ 接種時期", maxlen=40),
        FieldDefinition(key="vac_haien_none", label="肺炎球菌 未接種", kind="check"),
        FieldDefinition(key="vac_haien_date", label="肺炎球菌 接種日", kind="date"),
        FieldDefinition(key="vac_haien_when", label="肺炎球菌 接種時期", maxlen=40),
        FieldDefinition(
            key="vac_influ_none", label="インフルエンザ 未接種", kind="check"
        ),
        FieldDefinition(
            key="vac_influ_date", label="インフルエンザ 接種日", kind="date"
        ),
        FieldDefinition(
            key="vac_influ_when", label="インフルエンザ 接種時期", maxlen=40
        ),
        FieldDefinition(key="vac_note", label="ワクチン 備考", maxlen=255),
        FieldDefinition(key="kiou_note", label="既往歴の備考", maxlen=255),
        FieldDefinition(
            key="keika", label="入所中の経過", kind="textarea", maxlen=1300
        ),
        FieldDefinition(key="jushin_1_date", label="次回受診① 日付", maxlen=40),
        FieldDefinition(key="jushin_1_hospital", label="次回受診① 病院名", maxlen=60),
        FieldDefinition(key="jushin_1_dept", label="次回受診① 診療科", maxlen=40),
        FieldDefinition(key="jushin_1_reason", label="次回受診① 理由", maxlen=255),
        FieldDefinition(key="jushin_2_date", label="次回受診② 日付", maxlen=40),
        FieldDefinition(key="jushin_2_hospital", label="次回受診② 病院名", maxlen=60),
        FieldDefinition(key="jushin_2_dept", label="次回受診② 診療科", maxlen=40),
        FieldDefinition(key="jushin_2_reason", label="次回受診② 理由", maxlen=255),
        FieldDefinition(key="jushin_3_date", label="次回受診③ 日付", maxlen=40),
        FieldDefinition(key="jushin_3_hospital", label="次回受診③ 病院名", maxlen=60),
        FieldDefinition(key="jushin_3_dept", label="次回受診③ 診療科", maxlen=40),
        FieldDefinition(key="jushin_3_reason", label="次回受診③ 理由", maxlen=255),
        FieldDefinition(key="jushin_4_date", label="次回受診④ 日付", maxlen=40),
        FieldDefinition(key="jushin_4_hospital", label="次回受診④ 病院名", maxlen=60),
        FieldDefinition(key="jushin_4_dept", label="次回受診④ 診療科", maxlen=40),
        FieldDefinition(key="jushin_4_reason", label="次回受診④ 理由", maxlen=255),
        FieldDefinition(key="vital_date", label="測定日時 測定日", kind="date"),
        FieldDefinition(key="vital_time", label="測定日時 時刻", kind="time"),
        FieldDefinition(key="vital_bt", label="測定値 BT", kind="number", unit="℃"),
        FieldDefinition(key="vital_bp_systolic", label="測定値 最高血圧", kind="number", unit="mmHg"),
        FieldDefinition(key="vital_bp_diastolic", label="測定値 最低血圧", kind="number", unit="mmHg"),
        FieldDefinition(key="vital_p", label="測定値 P", kind="number", unit="回/分"),
        FieldDefinition(
            key="vital_spo2", label="測定値 SPO₂", kind="number", unit="％"
        ),
        FieldDefinition(
            key="kyuin", label="吸引 有無", kind="choice", options=("あり", "なし")
        ),
        FieldDefinition(
            key="kyuin_count", label="吸引 頻度", kind="number", unit="回/日位"
        ),
        FieldDefinition(
            key="jokuso_part",
            label="褥瘡 部位",
            kind="multi",
            options=("後頭部", "肩甲骨部", "仙骨部", "踵部", "その他"),
        ),
        FieldDefinition(key="jokuso_other", label="褥瘡 その他の部位", maxlen=255),
        FieldDefinition(key="shochi", label="処置内容", kind="textarea", maxlen=300),
        FieldDefinition(
            key="chiryoshoku1",
            label="治療食① 種類",
            kind="choice",
            allow_custom_choice=True,
            options=(
                "胃潰瘍食",
                "貧血食",
                "膵臓病食",
                "肝臓病食",
                "痛風食",
                "糖尿食",
                "心臓疾患減塩食",
                "腎臓病食",
                "脂質異常症食",
                "高度肥満症食",
                "減塩食",
            ),
        ),
        FieldDefinition(
            key="chiryoshoku1_kcal",
            label="治療食① カロリー",
            kind="number",
            unit="kcal",
        ),
        FieldDefinition(key="chiryoshoku2", label="治療食②（自由記述）", maxlen=255),
        FieldDefinition(
            key="shushoku",
            label="主食 形態",
            kind="choice",
            options=("常食", "全粥", "軟米飯", "ミキサー", "その他"),
        ),
        FieldDefinition(key="shushoku_other", label="主食 その他の内容", maxlen=255),
        FieldDefinition(
            key="fukushoku",
            label="副食 形態",
            kind="choice",
            options=("普通", "軟菜", "キザミ", "ミキサー", "その他"),
        ),
        FieldDefinition(key="fukushoku_other", label="副食 その他の内容", maxlen=255),
        FieldDefinition(
            key="sesshu", label="摂取量 状況", kind="choice", options=("良好", "不良")
        ),
        FieldDefinition(key="sesshu_note", label="摂取量 備考", maxlen=255),
        FieldDefinition(
            key="toromi",
            label="とろみ",
            kind="choice",
            options=("なし", "弱(0.5%)", "中(1.0%)", "強(3.0%)"),
            allow_custom_choice=True,
        ),
        FieldDefinition(key="hoshoku", label="補食・禁食 補食", maxlen=255),
        FieldDefinition(key="kinshoku", label="補食・禁食 禁食", maxlen=255),
        FieldDefinition(
            key="fukuyaku",
            label="服薬方法 方法",
            kind="multi",
            options=("手に乗せる", "介助で口腔内に入れる", "粉砕", "その他"),
        ),
        FieldDefinition(
            key="fukuyaku_other", label="服薬方法 その他の内容", maxlen=255
        ),
        FieldDefinition(key="shokuji_note", label="食事 自由記述", maxlen=255),
        FieldDefinition(
            key="irou", label="胃ろう 有無", kind="choice", options=("あり", "なし")
        ),
        FieldDefinition(key="irou_made", label="胃ろう 造設日", kind="date"),
        FieldDefinition(
            key="irou_type",
            label="種類 外部ストッパー",
            kind="choice",
            options=("ボタン型", "チューブ型"),
        ),
        FieldDefinition(
            key="irou_fix",
            label="種類 内部バンパー",
            kind="choice",
            options=("バルーン", "バンパー"),
        ),
        FieldDefinition(key="irou_fr", label="種類 径", kind="number", unit="Fr"),
        FieldDefinition(
            key="irou_water", label="種類 固定水", kind="number", unit="cc"
        ),
        FieldDefinition(
            key="irou_asa_name",
            label="朝 栄養剤",
            kind="choice",
            allow_custom_choice=True,
            options=("メイフロー", "メイグッド", "インスロー", "ラクフィール"),
        ),
        FieldDefinition(key="irou_asa_kcal", label="朝 量", kind="number", unit="kcal"),
        FieldDefinition(
            key="irou_asa_packs", label="朝 パック数", kind="number", unit="P"
        ),
        FieldDefinition(
            key="irou_asa_water", label="朝 白湯", kind="number", unit="ml"
        ),
        FieldDefinition(
            key="irou_hiru_name",
            label="昼 栄養剤",
            kind="choice",
            allow_custom_choice=True,
            options=("メイフロー", "メイグッド", "インスロー", "ラクフィール"),
        ),
        FieldDefinition(
            key="irou_hiru_kcal", label="昼 量", kind="number", unit="kcal"
        ),
        FieldDefinition(
            key="irou_hiru_packs", label="昼 パック数", kind="number", unit="P"
        ),
        FieldDefinition(
            key="irou_hiru_water", label="昼 白湯", kind="number", unit="ml"
        ),
        FieldDefinition(
            key="irou_yu_name",
            label="夕 栄養剤",
            kind="choice",
            allow_custom_choice=True,
            options=("メイフロー", "メイグッド", "インスロー", "ラクフィール"),
        ),
        FieldDefinition(key="irou_yu_kcal", label="夕 量", kind="number", unit="kcal"),
        FieldDefinition(
            key="irou_yu_packs", label="夕 パック数", kind="number", unit="P"
        ),
        FieldDefinition(key="irou_yu_water", label="夕 白湯", kind="number", unit="ml"),
        FieldDefinition(
            key="irou_min_name",
            label="眠前 栄養剤",
            kind="choice",
            allow_custom_choice=True,
            options=("メイフロー", "メイグッド", "インスロー", "ラクフィール"),
        ),
        FieldDefinition(
            key="irou_min_kcal", label="眠前 量", kind="number", unit="kcal"
        ),
        FieldDefinition(
            key="irou_min_packs", label="眠前 パック数", kind="number", unit="P"
        ),
        FieldDefinition(
            key="irou_min_water", label="眠前 白湯", kind="number", unit="ml"
        ),
        FieldDefinition(key="irou_hospital", label="交換 交換病院", maxlen=60),
        FieldDefinition(key="irou_changed", label="交換 最終交換日", kind="date"),
        FieldDefinition(key="irou_note", label="胃ろう 自由記述", maxlen=255),
        FieldDefinition(
            key="balloon",
            label="バルーンカテーテル 有無",
            kind="choice",
            options=("あり", "なし"),
        ),
        FieldDefinition(
            key="balloon_fr", label="バルーンカテーテル 径", kind="number", unit="Fr"
        ),
        FieldDefinition(
            key="balloon_changed", label="バルーンカテーテル 最終交換日", kind="date"
        ),
        FieldDefinition(
            key="nyoryo", label="バルーンカテーテル 尿量", kind="number", unit="ml/日"
        ),
        FieldDefinition(
            key="haiben_days", label="排便頻度 日数", kind="number", unit="日に"
        ),
        FieldDefinition(
            key="haiben_count", label="排便頻度 回数", kind="number", unit="回"
        ),
        FieldDefinition(key="haiben_last", label="最終排便 日付", kind="date"),
        FieldDefinition(key="haiben_form", label="最終排便 性状", maxlen=40),
        FieldDefinition(key="haiben_amount", label="最終排便 量", maxlen=40),
        FieldDefinition(
            key="gezai_pico", label="下剤 ピコスルファートNa 使用", kind="check"
        ),
        FieldDefinition(
            key="gezai_pico_drops",
            label="下剤 ピコスルファートNa 量",
            kind="number",
            unit="滴",
        ),
        FieldDefinition(
            key="gezai_pico_days", label="下剤 ピコスルファートNa －日で内服", maxlen=20
        ),
        FieldDefinition(key="gezai_senno", label="下剤 センノシド 使用", kind="check"),
        FieldDefinition(
            key="gezai_senno_tabs", label="下剤 センノシド 量", kind="number", unit="錠"
        ),
        FieldDefinition(
            key="gezai_senno_days", label="下剤 センノシド －日で内服", maxlen=20
        ),
        FieldDefinition(
            key="gezai_mg", label="下剤 酸化マグネシウム 使用", kind="check"
        ),
        FieldDefinition(
            key="gezai_mg_mg",
            label="下剤 酸化マグネシウム 量",
            kind="number",
            unit="mg",
        ),
        FieldDefinition(
            key="gezai_mg_days", label="下剤 酸化マグネシウム －日で内服", maxlen=20
        ),
        FieldDefinition(
            key="gezai_zayaku", label="下剤 テレミンソフト坐薬 使用", kind="check"
        ),
        FieldDefinition(
            key="gezai_zayaku_days",
            label="下剤 テレミンソフト坐薬 －日で使用",
            maxlen=20,
        ),
        FieldDefinition(key="gezai_other", label="その他の下剤", maxlen=255),
        FieldDefinition(key="haisetsu_note", label="排せつ 自由記述", maxlen=255),
        FieldDefinition(
            key="tenpu",
            label="添付書類",
            kind="multi",
            options=(
                "処方箋",
                "受診予約票",
                "ワクチン証明書（コピー）",
                "PEGカード（コピー）",
            ),
        ),
        FieldDefinition(key="biko", label="備考", kind="textarea", maxlen=300),
        FieldDefinition(
            key="kazoku_shido", label="家族指導", kind="textarea", maxlen=500
        ),
    ),
)

INPUT_LAYOUT = (
        Section(
            "記載",
            (
                Group(
                    "記載",
                    (
                        Control("written_on", short="記載日"),
                        Control("writer_floor", short="フロア"),
                        Control("writer", short="記載者", size="m"),
                    ),
                    key="record-entry",
                ),
                Group(
                    "入所期間",
                    (
                        Control("stay_from", short="開始"),
                        Control("stay_to", short="終了"),
                    ),
                    key="stay-period",
                ),
            ),
            key="record",
        ),
        Section(
            "感染症・アレルギー",
            (
                Group(
                    "感染症",
                    (
                        Control("inf_hbs", short="HBs抗原"),
                        Control("inf_hcv", short="HCV"),
                        Control("inf_wa", short="W氏"),
                        Control("inf_mrsa", short="MRSA"),
                    ),
                    key="infections",
                ),
                Group(
                    "薬剤アレルギー",
                    (Control("allergy_drug"),),
                    key="drug-allergy",
                ),
                Group(
                    "食物アレルギー",
                    (Control("allergy_food"),),
                    key="food-allergy",
                ),
            ),
            key="infections-and-allergies",
        ),
        Section(
            "自立度・身体",
            (
                Group(
                    "寝たきり度（障害自立度）",
                    (Control("netakiri"),),
                    key="bedridden-level",
                ),
                Group(
                    "認知度（認知症自立度）",
                    (Control("ninchi"),),
                    key="dementia-level",
                ),
                Group(
                    "長谷川式",
                    (
                        Control("hdsr", short="点数"),
                        Control("hdsr_date", short="評価日"),
                    ),
                    key="hdsr",
                ),
                Group(
                    "身長・体重",
                    (
                        Control("height", short="身長"),
                        Control("weight", short="体重"),
                    ),
                    key="body-measurements",
                ),
            ),
            key="independence-and-body",
        ),
        Section(
            "ワクチン",
            (
                Group(
                    "コロナ",
                    (
                        Control("vac_corona_none", short="未接種"),
                        Control("vac_corona_count", short="回数"),
                        Control("vac_corona_date", short="接種日"),
                        Control("vac_corona_when", short="接種時期", size="s"),
                    ),
                    hint="接種日が不明なときは接種時期に記入",
                    key="corona-vaccine",
                ),
                Group(
                    "肺炎球菌",
                    (
                        Control("vac_haien_none", short="未接種"),
                        Control("vac_haien_date", short="接種日"),
                        Control("vac_haien_when", short="接種時期", size="s"),
                    ),
                    key="pneumococcal-vaccine",
                ),
                Group(
                    "インフルエンザ",
                    (
                        Control("vac_influ_none", short="未接種"),
                        Control("vac_influ_date", short="接種日"),
                        Control("vac_influ_when", short="接種時期", size="s"),
                    ),
                    key="influenza-vaccine",
                ),
                Group(
                    "ワクチン 備考",
                    (Control("vac_note"),),
                    key="vaccine-note",
                ),
            ),
            key="vaccines",
        ),
        Section(
            "既往歴の備考・入所中の経過",
            (
                Group(
                    "既往歴の備考",
                    (Control("kiou_note"),),
                    key="past-history-note",
                ),
                Group(
                    "入所中の経過",
                    (Control("keika"),),
                    key="progress",
                ),
            ),
            key="history-and-progress",
        ),
        Section(
            "次回受診予定",
            (
                Group(
                    "次回受診①",
                    (
                        Control("jushin_1_date", short="日付", size="s"),
                        Control("jushin_1_hospital", short="病院名", size="m"),
                        Control("jushin_1_dept", short="診療科", size="s"),
                        Control("jushin_1_reason", short="理由", size="l"),
                    ),
                    key="appointment-1",
                ),
                Group(
                    "次回受診②",
                    (
                        Control("jushin_2_date", short="日付", size="s"),
                        Control("jushin_2_hospital", short="病院名", size="m"),
                        Control("jushin_2_dept", short="診療科", size="s"),
                        Control("jushin_2_reason", short="理由", size="l"),
                    ),
                    key="appointment-2",
                ),
                Group(
                    "次回受診③",
                    (
                        Control("jushin_3_date", short="日付", size="s"),
                        Control("jushin_3_hospital", short="病院名", size="m"),
                        Control("jushin_3_dept", short="診療科", size="s"),
                        Control("jushin_3_reason", short="理由", size="l"),
                    ),
                    key="appointment-3",
                ),
                Group(
                    "次回受診④",
                    (
                        Control("jushin_4_date", short="日付", size="s"),
                        Control("jushin_4_hospital", short="病院名", size="m"),
                        Control("jushin_4_dept", short="診療科", size="s"),
                        Control("jushin_4_reason", short="理由", size="l"),
                    ),
                    key="appointment-4",
                ),
            ),
            key="next-appointments",
        ),
        Section(
            "最終バイタル",
            (
                Group(
                    "測定日時",
                    (
                        Control("vital_date", short="測定日"),
                        Control("vital_time", short="時刻"),
                    ),
                    key="vitals-measured-at",
                ),
                Group(
                    "測定値",
                    (
                        Control("vital_bt", short="BT"),
                        Control("vital_p", short="P"),
                        Control("vital_spo2", short="SPO₂"),
                    ),
                    key="vitals-values",
                ),
                Group(
                    "血圧",
                    (
                        Control("vital_bp_systolic", short="最高血圧", size="s"),
                        Control("vital_bp_diastolic", short="最低血圧", size="s"),
                    ),
                    key="blood-pressure",
                ),
            ),
            key="latest-vitals",
        ),
        Section(
            "処置",
            (
                Group(
                    "吸引",
                    (
                        Control("kyuin", short="有無"),
                        Control("kyuin_count", short="頻度"),
                    ),
                    key="suction",
                ),
                Group(
                    "褥瘡",
                    (
                        Control("jokuso_part", short="部位"),
                        Control("jokuso_other", short="その他の部位", size="m"),
                    ),
                    key="pressure-ulcer",
                ),
                Group(
                    "処置内容",
                    (Control("shochi"),),
                    key="treatment-details",
                ),
            ),
            key="treatments",
        ),
        Section(
            "食事",
            (
                Group(
                    "治療食①",
                    (
                        Control("chiryoshoku1", short="種類"),
                        Control("chiryoshoku1_kcal", short="カロリー"),
                    ),
                    hint="カロリーは糖尿食のときに記入",
                    key="therapeutic-diet-1",
                ),
                Group(
                    "治療食②（自由記述）",
                    (Control("chiryoshoku2"),),
                    key="therapeutic-diet-2",
                ),
                Group(
                    "主食",
                    (
                        Control("shushoku", short="形態"),
                        Control("shushoku_other", short="その他の内容", size="m"),
                    ),
                    hint="常食(大盛) などは「その他」を選び、内容を記述",
                    key="staple-food",
                ),
                Group(
                    "副食",
                    (
                        Control("fukushoku", short="形態"),
                        Control("fukushoku_other", short="その他の内容", size="m"),
                    ),
                    hint="普通(1/2量) などは「その他」を選び、内容を記述",
                    key="side-dish",
                ),
                Group(
                    "摂取量",
                    (
                        Control("sesshu", short="状況"),
                        Control("sesshu_note", short="備考", size="l"),
                    ),
                    key="intake-amount",
                ),
                Group(
                    "とろみ",
                    (Control("toromi"),),
                    key="thickener",
                ),
                Group(
                    "補食・禁食",
                    (
                        Control("hoshoku", short="補食", size="m"),
                        Control("kinshoku", short="禁食", size="m"),
                    ),
                    key="snacks-and-restrictions",
                ),
                Group(
                    "服薬方法",
                    (
                        Control("fukuyaku", short="方法"),
                        Control("fukuyaku_other", short="その他の内容", size="m"),
                    ),
                    key="medication-method",
                ),
                Group(
                    "食事 自由記述",
                    (Control("shokuji_note"),),
                    key="meal-note",
                ),
            ),
            key="meals",
        ),
        Section(
            "胃ろう",
            (
                Group(
                    "胃ろう",
                    (
                        Control("irou", short="有無"),
                        Control("irou_made", short="造設日"),
                    ),
                    key="gastrostomy-status",
                ),
                Group(
                    "種類",
                    (
                        Control("irou_type", short="外部ストッパー"),
                        Control("irou_fix", short="内部バンパー"),
                        Control("irou_fr", short="径"),
                        Control("irou_water", short="固定水"),
                    ),
                    key="gastrostomy-tube",
                ),
                Group(
                    "朝",
                    (
                        Control("irou_asa_name", short="栄養剤"),
                        Control("irou_asa_kcal", short="量"),
                        Control("irou_asa_packs", short="パック数"),
                        Control("irou_asa_water", short="白湯"),
                    ),
                    key="gastrostomy-morning",
                ),
                Group(
                    "昼",
                    (
                        Control("irou_hiru_name", short="栄養剤"),
                        Control("irou_hiru_kcal", short="量"),
                        Control("irou_hiru_packs", short="パック数"),
                        Control("irou_hiru_water", short="白湯"),
                    ),
                    key="gastrostomy-noon",
                ),
                Group(
                    "夕",
                    (
                        Control("irou_yu_name", short="栄養剤"),
                        Control("irou_yu_kcal", short="量"),
                        Control("irou_yu_packs", short="パック数"),
                        Control("irou_yu_water", short="白湯"),
                    ),
                    key="gastrostomy-evening",
                ),
                Group(
                    "眠前",
                    (
                        Control("irou_min_name", short="栄養剤"),
                        Control("irou_min_kcal", short="量"),
                        Control("irou_min_packs", short="パック数"),
                        Control("irou_min_water", short="白湯"),
                    ),
                    key="gastrostomy-bedtime",
                ),
                Group(
                    "交換",
                    (
                        Control("irou_hospital", short="交換病院", size="m"),
                        Control("irou_changed", short="最終交換日"),
                    ),
                    key="gastrostomy-exchange",
                ),
                Group(
                    "胃ろう 自由記述",
                    (Control("irou_note"),),
                    key="gastrostomy-note",
                ),
            ),
            key="gastrostomy",
        ),
        Section(
            "排せつ",
            (
                Group(
                    "バルーンカテーテル",
                    (
                        Control("balloon", short="有無"),
                        Control("balloon_fr", short="径"),
                        Control("balloon_changed", short="最終交換日"),
                        Control("nyoryo", short="尿量"),
                    ),
                    key="balloon-catheter",
                ),
                Group(
                    "排便頻度",
                    (
                        Control("haiben_days", short="日数"),
                        Control("haiben_count", short="回数"),
                    ),
                    key="bowel-frequency",
                ),
                Group(
                    "最終排便",
                    (
                        Control("haiben_last", short="日付"),
                        Control("haiben_form", short="性状", size="s"),
                        Control("haiben_amount", short="量", size="s"),
                    ),
                    key="last-bowel-movement",
                ),
                Group(
                    "下剤 ピコスルファートNa",
                    (
                        Control("gezai_pico", short="使用"),
                        Control("gezai_pico_drops", short="量"),
                        Control("gezai_pico_days", short="－日で内服", size="s"),
                    ),
                    key="laxative-pico",
                ),
                Group(
                    "下剤 センノシド",
                    (
                        Control("gezai_senno", short="使用"),
                        Control("gezai_senno_tabs", short="量"),
                        Control("gezai_senno_days", short="－日で内服", size="s"),
                    ),
                    key="laxative-senno",
                ),
                Group(
                    "下剤 酸化マグネシウム",
                    (
                        Control("gezai_mg", short="使用"),
                        Control("gezai_mg_mg", short="量"),
                        Control("gezai_mg_days", short="－日で内服", size="s"),
                    ),
                    key="laxative-mg",
                ),
                Group(
                    "下剤 テレミンソフト坐薬",
                    (
                        Control("gezai_zayaku", short="使用"),
                        Control("gezai_zayaku_days", short="－日で使用", size="s"),
                    ),
                    key="laxative-zayaku",
                ),
                Group(
                    "その他の下剤",
                    (Control("gezai_other"),),
                    key="other-laxatives",
                ),
                Group(
                    "排せつ 自由記述",
                    (Control("haisetsu_note"),),
                    key="excretion-note",
                ),
            ),
            key="excretion",
        ),
        Section(
            "添付書類・備考・家族指導",
            (
                Group(
                    "添付書類",
                    (Control("tenpu"),),
                    key="attachments",
                ),
                Group(
                    "備考",
                    (Control("biko"),),
                    key="notes",
                ),
                Group(
                    "家族指導",
                    (Control("kazoku_shido"),),
                    hint="退所時指導書に反映されます",
                    key="family-guidance",
                ),
            ),
            key="attachments-and-notes",
        ),
    )
_DATE_MD_PATTERNS = (
    re.compile(r"(?:\d{4}[/-])?(\d{1,2})[/-](\d{1,2})"),
    re.compile(r"(?:(?:令和|平成|昭和)\d{1,2}年|\d{4}年)?(\d{1,2})月(\d{1,2})日"),
)
def format_month_day(value: Any) -> str:
    """日付文字列から年を除いた m/d 形式を作る。解析できない自由記述はそのまま返す。"""
    if value in (None, "", [], False):
        return ""
    text = str(value).strip()
    for pattern in _DATE_MD_PATTERNS:
        m = pattern.fullmatch(text)
        if m:
            month, day = int(m.group(1)), int(m.group(2))
            try:
                dt.date(2024, month, day)  # 閏日 2/29 を含む月日の妥当性を検証
            except ValueError:
                return text
            return f"{month}/{day}"
    return text


def _external(key: str, label: str, **options: Any) -> PrintPart:
    return PrintPart(key, label, value_key=key, external=True, **options)


def _visit_record(number: int) -> tuple[PrintPart, ...]:
    return tuple(
        _value(f"jushin_{number}_{key}", label, part=key,
               formatter=format_month_day if key == "date" else None)
        for key, label in (("date", "日付"), ("hospital", "病院名"), ("dept", "診療科"), ("reason", "理由"))
    )


def _infusion_time(key: str, label: str) -> PrintPart:
    return _group(
        f"nutrition-{key}", label,
        *(_value(f"irou_{key}_{suffix}", name, part=part) for suffix, name, part in (
            ("name", "栄養剤", "nutrition"),
            ("kcal", "量", "amount"),
            ("packs", "パック数", "packs"),
            ("water", "白湯", "water"),
        )),
        part="nutrition-time",
    )


def _laxative(key: str, label: str, amount: str = "") -> PrintPart:
    return _group(
        f"laxative-{key}", label,
        _value(f"gezai_{key}", "使用", part="presence"),
        *((_value(f"gezai_{key}_{amount}", "量", part="amount"),) if amount else ()),
        _value(
            f"gezai_{key}_days", "－日で使用" if key == "zayaku" else "－日で内服",
            part="days", unit="日",
        ),
        state_key=f"gezai_{key}",
        part="laxative",
    )


PRINT_LAYOUT = (
    _group(
        "resident", "利用者",
        _external("resident-name", "氏名"),
        _external("resident-birth-date", "生年月日"),
        _external("resident-age", "年齢", unit="歳"),
        _external("resident-sex", "性別"),
        _external("resident-care-level", "要介護度"),
        _external("resident-address", "住所"),
        _group("stay-period", "入所期間", _value("stay_from", "開始"), _value("stay_to", "終了")),
        _group(
            "key-person", "キーパーソン",
            _external("key-person-name", "氏名"),
            _external("key-person-relationship", "続柄"),
            _external("key-person-phone-1", "連絡先①"),
            _external("key-person-phone-2", "連絡先②"),
        ),
    ),
    _group(
        "illnesses", "傷病",
        PrintPart("current-diseases", "現病名", records=((
            _external("name", "病名"), _external("onset", "発症時期"),
        ),), record_source="current-diseases"),
        PrintPart("past-diseases", "既往歴", records=((
            _external("name", "病名"), _external("onset", "発症時期"),
        ),), record_source="past-diseases"),
        _value("kiou_note", "既往歴の備考"),
    ),
    _group("infections", "感染症", *(
        _value(key, name) for key, name in (
            ("inf_hbs", "HBs抗原"), ("inf_hcv", "HCV"), ("inf_wa", "W氏"), ("inf_mrsa", "MRSA")
        )
    )),
    _group("allergies", "アレルギー", _value("allergy_drug", "薬剤"), _value("allergy_food", "食物")),
    _group(
        "physical-mental-condition", "心身の状態", _value("netakiri", "寝たきり度"),
        _value("ninchi", "認知度"),
        _group("hasegawa", "長谷川式", _value("hdsr", "点数"), _value("hdsr_date", "評価日")),
        _value("height", "身長"), _value("weight", "体重"),
    ),
    _group(
        "vaccines", "ワクチン",
        *(_group(
            f"vaccine-{key}", name,
            _value(f"vac_{key}_none", "接種状況", checked="未接種", unchecked=""),
            *((_value("vac_corona_count", "回数"),) if key == "corona" else ()),
            _value(f"vac_{key}_date", "接種日"),
            _value(f"vac_{key}_when", "接種時期"),
        ) for key, name in (("corona", "コロナ"), ("haien", "肺炎球菌"), ("influ", "インフルエンザ"))),
        _value("vac_note", "備考"),
    ),
    _value("keika", "入所中の経過"),
    PrintPart("next-visits", "次回受診予定", records=tuple(_visit_record(n) for n in range(1, 5))),
    _group(
        "latest-vitals", "最終バイタル", _value("vital_date", "測定日"), _value("vital_time", "時刻"),
        _value("vital_bt", "BT"),
        _group("blood-pressure", "血圧", _value("vital_bp_systolic", "最高"), _value("vital_bp_diastolic", "最低")),
        _value("vital_p", "P"), _value("vital_spo2", "SpO2"),
    ),
    _group(
        "treatments", "処置",
        _group("suction", "吸引", _value("kyuin", "有無", part="presence"), _value("kyuin_count", "頻度"), state_key="kyuin"),
        _group("pressure-ulcer", "褥瘡", _value("jokuso_part", "部位"), _value("jokuso_other", "その他の部位", show_when_input_hidden=True)),
        _value("shochi", "処置内容"),
    ),
    _group(
        "meals", "食事",
        _group("diet-1", "治療食①", _value("chiryoshoku1", "種類"), _value("chiryoshoku1_kcal", "カロリー")),
        _value("chiryoshoku2", "治療食②"),
        _group("staple-food", "主食", _value("shushoku", "形態"), _value("shushoku_other", "その他の内容", show_when_input_hidden=True)),
        _group("side-dish", "副食", _value("fukushoku", "形態"), _value("fukushoku_other", "その他の内容", show_when_input_hidden=True)),
        _group("intake", "摂取量", _value("sesshu", "状況"), _value("sesshu_note", "備考")),
        _value("toromi", "とろみ"), _value("hoshoku", "補食"), _value("kinshoku", "禁食"),
        _value("shokuji_note", "備考"),
    ),
    _group("medication-method", "服薬方法", _value("fukuyaku", "方法"), _value("fukuyaku_other", "その他の内容", show_when_input_hidden=True)),
    _group(
        "gastrostomy", "胃ろう", _value("irou", "有無", part="presence"), _value("irou_made", "造設日"),
        _group("gastrostomy-catheter", "カテーテル", _value("irou_type", "外部ストッパー"),
               _value("irou_fix", "内部バンパー"), _value("irou_fr", "径"), _value("irou_water", "固定水")),
        _group("nutrition", "注入", *(_infusion_time(key, name) for key, name in (
            ("asa", "朝"), ("hiru", "昼"), ("yu", "夕"), ("min", "眠前"),
        ))),
        _group("gastrostomy-exchange", "交換", _value("irou_hospital", "病院"), _value("irou_changed", "最終交換日")),
        _value("irou_note", "備考"), state_key="irou",
    ),
    _group(
        "excretion", "排せつ",
        _group("urinary-catheter", "バルーンカテーテル", _value("balloon", "有無", part="presence"),
               _value("balloon_fr", "径"), _value("balloon_changed", "最終交換日"), _value("nyoryo", "尿量"),
               state_key="balloon"),
        _group("bowel-frequency", "排便頻度", _value("haiben_days", "日数", unit="日"), _value("haiben_count", "回数")),
        _group("last-bowel-movement", "最終排便", _value("haiben_last", "日付"),
               _value("haiben_form", "性状"), _value("haiben_amount", "量")),
        _group("laxatives", "下剤", _laxative("pico", "ピコスルファートNa", "drops"),
               _laxative("senno", "センノシド", "tabs"), _laxative("mg", "酸化マグネシウム", "mg"),
               _laxative("zayaku", "テレミンソフト坐薬"), _value("gezai_other", "その他")),
        _value("haisetsu_note", "備考"),
    ),
    _value("tenpu", "添付書類"),
    _value("biko", "備考"),
    _value("kazoku_shido", "家族指導"),
)
PRINT_CHOICE_GROUPS = {}
SOURCE_KEYS = {
        "stay_from": "admission_date",
        "stay_to": "discharge_date",
        "netakiri": "netakiri",
        "ninchi": "ninchi",
        "hdsr": "hdsr",
        "hdsr_date": "hdsr_date",
        "height": "height",
        "weight": "weight",
        "vital_date": "vital_date",
        "vital_time": "vital_time",
        "vital_bt": "vital_bt",
        "vital_bp_systolic": "vital_bp_systolic",
        "vital_bp_diastolic": "vital_bp_diastolic",
        "vital_p": "vital_p",
        "vital_spo2": "vital_spo2",
        "jokuso_part": "jokuso_part",
        "jokuso_other": "jokuso_other",
        "shushoku": "shushoku",
        "toromi": "toromi",
        "irou": "irou",
        "balloon": "balloon",
        "haiben_last": "haiben_last",
        "haiben_form": "haiben_form",
    }
CARRY_OVERRIDES = {
        "written_on": "none",
        "writer_floor": "none",
        "writer": "none",
        "jushin_1_date": "none",
        "jushin_1_hospital": "none",
        "jushin_1_dept": "none",
        "jushin_1_reason": "none",
        "jushin_2_date": "none",
        "jushin_2_hospital": "none",
        "jushin_2_dept": "none",
        "jushin_2_reason": "none",
        "jushin_3_date": "none",
        "jushin_3_hospital": "none",
        "jushin_3_dept": "none",
        "jushin_3_reason": "none",
        "jushin_4_date": "none",
        "jushin_4_hospital": "none",
        "jushin_4_dept": "none",
        "jushin_4_reason": "none",
        "haiben_amount": "none",
        "tenpu": "none",
    }

FORM = FormDefinition(
    schema=KANGO,
    slug="ns_summary",
    input_sections=INPUT_LAYOUT,
    print_sections=PRINT_LAYOUT,
    print_stylesheets=("css/pages/print-kango.css",),
    past_history_note_field="kiou_note",
    source_keys=SOURCE_KEYS,
    carry_overrides=CARRY_OVERRIDES,
    show_address=True,
    show_diseases=True,
    show_keyperson=True,
    show_writer=True,
    access_migration=ACCESS_MIGRATION,
)
