"""One form definition with its form-specific presentation and business rules."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from typing import Any

from app.doctype.kaigo.access_mapping import ACCESS_MIGRATION
from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintControl, PrintGroup, PrintSection

KAIGO = FormSchema(
    key="kaigo",
    title="介護サマリー",
    revised="2023年9月1日",
    fields=(
        FieldDefinition(key="written_on", label="記載 記載日", kind="date"),
        FieldDefinition(
            key="writer_floor",
            label="記載 フロア",
            kind="choice",
            options=("1F", "2F", "3F", "4F"),
        ),
        FieldDefinition(key="writer", label="記載 記載者", maxlen=40),
        FieldDefinition(
            key="shokuji_kaijo",
            label="介助",
            kind="choice",
            options=("自立", "見守り", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="shokuyoku",
            label="食欲・むせ込み 食欲",
            kind="choice",
            options=("あり", "なし"),
        ),
        FieldDefinition(
            key="musekomi",
            label="食欲・むせ込み むせ込み",
            kind="choice",
            options=("あり", "なし"),
        ),
        FieldDefinition(key="kenshoku", label="嫌食", maxlen=255),
        FieldDefinition(key="shokuji_note", label="食事 備考", maxlen=255),
        FieldDefinition(
            key="koku_kaijo",
            label="介助",
            kind="choice",
            options=("自立", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="gishi",
            label="義歯 種類",
            kind="choice",
            options=("なし", "総義歯", "部分義歯"),
        ),
        FieldDefinition(
            key="gishi_pos", label="義歯 位置", kind="multi", options=("上", "下")
        ),
        FieldDefinition(key="koku_note", label="口腔ケア 備考", maxlen=255),
        FieldDefinition(key="nyoi", label="尿意・便意・失禁 尿意あり", kind="check"),
        FieldDefinition(key="beni", label="尿意・便意・失禁 便意あり", kind="check"),
        FieldDefinition(key="shikkin", label="尿意・便意・失禁 失禁あり", kind="check"),
        FieldDefinition(
            key="hai_day_wear",
            label="日中 着用 種類",
            kind="multi",
            options=("布パンツ", "リハビリパンツ", "オムツ", "パッド"),
        ),
        FieldDefinition(
            key="hai_day_size_riha",
            label="日中 着用 リハビリパンツのサイズ",
            kind="choice",
            options=("M", "L"),
        ),
        FieldDefinition(
            key="hai_day_size_pad",
            label="日中 着用 パッドのサイズ",
            kind="choice",
            options=("S", "M", "L"),
        ),
        FieldDefinition(
            key="hai_day_size_omutsu",
            label="日中 着用 オムツのサイズ",
            kind="choice",
            options=("S", "M", "L"),
        ),
        FieldDefinition(
            key="hai_day_how",
            label="日中 手段",
            kind="multi",
            options=("トイレ", "ポータブルトイレ", "オムツ交換"),
        ),
        FieldDefinition(
            key="hai_night_wear",
            label="夜間 着用 種類",
            kind="multi",
            options=("布パンツ", "リハビリパンツ", "オムツ", "パッド"),
        ),
        FieldDefinition(
            key="hai_night_size_riha",
            label="夜間 着用 リハビリパンツのサイズ",
            kind="choice",
            options=("M", "L"),
        ),
        FieldDefinition(
            key="hai_night_size_pad",
            label="夜間 着用 パッドのサイズ",
            kind="choice",
            options=("S", "M", "L"),
        ),
        FieldDefinition(
            key="hai_night_size_omutsu",
            label="夜間 着用 オムツのサイズ",
            kind="choice",
            options=("S", "M", "L"),
        ),
        FieldDefinition(
            key="hai_night_how",
            label="夜間 手段",
            kind="multi",
            options=("トイレ", "ポータブルトイレ", "オムツ交換"),
        ),
        FieldDefinition(key="haisetsu_note", label="排せつ 備考", maxlen=27),
        FieldDefinition(
            key="nyuyoku_kaijo",
            label="介助",
            kind="choice",
            options=("自立", "見守り", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="yokuso",
            label="浴槽",
            kind="choice",
            options=("一般浴", "車いす浴", "寝台浴"),
        ),
        FieldDefinition(key="nyuyoku_last", label="最終入浴", kind="date"),
        FieldDefinition(key="nyuyoku_note", label="入浴 備考", maxlen=22),
        FieldDefinition(
            key="ido_how", label="方法 手段", kind="multi", options=("歩行", "車いす")
        ),
        FieldDefinition(
            key="ido_hoko_kaijo",
            label="方法 歩行の介助",
            kind="choice",
            options=("自立", "見守り", "手引き"),
        ),
        FieldDefinition(
            key="ido_kuruma_kaijo",
            label="方法 車いすの介助",
            kind="choice",
            options=("自操", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="hojogu",
            label="補助具 種類",
            kind="multi",
            options=("杖", "歩行器", "シルバーカー", "その他"),
        ),
        FieldDefinition(key="hojogu_other", label="補助具 その他の内容", maxlen=255),
        FieldDefinition(key="ido_note", label="移動 備考", maxlen=90),
        FieldDefinition(
            key="negaeri",
            label="寝返り",
            kind="choice",
            options=("自立", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="okiagari",
            label="起き上がり",
            kind="choice",
            options=("自立", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="tachiagari",
            label="立ち上がり",
            kind="choice",
            options=("自立", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="zai",
            label="座位保持",
            kind="choice",
            options=("自立", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="ritsui",
            label="立位保持",
            kind="choice",
            options=("自立", "一部介助", "全介助"),
        ),
        FieldDefinition(key="kikyo_note", label="起居移乗 備考", maxlen=128),
        FieldDefinition(
            key="koi_kaijo",
            label="介助",
            kind="choice",
            options=("自立", "見守り", "一部介助", "全介助"),
        ),
        FieldDefinition(
            key="pajama", label="パジャマ更衣", kind="choice", options=("あり", "なし")
        ),
        FieldDefinition(key="koi_note", label="更衣 備考", maxlen=32),
        FieldDefinition(
            key="suimin",
            label="状況",
            kind="choice",
            options=("良眠", "やや不眠", "不眠", "昼夜逆転"),
        ),
        FieldDefinition(key="suimin_note", label="睡眠 備考", maxlen=37),
        FieldDefinition(key="mahi", label="麻痺 あり", kind="check"),
        FieldDefinition(key="mahi_note", label="麻痺 備考", maxlen=42),
        FieldDefinition(key="koshuku", label="拘縮 あり", kind="check"),
        FieldDefinition(key="koshuku_note", label="拘縮 備考", maxlen=42),
        FieldDefinition(key="gengo", label="言語障害 あり", kind="check"),
        FieldDefinition(key="gengo_note", label="言語障害 備考", maxlen=42),
        FieldDefinition(key="shiryoku", label="視力障害 あり", kind="check"),
        FieldDefinition(key="shiryoku_note", label="視力障害 備考", maxlen=42),
        FieldDefinition(key="choryoku", label="聴力障害 あり", kind="check"),
        FieldDefinition(key="choryoku_note", label="聴力障害 備考", maxlen=42),
        FieldDefinition(key="ninchi_shojo", label="認知症状 問題あり", kind="check"),
        FieldDefinition(key="ninchi_shojo_note", label="認知症状 備考", maxlen=42),
        FieldDefinition(
            key="mondai", label="問題行動、その他", kind="textarea", maxlen=260
        ),
        FieldDefinition(key="riha", label="リハビリより", kind="textarea", maxlen=208),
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
            ),
            key="record",
        ),
        Section(
            "食事",
            (
                Group(
                    "介助",
                    (Control("shokuji_kaijo"),),
                    key="meal-assistance",
                ),
                Group(
                    "食欲・むせ込み",
                    (
                        Control("shokuyoku", short="食欲"),
                        Control("musekomi", short="むせ込み"),
                    ),
                    key="appetite-and-choking",
                ),
                Group(
                    "嫌食",
                    (Control("kenshoku"),),
                    key="disliked-food",
                ),
                Group(
                    "食事 備考",
                    (Control("shokuji_note"),),
                    key="meal-note",
                ),
            ),
            key="meals",
        ),
        Section(
            "口腔ケア",
            (
                Group(
                    "介助",
                    (Control("koku_kaijo"),),
                    key="oral-care-assistance",
                ),
                Group(
                    "義歯",
                    (
                        Control("gishi", short="種類"),
                        Control("gishi_pos", short="位置"),
                    ),
                    hint="i-MEDICからは有無だけ取り込みます。総義歯・部分義歯は選び直してください",
                    key="dentures",
                ),
                Group(
                    "口腔ケア 備考",
                    (Control("koku_note"),),
                    key="oral-care-note",
                ),
            ),
            key="oral-care",
        ),
        Section(
            "排せつ",
            (
                Group(
                    "尿意・便意・失禁",
                    (
                        Control("nyoi", short="尿意あり"),
                        Control("beni", short="便意あり"),
                        Control("shikkin", short="失禁あり"),
                    ),
                    key="continence",
                ),
                Group(
                    "日中 着用",
                    (
                        Control("hai_day_wear", short="種類"),
                        Control("hai_day_size_riha", short="リハビリパンツのサイズ"),
                        Control("hai_day_size_pad", short="パッドのサイズ"),
                        Control("hai_day_size_omutsu", short="オムツのサイズ"),
                    ),
                    key="daytime-wear",
                ),
                Group(
                    "日中 手段",
                    (Control("hai_day_how"),),
                    key="daytime-method",
                ),
                Group(
                    "夜間 着用",
                    (
                        Control("hai_night_wear", short="種類"),
                        Control("hai_night_size_riha", short="リハビリパンツのサイズ"),
                        Control("hai_night_size_pad", short="パッドのサイズ"),
                        Control("hai_night_size_omutsu", short="オムツのサイズ"),
                    ),
                    key="nighttime-wear",
                ),
                Group(
                    "夜間 手段",
                    (Control("hai_night_how"),),
                    key="nighttime-method",
                ),
                Group(
                    "排せつ 備考",
                    (Control("haisetsu_note"),),
                    key="excretion-note",
                ),
            ),
            key="excretion",
        ),
        Section(
            "入浴",
            (
                Group(
                    "介助",
                    (Control("nyuyoku_kaijo"),),
                    key="bathing-assistance",
                ),
                Group(
                    "浴槽",
                    (Control("yokuso"),),
                    key="bathtub",
                ),
                Group(
                    "最終入浴",
                    (Control("nyuyoku_last"),),
                    key="last-bath",
                ),
                Group(
                    "入浴 備考",
                    (Control("nyuyoku_note"),),
                    key="bathing-note",
                ),
            ),
            key="bathing",
        ),
        Section(
            "移動",
            (
                Group(
                    "方法",
                    (
                        Control("ido_how", short="手段"),
                        Control("ido_hoko_kaijo", short="歩行の介助"),
                        Control("ido_kuruma_kaijo", short="車いすの介助"),
                    ),
                    key="mobility-method",
                ),
                Group(
                    "補助具",
                    (
                        Control("hojogu", short="種類"),
                        Control("hojogu_other", short="その他の内容", size="m"),
                    ),
                    key="mobility-aids",
                ),
                Group(
                    "移動 備考",
                    (Control("ido_note"),),
                    key="mobility-note",
                ),
            ),
            key="mobility",
        ),
        Section(
            "起居移乗",
            (
                Group(
                    "寝返り",
                    (Control("negaeri"),),
                    key="rolling-over",
                ),
                Group(
                    "起き上がり",
                    (Control("okiagari"),),
                    key="sitting-up",
                ),
                Group(
                    "立ち上がり",
                    (Control("tachiagari"),),
                    key="standing-up",
                ),
                Group(
                    "座位保持",
                    (Control("zai"),),
                    key="sitting-balance",
                ),
                Group(
                    "立位保持",
                    (Control("ritsui"),),
                    key="standing-balance",
                ),
                Group(
                    "起居移乗 備考",
                    (Control("kikyo_note"),),
                    key="bed-and-transfer-note",
                ),
            ),
            key="bed-and-transfer",
        ),
        Section(
            "更衣",
            (
                Group(
                    "介助",
                    (Control("koi_kaijo"),),
                    key="dressing-assistance",
                ),
                Group(
                    "パジャマ更衣",
                    (Control("pajama"),),
                    key="pajama-change",
                ),
                Group(
                    "更衣 備考",
                    (Control("koi_note"),),
                    key="dressing-note",
                ),
            ),
            key="dressing",
        ),
        Section(
            "睡眠",
            (
                Group(
                    "状況",
                    (Control("suimin"),),
                    key="sleep-status",
                ),
                Group(
                    "睡眠 備考",
                    (Control("suimin_note"),),
                    key="sleep-note",
                ),
            ),
            key="sleep",
        ),
        Section(
            "身体状況",
            (
                Group(
                    "麻痺",
                    (
                        Control("mahi", short="あり"),
                        Control("mahi_note", short="備考", size="l"),
                    ),
                    hint="備考の例: 右上肢、右下肢、左上肢、左下肢、右上下肢、左上下肢",
                    key="paralysis",
                ),
                Group(
                    "拘縮",
                    (
                        Control("koshuku", short="あり"),
                        Control("koshuku_note", short="備考", size="l"),
                    ),
                    key="contracture",
                ),
                Group(
                    "言語障害",
                    (
                        Control("gengo", short="あり"),
                        Control("gengo_note", short="備考", size="l"),
                    ),
                    key="speech-impairment",
                ),
                Group(
                    "視力障害",
                    (
                        Control("shiryoku", short="あり"),
                        Control("shiryoku_note", short="備考", size="l"),
                    ),
                    key="vision-impairment",
                ),
                Group(
                    "聴力障害",
                    (
                        Control("choryoku", short="あり"),
                        Control("choryoku_note", short="備考", size="l"),
                    ),
                    key="hearing-impairment",
                ),
                Group(
                    "認知症状",
                    (
                        Control("ninchi_shojo", short="問題あり"),
                        Control("ninchi_shojo_note", short="備考", size="l"),
                    ),
                    key="cognitive-symptoms",
                ),
            ),
            key="physical-condition",
        ),
        Section(
            "問題行動・その他／リハビリより",
            (
                Group(
                    "問題行動、その他",
                    (Control("mondai"),),
                    key="problem-behavior",
                ),
                Group(
                    "リハビリより",
                    (Control("riha"),),
                    key="from-rehabilitation",
                ),
            ),
            key="behavior-and-rehabilitation",
        ),
    )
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
            printed=False,
        ),
        PrintSection(
            "食事",
            (
                PrintGroup("介助", (PrintControl("shokuji_kaijo"),), key="meal-assistance"),
                PrintGroup(
                    "食欲・むせ込み",
                    (
                        PrintControl("shokuyoku", short="食欲"),
                        PrintControl("musekomi", short="むせ込み"),
                    ),
                    key="appetite-and-choking",
                ),
                PrintGroup("嫌食", (PrintControl("kenshoku"),), key="disliked-food"),
                PrintGroup("食事 備考", (PrintControl("shokuji_note"),), key="meal-note"),
            ),
            key="meals",
        ),
        PrintSection(
            "口腔ケア",
            (
                PrintGroup("介助", (PrintControl("koku_kaijo"),), key="oral-care-assistance"),
                PrintGroup(
                    "義歯",
                    (
                        PrintControl("gishi", short="種類"),
                        PrintControl("gishi_pos", short="位置"),
                    ),
                    key="dentures",
                ),
                PrintGroup("口腔ケア 備考", (PrintControl("koku_note"),), key="oral-care-note"),
            ),
            key="oral-care",
        ),
        PrintSection(
            "排せつ",
            (
                PrintGroup(
                    "尿意・便意・失禁",
                    (
                        PrintControl("nyoi", short="尿意"),
                        PrintControl("beni", short="便意"),
                        PrintControl("shikkin", short="失禁"),
                    ),
                    key="continence",
                ),
                PrintGroup(
                    "日中 着用",
                    (
                        PrintControl("hai_day_wear", short="種類"),
                        PrintControl(
                            "hai_day_size_riha", short="リハビリパンツのサイズ"
                        ),
                        PrintControl("hai_day_size_pad", short="パッドのサイズ"),
                        PrintControl("hai_day_size_omutsu", short="オムツのサイズ"),
                    ),
                    key="daytime-wear",
                ),
                PrintGroup("日中 手段", (PrintControl("hai_day_how"),), key="daytime-method"),
                PrintGroup(
                    "夜間 着用",
                    (
                        PrintControl("hai_night_wear", short="種類"),
                        PrintControl(
                            "hai_night_size_riha", short="リハビリパンツのサイズ"
                        ),
                        PrintControl("hai_night_size_pad", short="パッドのサイズ"),
                        PrintControl("hai_night_size_omutsu", short="オムツのサイズ"),
                    ),
                    key="nighttime-wear",
                ),
                PrintGroup("夜間 手段", (PrintControl("hai_night_how"),), key="nighttime-method"),
                PrintGroup("排せつ 備考", (PrintControl("haisetsu_note"),), key="excretion-note"),
            ),
            key="excretion",
        ),
        PrintSection(
            "入浴",
            (
                PrintGroup("介助", (PrintControl("nyuyoku_kaijo"),), key="bathing-assistance"),
                PrintGroup("浴槽", (PrintControl("yokuso"),), key="bathtub"),
                PrintGroup("最終入浴", (PrintControl("nyuyoku_last"),), key="last-bath"),
                PrintGroup("入浴 備考", (PrintControl("nyuyoku_note"),), key="bathing-note"),
            ),
            key="bathing",
        ),
        PrintSection(
            "移動",
            (
                PrintGroup(
                    "方法",
                    (
                        PrintControl("ido_how", short="手段"),
                        PrintControl("ido_hoko_kaijo", short="歩行の介助"),
                        PrintControl("ido_kuruma_kaijo", short="車いすの介助"),
                    ),
                    key="mobility-method",
                ),
                PrintGroup(
                    "補助具",
                    (
                        PrintControl("hojogu", short="種類"),
                        PrintControl("hojogu_other", short="その他の内容"),
                    ),
                    key="mobility-aids",
                ),
                PrintGroup("移動 備考", (PrintControl("ido_note"),), key="mobility-note"),
            ),
            key="mobility",
        ),
        PrintSection(
            "起居移乗",
            (
                PrintGroup("寝返り", (PrintControl("negaeri"),), key="rolling-over"),
                PrintGroup("起き上がり", (PrintControl("okiagari"),), key="sitting-up"),
                PrintGroup("立ち上がり", (PrintControl("tachiagari"),), key="standing-up"),
                PrintGroup("座位保持", (PrintControl("zai"),), key="sitting-balance"),
                PrintGroup("立位保持", (PrintControl("ritsui"),), key="standing-balance"),
                PrintGroup("起居移乗 備考", (PrintControl("kikyo_note"),), key="bed-and-transfer-note"),
            ),
            key="bed-and-transfer",
        ),
        PrintSection(
            "更衣",
            (
                PrintGroup("介助", (PrintControl("koi_kaijo"),), key="dressing-assistance"),
                PrintGroup("パジャマ更衣", (PrintControl("pajama"),), key="pajama-change"),
                PrintGroup("更衣 備考", (PrintControl("koi_note"),), key="dressing-note"),
            ),
            key="dressing",
        ),
        PrintSection(
            "睡眠",
            (
                PrintGroup("状況", (PrintControl("suimin"),), key="sleep-status"),
                PrintGroup("睡眠 備考", (PrintControl("suimin_note"),), key="sleep-note"),
            ),
            key="sleep",
        ),
        PrintSection(
            "身体状況",
            (
                PrintGroup(
                    "麻痺",
                    (
                        PrintControl("mahi", short="麻痺"),
                        PrintControl("mahi_note", short="備考"),
                    ),
                    key="paralysis",
                ),
                PrintGroup(
                    "拘縮",
                    (
                        PrintControl("koshuku", short="拘縮"),
                        PrintControl("koshuku_note", short="備考"),
                    ),
                    key="contracture",
                ),
                PrintGroup(
                    "言語障害",
                    (
                        PrintControl("gengo", short="言語障害"),
                        PrintControl("gengo_note", short="備考"),
                    ),
                    key="speech-impairment",
                ),
                PrintGroup(
                    "視力障害",
                    (
                        PrintControl("shiryoku", short="視力障害"),
                        PrintControl("shiryoku_note", short="備考"),
                    ),
                    key="vision-impairment",
                ),
                PrintGroup(
                    "聴力障害",
                    (
                        PrintControl("choryoku", short="聴力障害"),
                        PrintControl("choryoku_note", short="備考"),
                    ),
                    key="hearing-impairment",
                ),
                PrintGroup(
                    "認知症状",
                    (
                        PrintControl("ninchi_shojo", short="認知症状", checked="問題あり"),
                        PrintControl("ninchi_shojo_note", short="備考"),
                    ),
                    key="cognitive-symptoms",
                ),
            ),
            key="physical-condition",
        ),
        PrintSection(
            "問題行動・その他／リハビリより",
            (
                PrintGroup("問題行動、その他", (PrintControl("mondai"),), key="problem-behavior"),
                PrintGroup("リハビリより", (PrintControl("riha"),), key="from-rehabilitation"),
            ),
            key="behavior-and-rehabilitation",
        ),
    )
PRINT_CHOICE_GROUPS = {}
SOURCE_KEYS = {
        "shokuji_kaijo": "adl_meal",
        "gishi": "gishi",
        "hai_day_wear": "hai_day_wear",
        "hai_day_how": "hai_day_how",
        "hai_night_wear": "hai_night_wear",
        "hai_night_how": "hai_night_how",
        "nyuyoku_kaijo": "adl_bathe",
        "nyuyoku_last": "nyuyoku_last",
        "negaeri": "adl_turning_over",
        "tachiagari": "adl_rising",
        "zai": "adl_sitting",
        "ritsui": "adl_standing",
        "koi_kaijo": "adl_dressing",
        "mahi": "mahi",
        "mahi_note": "mahi_note",
        "koshuku": "koshuku",
        "koshuku_note": "koshuku_note",
        "gengo": "gengo",
    }
CARRY_OVERRIDES = {
        "written_on": "none",
        "writer_floor": "none",
        "writer": "none",
    }

FORM = FormDefinition(
    schema=KAIGO,
    slug="cw_summary",
    input_sections=INPUT_LAYOUT,
    print_sections=PRINT_LAYOUT,
    print_stylesheets=("css/pages/print-kaigo.css",),
    source_keys=SOURCE_KEYS,
    carry_overrides=CARRY_OVERRIDES,
    show_address=True,
    show_writer=True,
    access_migration=ACCESS_MIGRATION,
)
