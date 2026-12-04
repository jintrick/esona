"""退所時情報提供書の項目・印刷順・保存済み値の表示整形。"""
from __future__ import annotations

from typing import Any, Literal, Mapping

from app import importer
from app.doctype.discharge_info.access_mapping import ACCESS_MIGRATION
from app.doctype.discharge_info.schema import FIELDS, FIELD_BY_KEY, SCHEMA, SECTIONS
from app.forms.definition import FormDefinition, FormHooks
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintChoice, PrintChoiceDetail, PrintNode
from app.forms.printing import format_print_date
from app.importer import ImportKey


FIELDS_BY_KEY = {field.key: field for field in FIELDS}
INPUT_LAYOUT = tuple(
    Section(title, tuple(
        Group(FIELDS_BY_KEY[key].label, (Control(key),))
        for key in keys
    ))
    for title, keys in SECTIONS
)


def _cell(
    identifier: str, label: str = "", value_key: str = "", text: str = "",
    *, label_suffix: str = "", value_prefix: str = "", value_suffix: str = "",
) -> PrintNode:
    return PrintNode(
        "cell", label=label, value_key=value_key, text=text, identifier=identifier,
        label_suffix=label_suffix, value_prefix=value_prefix, value_suffix=value_suffix,
    )


def _row(identifier: str, *cells: PrintNode) -> PrintNode:
    return PrintNode("row", children=tuple(cells), identifier=identifier)


def _section(number: int, title: str, *rows: PrintNode, note: str = "") -> PrintNode:
    heading_number = str(number).translate(str.maketrans("0123456789", "０１２３４５６７８９"))
    return PrintNode(
        "section", label=f"{heading_number}．{title}", children=tuple(rows), label_suffix=note,
        identifier=f"section-{number}",
    )


def _choice_node(
    value_key: str,
    options: tuple[Any, ...],
    *,
    details: Mapping[str, PrintChoiceDetail] | None = None,
    labels: Mapping[str, str] | None = None,
    choice_display: Literal["all", "selected"] = "all",
    value_prefix: str = "",
) -> PrintNode:
    details = details or {}
    labels = labels or {}
    return PrintNode(
        "choices",
        value_key=value_key,
        choice_display=choice_display,
        value_prefix=value_prefix,
        choices=tuple(
            PrintChoice(value, labels.get(str(value), str(value)), details.get(str(value)))
            for value in options
        ),
    )


def _choice_cell(
    identifier: str,
    label: str,
    key: str,
    *,
    options: tuple[Any, ...] | None = None,
    details: Mapping[str, PrintChoiceDetail] | None = None,
    labels: Mapping[str, str] | None = None,
    choice_display: Literal["all", "selected"] = "selected",
    intro_text: str = "",
) -> PrintNode:
    if options is None:
        options = FIELD_BY_KEY[key].options
    return PrintNode(
        "cell",
        label=label,
        children=(
            _choice_node(
                key, options, details=details, labels=labels,
                choice_display=choice_display, value_prefix=intro_text,
            ),
        ),
        identifier=identifier,
    )


COGNITION_PRINT_TEXT = {
    "cognition_supervision": {
        "0": "見守ってもらうことなく過ごすことができる",
        "1": "1日1回様子を確認してもらえれば一人で過ごすことができる",
        "2": "半日程度であれば見守ってもらうことなく一人で過ごすことができる",
        "3": "30分程度なら見守ってもらうことなく一人で過ごすことができる",
        "4": "常に見守りが必要である",
    },
    "cognition_orientation": {
        "0": "年月日はわかる",
        "1": "年月日はわからないが、現在いる場所の種類はわかる",
        "2": "場所の名称や種類はわからないが、その場にいる人が誰だかわかる",
        "3": "その場にいる人が誰だかわからないが、自分の名前はわかる",
        "4": "自分の名前がわからない",
    },
    "cognition_memory": {
        "0": "常に覚えている",
        "1": "たまに（週1回程度忘れることがあるが、考えることで思い出せる）",
        "2": "思い出せないこともあるが、きっかけがあれば自分で思い出すこともある",
        "3": "きっかけがあっても、ほとんど思い出せない",
        "4": "忘れたこと自体を認識していない",
    },
    "cognition_execution": {
        "0": "自由に操作できる",
        "1": "チャンネルの順送りなど普段している操作はできる",
        "2": "操作間違いが多いが、操作方法を教えてもらえれば使える",
        "3": "リモコンを認識しているが、リモコンの使い方が全く分からない",
        "4": "リモコンが何をするものかわからない",
    },
}


def _cognition_print_text(values: Mapping[str, Any], key: str) -> str:
    return COGNITION_PRINT_TEXT[key].get(str(values.get(key, "")), "")


def _family_details(values: dict[str, Any], prefix: str) -> str:
    parts = []
    relationship = values.get(f"{prefix}_続柄")
    age = values.get(f"{prefix}_年齢")
    living_together = values.get(f"{prefix}_同居")
    if relationship:
        parts.append(str(relationship))
    if age not in (None, ""):
        parts.append(f"{age}才")
    residence = ""
    if living_together not in (None, ""):
        residence = "（同居）" if living_together else "（別居）"
    return "・".join(parts) + residence


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").splitlines())


def _discussion_status(values: Mapping[str, Any]) -> str:
    status = values.get("terminal_talk")
    if status == "実施":
        date = format_print_date(values.get("ターミナルケア_意向の話し合い_実施日"))
        return f"本人・家族等との話し合いを実施している（最終実施日：{date}）"
    reasons = values.get("talk_reason") or ()
    detail = "、".join(
        label for option, label in (
            ("本人希望なし", "本人からの話し合いの希望がない"),
            ("本人以外の理由", "本人以外の理由"),
        ) if option in reasons
    )
    if detail:
        return f"話し合いを実施していない（{detail}）"
    return "話し合いを実施していない" if status == "未実施" else ""


def _terminal_intention(values: Mapping[str, Any]) -> str:
    if values.get("terminal_appendix") == "別紙参照":
        document = _one_line(values.get("ターミナルケア_意向_別紙参照_書類名"))
        return f"別紙参照（{document}）"
    return "下記をご参照ください"


def _terminal_attendees(values: Mapping[str, Any]) -> str:
    selected = values.get("terminal_attendees") or ()
    attendees = []
    if "本人" in selected:
        attendees.append("本人")
    if "医療ケアチーム" in selected:
        attendees.append("医療・ケアチーム")
    if "家族" in selected:
        family = "家族"
        for number in (1, 2):
            prefix = f"ターミナルケア_意向の話し合い_参加者_家族_{number}"
            name = _one_line(values.get(f"{prefix}_氏名"))
            relationship = _one_line(values.get(f"{prefix}_続柄"))
            if number == 1 or name or relationship:
                family += f"（氏名：{name}　続柄：{relationship}）"
        attendees.append(family)
    other = _one_line(values.get("ターミナルケア_意向の話し合い_参加者_その他参加者"))
    # 入力画面では、その他の参加者は選択肢ではなく自由記入欄で指定する。
    if other or "その他" in selected:
        attendees.append(f"その他（{other}）")
    return "　".join(attendees)


def _admission_history(values: Mapping[str, Any]) -> str:
    status = values.get("past_admissions") or ""
    if status != "あり":
        return status
    frequency = values.get("admission_frequency")
    reason = _one_line(values.get("過去半年間の入院_理由"))
    period = " ～ ".join(
        date for date in (
            format_print_date(values.get("過去半年間の入院_期間開始")),
            format_print_date(values.get("過去半年間の入院_期間終了")),
        ) if date
    )
    detail = "　".join(part for part in (
        frequency, f"理由：{reason}" if reason else "", f"期間：{period}" if period else "",
    ) if part)
    return f"あり（{detail}）" if detail else status


def _has_writer(values: dict[str, Any]) -> bool:
    return bool(values.get("writer_floor") or values.get("writer"))


def _print_extras(values: dict[str, Any]) -> dict[str, str]:
    extras = {
        "written_on__print": format_print_date(values.get("written_on")),
        "退所日__print": format_print_date(values.get("退所日")),
        "情報提供日__print": format_print_date(values.get("情報提供日")),
        "要介護認定申請日__print": format_print_date(values.get("要介護認定申請日")),
        "care_level_from__print": format_print_date(values.get("care_level_from")),
        "care_level_until__print": format_print_date(values.get("care_level_until")),
        "care-period__print": " ～ ".join(
            date for date in (
                format_print_date(values.get("care_level_from")),
                format_print_date(values.get("care_level_until")),
            ) if date
        ),
        "terminal_talk__print": _discussion_status(values),
        "terminal_intention__print": _terminal_intention(values),
        "terminal_attendees__print": _terminal_attendees(values),
        "past_admissions__print": _admission_history(values),
        "cognition_supervision__print": _cognition_print_text(values, "cognition_supervision"),
        "cognition_orientation__print": _cognition_print_text(values, "cognition_orientation"),
        "cognition_memory__print": _cognition_print_text(values, "cognition_memory"),
        "cognition_execution__print": _cognition_print_text(values, "cognition_execution"),
        "主介護者_details__print": _family_details(values, "主介護者"),
        "意思決定支援者_details__print": _family_details(values, "意思決定支援者"),
        "writer__print": "　".join(
            value for value in (
                str(values.get("writer_floor") or ""),
                str(values.get("writer") or ""),
            ) if value
        ),
        "consent_sentence__print": (
            "利用者(患者)／家族の同意に基づき、"
            f"{format_print_date(values.get('情報提供日'))}時点の"
            if values.get("情報提供日") else "利用者(患者)／家族の同意に基づき、"
        ) + (
            "施設生活における利用者情報（身体・生活機能など）を送付します。是非ご活用下さい。"
        ),
    }
    return extras


PRINT_STRUCTURE = (
    PrintNode("document", identifier="discharge-info-content", children=(
        PrintNode("header", identifier="document-heading", children=(
            _row("document-title-and-dates",
                 _cell("document-form-reference", text="別紙様式13準拠"),
                 PrintNode("heading", text="退所時情報提供書", identifier="document-title"),
                 PrintNode("group", identifier="document-dates", children=(
                     _cell("document-date-written", "記入日", "written_on__print", label_suffix="："),
                     _cell("document-date-discharge", "退所日", "退所日__print", label_suffix="："),
                     _cell("document-date-provided", "情報提供日", "情報提供日__print", label_suffix="："),
                 )),
            ),
            _row("document-addresses",
                 PrintNode("group", identifier="document-recipient", children=(
                     _cell("document-recipient-facility", "医療機関名", "情報提供先_医療機関名", label_suffix="："),
                     _cell("document-recipient-contact", "ご担当者名", "情報提供先_ご担当者名", label_suffix="：", value_suffix=" 様"),
                 )),
                 _cell("document-direction", text="⬅"),
                 PrintNode("group", identifier="document-sender", children=(
                     _cell("document-sender-facility", "施設名", "facility.name", label_suffix="："),
                     _cell("document-sender-contact", "担当者名", "担当者名", label_suffix="："),
                     _cell("document-sender-telephone", "TEL", "facility.tel", label_suffix="："),
                     _cell("document-sender-fax", "FAX", "facility.fax", label_suffix="："),
                 )),
            ),
            _row("document-consent",
                 _cell("document-consent-sentence", value_key="consent_sentence__print"),
            ),
        )),
        _section(1, "利用者(患者)基本情報について",
            _row("section-1-resident-and-birth",
                 PrintNode("cell", label="氏名", identifier="section-1-resident-name", children=(
                     PrintNode("value", value_key="basic.kana", identifier="section-1-resident-kana", value_prefix="（ﾌﾘｶﾞﾅ）"),
                     PrintNode("value", value_key="basic.ptid", identifier="section-1-resident-id", value_prefix="ID:"),
                     PrintNode("value", value_key="basic.name", identifier="section-1-resident-name-value"),
                 )),
                 _cell("section-1-birth-date", "生年月日", "basic.birth_date", value_prefix="西暦 "),
            ),
            _row("section-1-care-status",
                 _cell("section-1-care-level-heading", text="退所時の要介護度"),
                 _cell("section-1-care-level", "要介護状態区分", "basic.care_level"),
                 _cell("section-1-care-application-date", "申請日", "要介護認定申請日__print"),
                 _cell("section-1-care-validity", "有効期間", "care-period__print"),
            ),
            _row("section-1-independence-and-copay",
                 _cell("section-1-senior-independence", "障害高齢者の\n日常生活自立度", "netakiri"),
                 _cell("section-1-dementia-independence", "認知症高齢者の\n日常生活自立度", "ninchi"),
                 _choice_cell("section-1-copay", "介護保険の\n自己負担割合", "copay",
                              labels={"１割": "1割", "２割": "2割", "３割": "3割"}),
                 _choice_cell("section-1-disability-handbook", "障害手帳の有無", "disability_pension"),
            ),
            _row("section-1-pensions",
                 _choice_cell(
                     "section-1-pension-types", "年金などの種類", "pensions",
                     details={"その他": PrintChoiceDetail("年金などの種類_その他詳細", "（", "）", " ")},
                 ),
            ),
        ),
        _section(2, "家族連絡先について",
            _row("section-2-primary-caregiver",
                 _cell("section-2-primary-name", "主介護者氏名", "主介護者_氏名"),
                 _cell("section-2-primary-relationship", "続柄", "主介護者_details__print", label_suffix="："),
                 _cell("section-2-primary-phone", "電話番号", "主介護者_電話番号"),
            ),
            _row("section-2-decision-supporter",
                 _cell("section-2-supporter-name", "意思決定支援者", "意思決定支援者_氏名",
                       label_suffix="（代諾者）"),
                 _cell("section-2-supporter-relationship", "続柄", "意思決定支援者_details__print", label_suffix="："),
                 _cell("section-2-supporter-phone", "電話番号", "意思決定支援者_電話番号"),
            ),
        ),
        _section(3, "意思疎通について",
            _row("section-3-communication-equipment",
                 _choice_cell("section-3-vision", "視力", "vision"),
                 _choice_cell("section-3-hearing", "聴力", "hearing"),
                 _choice_cell("section-3-glasses", "眼鏡", "glasses"),
                 _choice_cell("section-3-hearing-aid", "補聴器", "hearing_aid"),
            ),
            _row("section-3-communication",
                 _choice_cell("section-3-communication-method", "意思疎通", "communication",
                              labels={"支障なし": "会話に支障がない"}),
            ),
        ),
        _section(4, "口腔・栄養について",
            _row("section-4-intake-and-allergy",
                 _choice_cell("section-4-intake-method", "摂食方法", "intake_method"),
                 _choice_cell("section-4-swallowing", "摂食嚥下機能障害", "swallowing"),
                 _choice_cell(
                     "section-4-food-allergy", "食物アレルギー", "food_allergy_none",
                     details={"あり": PrintChoiceDetail("食物アレルギー", "：")},
                 ),
            ),
            _row("section-4-food-texture",
                 _cell("section-4-food-texture-heading", text="食形態"),
                 _choice_cell(
                     "section-4-main-food", "（主食）", "main_food",
                     details={"その他": PrintChoiceDetail("主食形態_その他詳細", "（", "）", " ")},
                 ),
                 _choice_cell(
                     "section-4-side-food", "（副食）", "side_food",
                     details={"その他": PrintChoiceDetail("副食形態_その他詳細", "（", "）", " ")},
                 ),
                 _choice_cell(
                     "section-4-water-thickening", "（水分とろみ）", "water_thickening",
                     details={
                         value: PrintChoiceDetail("water_thickening", "（", "）")
                         for value in ("薄い", "中間", "濃い")
                     },
                     labels={value: "あり" for value in ("薄い", "中間", "濃い")},
                 ),
            ),
            _row("section-4-dental-care",
                 _choice_cell("section-4-dentures", "義歯使用", "dentures"),
                 _choice_cell("section-4-dental-dirt", "歯の汚れ", "dental_dirt"),
                 _choice_cell(
                     "section-4-gum-swelling", "歯肉の腫れ、出血", "gum_swelling",
                     details={"あり": PrintChoiceDetail("歯肉の腫れ出血_詳細", "（", "）", " ")},
                 ),
            ),
            _row("section-4-chewing-and-notes",
                 _choice_cell("section-4-chewing", "左右両方の奥歯で\nしっかりかみしめられる", "chewing"),
                 _cell("section-4-oral-notes", "特記事項", "口腔栄養特記事項"),
            ),
        ),
        _section(5, "お薬について",
            _row("section-5-medications",
                 _choice_cell("section-5-medication", "内服薬", "medication"),
                 _choice_cell(
                     "section-5-home-guidance", "居宅療養管理指導", "home_medical_guidance",
                     details={"あり": PrintChoiceDetail("居宅療養管理指導_職種", "（", "）", " ")},
                 ),
                 _choice_cell(
                     "section-5-drug-allergy", "薬剤アレルギー", "drug_allergy",
                     details={"あり": PrintChoiceDetail("薬剤アレルギー_詳細", "（", "）", " ")},
                 ),
            ),
            _row("section-5-drug-management",
                 _choice_cell(
                     "section-5-management", "薬剤管理", "drug_management",
                     details={"自己管理": PrintChoiceDetail("薬剤アレルギー_自己管理方法", "（", "）", " ")},
                     labels={"自己管理": "自己管理あり"},
                 ),
            ),
            _row("section-5-medication-assistance",
                 _choice_cell(
                     "section-5-assistance", "服薬介助", "medication_assistance",
                     details={"一部介助": PrintChoiceDetail("服薬介助_方法", "（", "）", " ")},
                 ),
            ),
            _row("section-5-medication-notes",
                 _cell("section-5-notes", "特記事項", "お薬について特記事項"),
            ),
            note="※必要に応じて、「お薬手帳（コピー）」を添付",
        ),
        _section(6, "人生の最終段階における医療・ケアに関する情報",
            _row("section-6-discussion-date",
                 _cell("section-6-discussion-status", "意向の話し合い", "terminal_talk__print"),
            ),
            _row("section-6-discussion-guidance",
                 _cell("section-6-discussion-guidance-note", text="※本人・家族等との話し合いを実施している場合のみ記載"),
            ),
            _row("section-6-intention",
                 _cell("section-6-intention-label", "本人・家族の意向", "terminal_intention__print"),
            ),
            _row("section-6-attendees",
                 _cell("section-6-attendees-selection", "話し合いへの参加者", "terminal_attendees__print"),
            ),
            _row("section-6-discussion-content",
                 _cell("section-6-discussion-content-value", "医療・ケアに関して本人または\n本人・家族等と医療・ケアチームで\n話し合った内容", "ターミナルケア_意向の話し合い_内容"),
            ),
            _row("section-6-other-shared-content",
                 _cell("section-6-other-content-value", "その他", "ターミナルケア_意向の話し合い_他共有したい内容",
                       value_prefix="上記の他、人生の最終段階における医療・ケアに関する情報で医療機関と共有したい内容"),
            ),
        ),
        _section(7, "退所前の身体・生活機能の状況／療養生活上の課題について",
            _row("section-7-paralysis",
                 _choice_cell(
                     "section-7-paralysis-value", "麻痺の状況", "paralysis",
                 ),
            ),
            _row("section-7-bedsore",
                 _choice_cell(
                     "section-7-bedsore-presence", "褥瘡等の有無", "bedsore",
                     details={"あり": PrintChoiceDetail("褥瘡等の部位深度大きさ等", "（", "）", " ")},
                 ),
            ),
            _row("section-7-bedsore-response",
                 _choice_cell(
                     "section-7-bedsore-care", "褥瘡等への対応", "bedsore_response",
                     labels={"エアマット": "エアーマット"},
                     details={
                         "体位変換": PrintChoiceDetail(
                             "褥瘡等への対応_体位変換_間隔", "（", "時間毎）", " ",
                         ),
                         "その他": PrintChoiceDetail(
                             "褥瘡等への対応_その他詳細", "（", "）", " ",
                         ),
                     },
                 ),
            ),
            _row("section-7-transfer-and-mobility",
                 _choice_cell("section-7-transfer", "移乗", "transfer"),
                 _choice_cell("section-7-mobility", "移動", "mobility"),
                 _choice_cell(
                     "section-7-outdoor-aids", "移動（屋外）", "outdoor_aids",
                     details={"その他": PrintChoiceDetail("移動_屋外_その他詳細", "（", "）", " ")},
                 ),
                 _choice_cell(
                     "section-7-indoor-aids", "移動（屋内）", "indoor_aids",
                     details={"その他": PrintChoiceDetail("移動_屋内_その他詳細", "（", "）", " ")},
                 ),
            ),
            _row("section-7-meal-and-toileting",
                 _choice_cell("section-7-meal-assistance", "食事", "meal_assistance"),
                 _choice_cell("section-7-toileting", "排泄", "toileting"),
            ),
            _row("section-7-adl-documents",
                 _choice_cell(
                     "section-7-adl-document-options", "退所前のADL/IADL", "adl_documents",
                     details={"その他": PrintChoiceDetail("adl_other_document", "（", "）")},
                     intro_text="同封の書類をご確認ください。　",
                 ),
            ),
            _row("section-7-adl-changes",
                 _cell("section-7-adl-change", "ADL・IADLに関する\n直近2週間以内の変化", "ADL２週間以内の変化"),
            ),
            PrintNode("group", label="認知機能の\n状況", identifier="section-7-cognition", children=(
                _row("section-7-cognition-supervision-row",
                     _cell("section-7-cognition-supervision", "みまもりの必要性", "cognition_supervision__print"),
                ),
                _row("section-7-cognition-orientation-row",
                     _cell("section-7-cognition-orientation", "見当識（日付や場所の認識）", "cognition_orientation__print"),
                ),
                _row("section-7-cognition-memory-row",
                     _cell("section-7-cognition-memory", "近似記憶（物を置いた場所を…）", "cognition_memory__print"),
                ),
                _row("section-7-cognition-execution-row",
                     _cell("section-7-cognition-execution", "遂行能力（TVリモコン）", "cognition_execution__print"),
                ),
            )),
            _row("section-7-past-admissions",
                 _cell("section-7-admission-history", "過去半年間における入院", "past_admissions__print"),
            ),
        ),
        _section(8, "退所前の生活における介護/医療の状況、本人の関心等",
            _row("section-8-reference-documents",
                 _cell("section-8-care-and-interest-label", "介護/医療の状況・\n本人の関心等"),
                 PrintNode("group", identifier="section-8-content", children=(
                     _choice_cell(
                         "section-8-reference-document-options", "", "reference_documents",
                         labels={"施設サービス計画（1）～（3）": "施設サービス計画（１）～（３）"},
                         details={"その他": PrintChoiceDetail("reference_other_document", "（", "）")},
                         intro_text="同封の書類をご確認ください。\n",
                     ),
                     _cell("section-8-person-interest-value", "特記事項", "特記事項や本人の関心", label_suffix="："),
                 )),
            ),
        ),
        _section(9, "かかりつけ医について",
            _row("section-9-medical-providers",
                 _cell("section-9-hospital-1", "かかりつけ医療機関１", "かかりつけ病院1"),
                 _cell("section-9-doctor-1", "医師名", "かかりつけ病院1_医師名"),
                 _cell("section-9-hospital-2", "かかりつけ医療機関２", "かかりつけ病院2"),
                 _cell("section-9-doctor-2", "医師名", "かかりつけ病院2_医師名"),
            ),
            _row("section-9-dentist-and-pharmacy",
                 _cell("section-9-dental-clinic", "かかりつけ歯科医療機関", "かかりつけ歯科"),
                 _cell("section-9-dentist", "医師名", "かかりつけ歯科_医師名"),
                 _cell("section-9-pharmacy", "かかりつけ薬局", "かかりつけ薬局"),
            ),
        ),
        _section(10, "カンファレンス等について（ケアマネジャー、支援相談員等からの希望）",
            _row("section-10-conference",
                 _choice_cell(
                     "section-10-conference-choice", "「退院前カンファレンス」\nへの参加", "conference",
                 ),
                 _cell("section-10-conference-request", "具体的な要望", "退院前カンファレンス_具体的な要望"),
            ),
            note="※医療機関への入院時のみ記入",
        ),
    )),
)


SOURCE_KEYS = {
    "netakiri": ImportKey.NETAKIRI,
    "ninchi": ImportKey.NINCHI,
    "退所日": ImportKey.DISCHARGE_DATE,
    "要介護認定申請日": importer.DischargeImportKey.CARE_APPLICATION_DATE,
    "care_level_from": importer.DischargeImportKey.CARE_LEVEL_FROM,
    "care_level_until": importer.DischargeImportKey.CARE_LEVEL_UNTIL,
    "water_thickening": ImportKey.DISCHARGE_THICKEN,
    "communication": ImportKey.DISCHARGE_COMMUNICATION,
    "cognition_orientation": ImportKey.DISCHARGE_COGNITION_ORIENTATION,
    "cognition_memory": ImportKey.DISCHARGE_COGNITION_MEMORY,
    "cognition_execution": ImportKey.DISCHARGE_COGNITION_EXECUTION,
    "past_admissions": importer.DischargeImportKey.HOSPITALIZED,
    "admission_frequency": importer.DischargeImportKey.HOSPITAL_FREQUENCY,
    "過去半年間の入院_期間開始": importer.DischargeImportKey.HOSPITAL_FROM,
    "過去半年間の入院_期間終了": importer.DischargeImportKey.HOSPITAL_UNTIL,
    "主介護者_氏名": importer.DischargeImportKey.FAMILY_NAME,
    "主介護者_続柄": importer.DischargeImportKey.FAMILY_RELATIONSHIP,
    "主介護者_年齢": importer.DischargeImportKey.FAMILY_AGE,
    "主介護者_同居": importer.DischargeImportKey.FAMILY_LIVING_TOGETHER,
    "主介護者_電話番号": importer.DischargeImportKey.FAMILY_PHONE,
}

FORM = FormDefinition(
    schema=SCHEMA,
    slug="discharge_info",
    input_sections=INPUT_LAYOUT,
    print_sections=(),
    print_structure=PRINT_STRUCTURE,
    print_document_identifier="discharge-info",
    print_complete_structure=True,
    hooks=FormHooks(print_extras=_print_extras),
    source_keys=SOURCE_KEYS,
    show_keyperson=True,
    show_writer=True,
    access_migration=ACCESS_MIGRATION,
    input_scripts=("js/discharge-info.js",),
    fetch_import_event_date=importer.fetch_discharge_info_event_date,
    fetch_import_at_date=importer.fetch_discharge_info_import,
)
