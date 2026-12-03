"""Access columns for the historical care summary."""

from dataclasses import replace

from app.forms.access_migration import (
    AccessChoiceGroup,
    AccessColumn,
    AccessDuplicateRule,
    AccessMigration,
    AccessTable,
)


ACCESS_COLUMNS = (
    AccessColumn("記載日", "written_on", converter="date", required=True),
    AccessColumn("記載者", "writer"),
    AccessColumn("食事_嫌食", "kenshoku"),
    AccessColumn("食事_備考", "shokuji_note"),
    AccessColumn("口腔ケア_備考", "koku_note"),
    AccessColumn("排せつ_有無_尿意", "nyoi", converter="boolean"),
    AccessColumn("排せつ_有無_便意", "beni", converter="boolean"),
    AccessColumn("排せつ_有無_失禁", "shikkin", converter="boolean"),
    AccessColumn("排せつ_日中_サイズ_リハビリパンツ", "hai_day_size_riha"),
    AccessColumn("排せつ_日中_サイズ_パッド", "hai_day_size_pad"),
    AccessColumn("排せつ_日中_サイズ_オムツ", "hai_day_size_omutsu"),
    AccessColumn("排せつ_夜間_サイズ_リハビリパンツ", "hai_night_size_riha"),
    AccessColumn("排せつ_夜間_サイズ_パッド", "hai_night_size_pad"),
    AccessColumn("排せつ_夜間_サイズ_オムツ", "hai_night_size_omutsu"),
    AccessColumn("排せつ_備考", "haisetsu_note"),
    AccessColumn("入浴_最終入浴", "nyuyoku_last", converter="date"),
    AccessColumn("入浴_備考", "nyuyoku_note"),
    AccessColumn("移動_補助具_その他_備考", "hojogu_other"),
    AccessColumn("移動_補助具_備考", "ido_note"),
    AccessColumn("起居移乗_備考", "kikyo_note"),
    AccessColumn("更衣_備考", "koi_note"),
    AccessColumn("睡眠_備考", "suimin_note"),
    AccessColumn("身体状況_麻痺", "mahi", converter="boolean"),
    AccessColumn("身体状況_麻痺_備考", "mahi_note"),
    AccessColumn("身体状況_拘縮", "koshuku", converter="boolean"),
    AccessColumn("身体状況_拘縮_備考", "koshuku_note"),
    AccessColumn("身体状況_言語障害", "gengo", converter="boolean"),
    AccessColumn("身体状況_言語障害_備考", "gengo_note"),
    AccessColumn("身体状況_視力障害", "shiryoku", converter="boolean"),
    AccessColumn("身体状況_視力障害_備考", "shiryoku_note"),
    AccessColumn("身体状況_聴力障害", "choryoku", converter="boolean"),
    AccessColumn("身体状況_聴力障害_備考", "choryoku_note"),
    AccessColumn("身体状況_認知症状", "ninchi_shojo", converter="boolean"),
    AccessColumn("身体状況_認知症状_備考", "ninchi_shojo_note"),
    AccessColumn("問題行動その他", "mondai"),
    AccessColumn("リハビリより", "riha"),
)

ACCESS_CHOICE_GROUPS = (
    AccessChoiceGroup(
        "writer_floor",
        tuple((f"記載者_{floor}", floor) for floor in ("1F", "2F", "3F", "4F")),
    ),
    AccessChoiceGroup(
        "shokuji_kaijo",
        (("食事_介助_自立", "自立"), ("食事_介助_見守り", "見守り"),
         ("食事_介助_一部介助", "一部介助"), ("食事_介助_全介助", "全介助")),
    ),
    AccessChoiceGroup("shokuyoku", (("食事_食欲_あり", "あり"), ("食事_食欲_なし", "なし"))),
    AccessChoiceGroup("musekomi", (("食事_むせ込み_あり", "あり"), ("食事_むせ込み_なし", "なし"))),
    AccessChoiceGroup(
        "koku_kaijo",
        (("口腔ケア_介助_自立", "自立"), ("口腔ケア_介助_一部介助", "一部介助"),
         ("口腔ケア_介助_全介助", "全介助")),
    ),
    AccessChoiceGroup(
        "gishi",
        (("口腔ケア_義歯_なし", "なし"), ("口腔ケア_義歯_部分義歯", "部分義歯"),
         ("口腔ケア_義歯_総義歯", "総義歯")),
    ),
    AccessChoiceGroup(
        "gishi_pos",
        (("口腔ケア_義歯_上", "上"), ("口腔ケア_義歯_下", "下")),
        multiple=True,
    ),
    AccessChoiceGroup(
        "hai_day_wear",
        (("排せつ_日中_着用_布パンツ", "布パンツ"),
         ("排せつ_日中_着用_リハビリパンツ", "リハビリパンツ"),
         ("排せつ_日中_着用_オムツ", "オムツ"), ("排せつ_日中_着用_パッド", "パッド")),
        multiple=True,
    ),
    AccessChoiceGroup(
        "hai_day_how",
        (("排せつ_日中_手段_トイレ", "トイレ"),
         ("排せつ_日中_手段_ポータブルトイレ", "ポータブルトイレ"),
         ("排せつ_日中_手段_オムツ交換", "オムツ交換")),
        multiple=True,
    ),
    AccessChoiceGroup(
        "hai_night_wear",
        (("排せつ_夜間_着用_布パンツ", "布パンツ"),
         ("排せつ_夜間_着用_リハビリパンツ", "リハビリパンツ"),
         ("排せつ_夜間_着用_オムツ", "オムツ"), ("排せつ_夜間_着用_パッド", "パッド")),
        multiple=True,
    ),
    AccessChoiceGroup(
        "hai_night_how",
        (("排せつ_夜間_手段_トイレ", "トイレ"),
         ("排せつ_夜間_手段_ポータブルトイレ", "ポータブルトイレ"),
         ("排せつ_夜間_手段_オムツ交換", "オムツ交換")),
        multiple=True,
    ),
    AccessChoiceGroup(
        "nyuyoku_kaijo",
        (("入浴_介助_自立", "自立"), ("入浴_介助_見守り", "見守り"),
         ("入浴_介助_一部介助", "一部介助"), ("入浴_介助_全介助", "全介助")),
    ),
    AccessChoiceGroup(
        "yokuso",
        (("入浴_浴槽_一般浴", "一般浴"), ("入浴_浴槽_車いす浴", "車いす浴"),
         ("入浴_浴槽_寝台浴", "寝台浴")),
    ),
    AccessChoiceGroup(
        "ido_how",
        (("移動_方法_歩行", "歩行"), ("移動_方法_車いす", "車いす")),
        multiple=True,
    ),
    AccessChoiceGroup(
        "ido_hoko_kaijo",
        (("移動_方法_歩行_介助_自立", "自立"), ("移動_方法_歩行_介助_見守り", "見守り"),
         ("移動_方法_歩行_介助_手引き", "手引き")),
    ),
    AccessChoiceGroup(
        "ido_kuruma_kaijo",
        (("移動_方法_車いす_介助_自操", "自操"),
         ("移動_方法_車いす_介助_一部介助", "一部介助"),
         ("移動_方法_車いす_介助_全介助", "全介助")),
    ),
    AccessChoiceGroup(
        "hojogu",
        (("移動_補助具_杖", "杖"), ("移動_補助具_歩行器", "歩行器"),
         ("移動_補助具_シルバーカー", "シルバーカー"), ("移動_補助具_その他", "その他")),
        multiple=True,
    ),
    AccessChoiceGroup(
        "negaeri",
        (("起居移乗_寝返り_自立", "自立"), ("起居移乗_寝返り_一部介助", "一部介助"),
         ("起居移乗_寝返り_全介助", "全介助")),
    ),
    AccessChoiceGroup(
        "okiagari",
        (("起居移乗_起き上がり_自立", "自立"),
         ("起居移乗_起き上がり_一部介助", "一部介助"),
         ("起居移乗_起き上がり_全介助", "全介助")),
    ),
    AccessChoiceGroup(
        "tachiagari",
        (("起居移乗_立ち上がり_自立", "自立"),
         ("起居移乗_立ち上がり_一部介助", "一部介助"),
         ("起居移乗_立ち上がり_全介助", "全介助")),
    ),
    AccessChoiceGroup(
        "zai",
        (("起居移乗_座位保持_自立", "自立"),
         ("起居移乗_座位保持_一部介助", "一部介助"),
         ("起居移乗_座位保持_全介助", "全介助")),
    ),
    AccessChoiceGroup(
        "ritsui",
        (("起居移乗_立位保持_自立", "自立"),
         ("起居移乗_立位保持_一部介助", "一部介助"),
         ("起居移乗_立位保持_全介助", "全介助")),
    ),
    AccessChoiceGroup(
        "koi_kaijo",
        (("更衣_介助_自立", "自立"), ("更衣_介助_見守り", "見守り"),
         ("更衣_介助_一部介助", "一部介助"), ("更衣_介助_全介助", "全介助")),
    ),
    AccessChoiceGroup("pajama", (("更衣_パジャマ更衣_あり", "あり"), ("更衣_パジャマ更衣_なし", "なし"))),
    AccessChoiceGroup(
        "suimin",
        (("睡眠_状況_良眠", "良眠"), ("睡眠_状況_やや不眠", "やや不眠"),
         ("睡眠_状況_不眠", "不眠"), ("睡眠_状況_昼夜逆転", "昼夜逆転")),
    ),
)

ACCESS_MIGRATION = AccessMigration(
    clear_unreadable_optional=True,
    primary_table="介護サマリー",
    patient_number_column="利用者ID",
    access_id_column="ID",
    access_id_type="integer",
    tables=(AccessTable("介護サマリー", (), ()),),
    columns=ACCESS_COLUMNS,
    choice_groups=ACCESS_CHOICE_GROUPS,
    duplicate_rule=AccessDuplicateRule(
        fields=("access_id",), mode="reject_all", phase="source", reason="Access ID重複",
    ),
    created_at_column="last_update",
    updated_at_column="last_update",
    source_label="Access 介護サマリー",
)
ACCESS_MIGRATION = replace(
    ACCESS_MIGRATION,
    tables=(AccessTable(
        "介護サマリー",
        ACCESS_MIGRATION.source_columns,
        ACCESS_MIGRATION.source_columns,
    ),),
)
