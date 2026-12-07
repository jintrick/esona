"""退所時情報提供書の項目と、紙面の区分順。"""
from __future__ import annotations

from app.forms.form_schema import FieldDefinition, FormSchema
from app.importer import NETAKIRI_CHOICES, NINCHI_CHOICES


# Access の複数列チェックをひとつの選択肢に束ねる。独立して保存される選択肢は multi。
CHECK_GROUPS = (
    ("care_application", "要介護度の申請", "choice", ("申請中", "区変中"), (("要介護度_申請中", "申請中"), ("要介護度_区変中", "区変中")), False),
    ("copay", "自己負担割合", "choice", ("１割", "２割", "３割"),
     (("介護保険の自己負担割合_１割", "１割"), ("介護保険の自己負担割合_２割", "２割"), ("介護保険の自己負担割合_３割", "３割")), False),
    ("disability_pension", "障碍者手帳", "multi", ("身体", "精神", "知的", "なし"),
     (("障碍者手帳の有無_身体", "身体"), ("障碍者手帳の有無_精神", "精神"), ("障碍者手帳の有無_知的", "知的"), ("障碍者手帳の有無_なし", "なし")), True),
    ("pensions", "年金などの種類", "multi", ("国民年金", "厚生年金", "障害年金", "生活保護", "その他"),
     tuple((f"年金などの種類_{v}", v) for v in ("国民年金", "厚生年金", "障害年金", "生活保護", "その他")), True),
    ("vision", "視力", "choice", ("問題なし", "やや難あり", "困難"),
     tuple((f"視力_{v}", v) for v in ("問題なし", "やや難あり", "困難")), False),
    ("hearing", "聴力", "choice", ("問題なし", "やや難あり", "困難"),
     tuple((f"聴力_{v}", v) for v in ("問題なし", "やや難あり", "困難")), False),
    ("glasses", "メガネ", "choice", ("あり", "なし"), (("メガネ_あり", "あり"), ("メガネ_なし", "なし")), False),
    ("hearing_aid", "補聴器", "choice", ("あり", "なし"), (("補聴器_あり", "あり"), ("補聴器_なし", "なし")), False),
    ("communication", "意思疎通", "choice", ("支障なし", "普通に会話はできる", "欲求を伝えることはできる", "発語はある", "無言である"),
     tuple((f"意思疎通_{a}", v) for a, v in (("支障なし", "支障なし"), ("普通に会話はできる", "普通に会話はできる"), ("欲求を伝えることはできる", "欲求を伝えることはできる"), ("発語はある", "発語はある"), ("無言である", "無言である"))), False),
    ("intake_method", "摂取方法", "multi", ("経口", "経管栄養", "静脈栄養"), tuple((f"摂取方法_{v}", v) for v in ("経口", "経管栄養", "静脈栄養")), True),
    ("swallowing", "摂食嚥下機能障害", "choice", ("あり", "なし"), (("摂食嚥下機能障害_あり", "あり"), ("摂食嚥下機能障害_なし", "なし")), False),
    ("food_allergy_none", "食物アレルギーの有無", "choice", ("なし", "あり"), (("食物アレルギー_有無", "なし"),), False),
    ("main_food", "主食形態", "choice", ("米飯", "軟飯", "全粥", "その他"), tuple((f"主食形態_{v}", v) for v in ("米飯", "軟飯", "全粥", "その他")), False),
    ("side_food", "副食形態", "choice", ("普通", "軟菜", "その他"), tuple((f"副食形態_{v}", v) for v in ("普通", "軟菜", "その他")), False),
    ("water_thickening", "水分とろみ", "choice", ("なし", "薄い", "中間", "濃い"), tuple((f"水分とろみ_{v}", v) for v in ("なし", "薄い", "中間", "濃い")), False),
    ("dentures", "義歯使用", "multi", ("部分義歯", "総義歯", "なし"), tuple((f"義歯使用_{v}", v) for v in ("部分義歯", "総義歯", "なし")), True),
    ("dental_dirt", "歯の汚れ", "choice", ("あり", "なし"), (("歯の汚れ_あり", "あり"), ("歯の汚れ_なし", "なし")), False),
    ("gum_swelling", "歯肉の腫れ出血", "choice", ("あり", "なし"), (("歯肉の腫れ出血_あり", "あり"), ("歯肉の腫れ出血_なし", "なし")), False),
    ("chewing", "噛みしめ", "choice", ("できる", "できない"), (("噛みしめ_できる", "できる"), ("噛みしめ_できない", "できない")), False),
    ("medication", "内服薬", "choice", ("あり", "なし"), (("内服薬_あり", "あり"), ("内服薬_なし", "なし")), False),
    ("home_medical_guidance", "居宅療養管理指導", "choice", ("あり", "なし"), (("居宅療養管理指導_あり", "あり"), ("居宅療養管理指導_なし", "なし")), False),
    ("drug_allergy", "薬剤アレルギー", "choice", ("あり", "なし"), (("薬剤アレルギー_あり", "あり"), ("薬剤アレルギー_なし", "なし")), False),
    ("drug_management", "薬剤管理", "choice", ("自己管理", "自己管理なし"), (("薬剤管理_自己管理", "自己管理"), ("薬剤管理_自己管理なし", "自己管理なし")), False),
    ("medication_assistance", "服薬介助", "choice", ("自立", "一部介助", "全介助"), tuple((f"服薬介助_{v}", v) for v in ("自立", "一部介助", "全介助")), False),
    ("terminal_talk", "意向の話し合い", "choice", ("実施",), (("ターミナルケア_意向の話し合い", "実施"),), False),
    ("talk_reason", "話し合い未実施理由", "multi", ("本人希望なし", "本人以外の理由"), tuple((f"ターミナルケア_話し合い未実施理由_{v}", v) for v in ("本人希望なし", "本人以外の理由")), True),
    ("terminal_appendix", "意向の別紙", "choice", ("別紙参照",), (("ターミナルケア_意向_別紙参照", "別紙参照"),), False),
    ("terminal_attendees", "話し合いの参加者", "multi", ("本人", "家族", "医療ケアチーム"), tuple((f"ターミナルケア_意向の話し合い_参加者_{v}", v) for v in ("本人", "家族", "医療ケアチーム")), True),
    ("paralysis", "麻痺の状況", "multi", ("右上肢", "左上肢", "右下肢", "左下肢"), tuple((f"麻痺の状況_{v}", v) for v in ("右上肢", "左上肢", "右下肢", "左下肢")), True),
    ("bedsore", "褥瘡等の有無", "choice", ("あり", "なし"), (("褥瘡等の有無_あり", "あり"), ("褥瘡等の有無_なし", "なし")), False),
    ("bedsore_response", "褥瘡等への対応", "multi", ("エアマット", "クッション", "体位変換", "その他"), tuple((f"褥瘡等への対応_{v}", v) for v in ("エアマット", "クッション", "体位変換", "その他")), True),
    ("transfer", "移乗", "choice", ("自立", "見守り", "一部介助", "全介助"), tuple((f"移乗_{v}", v) for v in ("自立", "見守り", "一部介助", "全介助")), False),
    ("mobility", "移動", "choice", ("自立", "見守り", "一部介助", "全介助"), tuple((f"移動_{v}", v) for v in ("自立", "見守り", "一部介助", "全介助")), False),
    ("outdoor_aids", "移動 屋外の補助具", "multi", ("杖", "歩行器", "車椅子", "その他"), tuple((f"移動_屋外_{v}", v) for v in ("杖", "歩行器", "車椅子", "その他")), True),
    ("indoor_aids", "移動 屋内の補助具", "multi", ("杖", "歩行器", "車椅子", "その他"), tuple((f"移動_屋内_{v}", v) for v in ("杖", "歩行器", "車椅子", "その他")), True),
    ("meal_assistance", "食事", "choice", ("自立", "見守り", "一部介助", "全介助"), tuple((f"食事_{v}", v) for v in ("自立", "見守り", "一部介助", "全介助")), False),
    ("toileting", "排泄", "choice", ("自立", "見守り", "一部介助", "全介助"), tuple((f"排泄_{v}", v) for v in ("自立", "見守り", "一部介助", "全介助")), False),
    ("cognition_supervision", "認知機能 見守りの必要性", "choice", ("0", "1", "2", "3", "4"), tuple((f"認知機能_見守りの必要性_{v}", v) for v in ("0", "1", "2", "3", "4")), False),
    ("cognition_orientation", "認知機能 見当識", "choice", ("0", "1", "2", "3", "4"), tuple((f"認知機能_見当識_{v}", v) for v in ("0", "1", "2", "3", "4")), False),
    ("cognition_memory", "認知機能 近時記憶", "choice", ("0", "1", "2", "3", "4"), tuple((f"認知機能_近時記憶_{v}", v) for v in ("0", "1", "2", "3", "4")), False),
    ("cognition_execution", "認知機能 遂行能力", "choice", ("0", "1", "2", "3", "4"), tuple((f"認知機能_遂行能力_{v}", v) for v in ("0", "1", "2", "3", "4")), False),
    ("past_admissions", "過去半年間の入院", "choice", ("なし", "不明", "あり"), tuple((f"過去半年間の入院_{v}", v) for v in ("なし", "不明", "あり")), False),
    ("admission_frequency", "入院頻度", "choice", ("１回", "２回以上"), (("過去半年間の入院_頻度_１回", "１回"), ("過去半年間の入院_頻度_２回以上", "２回以上")), False),
    ("conference", "退院前カンファレンス", "choice", ("希望あり", "希望なし"), (("退院前カンファレンス_希望あり", "希望あり"), ("退院前カンファレンス_希望なし", "希望なし")), False),
)


EXCLUSIVE_OPTIONS: dict[str, tuple[str, ...]] = {
    "disability_pension": ("なし",),
    "dentures": ("なし",),
}


INPUT_OPTION_LABELS: dict[str, tuple[tuple[str, str], ...]] = {
    "cognition_supervision": (
        ("0", "見守り不要"),
        ("1", "１日１回の様子確認でOK"),
        ("2", "半日程度なら見守り不要"),
        ("3", "30分程度なら見守り不要"),
        ("4", "常時見守りが必要"),
    ),
    "cognition_orientation": (
        ("0", "年月日はわかる"),
        ("1", "年月日はわからないが、現在いる場所はわかる"),
        ("2", "場所はわからないが、その場にいる人が誰かわかる"),
        ("3", "自分の名前はわかる"),
        ("4", "自分の名前がわからない"),
    ),
    "cognition_memory": (
        ("0", "常に覚えている"),
        ("1", "たまに忘れるが、考えれば思い出せる"),
        ("2", "きっかけがあれば自分で思い出すこともある"),
        ("3", "きっかけがあっても、ほとんど思い出せない"),
        ("4", "忘れたこと自体を認識していない"),
    ),
    "cognition_execution": (
        ("0", "自由に操作できる"),
        ("1", "普段している操作はできる"),
        ("2", "操作間違いが多いが、教えてもらえればできる"),
        ("3", "リモコンを認識しているが、使い方が全く分からない"),
        ("4", "リモコンが何をするものかわからない"),
    ),
}


GROUP_FIELDS = tuple(
    FieldDefinition(
        key=key,
        label=label,
        kind=kind,
        options=options,
        exclusive_options=EXCLUSIVE_OPTIONS.get(key, ()),
        option_labels=INPUT_OPTION_LABELS.get(key, ()),
    )
    for key, label, kind, options, _checks, _multiple in CHECK_GROUPS
)


TEXT_FIELDS = (
    FieldDefinition("written_on", "記載日", "date"),
    FieldDefinition("care_level_from", "認定有効期間 開始", "calculated", input_visible=False),
    FieldDefinition("care_level_until", "認定有効期間 終了", "calculated", input_visible=False),
    FieldDefinition("writer_floor", "記載フロア", "choice", ("1F", "2F", "3F", "4F")),
    FieldDefinition("writer", "記載者", maxlen=40),
    FieldDefinition("情報提供日", "情報提供日", "date"),
    FieldDefinition("担当者名", "担当者名", maxlen=80),
    FieldDefinition("要介護認定申請日", "要介護認定申請日", "date"),
    FieldDefinition("年金などの種類_その他詳細", "年金などの種類 その他詳細", maxlen=255),
    FieldDefinition("退所日", "退所日", "date"),
    FieldDefinition("情報提供先_医療機関名", "情報提供先 医療機関名", maxlen=100),
    FieldDefinition("情報提供先_ご担当者名", "情報提供先 ご担当者名", maxlen=80),
    FieldDefinition("主介護者_氏名", "主介護者 氏名", maxlen=80),
    FieldDefinition("主介護者_続柄", "主介護者 続柄", maxlen=40),
    FieldDefinition("主介護者_年齢", "主介護者 年齢", "number"),
    FieldDefinition("主介護者_電話番号", "主介護者 電話番号", maxlen=40),
    FieldDefinition("主介護者_同居", "主介護者 同居", "check"),
    FieldDefinition("意思決定支援者_氏名", "意思決定支援者 氏名", maxlen=80),
    FieldDefinition("意思決定支援者_続柄", "意思決定支援者 続柄", maxlen=40),
    FieldDefinition("意思決定支援者_年齢", "意思決定支援者 年齢", "number"),
    FieldDefinition("意思決定支援者_電話番号", "意思決定支援者 電話番号", maxlen=40),
    FieldDefinition("意思決定支援者_同居", "意思決定支援者 同居", "check"),
    FieldDefinition("食物アレルギー", "食物アレルギー 詳細", "textarea", maxlen=255),
    FieldDefinition("主食形態_その他詳細", "主食形態 その他詳細", maxlen=255),
    FieldDefinition("副食形態_その他詳細", "副食形態 その他詳細", maxlen=255),
    FieldDefinition("歯肉の腫れ出血_詳細", "歯肉の腫れ出血 詳細", maxlen=255),
    FieldDefinition("口腔栄養特記事項", "口腔・栄養 特記事項", "textarea", maxlen=1000),
    FieldDefinition("居宅療養管理指導_職種", "居宅療養管理指導 職種", maxlen=80),
    FieldDefinition("薬剤アレルギー_詳細", "薬剤アレルギー 詳細", maxlen=255),
    FieldDefinition("薬剤アレルギー_自己管理方法", "薬剤管理 自己管理方法", maxlen=255),
    FieldDefinition("服薬介助_方法", "服薬介助 方法", maxlen=255),
    FieldDefinition("お薬について特記事項", "お薬について 特記事項", "textarea", maxlen=1000),
    FieldDefinition("ターミナルケア_意向の話し合い_実施日", "意向の話し合い 実施日", "date"),
    FieldDefinition("ターミナルケア_意向_別紙参照_書類名", "別紙 書類名", maxlen=255),
    FieldDefinition("ターミナルケア_意向の話し合い_参加者_家族_1_氏名", "参加者 家族1 氏名", maxlen=80),
    FieldDefinition("ターミナルケア_意向の話し合い_参加者_家族_1_続柄", "参加者 家族1 続柄", maxlen=40),
    FieldDefinition("ターミナルケア_意向の話し合い_参加者_家族_2_氏名", "参加者 家族2 氏名", maxlen=80),
    FieldDefinition("ターミナルケア_意向の話し合い_参加者_家族_2_続柄", "参加者 家族2 続柄", maxlen=40),
    FieldDefinition("ターミナルケア_意向の話し合い_参加者_その他参加者", "参加者 その他", maxlen=255),
    FieldDefinition("ターミナルケア_意向の話し合い_内容", "話し合いの内容", "textarea", maxlen=2000),
    FieldDefinition("ターミナルケア_意向の話し合い_他共有したい内容", "他に共有したい内容", "textarea", maxlen=2000),
    FieldDefinition("褥瘡等の部位深度大きさ等", "褥瘡等 部位・深度・大きさ等", "textarea", maxlen=1000),
    FieldDefinition("褥瘡等への対応_体位変換_間隔", "体位変換 間隔", maxlen=100),
    FieldDefinition("褥瘡等への対応_その他詳細", "褥瘡対応 その他詳細", maxlen=255),
    FieldDefinition("移動_屋外_その他詳細", "移動 屋外 その他詳細", maxlen=255),
    FieldDefinition("移動_屋内_その他詳細", "移動 屋内 その他詳細", maxlen=255),
    FieldDefinition("ADL２週間以内の変化", "ADL 2週間以内の変化", "textarea", maxlen=1000),
    FieldDefinition("過去半年間の入院_理由", "過去半年間の入院 理由", maxlen=255),
    FieldDefinition("過去半年間の入院_期間開始", "過去半年間の入院 期間開始", "date"),
    FieldDefinition("過去半年間の入院_期間終了", "過去半年間の入院 期間終了", "date"),
    FieldDefinition("特記事項や本人の関心", "特記事項や本人の関心", "textarea", maxlen=2000),
    FieldDefinition("かかりつけ病院1", "かかりつけ病院1", maxlen=100),
    FieldDefinition("かかりつけ病院1_医師名", "かかりつけ病院1 医師名", maxlen=80),
    FieldDefinition("かかりつけ病院2", "かかりつけ病院2", maxlen=100),
    FieldDefinition("かかりつけ病院2_医師名", "かかりつけ病院2 医師名", maxlen=80),
    FieldDefinition("かかりつけ歯科", "かかりつけ歯科", maxlen=100),
    FieldDefinition("かかりつけ歯科_医師名", "かかりつけ歯科 医師名", maxlen=80),
    FieldDefinition("かかりつけ薬局", "かかりつけ薬局", maxlen=100),
    FieldDefinition("退院前カンファレンス_具体的な要望", "退院前カンファレンス 具体的な要望", "textarea", maxlen=1000),
)


ADDITIONAL_FIELDS = (
    FieldDefinition("netakiri", "障害高齢者の日常生活自立度", "choice", tuple(sorted(NETAKIRI_CHOICES))),
    FieldDefinition("ninchi", "認知症高齢者の日常生活自立度", "choice", tuple(sorted(NINCHI_CHOICES))),
    FieldDefinition(
        "adl_documents", "退所前のADL/IADLの同封書類", "multi",
        ("アセスメントシート（フェイスシート）", "その他"),
    ),
    FieldDefinition("adl_other_document", "退所前のADL/IADL その他の書類名", maxlen=255),
    FieldDefinition(
        "reference_documents", "介護・医療の状況等の同封書類", "multi",
        ("施設サービス計画（1）～（3）", "アセスメントシート", "その他"),
    ),
    FieldDefinition("reference_other_document", "介護・医療の状況等 その他の書類名", maxlen=255),
)

FIELDS = TEXT_FIELDS + GROUP_FIELDS + ADDITIONAL_FIELDS
FIELD_BY_KEY = {field.key: field for field in FIELDS}

SECTIONS = (
    ("1 基本情報", ("written_on", "writer_floor", "writer", "情報提供日", "担当者名", "care_application", "要介護認定申請日", "netakiri", "ninchi", "copay", "disability_pension", "pensions", "年金などの種類_その他詳細", "退所日", "情報提供先_医療機関名", "情報提供先_ご担当者名")),
    ("2 家族連絡先", ("主介護者_氏名", "主介護者_続柄", "主介護者_年齢", "主介護者_同居", "主介護者_電話番号", "意思決定支援者_氏名", "意思決定支援者_続柄", "意思決定支援者_年齢", "意思決定支援者_同居", "意思決定支援者_電話番号")),
    ("3 意思疎通", ("vision", "hearing", "glasses", "hearing_aid", "communication")),
    ("4 口腔・栄養", ("intake_method", "swallowing", "food_allergy_none", "食物アレルギー", "main_food", "主食形態_その他詳細", "side_food", "副食形態_その他詳細", "water_thickening", "dentures", "dental_dirt", "gum_swelling", "歯肉の腫れ出血_詳細", "chewing", "口腔栄養特記事項")),
    ("5 お薬", ("medication", "home_medical_guidance", "居宅療養管理指導_職種", "drug_allergy", "薬剤アレルギー_詳細", "drug_management", "薬剤アレルギー_自己管理方法", "medication_assistance", "服薬介助_方法", "お薬について特記事項")),
    ("6 人生の最終段階における医療・ケア", ("terminal_talk", "ターミナルケア_意向の話し合い_実施日", "talk_reason", "terminal_appendix", "ターミナルケア_意向_別紙参照_書類名", "terminal_attendees", "ターミナルケア_意向の話し合い_参加者_家族_1_氏名", "ターミナルケア_意向の話し合い_参加者_家族_1_続柄", "ターミナルケア_意向の話し合い_参加者_家族_2_氏名", "ターミナルケア_意向の話し合い_参加者_家族_2_続柄", "ターミナルケア_意向の話し合い_参加者_その他参加者", "ターミナルケア_意向の話し合い_内容", "ターミナルケア_意向の話し合い_他共有したい内容")),
    ("7 退所前の身体・生活機能", ("paralysis", "bedsore", "褥瘡等の部位深度大きさ等", "bedsore_response", "褥瘡等への対応_体位変換_間隔", "褥瘡等への対応_その他詳細", "transfer", "mobility", "outdoor_aids", "移動_屋外_その他詳細", "indoor_aids", "移動_屋内_その他詳細", "meal_assistance", "toileting", "adl_documents", "adl_other_document", "ADL２週間以内の変化", "cognition_supervision", "cognition_orientation", "cognition_memory", "cognition_execution", "past_admissions", "admission_frequency", "過去半年間の入院_理由", "過去半年間の入院_期間開始", "過去半年間の入院_期間終了")),
    ("8 生活における介護・医療、本人の関心", ("reference_documents", "reference_other_document", "特記事項や本人の関心")),
    ("9 かかりつけ医", ("かかりつけ病院1", "かかりつけ病院1_医師名", "かかりつけ病院2", "かかりつけ病院2_医師名", "かかりつけ歯科", "かかりつけ歯科_医師名", "かかりつけ薬局")),
    ("10 カンファレンス", ("conference", "退院前カンファレンス_具体的な要望",)),
)

SCHEMA = FormSchema("discharge_info", "退所時情報提供書", "2026年12月3日", FIELDS)
