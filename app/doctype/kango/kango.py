"""One form definition with its form-specific presentation and business rules."""
from __future__ import annotations

from collections.abc import Mapping
import datetime as dt
import json
import math
import re
from typing import Any

from app.doctype.kango.access_mapping import ACCESS_MIGRATION
from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import (
    PrintControl,
    PrintField as Field,
    PrintGroup,
    PrintPair,
    PrintSection,
)
from app.forms.printing import (
    display,
    format_date_only,
    format_field_pairs,
    format_field_summary,
    format_other_choice,
    format_presence_details,
)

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
                ),
                Group(
                    "入所期間",
                    (
                        Control("stay_from", short="開始"),
                        Control("stay_to", short="終了"),
                    ),
                ),
            ),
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
                ),
                Group(
                    "薬剤アレルギー",
                    (Control("allergy_drug"),),
                ),
                Group(
                    "食物アレルギー",
                    (Control("allergy_food"),),
                ),
            ),
        ),
        Section(
            "自立度・身体",
            (
                Group(
                    "寝たきり度（障害自立度）",
                    (Control("netakiri"),),
                ),
                Group(
                    "認知度（認知症自立度）",
                    (Control("ninchi"),),
                ),
                Group(
                    "長谷川式",
                    (
                        Control("hdsr", short="点数"),
                        Control("hdsr_date", short="評価日"),
                    ),
                ),
                Group(
                    "身長・体重",
                    (
                        Control("height", short="身長"),
                        Control("weight", short="体重"),
                    ),
                ),
            ),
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
                ),
                Group(
                    "肺炎球菌",
                    (
                        Control("vac_haien_none", short="未接種"),
                        Control("vac_haien_date", short="接種日"),
                        Control("vac_haien_when", short="接種時期", size="s"),
                    ),
                ),
                Group(
                    "インフルエンザ",
                    (
                        Control("vac_influ_none", short="未接種"),
                        Control("vac_influ_date", short="接種日"),
                        Control("vac_influ_when", short="接種時期", size="s"),
                    ),
                ),
                Group(
                    "ワクチン 備考",
                    (Control("vac_note"),),
                ),
            ),
        ),
        Section(
            "既往歴の備考・入所中の経過",
            (
                Group(
                    "既往歴の備考",
                    (Control("kiou_note"),),
                ),
                Group(
                    "入所中の経過",
                    (Control("keika"),),
                ),
            ),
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
                ),
                Group(
                    "次回受診②",
                    (
                        Control("jushin_2_date", short="日付", size="s"),
                        Control("jushin_2_hospital", short="病院名", size="m"),
                        Control("jushin_2_dept", short="診療科", size="s"),
                        Control("jushin_2_reason", short="理由", size="l"),
                    ),
                ),
                Group(
                    "次回受診③",
                    (
                        Control("jushin_3_date", short="日付", size="s"),
                        Control("jushin_3_hospital", short="病院名", size="m"),
                        Control("jushin_3_dept", short="診療科", size="s"),
                        Control("jushin_3_reason", short="理由", size="l"),
                    ),
                ),
                Group(
                    "次回受診④",
                    (
                        Control("jushin_4_date", short="日付", size="s"),
                        Control("jushin_4_hospital", short="病院名", size="m"),
                        Control("jushin_4_dept", short="診療科", size="s"),
                        Control("jushin_4_reason", short="理由", size="l"),
                    ),
                ),
            ),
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
                ),
                Group(
                    "測定値",
                    (
                        Control("vital_bt", short="BT"),
                        Control("vital_p", short="P"),
                        Control("vital_spo2", short="SPO₂"),
                    ),
                ),
                Group(
                    "血圧",
                    (
                        Control("vital_bp_systolic", short="最高血圧", size="s"),
                        Control("vital_bp_diastolic", short="最低血圧", size="s"),
                    ),
                ),
            ),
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
                ),
                Group(
                    "褥瘡",
                    (
                        Control("jokuso_part", short="部位"),
                        Control("jokuso_other", short="その他の部位", size="m"),
                    ),
                ),
                Group(
                    "処置内容",
                    (Control("shochi"),),
                ),
            ),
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
                ),
                Group(
                    "治療食②（自由記述）",
                    (Control("chiryoshoku2"),),
                ),
                Group(
                    "主食",
                    (
                        Control("shushoku", short="形態"),
                        Control("shushoku_other", short="その他の内容", size="m"),
                    ),
                    hint="常食(大盛) などは「その他」を選び、内容を記述",
                ),
                Group(
                    "副食",
                    (
                        Control("fukushoku", short="形態"),
                        Control("fukushoku_other", short="その他の内容", size="m"),
                    ),
                    hint="普通(1/2量) などは「その他」を選び、内容を記述",
                ),
                Group(
                    "摂取量",
                    (
                        Control("sesshu", short="状況"),
                        Control("sesshu_note", short="備考", size="l"),
                    ),
                ),
                Group(
                    "とろみ",
                    (Control("toromi"),),
                ),
                Group(
                    "補食・禁食",
                    (
                        Control("hoshoku", short="補食", size="m"),
                        Control("kinshoku", short="禁食", size="m"),
                    ),
                ),
                Group(
                    "服薬方法",
                    (
                        Control("fukuyaku", short="方法"),
                        Control("fukuyaku_other", short="その他の内容", size="m"),
                    ),
                ),
                Group(
                    "食事 自由記述",
                    (Control("shokuji_note"),),
                ),
            ),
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
                ),
                Group(
                    "種類",
                    (
                        Control("irou_type", short="外部ストッパー"),
                        Control("irou_fix", short="内部バンパー"),
                        Control("irou_fr", short="径"),
                        Control("irou_water", short="固定水"),
                    ),
                ),
                Group(
                    "朝",
                    (
                        Control("irou_asa_name", short="栄養剤"),
                        Control("irou_asa_kcal", short="量"),
                        Control("irou_asa_packs", short="パック数"),
                        Control("irou_asa_water", short="白湯"),
                    ),
                ),
                Group(
                    "昼",
                    (
                        Control("irou_hiru_name", short="栄養剤"),
                        Control("irou_hiru_kcal", short="量"),
                        Control("irou_hiru_packs", short="パック数"),
                        Control("irou_hiru_water", short="白湯"),
                    ),
                ),
                Group(
                    "夕",
                    (
                        Control("irou_yu_name", short="栄養剤"),
                        Control("irou_yu_kcal", short="量"),
                        Control("irou_yu_packs", short="パック数"),
                        Control("irou_yu_water", short="白湯"),
                    ),
                ),
                Group(
                    "眠前",
                    (
                        Control("irou_min_name", short="栄養剤"),
                        Control("irou_min_kcal", short="量"),
                        Control("irou_min_packs", short="パック数"),
                        Control("irou_min_water", short="白湯"),
                    ),
                ),
                Group(
                    "交換",
                    (
                        Control("irou_hospital", short="交換病院", size="m"),
                        Control("irou_changed", short="最終交換日"),
                    ),
                ),
                Group(
                    "胃ろう 自由記述",
                    (Control("irou_note"),),
                ),
            ),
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
                ),
                Group(
                    "排便頻度",
                    (
                        Control("haiben_days", short="日数"),
                        Control("haiben_count", short="回数"),
                    ),
                ),
                Group(
                    "最終排便",
                    (
                        Control("haiben_last", short="日付"),
                        Control("haiben_form", short="性状", size="s"),
                        Control("haiben_amount", short="量", size="s"),
                    ),
                ),
                Group(
                    "下剤 ピコスルファートNa",
                    (
                        Control("gezai_pico", short="使用"),
                        Control("gezai_pico_drops", short="量"),
                        Control("gezai_pico_days", short="－日で内服", size="s"),
                    ),
                ),
                Group(
                    "下剤 センノシド",
                    (
                        Control("gezai_senno", short="使用"),
                        Control("gezai_senno_tabs", short="量"),
                        Control("gezai_senno_days", short="－日で内服", size="s"),
                    ),
                ),
                Group(
                    "下剤 酸化マグネシウム",
                    (
                        Control("gezai_mg", short="使用"),
                        Control("gezai_mg_mg", short="量"),
                        Control("gezai_mg_days", short="－日で内服", size="s"),
                    ),
                ),
                Group(
                    "下剤 テレミンソフト坐薬",
                    (
                        Control("gezai_zayaku", short="使用"),
                        Control("gezai_zayaku_days", short="－日で使用", size="s"),
                    ),
                ),
                Group(
                    "その他の下剤",
                    (Control("gezai_other"),),
                ),
                Group(
                    "排せつ 自由記述",
                    (Control("haisetsu_note"),),
                ),
            ),
        ),
        Section(
            "添付書類・備考・家族指導",
            (
                Group(
                    "添付書類",
                    (Control("tenpu"),),
                ),
                Group(
                    "備考",
                    (Control("biko"),),
                ),
                Group(
                    "家族指導",
                    (Control("kazoku_shido"),),
                    hint="退所時指導書に反映されます",
                ),
            ),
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


def _compact_unit(f: Field, value: Any) -> str:
    if value in (None, "", [], False):
        return ""
    text = str(value)
    has_numeric_unit = f.kind == "number"
    if f.unit and has_numeric_unit and not text.endswith(f.unit):
        return f"{text}{f.unit}"
    return text


def _field_value(field: Field, values: dict[str, Any]) -> str:
    value = values.get(field.key)
    if field.kind in {"date", "multi"}:
        return display(field, value)
    return _compact_unit(field, value)


_INFECTION_PRINT_LABELS = (
    ("inf_hbs", "HBs抗原"),
    ("inf_hcv", "HCV"),
    ("inf_wa", "W氏"),
    ("inf_mrsa", "MRSA"),
)
_LAXATIVES = (
    ("gezai_pico", "gezai_pico_days", "gezai_pico_drops", "ラキソベロン"),
    ("gezai_senno", "gezai_senno_days", "gezai_senno_tabs", "センノシド"),
    ("gezai_mg", "gezai_mg_days", "gezai_mg_mg", "酸化マグネシウム"),
    ("gezai_zayaku", "gezai_zayaku_days", None, "テレミンソフト坐薬"),
)


def _format_values_compact(keys: tuple[str, ...]):
    def _formatter(values: Mapping[str, Any], fields: Mapping[str, Field]) -> str:
        return "　".join(
            text for key in keys if (text := _field_value(fields[key], values))
        )

    return _formatter


def _mapped_pairs(labels: tuple[tuple[str, str], ...]):
    def _formatter(
        values: Mapping[str, Any], fields: Mapping[str, Field]
    ) -> list[PrintPair]:
        label_keys = {key for key, _ in labels}
        for key in fields:
            if key not in label_keys:
                raise ValueError(f"印刷ラベルが未定義です: {key}")
        pairs: list[PrintPair] = []
        for key, label in labels:
            field = fields[key]
            text = _field_value(field, values)
            if text:
                pairs.append(PrintPair(label, text, key))
        return pairs

    return _formatter


def _key_with_suffix(fields: Mapping[str, Field], suffix: str) -> str | None:
    matches = [key for key in fields if key.endswith(suffix)]
    if len(matches) > 1:
        raise ValueError(
            f"複数の項目が末尾 {suffix} に一致します: {', '.join(matches)}"
        )
    return matches[0] if matches else None


def _format_vaccine(values: Mapping[str, Any], fields: Mapping[str, Field]) -> str:
    date_key = _key_with_suffix(fields, "_date")
    if date_key is None:
        raise ValueError("ワクチンの印刷日付項目がありません")
    date = display(fields[date_key], values.get(date_key))
    if date:
        return date
    when_key = _key_with_suffix(fields, "_when")
    if when_key is not None:
        when = display(fields[when_key], values.get(when_key))
        if when:
            return when
    none_key = _key_with_suffix(fields, "_none")
    return "未接種" if none_key and values.get(none_key) else ""


def _format_appointment(values: Mapping[str, Any], fields: Mapping[str, Field]) -> str:
    parts: list[str] = []
    for suffix in ("date", "hospital", "dept", "reason"):
        key = _key_with_suffix(fields, f"_{suffix}")
        if key is None:
            continue
        text = display(fields[key], values.get(key))
        if text:
            parts.append(format_month_day(text) if suffix == "date" else text)
    return "　".join(parts)


def _format_suction(values: Mapping[str, Any], fields: Mapping[str, Field]) -> str:
    status = display(fields["kyuin"], values.get("kyuin"))
    if status == "なし":
        return "なし"
    count = _compact_unit(fields["kyuin_count"], values.get("kyuin_count"))
    return "　".join(part for part in (status, count) if part)


def _format_bowel_frequency(values: Mapping[str, Any], fields: Mapping[str, Field]) -> str:
    days = _compact_unit(fields["haiben_days"], values.get("haiben_days"))
    count = _compact_unit(fields["haiben_count"], values.get("haiben_count"))
    if days.endswith("日に"):
        days = days[:-2]
    if count.endswith("回"):
        count = count[:-1]
    if days and count:
        return f"{days}日に{count}回"
    if days:
        return f"{days}日に"
    return f"{count}回" if count else ""


def _format_laxatives(values: Mapping[str, Any], fields: Mapping[str, Field]) -> list[str]:
    items: list[str] = []
    for check_key, days_key, amount_key, name in _LAXATIVES:
        if not values.get(check_key):
            continue
        days = display(fields[days_key], values.get(days_key))
        amount = _field_value(fields[amount_key], values) if amount_key else ""
        days = re.sub(r"日$", "", days.strip())
        if days and amount:
            detail = f"-{days}日で{amount}"
        elif days:
            detail = f"-{days}日"
        else:
            detail = amount
        items.append(f"{name}　{detail}" if detail else name)
    other = display(fields["gezai_other"], values.get("gezai_other"))
    if other:
        items.append(other)
    return items


PRINT_LAYOUT = (
        PrintSection(
            "記載",
            (
                PrintGroup(
                    "記載",
                    (
                        PrintControl("written_on", short="記載日"),
                        PrintControl("writer_floor", short="フロア"),
                        PrintControl("writer", short="記載者"),
                    ),
                    key="record-entry",
                ),
            ),
            key="record",
        ),
        PrintSection(
            "入所期間",
            (
                PrintGroup(
                    "入所期間",
                    (
                        PrintControl("stay_from", short="開始"),
                        PrintControl("stay_to", short="終了"),
                    ),
                    key="stay-period",
                ),
            ),
            key="stay",
        ),
        PrintSection(
            "感染症・アレルギー",
            (
                PrintGroup(
                    "",
                    (
                        PrintControl("inf_hbs", short="HBs抗原"),
                        PrintControl("inf_hcv", short="HCV"),
                        PrintControl("inf_wa", short="W氏"),
                        PrintControl("inf_mrsa", short="MRSA"),
                    ),
                    formatter=_mapped_pairs(_INFECTION_PRINT_LABELS),
                    key="infections",
                ),
                PrintGroup("薬剤アレルギー", (PrintControl("allergy_drug"),), key="drug-allergy"),
                PrintGroup("食物アレルギー", (PrintControl("allergy_food"),), key="food-allergy"),
            ),
            key="infection-allergy",
        ),
        PrintSection(
            "自立度・身体",
            (
                PrintGroup("寝たきり度", (PrintControl("netakiri"),), key="bedridden-level"),
                PrintGroup("認知度", (PrintControl("ninchi"),), key="dementia-level"),
                PrintGroup(
                    "長谷川式",
                    (
                        PrintControl("hdsr", short="点数"),
                        PrintControl("hdsr_date", short="評価日"),
                    ),
                    formatter=format_field_summary,
                    key="hasegawa-score",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("height", short="身長"),
                        PrintControl("weight", short="体重"),
                    ),
                    pair_list_layout="height-weight",
                    formatter=format_field_pairs,
                    key="height-and-weight",
                ),
            ),
            key="independence-body",
        ),
        PrintSection(
            "ワクチン接種日",
            (
                PrintGroup(
                    "コロナ",
                    (
                        PrintControl("vac_corona_none", short="未接種"),
                        PrintControl("vac_corona_count", short="回数"),
                        PrintControl("vac_corona_date", short="接種日"),
                        PrintControl("vac_corona_when", short="接種時期"),
                    ),
                    formatter=_format_vaccine,
                    key="vaccine-covid",
                ),
                PrintGroup(
                    "肺炎球菌",
                    (
                        PrintControl("vac_haien_none", short="未接種"),
                        PrintControl("vac_haien_date", short="接種日"),
                        PrintControl("vac_haien_when", short="接種時期"),
                    ),
                    formatter=_format_vaccine,
                    key="vaccine-pneumococcal",
                ),
                PrintGroup(
                    "インフルエンザ",
                    (
                        PrintControl("vac_influ_none", short="未接種"),
                        PrintControl("vac_influ_date", short="接種日"),
                        PrintControl("vac_influ_when", short="接種時期"),
                    ),
                    formatter=_format_vaccine,
                    key="vaccine-influenza",
                ),
                PrintGroup("備考", (PrintControl("vac_note"),), layout="multiline", key="vaccine-note"),
            ),
            key="vaccinations",
        ),
        PrintSection(
            "入所中の経過",
            (
                PrintGroup("", (PrintControl("keika"),), layout="paragraph", key="progress-text"),
            ),
            key="progress",
        ),
        PrintSection(
            "次回受診予定",
            (
                PrintGroup(
                    "",
                    (
                        PrintControl("jushin_1_date", short="日付"),
                        PrintControl("jushin_1_hospital", short="病院名"),
                        PrintControl("jushin_1_dept", short="診療科"),
                        PrintControl("jushin_1_reason", short="理由"),
                    ),
                    layout="paragraph",
                    formatter=_format_appointment,
                    key="next-visit-1",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("jushin_2_date", short="日付"),
                        PrintControl("jushin_2_hospital", short="病院名"),
                        PrintControl("jushin_2_dept", short="診療科"),
                        PrintControl("jushin_2_reason", short="理由"),
                    ),
                    layout="paragraph",
                    formatter=_format_appointment,
                    key="next-visit-2",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("jushin_3_date", short="日付"),
                        PrintControl("jushin_3_hospital", short="病院名"),
                        PrintControl("jushin_3_dept", short="診療科"),
                        PrintControl("jushin_3_reason", short="理由"),
                    ),
                    layout="paragraph",
                    formatter=_format_appointment,
                    key="next-visit-3",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("jushin_4_date", short="日付"),
                        PrintControl("jushin_4_hospital", short="病院名"),
                        PrintControl("jushin_4_dept", short="診療科"),
                        PrintControl("jushin_4_reason", short="理由"),
                    ),
                    layout="paragraph",
                    formatter=_format_appointment,
                    key="next-visit-4",
                ),
            ),
            key="next-visits",
        ),
        PrintSection(
            "最終バイタル",
            (
                PrintGroup(
                    "",
                    (
                        PrintControl("vital_date", short="測定日"),
                        PrintControl("vital_time", short="時刻"),
                    ),
                    layout="value-only",
                    formatter=format_field_summary,
                    key="vitals-measured-at",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("vital_bt", short="BT"),
                        PrintControl("vital_bp_systolic", short="最高血圧"),
                        PrintControl("vital_bp_diastolic", short="最低血圧"),
                        PrintControl("vital_p", short="P"),
                        PrintControl("vital_spo2", short="SpO2"),
                    ),
                    formatter=format_field_pairs,
                    key="vitals-values",
                ),
            ),
            pair_list_layout="vitals",
            key="latest-vitals",
        ),
        PrintSection(
            "処置",
            (
                PrintGroup(
                    "吸引",
                    (
                        PrintControl("kyuin", short="有無"),
                        PrintControl("kyuin_count", short="頻度"),
                    ),
                    formatter=_format_suction,
                    key="suction",
                ),
                PrintGroup(
                    "褥瘡部位",
                    (
                        PrintControl("jokuso_part", short="部位"),
                        PrintControl("jokuso_other", short="その他の部位"),
                    ),
                    formatter=format_other_choice,
                    key="pressure-ulcer",
                ),
                PrintGroup("処置内容", (PrintControl("shochi"),), key="treatment-details"),
            ),
            key="treatments",
        ),
        PrintSection(
            "食事",
            (
                PrintGroup(
                    "治療食①",
                    (
                        PrintControl("chiryoshoku1", short="種類"),
                        PrintControl("chiryoshoku1_kcal", short="カロリー"),
                    ),
                    formatter=_format_values_compact(("chiryoshoku1", "chiryoshoku1_kcal")),
                    key="therapeutic-diet-1",
                ),
                PrintGroup("治療食②（自由記述）", (PrintControl("chiryoshoku2"),), layout="multiline", key="therapeutic-diet-2"),
                PrintGroup(
                    "主食",
                    (
                        PrintControl("shushoku", short="形態"),
                        PrintControl("shushoku_other", short="その他の内容"),
                    ),
                    formatter=format_other_choice,
                    key="staple-food",
                ),
                PrintGroup(
                    "副食",
                    (
                        PrintControl("fukushoku", short="形態"),
                        PrintControl("fukushoku_other", short="その他の内容"),
                    ),
                    formatter=format_other_choice,
                    key="side-dish",
                ),
                PrintGroup("摂取量", (PrintControl("sesshu"),), key="intake-amount"),
                PrintGroup("", (PrintControl("sesshu_note"),), layout="paragraph", key="intake-note"),
                PrintGroup("とろみ", (PrintControl("toromi"),), key="thickener"),
                PrintGroup("補食", (PrintControl("hoshoku"),), key="supplement-food"),
                PrintGroup("禁食", (PrintControl("kinshoku"),), key="fasting"),
                PrintGroup(
                    "服薬方法",
                    (
                        PrintControl("fukuyaku", short="方法"),
                        PrintControl("fukuyaku_other", short="その他の内容"),
                    ),
                    formatter=format_other_choice,
                    key="medication-method",
                ),
                PrintGroup("食事 自由記述", (PrintControl("shokuji_note"),), layout="multiline", key="meal-note"),
            ),
            key="meals",
        ),
        PrintSection(
            "胃ろう",
            (
                PrintGroup(
                    "造設日",
                    (
                        PrintControl("irou", short="有無"),
                        PrintControl("irou_made", short="造設日"),
                    ),
                    formatter=format_date_only,
                    key="gastrostomy-creation",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("irou_type", short="外部ストッパー"),
                        PrintControl("irou_fix", short="内部バンパー"),
                        PrintControl("irou_fr", short="径"),
                        PrintControl("irou_water", short="固定水"),
                    ),
                    layout="value-only",
                    formatter=_format_values_compact(
                        ("irou_type", "irou_fix", "irou_fr", "irou_water")
                    ),
                    key="gastrostomy-tube",
                ),
                PrintGroup(
                    "朝",
                    (
                        PrintControl("irou_asa_name", short="栄養剤"),
                        PrintControl("irou_asa_kcal", short="量"),
                        PrintControl("irou_asa_packs", short="パック数"),
                        PrintControl("irou_asa_water", short="白湯"),
                    ),
                    formatter=_format_values_compact(
                        ("irou_asa_name", "irou_asa_kcal", "irou_asa_packs", "irou_asa_water")
                    ),
                    key="gastrostomy-morning",
                ),
                PrintGroup(
                    "昼",
                    (
                        PrintControl("irou_hiru_name", short="栄養剤"),
                        PrintControl("irou_hiru_kcal", short="量"),
                        PrintControl("irou_hiru_packs", short="パック数"),
                        PrintControl("irou_hiru_water", short="白湯"),
                    ),
                    formatter=_format_values_compact(
                        ("irou_hiru_name", "irou_hiru_kcal", "irou_hiru_packs", "irou_hiru_water")
                    ),
                    key="gastrostomy-noon",
                ),
                PrintGroup(
                    "夕",
                    (
                        PrintControl("irou_yu_name", short="栄養剤"),
                        PrintControl("irou_yu_kcal", short="量"),
                        PrintControl("irou_yu_packs", short="パック数"),
                        PrintControl("irou_yu_water", short="白湯"),
                    ),
                    formatter=_format_values_compact(
                        ("irou_yu_name", "irou_yu_kcal", "irou_yu_packs", "irou_yu_water")
                    ),
                    key="gastrostomy-evening",
                ),
                PrintGroup(
                    "眠前",
                    (
                        PrintControl("irou_min_name", short="栄養剤"),
                        PrintControl("irou_min_kcal", short="量"),
                        PrintControl("irou_min_packs", short="パック数"),
                        PrintControl("irou_min_water", short="白湯"),
                    ),
                    formatter=_format_values_compact(
                        ("irou_min_name", "irou_min_kcal", "irou_min_packs", "irou_min_water")
                    ),
                    key="gastrostomy-bedtime",
                ),
                PrintGroup(
                    "交換",
                    (
                        PrintControl("irou_hospital", short="交換病院"),
                        PrintControl("irou_changed", short="最終交換日"),
                    ),
                    formatter=_format_values_compact(("irou_hospital", "irou_changed")),
                    key="gastrostomy-exchange",
                ),
                PrintGroup("胃ろう 自由記述", (PrintControl("irou_note"),), layout="multiline", key="gastrostomy-note"),
            ),
            hide_when=("irou", "なし"),
            key="gastrostomy",
        ),
        PrintSection(
            "排せつ",
            (
                PrintGroup(
                    "バルーンカテーテル",
                    (
                        PrintControl("balloon", short="有無"),
                        PrintControl("balloon_fr", short="径"),
                        PrintControl("balloon_changed", short="最終交換日"),
                        PrintControl("nyoryo", short="尿量"),
                    ),
                    layout="wide",
                    formatter=format_presence_details,
                    key="urinary-catheter",
                ),
                PrintGroup(
                    "排便頻度",
                    (
                        PrintControl("haiben_days", short="日数"),
                        PrintControl("haiben_count", short="回数"),
                    ),
                    formatter=_format_bowel_frequency,
                    key="bowel-frequency",
                ),
                PrintGroup(
                    "最終排便",
                    (
                        PrintControl("haiben_last", short="日付"),
                        PrintControl("haiben_form", short="性状"),
                        PrintControl("haiben_amount", short="量"),
                    ),
                    formatter=format_date_only,
                    key="last-bowel-movement",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("gezai_pico", short="使用"),
                        PrintControl("gezai_pico_drops", short="量"),
                        PrintControl("gezai_pico_days", short="－日で内服"),
                        PrintControl("gezai_senno", short="使用"),
                        PrintControl("gezai_senno_tabs", short="量"),
                        PrintControl("gezai_senno_days", short="－日で内服"),
                        PrintControl("gezai_mg", short="使用"),
                        PrintControl("gezai_mg_mg", short="量"),
                        PrintControl("gezai_mg_days", short="－日で内服"),
                        PrintControl("gezai_zayaku", short="使用"),
                        PrintControl("gezai_zayaku_days", short="－日で使用"),
                        PrintControl("gezai_other"),
                    ),
                    layout="paragraph",
                    subheading="下剤",
                    formatter=_format_laxatives,
                    key="laxatives",
                ),
                PrintGroup("排せつ 自由記述", (PrintControl("haisetsu_note"),), layout="multiline", key="excretion-note"),
            ),
            key="excretion",
        ),
        PrintSection(
            "添付書類・備考・家族指導",
            (
                PrintGroup("添付書類", (PrintControl("tenpu"),), key="attached-documents"),
                PrintGroup("備考", (PrintControl("biko"),), key="remarks"),
                PrintGroup("家族指導", (PrintControl("kazoku_shido"),), key="family-guidance"),
            ),
            key="attachments-and-guidance",
        ),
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
    past_history_note_field="kiou_note",
    source_keys=SOURCE_KEYS,
    carry_overrides=CARRY_OVERRIDES,
    show_address=True,
    show_diseases=True,
    show_keyperson=True,
    show_writer=True,
    access_migration=ACCESS_MIGRATION,
)
