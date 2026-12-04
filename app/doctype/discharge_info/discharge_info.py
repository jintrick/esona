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


def _cell(identifier: str, label: str = "", value_key: str = "", text: str = "") -> PrintNode:
    return PrintNode(
        "cell", label=label, value_key=value_key, text=text, identifier=identifier,
    )


def _row(identifier: str, *cells: PrintNode) -> PrintNode:
    return PrintNode("row", children=tuple(cells), identifier=identifier)


def _section(number: int, title: str, *rows: PrintNode) -> PrintNode:
    return PrintNode(
        "section", label=f"{number}．{title}", children=tuple(rows),
        identifier=f"section-{number}",
    )


def _choice_node(
    value_key: str,
    options: tuple[Any, ...],
    *,
    details: Mapping[str, PrintChoiceDetail] | None = None,
    labels: Mapping[str, str] | None = None,
    choice_display: Literal["all", "selected"] = "all",
) -> PrintNode:
    details = details or {}
    labels = labels or {}
    return PrintNode(
        "choices",
        value_key=value_key,
        choice_display=choice_display,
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
    children = ([PrintNode("value", text=intro_text)] if intro_text else [])
    children.append(_choice_node(
        key, options, details=details, labels=labels, choice_display=choice_display,
    ))
    return PrintNode(
        "cell", label=label, children=tuple(children), identifier=identifier,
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
        "1": "たまに（週1回程度忘れることがあるが、考えることで思い出せる",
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
        parts.append(f"続柄：{relationship}")
    if age not in (None, ""):
        parts.append(f"{age}歳")
    if living_together is not None:
        parts.append("同居" if living_together else "別居")
    return "　".join(parts)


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
        "terminal_talk_date__print": format_print_date(
            values.get("ターミナルケア_意向の話し合い_実施日")
        ),
        "入院期間__print": " ～ ".join(
            date for date in (
                format_print_date(values.get("過去半年間の入院_期間開始")),
                format_print_date(values.get("過去半年間の入院_期間終了")),
            ) if date
        ),
        "cognition_supervision__print": _cognition_print_text(values, "cognition_supervision"),
        "cognition_orientation__print": _cognition_print_text(values, "cognition_orientation"),
        "cognition_memory__print": _cognition_print_text(values, "cognition_memory"),
        "cognition_execution__print": _cognition_print_text(values, "cognition_execution"),
        "主介護者_details__print": _family_details(values, "主介護者"),
        "意思決定支援者_details__print": _family_details(values, "意思決定支援者"),
        "terminal_family_1__print": "　".join(
            part for part in (
                str(values.get("ターミナルケア_意向の話し合い_参加者_家族_1_氏名") or ""),
                str(values.get("ターミナルケア_意向の話し合い_参加者_家族_1_続柄") or ""),
            ) if part
        ),
        "terminal_family_2__print": "　".join(
            part for part in (
                str(values.get("ターミナルケア_意向の話し合い_参加者_家族_2_氏名") or ""),
                str(values.get("ターミナルケア_意向の話し合い_参加者_家族_2_続柄") or ""),
            ) if part
        ),
        "writer__print": "　".join(
            value for value in (
                str(values.get("writer_floor") or ""),
                str(values.get("writer") or ""),
            ) if value
        ),
        "consent_sentence__print": (
            "利用者（患者）／家族の同意に基づき、"
            f"{format_print_date(values.get('情報提供日'))}時点の"
            if values.get("情報提供日") else "利用者（患者）／家族の同意に基づき、"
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
                     _cell("document-date-written", "記入日", "written_on__print"),
                     _cell("document-date-discharge", "退所日", "退所日__print"),
                     _cell("document-date-provided", "情報提供日", "情報提供日__print"),
                 )),
            ),
            _row("document-addresses",
                 PrintNode("group", identifier="document-recipient", children=(
                     _cell("document-recipient-facility", "医療機関名", "情報提供先_医療機関名"),
                     _cell("document-recipient-contact", "ご担当者名", "情報提供先_ご担当者名"),
                 )),
                 _cell("document-direction", text="⬅"),
                 PrintNode("group", identifier="document-sender", children=(
                     _cell("document-sender-facility", "施設名", "facility.name"),
                     _cell("document-sender-contact", "担当者名", "担当者名"),
                     _cell("document-sender-telephone", "TEL", "facility.tel"),
                     _cell("document-sender-fax", "FAX", "facility.fax"),
                     PrintNode(
                         "cell", label="記載者", value_key="writer__print",
                         identifier="document-sender-writer", when=_has_writer,
                     ),
                 )),
            ),
            _row("document-consent",
                 _cell("document-consent-sentence", value_key="consent_sentence__print"),
            ),
        )),
        _section(1, "利用者（患者）基本情報について",
            _row("section-1-resident-and-birth",
                 PrintNode("cell", label="氏名", identifier="section-1-resident-name", children=(
                     PrintNode("value", value_key="basic.kana", identifier="section-1-resident-kana"),
                     PrintNode("value", value_key="basic.ptid", identifier="section-1-resident-id"),
                     PrintNode("value", value_key="basic.name", identifier="section-1-resident-name-value"),
                 )),
                 _cell("section-1-birth-date", "生年月日", "basic.birth_date"),
            ),
            _row("section-1-care-status",
                 _cell("section-1-care-level", "退所時の要介護度", "basic.care_level"),
                 _choice_cell("section-1-care-application", "要介護度区分", "care_application"),
                 _cell("section-1-care-application-date", "申請日", "要介護認定申請日__print"),
                 _cell("section-1-care-validity", "有効期間", "care-period__print"),
            ),
            _row("section-1-independence-and-copay",
                 _cell("section-1-senior-independence", "障害高齢者の日常生活自立度"),
                 _cell("section-1-dementia-independence", "認知症高齢者の日常生活自立度"),
                 _choice_cell("section-1-copay", "介護保険の自己負担割合", "copay"),
                 _choice_cell("section-1-disability-handbook", "障害手帳の有無", "disability_pension"),
            ),
            _row("section-1-pensions",
                 _choice_cell(
                     "section-1-pension-types", "年金などの種類", "pensions",
                     details={"その他": PrintChoiceDetail("年金などの種類_その他詳細", "（", "）", " ")},
                     choice_display="all",
                 ),
            ),
        ),
        _section(2, "家族連絡先について",
            _row("section-2-primary-caregiver",
                 _cell("section-2-primary-name", "主介護者氏名", "主介護者_氏名"),
                 _cell("section-2-primary-relationship", value_key="主介護者_details__print"),
                 _cell("section-2-primary-phone", "電話番号", "主介護者_電話番号"),
            ),
            _row("section-2-decision-supporter",
                 _cell("section-2-supporter-name", "意思決定支援者（代弁者）", "意思決定支援者_氏名"),
                 _cell("section-2-supporter-relationship", value_key="意思決定支援者_details__print"),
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
                 _choice_cell("section-3-communication-method", "意思疎通", "communication"),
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
                 _choice_cell(
                     "section-4-main-food", "主食形態", "main_food",
                     details={"その他": PrintChoiceDetail("主食形態_その他詳細", "（", "）", " ")},
                 ),
                 _choice_cell(
                     "section-4-side-food", "副食形態", "side_food",
                     details={"その他": PrintChoiceDetail("副食形態_その他詳細", "（", "）", " ")},
                 ),
                 _choice_cell(
                     "section-4-water-thickening", "水分とろみ", "water_thickening",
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
                 _choice_cell("section-4-chewing", "左右両方の奥歯でしっかりかみしめられる", "chewing"),
                 _cell("section-4-oral-notes", "特記事項", "口腔栄養特記事項"),
            ),
        ),
        _section(5, "お薬について",
            _row("section-5-medication-copy-note",
                 _cell("section-5-medication-copy-note-value", text="※必要に応じて、「お薬手帳（コピー）」を添付"),
            ),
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
                     details={"自立": PrintChoiceDetail("服薬介助_方法", "（", "）", " ")},
                 ),
            ),
            _row("section-5-medication-notes",
                 _cell("section-5-notes", "特記事項", "お薬について特記事項"),
            ),
        ),
        _section(6, "人生の最終段階における医療・ケアに関する情報",
            _row("section-6-discussion-date",
                 _choice_cell("section-6-discussion-status", "意向の話し合い", "terminal_talk"),
                 _cell("section-6-discussion-date-value", "最終実施日", "terminal_talk_date__print"),
            ),
            _row("section-6-discussion-guidance",
                 _cell("section-6-discussion-guidance-note", text="※本人・家族等との話し合いを実施している場合のみ記載"),
            ),
            _row("section-6-intention",
                 _choice_cell("section-6-intention-label", "本人・家族の意向", "terminal_appendix"),
                 _cell("section-6-intention-document", "別紙", "ターミナルケア_意向_別紙参照_書類名"),
                 _choice_cell("section-6-reasons", "話し合い未実施理由", "talk_reason"),
            ),
            _row("section-6-attendees",
                 _choice_cell(
                     "section-6-attendees-selection", "話し合いへの参加者", "terminal_attendees",
                     choice_display="all",
                 ),
                 _cell("section-6-family-1", "家族（氏名・続柄）", "terminal_family_1__print"),
                 _cell("section-6-family-2", "家族（氏名・続柄）", "terminal_family_2__print"),
                 _cell("section-6-other-attendees", "その他", "ターミナルケア_意向の話し合い_参加者_その他参加者"),
            ),
            _row("section-6-discussion-content",
                 _cell("section-6-discussion-content-value", "医療・ケアについて話し合った内容", "ターミナルケア_意向の話し合い_内容"),
            ),
            _row("section-6-other-shared-content",
                 _cell("section-6-other-content-value", "その他、医療機関と共有したい内容", "ターミナルケア_意向の話し合い_他共有したい内容"),
            ),
        ),
        _section(7, "退所前の身体・生活機能の状況／療養生活上の課題について",
            _row("section-7-paralysis",
                 _choice_cell(
                     "section-7-paralysis-value", "麻痺の状況", "paralysis",
                     choice_display="all",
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
                     details={
                         "体位変換": PrintChoiceDetail(
                             "褥瘡等への対応_体位変換_間隔", "（", "時間毎）", " ",
                         ),
                         "その他": PrintChoiceDetail(
                             "褥瘡等への対応_その他詳細", "（", "）", " ",
                         ),
                     },
                     choice_display="all",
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
                     "section-7-adl-document-options", "", "",
                     options=("アセスメントシート", "その他"),
                     choice_display="all",
                     intro_text="同封の書類をご確認ください。　",
                 ),
            ),
            _row("section-7-adl-changes",
                 _cell("section-7-adl-change", "ADL・IADLに関する直近2週間以内の変化", "ADL２週間以内の変化"),
            ),
            PrintNode("group", label="認知機能の状況", identifier="section-7-cognition", children=(
                _row("section-7-cognition-supervision-row",
                     _cell("section-7-cognition-supervision", "見守りの必要性", "cognition_supervision__print"),
                ),
                _row("section-7-cognition-orientation-row",
                     _cell("section-7-cognition-orientation", "見当識", "cognition_orientation__print"),
                ),
                _row("section-7-cognition-memory-row",
                     _cell("section-7-cognition-memory", "近時記憶", "cognition_memory__print"),
                ),
                _row("section-7-cognition-execution-row",
                     _cell("section-7-cognition-execution", "遂行能力", "cognition_execution__print"),
                ),
            )),
            _row("section-7-past-admissions",
                 _choice_cell("section-7-admission-history", "過去半年間における入院", "past_admissions"),
                 _choice_cell("section-7-admission-frequency", "入院頻度", "admission_frequency"),
                 _cell("section-7-admission-reason", "入院理由", "過去半年間の入院_理由"),
                 _cell("section-7-admission-period", "入院期間", "入院期間__print"),
            ),
        ),
        _section(8, "退所前の生活における介護／医療の状況、本人の関心等",
            _row("section-8-reference-documents",
                 _cell("section-8-care-and-interest-label", "介護／医療の状況・本人の関心等"),
                 _choice_cell(
                     "section-8-reference-document-options", "", "",
                     options=("施設サービス計画（1）～（3）", "アセスメントシート", "その他"),
                     choice_display="all",
                     intro_text="同封の書類をご確認ください。　",
                 ),
            ),
            _row("section-8-person-interest",
                 _cell("section-8-person-interest-value", "特記事項", "特記事項や本人の関心"),
            ),
        ),
        _section(9, "かかりつけ医について",
            _row("section-9-medical-providers",
                 _cell("section-9-hospital-1", "かかりつけ医療機関1", "かかりつけ病院1"),
                 _cell("section-9-doctor-1", "医師名", "かかりつけ病院1_医師名"),
                 _cell("section-9-hospital-2", "かかりつけ医療機関2", "かかりつけ病院2"),
                 _cell("section-9-doctor-2", "医師名", "かかりつけ病院2_医師名"),
            ),
            _row("section-9-dentist-and-pharmacy",
                 _cell("section-9-dental-clinic", "かかりつけ歯科医療機関", "かかりつけ歯科"),
                 _cell("section-9-dentist", "歯科医師名", "かかりつけ歯科_医師名"),
                 _cell("section-9-pharmacy", "かかりつけ薬局", "かかりつけ薬局"),
            ),
        ),
        _section(10, "カンファレンス等について（ケアマネジャー、支援相談員等からの希望）",
            _row("section-10-hospitalization-note",
                 _cell("section-10-hospitalization-note-value", text="※医療機関への入院時のみ記入"),
            ),
            _row("section-10-conference",
                 _choice_cell(
                     "section-10-conference-choice", "退院前カンファレンスへの参加", "conference",
                     choice_display="all",
                 ),
                 _cell("section-10-conference-request", "具体的な要望", "退院前カンファレンス_具体的な要望"),
            ),
        ),
    )),
)


SOURCE_KEYS = {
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
