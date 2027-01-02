"""Convert i-MEDIC query results into values owned by the application."""
from __future__ import annotations

import datetime as dt
import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, NamedTuple

from app import calendars, db

logger = logging.getLogger(__name__)

KAIJO_3LEVEL = {2: "自立", 1: "一部介助", 0: "全介助"}
KAIJO_4LEVEL = {3: "自立", 2: "見守り", 1: "一部介助", 0: "全介助"}
TOROMI = {0: "なし", 1: "弱(0.5%)", 2: "中(1.0%)", 3: "強(3.0%)"}
MEAL_FORM = {
    "50": "常食", "40": "嚥下調整食4", "30": "嚥下調整食3", "22": "嚥下調整食2-2",
    "21": "嚥下調整食2-1", "10": "嚥下調整食1j", "02": "嚥下訓練食品0t", "01": "嚥下訓練食品0j",
}
DISCHARGE_THICKEN = {0: "なし", 1: "薄い", 2: "中間", 3: "濃い"}
DISCHARGE_COGNITION = {5: "0", 4: "1", 3: "2", 2: "3", 1: "4"}
DISCHARGE_COMMUNICATION = {
    5: "支障なし", 4: "普通に会話はできる", 3: "欲求を伝えることはできる",
    2: "発語はある", 1: "無言である",
}
DIAPER = {0: "なし", 1: "夜間のみ", 2: "日中のみ", 3: "終日"}
BEDSORE_OTHER_PARTS = (
    ("bedsore_ischium", "坐骨部"), ("bedsore_coccyx", "尾骨部"),
    ("bedsore_iliac", "腸骨部"), ("bedsore_trochanter", "大転子部"),
)
NETAKIRI_CHOICES = frozenset(("自立", "J1", "J2", "A1", "A2", "B1", "B2", "C1", "C2"))
NINCHI_CHOICES = frozenset(("なし", "Ⅰ", "Ⅱa", "Ⅱb", "Ⅲa", "Ⅲb", "Ⅳ", "M"))

class ImportKey:
    """Imported item names are declared here and referenced by symbol elsewhere."""

    ADMISSION_DATE = "admission_date"
    DISCHARGE_DATE = "discharge_date"
    NETAKIRI = "netakiri"
    NINCHI = "ninchi"
    HDSR = "hdsr"
    HDSR_DATE = "hdsr_date"
    HEIGHT = "height"
    WEIGHT = "weight"
    VITAL_DATE = "vital_date"
    VITAL_TIME = "vital_time"
    VITAL_BT = "vital_bt"
    VITAL_BP_SYSTOLIC = "vital_bp_systolic"
    VITAL_BP_DIASTOLIC = "vital_bp_diastolic"
    VITAL_P = "vital_p"
    VITAL_SPO2 = "vital_spo2"
    JOKUSO_PART = "jokuso_part"
    JOKUSO_OTHER = "jokuso_other"
    ADL_MEAL = "adl_meal"
    ADL_BATHE = "adl_bathe"
    ADL_DRESSING = "adl_dressing"
    ADL_TURNING_OVER = "adl_turning_over"
    ADL_SITTING = "adl_sitting"
    ADL_RISING = "adl_rising"
    ADL_STANDING = "adl_standing"
    HAI_DAY_WEAR = "hai_day_wear"
    HAI_NIGHT_WEAR = "hai_night_wear"
    HAI_DAY_HOW = "hai_day_how"
    HAI_NIGHT_HOW = "hai_night_how"
    BALLOON = "balloon"
    NYUYOKU_LAST = "nyuyoku_last"
    HAIBEN_LAST = "haiben_last"
    HAIBEN_FORM = "haiben_form"
    MAHI = "mahi"
    MAHI_NOTE = "mahi_note"
    KOSHUKU = "koshuku"
    KOSHUKU_NOTE = "koshuku_note"
    GENGO = "gengo"
    # 言語障害を あり／なし の選択肢で受け取る帳票用（看護師情報提供書）。GENGO と同じ列。
    GENGO_PRESENCE = "gengo_presence"
    GISHI = "gishi"
    TOROMI = "toromi"
    SHUSHOKU = "shushoku"
    IROU = "irou"
    DISCHARGE_THICKEN = "discharge_thicken"
    DISCHARGE_COMMUNICATION = "discharge_communication"
    DISCHARGE_COGNITION_ORIENTATION = "discharge_cognition_orientation"
    DISCHARGE_COGNITION_MEMORY = "discharge_cognition_memory"
    DISCHARGE_COGNITION_EXECUTION = "discharge_cognition_execution"


class DischargeImportKey:
    """退所時情報提供書が追加問い合わせから受け取る項目。"""

    FAMILY_NAME = "discharge_family_name"
    FAMILY_RELATIONSHIP = "discharge_family_relationship"
    FAMILY_AGE = "discharge_family_age"
    FAMILY_LIVING_TOGETHER = "discharge_family_living_together"
    FAMILY_PHONE = "discharge_family_phone"
    HOSPITALIZED = "discharge_hospitalized"
    HOSPITAL_FREQUENCY = "discharge_hospital_frequency"
    HOSPITAL_FROM = "discharge_hospital_from"
    HOSPITAL_UNTIL = "discharge_hospital_until"
    CARE_LEVEL_FROM = "care_level_from"
    CARE_LEVEL_UNTIL = "care_level_until"
    CARE_APPLICATION_DATE = "care_application_date"


DISCHARGE_IMPORT_KEYS = frozenset(
    value for name, value in vars(DischargeImportKey).items() if name.isupper()
)


class VisitImportKey:
    """受診カレンダー専用の台帳値。サマリー取り込みSQLの宣言とは分ける。"""

    RESIDENT_ID = "visit_resident_id"
    RESIDENT_NAME = "visit_resident_name"
    RESIDENT_FLOOR = "visit_resident_floor"


class AdmissionImportKey:
    """入所予定の帳票で参照する i-MEDIC 項目。"""

    RESIDENT_ID = "admission_resident_id"
    RESIDENT_NAME = "admission_resident_name"
    ADDRESS = "admission_resident_address"
    CATEGORY = "admission_category"
    ADMISSION_DATE = "admission_record_date"
    ADMISSION_TIME = "admission_record_time"
    DISCHARGE_DATE = "discharge_record_date"
    DISCHARGE_TIME = "discharge_record_time"
    ROOM = "admission_room"
    CARE_LEVEL = "admission_care_level"
    CARE_LEVEL_RANK = "admission_care_level_rank"
    CARE_LEVEL_IN_EFFECT = "admission_care_level_in_effect"
    BEFORE_STATUS = "admission_before_status"
    BEFORE_FACILITY = "admission_before_facility"


class DischargeContactImportKey:
    """退所連絡票で参照する i-MEDIC 項目。"""

    RESIDENT_ID = "discharge_contact_resident_id"
    RESIDENT_NAME = "discharge_contact_resident_name"
    FLOOR = "discharge_contact_floor"
    DISCHARGE_DATE = "discharge_contact_discharge_date"
    DISCHARGE_TIME = "discharge_contact_discharge_time"
    DESTINATION_KIND = "discharge_contact_destination_kind"
    DESTINATION_NAME = "discharge_contact_destination_name"
    ADDRESS = "discharge_contact_resident_address"


class WaitingListImportKey:
    RESIDENT_ID = "waiting_list_resident_id"
    RESIDENT_NAME = "waiting_list_resident_name"
    CATEGORY = "waiting_list_category"


class DaycareStartImportKey:
    """通所連絡票（開始）で参照する i-MEDIC 項目。"""

    RESIDENT_ID = "daycare_start_resident_id"
    RESIDENT_NAME = "daycare_start_resident_name"
    RESIDENT_KANA = "daycare_start_resident_kana"
    START_DATE = "daycare_start_start_date"
    SYURUI_CD = "daycare_start_syurui_cd"
    SERVICE_CATEGORY = "daycare_start_service_category"
    CARE_LEVEL = "daycare_start_care_level"
    CARE_LEVEL_RANK = "daycare_start_care_level_rank"
    USE_WEEKDAYS = "daycare_start_use_weekdays"
    IMEDIC_BATHING_WEEKDAYS = "daycare_start_imedic_bathing_weekdays"


class DaycareEndImportKey:
    """通所連絡票（終了）で参照する i-MEDIC 項目。"""

    RESIDENT_ID = "daycare_end_resident_id"
    RESIDENT_NAME = "daycare_end_resident_name"
    RESIDENT_KANA = "daycare_end_resident_kana"
    END_DATE = "daycare_end_end_date"
    END_REASON = "daycare_end_end_reason"


RESIDENT_ID_IMPORT_KEYS = frozenset((
    VisitImportKey.RESIDENT_ID,
    AdmissionImportKey.RESIDENT_ID,
    WaitingListImportKey.RESIDENT_ID,
    DischargeContactImportKey.RESIDENT_ID,
    DaycareStartImportKey.RESIDENT_ID,
    DaycareEndImportKey.RESIDENT_ID,
))


VALUE_KEYS = frozenset(
    value for name, value in vars(ImportKey).items() if name.isupper()
)
PARTIAL_KEYS = frozenset((
    ImportKey.HAI_DAY_WEAR, ImportKey.HAI_NIGHT_WEAR,
    ImportKey.HAI_DAY_HOW, ImportKey.HAI_NIGHT_HOW,
))
REFERENCE_KEYS = VALUE_KEYS | PARTIAL_KEYS
IMPORTED_KEYS = VALUE_KEYS | REFERENCE_KEYS | PARTIAL_KEYS
ADMISSION_IMPORT_KEYS = frozenset(
    value for name, value in vars(AdmissionImportKey).items() if name.isupper()
)
WAITING_LIST_IMPORT_KEYS = frozenset(
    value for name, value in vars(WaitingListImportKey).items() if name.isupper()
)
DISCHARGE_CONTACT_IMPORT_KEYS = frozenset(
    value for name, value in vars(DischargeContactImportKey).items() if name.isupper()
)
DAYCARE_START_IMPORT_KEYS = frozenset(
    value for name, value in vars(DaycareStartImportKey).items() if name.isupper()
)
DAYCARE_END_IMPORT_KEYS = frozenset(
    value for name, value in vars(DaycareEndImportKey).items() if name.isupper()
)
# 施設業務日誌の人数。sql/daily_log_counts.sql の列名が、そのまま項目名の元になる。
DAILY_LOG_COUNT_COLUMNS = (
    "total", "admit_male", "admit_female", "stay_male", "stay_female",
    "care_support1", "care_support2", "care_level1", "care_level2", "care_level3", "care_level4",
    "care_level5", "care_applying",
    "moved_in_facility", "moved_out_facility", "transfer_in", "transfer_out",
    "rescue_stretcher", "rescue_wheelchair", "rescue_walking",
    "bedridden_j1", "bedridden_j2", "bedridden_a1", "bedridden_a2",
    "bedridden_b1", "bedridden_b2", "bedridden_c1", "bedridden_c2",
    "dementia_none", "dementia_1", "dementia_2a", "dementia_2b", "dementia_3a", "dementia_3b",
    "dementia_4", "dementia_m",
)


def daily_log_import_key(column: str) -> str:
    return f"daily_log_{column}"


DAILY_LOG_IMPORT_KEYS = frozenset(daily_log_import_key(column) for column in DAILY_LOG_COUNT_COLUMNS)
PUBLISHED_IMPORT_KEYS = IMPORTED_KEYS | ADMISSION_IMPORT_KEYS | WAITING_LIST_IMPORT_KEYS | DISCHARGE_CONTACT_IMPORT_KEYS | DAYCARE_START_IMPORT_KEYS | DAYCARE_END_IMPORT_KEYS | DAILY_LOG_IMPORT_KEYS | frozenset((
    VisitImportKey.RESIDENT_ID,
    VisitImportKey.RESIDENT_NAME,
    VisitImportKey.RESIDENT_FLOOR,
)) | DISCHARGE_IMPORT_KEYS

# 取り込み元単位で記録日と行の有無を読む。帳票項目側には日付列を持たせない。
class SourceUnit(NamedTuple):
    keys: tuple[str, ...]
    date_column: str
    present_column: str
    label: str
    date_kind: str
    measured_date_column: str | None
    show_source_text: bool = False


SOURCE_UNITS = (
    SourceUnit((ImportKey.ADMISSION_DATE,), "admission_record_date", "admission_record_present", "入退所記録", "記録日", None, show_source_text=True),
    SourceUnit((ImportKey.DISCHARGE_DATE,), "discharge_record_date", "discharge_record_present", "入退所記録", "記録日", None, show_source_text=True),
    SourceUnit((ImportKey.NETAKIRI,), "netakiri_record_date", "netakiri_record_present", "自立度", "開始日", None, show_source_text=True),
    SourceUnit((ImportKey.NINCHI,), "ninchi_record_date", "ninchi_record_present", "自立度", "開始日", None, show_source_text=True),
    SourceUnit((ImportKey.HDSR, ImportKey.HDSR_DATE), "hdsr_record_date", "hdsr_record_present", "LIFE リハビリ", "評価日", "hdsr_date", show_source_text=True),
    SourceUnit((ImportKey.HEIGHT,), "height_date", "height_present", "身体測定", "測定日", "height_date", show_source_text=True),
    SourceUnit((ImportKey.WEIGHT,), "weight_date", "weight_present", "身体測定", "測定日", "weight_date", show_source_text=True),
    SourceUnit((ImportKey.VITAL_DATE, ImportKey.VITAL_TIME, ImportKey.VITAL_BT), "bt_date", "bt_present", "バイタル", "測定日", "bt_date", show_source_text=True),
    SourceUnit((ImportKey.VITAL_BP_SYSTOLIC,), "bp_high_date", "bp_high_present", "バイタル", "測定日", "bp_high_date", show_source_text=True),
    SourceUnit((ImportKey.VITAL_BP_DIASTOLIC,), "bp_low_date", "bp_low_present", "バイタル", "測定日", "bp_low_date", show_source_text=True),
    SourceUnit((ImportKey.VITAL_P,), "pulse_date", "pulse_present", "バイタル", "測定日", "pulse_date", show_source_text=True),
    SourceUnit((ImportKey.VITAL_SPO2,), "spo2_date", "spo2_present", "バイタル", "測定日", "spo2_date", show_source_text=True),
    SourceUnit((ImportKey.JOKUSO_PART, ImportKey.JOKUSO_OTHER, ImportKey.ADL_MEAL, ImportKey.ADL_BATHE, ImportKey.ADL_DRESSING,
      ImportKey.ADL_TURNING_OVER, ImportKey.ADL_SITTING, ImportKey.ADL_RISING, ImportKey.ADL_STANDING),
     "jokuso_record_date", "jokuso_present", "褥瘡対策ケア計画", "評価日", "jokuso_eval_date", show_source_text=True),
    SourceUnit((ImportKey.HAI_DAY_WEAR, ImportKey.HAI_NIGHT_WEAR, ImportKey.HAI_DAY_HOW, ImportKey.HAI_NIGHT_HOW, ImportKey.BALLOON),
     "haisetu_record_date", "haisetu_present", "排せつ支援計画", "評価日", "haisetu_eval_date", show_source_text=True),
    SourceUnit((ImportKey.NYUYOKU_LAST,), "bath_record_date", "bath_present", "入浴記録", "実施日", None, show_source_text=True),
    SourceUnit((ImportKey.HAIBEN_LAST, ImportKey.HAIBEN_FORM), "stool_record_date", "stool_present", "排便記録", "記録日", None, show_source_text=True),
    SourceUnit((ImportKey.MAHI, ImportKey.MAHI_NOTE, ImportKey.KOSHUKU, ImportKey.KOSHUKU_NOTE, ImportKey.GENGO,
                ImportKey.GENGO_PRESENCE),
     "reha_record_date", "reha_present", "LIFE リハビリ", "評価日", None, show_source_text=True),
    SourceUnit((ImportKey.GISHI, ImportKey.TOROMI, ImportKey.SHUSHOKU), "kagaku_record_date", "kagaku_present", "LIFE 科学的介護", "評価日", None, show_source_text=True),
    SourceUnit((ImportKey.DISCHARGE_THICKEN, ImportKey.DISCHARGE_COMMUNICATION,
                ImportKey.DISCHARGE_COGNITION_ORIENTATION, ImportKey.DISCHARGE_COGNITION_MEMORY,
                ImportKey.DISCHARGE_COGNITION_EXECUTION),
               "kagaku_record_date", "kagaku_present", "LIFE 科学的介護", "評価日", None, show_source_text=True),
    SourceUnit((ImportKey.IROU,), "eiyo_record_date", "eiyo_present", "LIFE 栄養・摂食嚥下", "実施日", None, show_source_text=True),
)

DATED_SOURCE_KEYS = frozenset(key for unit in SOURCE_UNITS if unit.show_source_text for key in unit.keys)

# Imported-value conversion rules. Keep field names and their code/value
# transformations in declarations; normalize_import only interprets these.
NUMBER_LIMITS = {
    ImportKey.HEIGHT: (100, 200),
    ImportKey.WEIGHT: (20, 150),
    ImportKey.VITAL_BT: (33, 43),
    ImportKey.VITAL_BP_SYSTOLIC: (50, 260),
    ImportKey.VITAL_BP_DIASTOLIC: (20, 160),
}
INTEGER_LIMITS = {
    ImportKey.VITAL_P: (20, 220),
    ImportKey.VITAL_SPO2: (50, 100),
}
ZERO_IS_MISSING = frozenset((ImportKey.HEIGHT, ImportKey.WEIGHT))
VALUE_ALIASES = {ImportKey.NINCHI: {"自立": "なし"}}
ADL_VALUE_RULES = (
    (ImportKey.ADL_MEAL, "adl_meal", KAIJO_3LEVEL),
    (ImportKey.ADL_BATHE, "adl_bathe", KAIJO_3LEVEL),
    (ImportKey.ADL_DRESSING, "adl_dressing", KAIJO_3LEVEL),
    (ImportKey.ADL_TURNING_OVER, "adl_turning_over", KAIJO_4LEVEL),
    (ImportKey.ADL_SITTING, "adl_sitting", KAIJO_4LEVEL),
    (ImportKey.ADL_RISING, "adl_rising", KAIJO_4LEVEL),
    (ImportKey.ADL_STANDING, "adl_standing", KAIJO_4LEVEL),
)
ELIMINATION_VALUE_RULES = (
    (
        "diaper",
        "オムツ",
        ((ImportKey.HAI_DAY_WEAR, (2, 3)), (ImportKey.HAI_NIGHT_WEAR, (1, 3))),
    ),
    (
        "portable_toilet",
        "ポータブルトイレ",
        ((ImportKey.HAI_DAY_HOW, (2, 3)), (ImportKey.HAI_NIGHT_HOW, (1, 3))),
    ),
)
ELIMINATION_SOURCE_KEYS = tuple(
    key for _, _, source_rules in ELIMINATION_VALUE_RULES for key, _ in source_rules
) + (ImportKey.BALLOON,)
BASIC_SOURCE_KEYS = frozenset((ImportKey.ADMISSION_DATE, ImportKey.DISCHARGE_DATE))
CHOICE_VALUE_RULES = (
    (ImportKey.NETAKIRI, "netakiri_do", NETAKIRI_CHOICES),
    (ImportKey.NINCHI, "ninchi_do", NINCHI_CHOICES),
)
REFERENCE_CHOICE_VALUES = {
    key: frozenset(("見守り",))
    for key, _, _ in ADL_VALUE_RULES
}
VALUE_RULES = (
    {"key": ImportKey.ADMISSION_DATE, "row": "basic", "column": "admission_date", "kind": "date"},
    {"key": ImportKey.DISCHARGE_DATE, "row": "basic", "column": "discharge_date", "kind": "date"},
    *(
        {"key": key, "column": column, "kind": "allowed", "choices": choices,
         "aliases": VALUE_ALIASES.get(key, {})}
        for key, column, choices in CHOICE_VALUE_RULES
    ),
    {"key": ImportKey.HDSR, "column": "hdsr_score", "kind": "integer"},
    {"key": ImportKey.HDSR_DATE, "column": "hdsr_date", "kind": "date"},
    {"key": ImportKey.HEIGHT, "column": "height_cm", "kind": "number"},
    {"key": ImportKey.WEIGHT, "column": "weight_kg", "kind": "number"},
    {"key": ImportKey.VITAL_DATE, "column": "bt_date", "kind": "date"},
    {"key": ImportKey.VITAL_TIME, "column": "bt_time", "kind": "raw", "read_when_date_unreadable": True},
    {"key": ImportKey.VITAL_BT, "column": "bt", "kind": "number"},
    {"key": ImportKey.VITAL_BP_SYSTOLIC, "column": "bp_high", "kind": "number"},
    {"key": ImportKey.VITAL_BP_DIASTOLIC, "column": "bp_low", "kind": "number"},
    {"key": ImportKey.VITAL_P, "column": "pulse", "kind": "integer"},
    {"key": ImportKey.VITAL_SPO2, "column": "spo2", "kind": "integer"},
    *(
        {"key": key, "column": column, "kind": "choice", "mapping": mapping,
         "reference_values": REFERENCE_CHOICE_VALUES[key]}
        for key, column, mapping in ADL_VALUE_RULES
    ),
    {"key": ImportKey.NYUYOKU_LAST, "column": "last_bath_date", "kind": "date"},
    {"key": ImportKey.HAIBEN_LAST, "column": "last_stool_date", "kind": "date"},
    {"key": ImportKey.HAIBEN_FORM, "column": "last_stool_form", "kind": "raw"},
    {"key": ImportKey.MAHI, "column": "paralysis", "kind": "boolean"},
    {"key": ImportKey.KOSHUKU, "column": "contracture", "kind": "boolean"},
    {"key": ImportKey.GENGO, "column": "speech_disorder", "kind": "boolean"},
    {"key": ImportKey.GENGO_PRESENCE, "column": "speech_disorder", "kind": "coded",
     "mapping": {0: "なし", 1: "あり"}, "valid_codes": frozenset((0, 1))},
    {"key": ImportKey.MAHI_NOTE, "column": "paralysis_note", "kind": "raw"},
    {"key": ImportKey.KOSHUKU_NOTE, "column": "contracture_note", "kind": "raw"},
    {"key": ImportKey.GISHI, "column": "denture", "kind": "coded", "mapping": {0: "なし"},
     "reference_mapping": {1: "あり"}, "valid_codes": frozenset((0, 1))},
    {"key": ImportKey.TOROMI, "column": "thicken", "kind": "choice", "mapping": TOROMI},
    {"key": ImportKey.DISCHARGE_THICKEN, "column": "thicken", "kind": "choice", "mapping": DISCHARGE_THICKEN},
    {"key": ImportKey.DISCHARGE_COMMUNICATION, "column": "communication_ability", "kind": "coded",
     "mapping": DISCHARGE_COMMUNICATION, "valid_codes": frozenset(DISCHARGE_COMMUNICATION)},
    {"key": ImportKey.DISCHARGE_COGNITION_ORIENTATION, "column": "cognitive_orientation", "kind": "coded",
     "mapping": DISCHARGE_COGNITION, "valid_codes": frozenset(DISCHARGE_COGNITION)},
    {"key": ImportKey.DISCHARGE_COGNITION_MEMORY, "column": "cognitive_recent_memory", "kind": "coded",
     "mapping": DISCHARGE_COGNITION, "valid_codes": frozenset(DISCHARGE_COGNITION)},
    {"key": ImportKey.DISCHARGE_COGNITION_EXECUTION, "column": "cognitive_execution", "kind": "coded",
     "mapping": DISCHARGE_COGNITION, "valid_codes": frozenset(DISCHARGE_COGNITION)},
    {"key": ImportKey.SHUSHOKU, "column": "meal_form_cd", "kind": "text_code", "mapping": MEAL_FORM,
     "reference_all": True},
    {"key": ImportKey.IROU, "column": "enteral_nutrition", "kind": "coded", "mapping": {0: "なし"},
     "reference_mapping": {1: "あり"}, "valid_codes": frozenset((0, 1))},
)
BEDSORE_RULE = {
    "main_column": "bedsore",
    "main_key": ImportKey.JOKUSO_PART,
    "other_key": ImportKey.JOKUSO_OTHER,
    "standard_parts": (("bedsore_sacral", "仙骨部"), ("bedsore_heel", "踵部")),
    "other_parts": BEDSORE_OTHER_PARTS,
    "other_flag_column": "bedsore_other",
    "other_note_column": "bedsore_other_note",
}
ELIMINATION_RULE = {
    "values": ELIMINATION_VALUE_RULES,
    "valid_codes": frozenset(DIAPER),
    "catheter_column": "urinary_catheter",
    "catheter_key": ImportKey.BALLOON,
}
@dataclass
class ImportedValue:
    value: Any = None
    recorded_on: str | None = None
    source_label: str = ""
    date_kind: str = "記録日"
    status: str = "missing"
    reference_value: Any = None
    partial: tuple[set[str], set[str]] | None = None


@dataclass
class Imported:
    basic: dict[str, Any]
    diseases: list[dict[str, Any]]
    items: dict[str, ImportedValue] = field(default_factory=dict)
    warnings: dict[str, str] = field(default_factory=dict)
    basic_warnings: dict[str, str] = field(default_factory=dict)
    disease_warnings: dict[str, str] = field(default_factory=dict)
    external_state: dict[str, Any] = field(default_factory=dict)

    @property
    def values(self) -> dict[str, Any]:
        return {
            key: item.value for key, item in self.items.items()
            if item.status in ("present", "empty", "unreadable")
        }

    @property
    def refs(self) -> dict[str, str]:
        return {
            key: str(item.reference_value)
            for key, item in self.items.items()
            if item.reference_value not in (None, "")
        }

    @property
    def partial(self) -> dict[str, tuple[set[str], set[str]]]:
        return {key: item.partial for key, item in self.items.items() if item.partial is not None}


def _jsonable(value: Any) -> Any:
    if isinstance(value, dt.time):
        return value.strftime("%H:%M")
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _int(value: Any) -> int | None:
    if _is_missing(value):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or number != number.to_integral_value():
        return None
    return int(number)


def _num(value: Any) -> float | int | None:
    if _is_missing(value):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    return _jsonable(number)


def _half(value: Any) -> str | None:
    """全角英数字を半角にする（Ｊ１ → J1、Ⅱａ → Ⅱa）。ローマ数字はそのまま残す。"""
    if _is_missing(value):
        return None
    return "".join(
        unicodedata.normalize("NFKC", char) if ("Ａ" <= char <= "ｚ" or "０" <= char <= "９") else char
        for char in str(value).strip()
    ) or None


def _date_str(value: Any) -> str | None:
    """日付列・文字列（2026/08/26 など）を YYYY-MM-DD にそろえる。"""
    if _is_missing(value):
        return None
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    text = str(value).strip().replace("/", "-")
    try:
        return dt.date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


# この日以前の日付は、日付が分からない印として扱う（従来の療養録の規則）。
_UNKNOWN_DATE_LIMIT = dt.date(1910, 12, 31)


def _known_date(value: Any) -> str | None:
    """分かっている日付を YYYY-MM-DD で返す。不詳と未定の番兵日付は None。"""
    text = _date_str(value)
    if text is None or not _UNKNOWN_DATE_LIMIT < dt.date.fromisoformat(text) < dt.date(3000, 1, 1):
        return None
    return text


def _known_onset_text(value: Any) -> str | None:
    """既往歴の発症時期を入力された文字のまま返す。不詳の番兵日付（1901/2/1 など）は None、未入力は空文字。"""
    text = str(value or "")
    year = re.match(r"\s*(\d{4})(?!\d)", text)
    if year and int(year.group(1)) <= _UNKNOWN_DATE_LIMIT.year:
        return None
    return text


def _warning(key: str, raw: Any, warnings: dict[str, str]) -> None:
    logger.warning("i-MEDIC の項目 %s を読み取れませんでした。原文=%r", key, raw)
    warnings[key] = f"i-MEDIC の値を読み取れませんでした。受け取った値: {raw!r}"


@dataclass(frozen=True)
class Prescription:
    """処方の薬1つ。i-MEDIC のコード値と番兵値は含めない。"""

    ptid: int
    drug_name: str
    category: str  # regular / temporary / as_needed
    amount_text: str | None
    amount_unit: str | None
    amount_kind: str | None  # daily / total / per_use。読み取れないときは None
    use_count: str | None  # per_use の回数
    usage_text: str | None
    dose_breakdown: str | None
    order_date: dt.date
    start_date: dt.date
    end_date: dt.date | None  # 終わりの日が記録されていないときは None
    days_supplied: int | None
    is_brought_in: bool
    is_eye_drops: bool
    is_oral: bool
    drug_price_code: str | None = None


@dataclass(frozen=True)
class UnreadablePrescription:
    drug_name: str
    message: str  # 読み取れなかったことと原文
    drug_price_code: str | None = None


@dataclass(frozen=True)
class CcrRecord:
    """経過記録から読み取ったクレアチニンクリアランス。"""

    value: float
    value_text: str
    recorded_date: dt.date
    quote: str


def fetch_prescriptions(
    ptid: int | None, since_date: dt.date,
) -> tuple[list[Prescription], list[UnreadablePrescription]]:
    """処方の薬を並び順どおりに返す。読み取れない値は、値なしとして扱い、原文をログと2つ目の戻り値に残す。
    開始日を読み取れない薬は、表の位置を決められないので1つ目に含めない。DB のエラーはそのまま送出する。"""
    prescriptions: list[Prescription] = []
    unreadable: list[UnreadablePrescription] = []
    for row in db.imedic_query("patient_prescriptions.sql", ptid=ptid, since_date=since_date):
        name = row["drug_name"] or ""
        problems: list[tuple[str, Any]] = []
        if row["start_date"] is None:
            problems.append(("prescriptions.start_date", row["start_raw"]))
        elif row["amount_kind"] == "daily" and row["end_date"] is None:
            problems.append(("prescriptions.end_date", row["end_raw"]))
        if row["amount_kind"] is None:
            problems.append(("prescriptions.period_kind", row["stdkbn_raw"]))
        if row["meal_raw"] not in (None, "0", "1", "2", "3", "4"):
            problems.append(("prescriptions.meal_relation", row["meal_raw"]))
        for key, raw in problems:
            warnings: dict[str, str] = {}
            _warning(key, raw, warnings)
            unreadable.append(UnreadablePrescription(name, warnings[key], drug_price_code=row.get("yaku_kijun")))
        if row["start_date"] is None:
            continue
        prescriptions.append(Prescription(
            ptid=int(row["ptid"]), drug_name=name, category=row["category"],
            amount_text=row["amount_text"], amount_unit=row["amount_unit"], amount_kind=row["amount_kind"],
            use_count=row["use_count"], usage_text=row["usage_text"], dose_breakdown=row["dose_breakdown"],
            order_date=row["sinsatuymd"], start_date=row["start_date"], end_date=row["end_date"],
            days_supplied=row["days_supplied"], is_brought_in=row["is_brought_in"],
            is_eye_drops=row["is_eye_drops"], is_oral=row["is_oral"],
            drug_price_code=row.get("yaku_kijun"),
        ))
    return prescriptions, unreadable


def fetch_latest_ccr(ptid: int) -> CcrRecord | None:
    """経過記録から数値を読み取れる最新の CCr 記載を返す。無ければ None。DB エラーは送出する。"""
    from app import renal_dose

    for row in db.imedic_query("patient_ccr_records.sql", ptid=ptid):
        parsed = renal_dose.parse_ccr_from_text(row["subject"] or "")
        if parsed is None:
            continue
        recorded_date = row["recorded_date"]
        if isinstance(recorded_date, dt.datetime):
            recorded_date = recorded_date.date()
        elif not isinstance(recorded_date, dt.date):
            recorded_date = dt.date.fromisoformat(str(recorded_date)[:10])
        return CcrRecord(
            value=parsed.value,
            value_text=parsed.value_text,
            recorded_date=recorded_date,
            quote=parsed.quote,
        )
    return None


def _normalize_sex(raw: Any, warning_key: str, warnings: dict[str, str]) -> str | None:
    if _is_missing(raw):
        return None
    code = str(raw).strip()
    sex = {"1": "男", "2": "女"}.get(code)
    if sex is None:
        _warning(warning_key, raw, warnings)
    return sex


def _care_level_rank(raw: Any) -> int | None:
    """i-MEDIC の認定コードを、業務で使う要介護度の段階へ変換する。"""
    code = str(raw or "").strip()
    return {"21": 1, "22": 2, "23": 3, "24": 4, "25": 5}.get(code)


def _basic_from_row(row: dict[str, Any], warnings: dict[str, str]) -> dict[str, Any]:
    basic = {
        "ptid": _int(row.get("ptid")),
        "resident_number": _jsonable(row.get("resident_number")),
        "name": _jsonable(row.get("pt_name")),
        "kana": _jsonable(row.get("pt_kana")),
        "birth_date": _date_str(row.get("pt_birthday")),
        "age": _int(row.get("age")),
        "sex": _normalize_sex(row.get("sex_code"), "basic.sex", warnings),
        "address": _jsonable(row.get("address")),
        "care_level": _jsonable(row.get("kaigodo_name")),
        "care_level_code": _jsonable(row.get("kaigodo_cd")),
        "care_level_rank": _care_level_rank(row.get("kaigodo_cd")),
        "care_level_from": _date_str(row.get("kaigodo_from", row.get("nintei_from"))),
        "care_level_until": _date_str(row.get("kaigodo_until", row.get("nintei_to"))),
        "care_application_date": _date_str(row.get("care_application_date")),
        "care_level_in_effect": bool(row.get("kaigodo_in_effect")),
        "key_person_name": _jsonable(row.get("keyperson_name")),
        "key_person_relationship": _jsonable(row.get("keyperson_relationship")),
        "key_person_phone_1": _jsonable(row.get("keyperson_tel1")),
        "key_person_phone_2": _jsonable(row.get("keyperson_tel2")),
        "keyperson_primary_caregiver": bool(row.get("keyperson_primary_caregiver")),
        "admission_date": _date_str(row.get("admission_date")),
        "discharge_date": _date_str(row.get("discharge_date")),
    }
    if not _is_missing(row.get("pt_birthday")) and basic["birth_date"] is None:
        _warning("basic.birth_date", row.get("pt_birthday"), warnings)
    if not _is_missing(row.get("age")) and basic["age"] is None:
        _warning("basic.age", row.get("age"), warnings)
    for key in ("admission_date", "discharge_date"):
        if not _is_missing(row.get(key)) and basic[key] is None:
            _warning(f"basic.{key}", row.get(key), warnings)
    return basic


def current_operator(client_ip: str | None, max_age_hours: int = 12) -> dict[str, Any] | None:
    """アクセス元の端末で i-MEDIC を最後に操作した職員。分からなければ None。

    ログインの記録ではなく「その端末で最後に操作した人」なので、本人確認には使えない。
    記載者の初期値にだけ使う。
    """
    if not client_ip or client_ip in ("127.0.0.1", "::1", "localhost"):
        return None
    rows = db.imedic_query("current_operator.sql", ip=client_ip, hours=max_age_hours)
    if not rows or _is_missing(rows[0].get("user_name")):
        return None
    row = rows[0]
    return {
        "operator_id": _jsonable(row.get("user_id")),
        "display_name": _jsonable(row.get("user_name")),
        "doctor": row.get("is_doctor") is True,
        "terminal_name": _jsonable(row.get("term_id")),
        "occurred_at": _jsonable(row.get("log_datetime")),
        "default_ward_id": _int(row.get("default_ward_id")),
        "default_ward": _jsonable(row.get("default_ward_name")),
    }


def ward_to_floor(ward_name: str | None) -> str | None:
    """病棟名を、サマリーの記載者フロア（1F〜4F）に置き換える。"""
    if not ward_name:
        return None
    name = unicodedata.normalize("NFKC", ward_name)
    match = re.search(r"([1-4])F", name)
    if not match:
        return None
    floor = f"{match.group(1)}F"
    if "新館" in name and floor != "1F":
        return None
    return floor


def fetch_resident_directory() -> list[dict[str, Any]]:
    """帳票の利用者選択一覧をアプリ側の項目名へ変換して返す。"""
    rows = db.imedic_query("resident_directory.sql")
    return [{
        "ptid": _int(row.get("ptid")),
        "resident_number": _jsonable(row.get("resident_number")),
        "name": _jsonable(row.get("pt_name")),
        "kana": _jsonable(row.get("pt_kana")),
        "age": _int(row.get("age")),
        "sex": _normalize_sex(row.get("sex_code"), "resident.sex", {}),
        "in_residence": bool(row.get("in_residence")),
        "ward_name": _jsonable(row.get("byoutou_name")),
        "room": _jsonable(row.get("room_no")),
        "bed": _jsonable(row.get("bed_no")),
        "admission_date": _date_str(row.get("admission_date")),
        "discharge_date": _date_str(row.get("discharge_date")),
        "registration_date": _date_str(row.get("registration_date")),
    } for row in rows]


# 居宅サービスの種類（ktbl_riyo_head.syurui_cd）。どちらも介護予防を含む。
DAYCARE_SERVICE_CODES = ("16", "66")       # 通所リハ
HOME_VISIT_SERVICE_CODES = ("14", "64")    # 訪問リハ


def fetch_service_weekdays(month_start: dt.date, service_codes: Sequence[str]) -> set[tuple[int, int | None]]:
    """指定月の、自施設の service_codes の種類の利用予定を、ptid と ISO 曜日の組で返す。通う曜日が分からない予定は曜日が None。"""
    rows = db.imedic_query(
        "service_weekdays.sql",
        service_codes=list(service_codes),
        month_start=month_start,
        next_month_start=calendars.next_month_start(month_start),
    )
    return {
        (ptid, _int(row.get("weekday")))
        for row in rows
        if (ptid := _int(row.get("ptid"))) is not None
    }


def _decimal(value: Any) -> Decimal | None:
    if _is_missing(value):
        return None
    try:
        return Decimal(str(value).strip())
    except InvalidOperation:
        return None


def fetch_body_measurements(ptids: list[int]) -> dict[int, dict[str, Any]]:
    """体重推移表の一覧用。利用者ごとの最新の体重・前回の体重・身長を、開くたびに i-MEDIC から読む。

    体重は 900000008 のみ（栄養アセスメントの体重は施設管理からの転記のため使わない）。
    身長は栄養アセスメントとバイタル入力のうち新しい方で、その測定日を height_date として設定する。結果は保持しない。
    """
    if not ptids:
        return {}
    weight_min, weight_max = NUMBER_LIMITS[ImportKey.WEIGHT]
    height_min, height_max = NUMBER_LIMITS[ImportKey.HEIGHT]
    rows = db.imedic_query(
        "weight_list.sql", ptids=list(ptids),
        weight_min=weight_min, weight_max=weight_max,
        height_min=height_min, height_max=height_max,
    )
    return {
        _int(row.get("ptid")): {
            "weight": _decimal(row.get("weight_kg")),
            "weight_date": _date_str(row.get("weight_date")),
            "previous_weight": _decimal(row.get("previous_weight")),
            "height": _decimal(row.get("height")),
            "height_date": _date_str(row.get("height_date")),
        }
        for row in rows
    }


def fetch_weight_histories(ptids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """体重推移表の印刷用。複数の利用者の体重の全記録を、1回の問い合わせでまとめて読む。結果は保持しない。

    返す値: {ptid: [{"date": "YYYY-MM-DD", "weight": Decimal}, ...]}。各利用者の並びは測定日の古い順。
    記録の無い利用者はキーを持たない。範囲と除外の決まりは weight_history.sql と同じ。
    """
    if not ptids:
        return {}
    weight_min, weight_max = NUMBER_LIMITS[ImportKey.WEIGHT]
    rows = db.imedic_query(
        "weight_history.sql", ptids=[int(ptid) for ptid in ptids],
        weight_min=weight_min, weight_max=weight_max,
    )
    histories: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        ptid = _int(row.get("ptid"))
        date = _date_str(row.get("measured_on"))
        weight = _decimal(row.get("weight_kg"))
        if ptid is None or date is None or weight is None:
            continue
        histories.setdefault(ptid, []).append({"date": date, "weight": weight})
    return histories


def fetch_weight_history(ptid: int) -> list[dict[str, Any]]:
    """体重推移表のカード用。1人分の体重の全記録を、測定日の古い順に読む。結果は保持しない。

    返す値: {"date": "YYYY-MM-DD", "weight": Decimal}。範囲と除外の決まりは weight_history.sql と同じ。
    """
    return fetch_weight_histories([int(ptid)]).get(int(ptid), [])


DAYCARE_ABSENCE_SINCE = dt.date(2026, 12, 23)
DAYCARE_ABSENCE_KEYWORD = "休み連絡"


def fetch_daycare_absences(
    since: dt.date = DAYCARE_ABSENCE_SINCE, keyword: str = DAYCARE_ABSENCE_KEYWORD,
) -> list[dict[str, Any]]:
    """デイケア休み連絡の候補。通所リハ・介護予防通所リハの経過記録のうち、本文に keyword を含むものを返す。

    返す値は記録の一意キー（kikan_cd・ptid・jigyosyo_no・syurui_cd・keikakiroku_no・st_no）と、
    記載日（kisai_date）、時刻の文字（kisai_time。読めない形のものもそのまま）、本文、記載者の氏名、利用者の氏名と利用者ID。
    結果は保持せず、開くたびに i-MEDIC から読む。並びは呼ぶ側が決める（app/daycare_absence.py）。
    """
    rows = db.imedic_query("daycare_absences.sql", since=since, keyword=keyword)
    return [{
        "kikan_cd": str(row["kikan_cd"]),
        "ptid": _int(row["ptid"]),
        "jigyosyo_no": str(row["jigyosyo_no"]),
        "syurui_cd": str(row["syurui_cd"]),
        "keikakiroku_no": _int(row["keikakiroku_no"]),
        "st_no": _int(row["st_no"]),
        "kisai_date": row["kisai_date"],
        "kisai_time": None if _is_missing(row.get("kisai_time")) else str(row["kisai_time"]).strip(),
        "body": "" if row.get("kisai_comm") is None else str(row["kisai_comm"]),
        "writer_name": None if _is_missing(row.get("writer_name")) else str(row["writer_name"]),
        "resident_name": None if _is_missing(row.get("resident_name")) else str(row["resident_name"]),
        "resident_number": None if _is_missing(row.get("resident_number")) else str(row["resident_number"]),
    } for row in rows]


def _fetch_basic_row(
    ptid: int, *, as_of_date: dt.date | None = None, strict_as_of: bool = False,
    age_as_of_date: dt.date | None = None,
) -> dict[str, Any]:
    rows = db.imedic_query(
        "summary_basic.sql", ptid=ptid, as_of_date=as_of_date, as_of_strict=strict_as_of,
        age_as_of_date=age_as_of_date,
    )
    if not rows:
        raise LookupError("利用者が i-MEDIC に見つかりません。")
    return rows[0]


def fetch_basic(
    ptid: int, *, as_of_date: dt.date | None = None, strict_as_of: bool = False,
    age_as_of_date: dt.date | None = None,
) -> dict[str, Any]:
    """基本情報を読む。認定日と年齢日を独立して指定でき、通常の年齢日は現在日。"""
    warnings: dict[str, str] = {}
    return _basic_from_row(
        _fetch_basic_row(
            ptid, as_of_date=as_of_date, strict_as_of=strict_as_of,
            age_as_of_date=age_as_of_date,
        ),
        warnings,
    )


def fetch_family_contacts(ptid: int) -> list[dict[str, Any]]:
    """家族・連絡先（最大3名）。同じ電話番号は1回だけ返し、空の値は除く。"""
    def filled(row: dict[str, Any], *keys: str) -> list[str]:
        return [text for key in keys if (text := str(row.get(key) or "").strip())]

    return [{
        "name": row["name"].strip(),
        "relationship": _jsonable(row.get("relationship")),
        "is_primary_caregiver": bool(row.get("is_primary_caregiver")),
        "phones": list(dict.fromkeys(filled(row, "tel1", "tel2", "tel3"))),
        "address": " ".join(filled(row, "address1", "address2")),
    } for row in db.imedic_query("resident_family_contacts.sql", ptid=ptid)]


def fetch_ryoyoroku(ptid: int, today: dt.date) -> dict[str, Any]:
    """療養録（完全版）の印刷が使う i-MEDIC の値を、呼ばれるたびに読む。

    利用者が無ければ LookupError、読めなければ psycopg2.Error。一部だけを空にして返さない。
    """
    row = _fetch_basic_row(ptid)
    with db.imedic_cursor() as cur:
        certifications = db.run_sql(cur, "ryoyoroku_certifications.sql", ptid=ptid)
        public_expenses = db.run_sql(cur, "ryoyoroku_public_expenses.sql", ptid=ptid, today=today)
        disease_rows = db.run_sql(cur, "summary_diseases.sql", ptid=ptid, as_of_date=today)
        contact_rows = db.run_sql(cur, "resident_family_contacts.sql", ptid=ptid)

    def text(value: Any) -> str:
        return str(value or "").strip()

    # 主病名を先頭にし、残りは開始日の古い順。変換前の日付で並べるので、開始日が不詳のものは主病名の直後に並ぶ。
    current = sorted(
        (row_ for row_ in disease_rows if row_["kind"] == "current"),
        key=lambda item: (not item["is_main"], item["onset_date"] or dt.date.min, item["record_seq"]),
    )
    by_position = {int(contact["position"]): contact for contact in contact_rows}

    def contact(position: int) -> dict[str, str]:
        item = by_position.get(position) or {}
        postal = text(item.get("zip"))
        return {
            "name": text(item.get("name")),
            "relationship": text(item.get("relationship")),
            "zip": postal if any(c.isdigit() for c in postal) else "",
            "address1": text(item.get("address1")),
            "address2": text(item.get("address2")),
            "phone1": text(item.get("tel1")),
            "phone2": text(item.get("tel2")),
            "note": text(item.get("note")),
        }

    postal = text(row.get("zip"))
    return {
        "basic": _basic_from_row(row, {}),
        "zip": postal if any(c.isdigit() for c in postal) else "",
        "phone": text(row.get("phone")),
        "insurer_number": text(row.get("insurer_number")),
        "insured_number": text(row.get("insured_number")),
        # 職員が入力した自由記述。加工しない。
        "memo": row.get("ledger_memo") or "",
        "certifications": [{
            "care_level": text(item.get("care_level")),
            "certified_on": _known_date(item.get("certified_on")),
            "starts_on": _known_date(item.get("starts_on")),
            "ends_on": _known_date(item.get("ends_on")),
            "note": text(item.get("note")),
        } for item in certifications],
        "public_expenses": [
            {"payer": text(item.get("payer")), "recipient": text(item.get("recipient"))}
            for item in public_expenses
        ],
        "diseases": [{
            "primary": bool(item["is_main"]),
            "name": text(item.get("disease_name")),
            "started_on": _known_date(item.get("onset_date")),
        } for item in current],
        "past_diseases": [
            {"name": text(item.get("disease_name")), "when": _known_onset_text(item.get("onset_text"))}
            for item in disease_rows if item["kind"] == "past"
        ],
        "contacts": [contact(position) for position in (1, 2, 3)],
    }


def fetch_resident_display_number(ptid: int) -> str | None:
    """保存済み記録の表示に使う利用者番号だけを取得する。"""
    rows = db.imedic_query("resident_display_number.sql", ptid=ptid)
    return _jsonable(rows[0].get("resident_number")) if rows else None


def _visit_resident_from_row(row: dict[str, Any]) -> Imported:
    warnings: dict[str, str] = {}
    basic = _basic_from_row(row, warnings)
    items = {
        VisitImportKey.RESIDENT_ID: ImportedValue(
            value=basic.get("resident_number"), recorded_on=_date_str(row.get("identity_record_date")),
            source_label="利用者台帳", date_kind="記録日", status="present"),
        VisitImportKey.RESIDENT_NAME: ImportedValue(
            value=_jsonable(row.get("pt_name")), recorded_on=_date_str(row.get("identity_record_date")),
            source_label="利用者台帳", date_kind="記録日", status="present"),
        VisitImportKey.RESIDENT_FLOOR: ImportedValue(
            value=ward_to_floor(_jsonable(row.get("byoutou_name"))), recorded_on=_date_str(row.get("floor_record_date")),
            source_label="病床配置", date_kind="記録日", status="present"),
    }
    for key, item in items.items():
        if item.value is None:
            item.status = "empty"
    basic["ward_name"] = _jsonable(row.get("byoutou_name"))
    basic["identity_record_date"] = _date_str(row.get("identity_record_date"))
    basic["floor_record_date"] = _date_str(row.get("floor_record_date"))
    return Imported(basic=basic, diseases=[], items=items, basic_warnings=warnings)


def fetch_visit_residents(ptids: list[int]) -> dict[int, Imported]:
    """対象IDだけを一度に読み、帳票に必要な基本情報を返す。"""
    if not ptids:
        return {}
    rows = db.imedic_query("visit_resident.sql", ptids=list(dict.fromkeys(ptids)))
    return {
        int(imported.basic["ptid"]): imported
        for row in rows
        if (imported := _visit_resident_from_row(row)).basic.get("ptid") is not None
    }


def fetch_access_patient_matches(access_ids: list[int]) -> dict[int, list[int]]:
    """Accessの利用者番号ごとに一致するi-MEDIC内部ptidを返す。"""
    if not access_ids:
        return {}
    rows = db.imedic_query(
        "access_patient_matches.sql", access_ids=list(dict.fromkeys(access_ids)),
    )
    matches: dict[int, list[int]] = {access_id: [] for access_id in access_ids}
    for row in rows:
        ptid = row.get("ptid")
        if ptid is not None:
            matches[int(row["access_id"])].append(int(ptid))
    return matches


def fetch_admission_calendar(start_date: dt.date, end_date: dt.date) -> list[dict[str, Any]]:
    """表示月の入所・SS予定を i-MEDIC から都度読む。"""
    return db.imedic_query(
        "calendar_admissions.sql", start_date=start_date, end_date=end_date,
    )


def fetch_discharge_calendar(start_date: dt.date, end_date: dt.date) -> list[dict[str, Any]]:
    """表示月の長期入所退所予定を i-MEDIC から都度読む。"""
    return db.imedic_query(
        "calendar_discharges.sql", start_date=start_date, end_date=end_date,
    )


def fetch_daycare_calendar(start_date: dt.date, end_date: dt.date) -> list[dict[str, Any]]:
    """表示月のデイケア開始・終了予定を i-MEDIC から都度読む。"""
    return db.imedic_query(
        "calendar_daycare.sql", start_date=start_date, end_date=end_date,
    )


def fetch_transport_schedules(
    start_date: dt.date, end_date: dt.date, keys: list[tuple[int, str]],
) -> dict[tuple[int, str], dict[str, Any]]:
    """入所日か退所日が [start_date, end_date) の有効な入所・SS と、keys の有効な予定を都度読む。

    取り消された予定と、i-MEDIC に無い予定は返さない。在所中で決まっていない退所日は None。
    """
    rows = db.imedic_query(
        "transport_schedules.sql", start_date=start_date, end_date=end_date,
        ptids=[str(ptid) for ptid, _ in keys],
        record_ids=[str(record_id) for _, record_id in keys],
    )
    return {(int(row["ptid"]), row["record_id"]): row for row in rows}


def fetch_admission_import_candidates(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Match Access admission keys to exact i-MEDIC history records in one query."""
    if not records:
        return []
    return db.imedic_query(
        "admission_import_candidates.sql",
        ptids=[record["ptid"] for record in records],
        admission_dates=[record["admission_date"] for record in records],
        cancelled=[record["cancelled"] for record in records],
    )


def fetch_daycare_import_candidates(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Access「通所」の開始キーを i-MEDIC 通所利用履歴（16・66）と一括照合する。"""
    if not records:
        return []
    return db.imedic_query(
        "daycare_import_candidates.sql",
        ptids=[record["ptid"] for record in records],
        start_dates=[record["start_date"] for record in records],
        cancelled=[record["cancelled"] for record in records],
    )


def fetch_daycare_end_import_candidates(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Access「通所」の終了キーを i-MEDIC 通所利用履歴（16・66）の有効な終了予定と一括照合する。"""
    if not records:
        return []
    return db.imedic_query(
        "daycare_end_import_candidates.sql",
        ptids=[record["ptid"] for record in records],
        end_dates=[record["end_date"] for record in records],
    )


def fetch_waiting_list_import(ptid: int) -> Imported:
    """待機者帳票に必要な利用者情報と、過去の有効な入所・SS履歴を読む。"""
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    basic = fetch_basic(ptid)
    rows = db.imedic_query("waiting_list_import.sql", ptid=ptid, as_of_date=today)
    prior_date = _date_str(rows[0].get("previous_admission_date")) if rows else None
    category = "再利用" if prior_date else "新規"
    items = {
        WaitingListImportKey.RESIDENT_ID: ImportedValue(
            value=basic.get("resident_number"), recorded_on=today.isoformat(),
            source_label="利用者台帳", date_kind="記録日",
            status="present" if basic.get("resident_number") not in (None, "") else "empty",
        ),
        WaitingListImportKey.RESIDENT_NAME: ImportedValue(
            value=basic.get("name"), recorded_on=today.isoformat(),
            source_label="利用者台帳", date_kind="記録日", status="present",
        ),
        WaitingListImportKey.CATEGORY: ImportedValue(
            value=category, recorded_on=today.isoformat(),
            source_label="入所・SS 履歴", date_kind="利用日", status="present",
        ),
    }
    return Imported(basic=basic, diseases=[], items=items)


def fetch_waiting_list_schedule_dates(ptids: list[int]) -> dict[int, dt.date]:
    """各利用者の最新の有効な入所・SS予定日を i-MEDIC から都度読む。"""
    unique_ptids = list(dict.fromkeys(ptids))
    if not unique_ptids:
        return {}
    rows = db.imedic_query("waiting_list_schedules.sql", ptids=unique_ptids)
    return {
        int(row["ptid"]): dt.date.fromisoformat(date_text)
        for row in rows
        if (date_text := _date_str(row.get("latest_admission_date"))) is not None
    }


_BEFORE_ADMISSION_STATUS = {
    "2": "医療機関（協力）",
    "3": "医療機関（その他）",
    "4": "介護老人福祉施設",
    "5": "介護老人保健施設",
    "6": "居宅",
    "7": "その他",
    "12": "有料老人ホーム",
    "13": "認知症高齢者ｸﾞﾙｰﾌﾟﾎｰﾑ",
    "14": "ｻｰﾋﾞｽ付き高齢者向け住宅",
}


def _admission_record_rows(keys: list[tuple[int, str]]) -> dict[tuple[int, str], dict[str, Any]]:
    """入所・SS の予定を、利用者IDと利用履歴IDの組ごとに1本の問い合わせで読む。"""
    rows = db.imedic_query(
        "admission_record.sql",
        ptids=[str(ptid) for ptid, _ in keys],
        record_ids=[str(record_id) for _, record_id in keys],
    )
    return {(int(row["ptid"]), str(row["record_id"])): row for row in rows}


def _basic_rows_as_of(
    pairs: list[tuple[int, dt.date | None]], *, strict_as_of: bool = False,
) -> dict[tuple[int, dt.date | None], dict[str, Any]]:
    """利用者IDと基準日の組ごとの基本情報を、1本の問い合わせで読む。読み方は summary_basic.sql と同じ。"""
    unique = list(dict.fromkeys(pairs))
    if not unique:
        return {}
    rows = db.imedic_query(
        "summary_basic_batch.sql",
        ptids=[ptid for ptid, _ in unique],
        as_of_dates=[as_of for _, as_of in unique],
        as_of_stricts=[strict_as_of for _ in unique],
        age_as_of_dates=[None for _ in unique],
    )
    return {(int(row["key_ptid"]), row["key_as_of_date"]): row for row in rows}


def fetch_admission_imports(keys: list[tuple[int, str]]) -> dict[tuple[int, str], Imported]:
    """入所・SS の予定と、それぞれの入所日時点で有効な基本情報を、まとめて読み直す。

    予定1件ずつ問い合わせず、予定と基本情報をそれぞれ1本で読む。見つからない予定があれば LookupError。
    """
    keys = [(int(ptid), str(record_id)) for ptid, record_id in dict.fromkeys(keys)]
    if not keys:
        return {}
    records = _admission_record_rows(keys)
    missing = [key for key in keys if key not in records]
    if missing:
        raise LookupError(f"入所・SS の予定が i-MEDIC に見つかりません（{len(missing)}件）。")

    def as_of(row: dict[str, Any]) -> dt.date | None:
        admission_date = _date_str(row.get("date_s"))
        return dt.date.fromisoformat(admission_date) if admission_date else None

    basics = _basic_rows_as_of([(ptid, as_of(records[(ptid, rid)])) for ptid, rid in keys])
    imported = {}
    for key in keys:
        row = records[key]
        basic_row = basics.get((key[0], as_of(row)))
        if basic_row is None:
            raise LookupError("利用者が i-MEDIC に見つかりません。")
        imported[key] = _admission_imported(row, _basic_from_row(basic_row, {}))
    return imported


def fetch_admission_import(ptid: int, record_id: str) -> Imported:
    """入所・SS の1件と、その入所日時点で有効な基本情報を読み直す。"""
    return fetch_admission_imports([(ptid, record_id)])[(int(ptid), str(record_id))]


def _admission_imported(row: dict[str, Any], basic: dict[str, Any]) -> Imported:
    admission_date = _date_str(row.get("date_s"))
    before_code = str(row.get("before_kbn") or "0")
    if before_code == "0":
        before_status = None
    else:
        before_status = _BEFORE_ADMISSION_STATUS.get(before_code, f"未確認（コード {before_code}）")
    before_facility = _jsonable(row.get("before_kkn_name"))
    recorded_on = admission_date
    care_level = basic.get("care_level")
    if care_level and not basic.get("care_level_in_effect"):
        start = basic.get("care_level_from") or "開始日不明"
        end = basic.get("care_level_until") or "終了日不明"
        care_level = f"{care_level}（有効期間 {start}〜{end}）"
    values = {
        AdmissionImportKey.RESIDENT_ID: basic.get("resident_number"),
        AdmissionImportKey.RESIDENT_NAME: basic.get("name"),
        AdmissionImportKey.ADDRESS: basic.get("address"),
        AdmissionImportKey.CATEGORY: row.get("admission_category"),
        AdmissionImportKey.ADMISSION_DATE: recorded_on,
        AdmissionImportKey.ADMISSION_TIME: _jsonable(row.get("admission_time")),
        AdmissionImportKey.DISCHARGE_DATE: _date_str(row.get("discharge_date")),
        AdmissionImportKey.DISCHARGE_TIME: _jsonable(row.get("discharge_time")),
        AdmissionImportKey.ROOM: row.get("room_name"),
        AdmissionImportKey.CARE_LEVEL: care_level,
        AdmissionImportKey.CARE_LEVEL_RANK: basic.get("care_level_rank"),
        AdmissionImportKey.CARE_LEVEL_IN_EFFECT: basic.get("care_level_in_effect"),
        AdmissionImportKey.BEFORE_STATUS: before_status,
        AdmissionImportKey.BEFORE_FACILITY: before_facility,
    }
    items = {
        key: ImportedValue(
            value=value,
            recorded_on=recorded_on,
            source_label="入所・SS の予定",
            date_kind="入所日",
            status="present" if value not in (None, "") else "empty",
        )
        for key, value in values.items()
    }
    return Imported(
        basic=basic,
        diseases=[],
        items=items,
        external_state={"cancelled": bool(row.get("is_cancelled"))},
    )


def fetch_admission_external_state(ptid: int, record_id: str) -> dict[str, bool]:
    """予定の現在の取消状態を、i-MEDIC の利用履歴IDから読む。"""
    row = _admission_record_rows([(int(ptid), str(record_id))]).get((int(ptid), str(record_id)))
    if row is None:
        raise LookupError("入所・SS の予定が i-MEDIC に見つかりません。")
    return {"cancelled": bool(row.get("is_cancelled"))}


_DAYCARE_WEEKDAY_NAMES = {1: "月", 2: "火", 3: "水", 4: "木", 5: "金", 6: "土"}


def _daycare_start_record_rows(keys: list[tuple[int, str]]) -> dict[tuple[int, str], dict[str, Any]]:
    rows = db.imedic_query(
        "daycare_start_imports.sql",
        ptids=[str(ptid) for ptid, _ in keys],
        record_ids=[str(record_id) for _, record_id in keys],
    )
    return {(int(row["ptid"]), str(row["record_id"])): row for row in rows}


def _daycare_start_schedules(
    pairs: list[tuple[int, dt.date | None]],
) -> dict[tuple[int, dt.date], tuple[list[str], list[str]]]:
    valid_pairs = [(ptid, start_date) for ptid, start_date in dict.fromkeys(pairs) if start_date is not None]
    if not valid_pairs:
        return {}
    rows = db.imedic_query(
        "daycare_start_schedule.sql",
        ptids=[ptid for ptid, _ in valid_pairs],
        start_dates=[start_date for _, start_date in valid_pairs],
    )
    grouped: dict[tuple[int, dt.date], tuple[list[str], list[str]]] = {}
    for row in rows:
        start_date = row.get("start_date")
        if isinstance(start_date, str):
            start_date = dt.date.fromisoformat(start_date[:10])
        if start_date is None:
            continue
        key = (int(row["ptid"]), start_date)
        use_days, bath_days = grouped.setdefault(key, ([], []))
        weekday = _DAYCARE_WEEKDAY_NAMES.get(int(row["weekday"]))
        if not weekday:
            continue
        if weekday not in use_days:
            use_days.append(weekday)
        if row.get("has_bathing") and weekday not in bath_days:
            bath_days.append(weekday)
    return grouped


def _daycare_start_imported(
    row: dict[str, Any],
    basic: dict[str, Any],
    use_days: list[str],
    bath_days: list[str],
) -> Imported:
    start_date = _date_str(row.get("date_s"))
    syurui_cd = str(row.get("syurui_cd") or "")
    care_level = basic.get("care_level")
    if care_level and not basic.get("care_level_in_effect"):
        start = basic.get("care_level_from") or "開始日不明"
        end = basic.get("care_level_until") or "終了日不明"
        care_level = f"{care_level}（有効期間 {start}〜{end}）"
    use_weekdays_text = "・".join(use_days)
    imedic_bathing_text = "・".join(bath_days) if syurui_cd == "16" else ""
    service_category = "介護予防通所リハ" if syurui_cd == "66" else "通所リハ" if syurui_cd == "16" else ""
    values = {
        DaycareStartImportKey.RESIDENT_ID: basic.get("resident_number"),
        DaycareStartImportKey.RESIDENT_NAME: basic.get("name"),
        DaycareStartImportKey.RESIDENT_KANA: basic.get("kana"),
        DaycareStartImportKey.START_DATE: start_date,
        DaycareStartImportKey.SYURUI_CD: syurui_cd,
        DaycareStartImportKey.SERVICE_CATEGORY: service_category,
        DaycareStartImportKey.CARE_LEVEL: care_level,
        DaycareStartImportKey.CARE_LEVEL_RANK: basic.get("care_level_rank"),
        DaycareStartImportKey.USE_WEEKDAYS: use_weekdays_text,
        DaycareStartImportKey.IMEDIC_BATHING_WEEKDAYS: imedic_bathing_text,
    }
    items = {
        key: ImportedValue(
            value=value,
            recorded_on=start_date,
            source_label="デイケアの予定",
            date_kind="利用開始日",
            status="present" if value not in (None, "") else "empty",
        )
        for key, value in values.items()
    }
    warnings: dict[str, str] = {}
    if not use_days:
        warnings[DaycareStartImportKey.USE_WEEKDAYS] = (
            "利用開始日から4週間以内の予定が i-MEDIC に登録されていません。"
        )
    return Imported(
        basic=basic,
        diseases=[],
        items=items,
        warnings=warnings,
        external_state={"cancelled": bool(row.get("is_cancelled"))},
    )


def fetch_daycare_start_imports(keys: list[tuple[int, str]]) -> dict[tuple[int, str], Imported]:
    """デイケア開始予定と、それぞれの利用開始日時点の基本情報・4週間以内の曜日予定をまとめて読む。"""
    keys = [(int(ptid), str(record_id)) for ptid, record_id in dict.fromkeys(keys)]
    if not keys:
        return {}
    records = _daycare_start_record_rows(keys)
    missing = [key for key in keys if key not in records]
    if missing:
        raise LookupError(f"デイケアの開始予定が i-MEDIC に見つかりません（{len(missing)}件）。")

    def as_of(row: dict[str, Any]) -> dt.date | None:
        start_date = _date_str(row.get("date_s"))
        return dt.date.fromisoformat(start_date) if start_date else None

    date_pairs = [(ptid, as_of(records[(ptid, rid)])) for ptid, rid in keys]
    basics = _basic_rows_as_of(date_pairs)
    schedules = _daycare_start_schedules(date_pairs)
    imported = {}
    for key in keys:
        row = records[key]
        start_date = as_of(row)
        basic_row = basics.get((key[0], start_date))
        if basic_row is None:
            raise LookupError("利用者が i-MEDIC に見つかりません。")
        use_days, bath_days = schedules.get((key[0], start_date), ([], [])) if start_date else ([], [])
        imported[key] = _daycare_start_imported(row, _basic_from_row(basic_row, {}), use_days, bath_days)
    return imported


def fetch_daycare_start_import(ptid: int, record_id: str) -> Imported:
    """デイケア開始予定の1件を読み直す。"""
    return fetch_daycare_start_imports([(ptid, record_id)])[(int(ptid), str(record_id))]


def fetch_daycare_start_external_state(ptid: int, record_id: str) -> dict[str, bool]:
    """デイケア開始予定の現在の取消状態を、i-MEDIC の利用履歴IDから読む。"""
    row = _daycare_start_record_rows([(int(ptid), str(record_id))]).get((int(ptid), str(record_id)))
    if row is None:
        raise LookupError("デイケアの開始予定が i-MEDIC に見つかりません。")
    return {"cancelled": bool(row.get("is_cancelled"))}


# 退所後の状況（next_kbn）・通所終了理由（end_reson）。コードの意味は docs/imedic_db.md の表。0 は空欄。
_DISCHARGE_DESTINATION = {
    1: "居宅",
    3: "医療機関入院",
    4: "死亡",
    5: "その他",
    6: "介護老人福祉施設入所",
    7: "介護老人保健施設入所",
    10: "有料老人ホーム",
    11: "認知症高齢者ｸﾞﾙｰﾌﾟﾎｰﾑ",
    12: "ｻｰﾋﾞｽ付き高齢者向け住宅",
}


def _discharge_destination_label(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    code = int(raw)
    if code == 0:
        return None
    return _DISCHARGE_DESTINATION.get(code, f"未確認（コード {code}）")


def _daycare_end_imported(row: dict[str, Any], basic: dict[str, Any]) -> Imported:
    end_date = _date_str(row.get("date_e"))
    values = {
        DaycareEndImportKey.RESIDENT_ID: basic.get("resident_number"),
        DaycareEndImportKey.RESIDENT_NAME: basic.get("name"),
        DaycareEndImportKey.RESIDENT_KANA: basic.get("kana"),
        DaycareEndImportKey.END_DATE: end_date,
        DaycareEndImportKey.END_REASON: _discharge_destination_label(row.get("end_reson")),
    }
    items = {
        key: ImportedValue(
            value=value,
            recorded_on=end_date,
            source_label="デイケアの終了予定",
            date_kind="利用終了日",
            status="present" if value not in (None, "") else "empty",
        )
        for key, value in values.items()
    }
    return Imported(basic=basic, diseases=[], items=items)


def fetch_daycare_end_imports(keys: list[tuple[int, str]]) -> dict[tuple[int, str], Imported]:
    """デイケア終了予定と、それぞれの利用終了日時点の基本情報をまとめて読む。"""
    keys = [(int(ptid), str(record_id)) for ptid, record_id in dict.fromkeys(keys)]
    if not keys:
        return {}
    rows = db.imedic_query(
        "daycare_end_imports.sql",
        ptids=[str(ptid) for ptid, _ in keys],
        record_ids=[str(record_id) for _, record_id in keys],
    )
    records = {(int(row["ptid"]), str(row["record_id"])): row for row in rows}
    missing = [key for key in keys if key not in records]
    if missing:
        raise LookupError(f"デイケアの終了予定が i-MEDIC に見つかりません（{len(missing)}件）。")

    def as_of(row: dict[str, Any]) -> dt.date | None:
        end_date = _date_str(row.get("date_e"))
        return dt.date.fromisoformat(end_date) if end_date else None

    date_pairs = [(ptid, as_of(records[(ptid, rid)])) for ptid, rid in keys]
    basics = _basic_rows_as_of(date_pairs)
    imported = {}
    for key in keys:
        row = records[key]
        end_date = as_of(row)
        basic_row = basics.get((key[0], end_date))
        if basic_row is None:
            raise LookupError("利用者が i-MEDIC に見つかりません。")
        imported[key] = _daycare_end_imported(row, _basic_from_row(basic_row, {}))
    return imported


def fetch_daycare_end_import(ptid: int, record_id: str) -> Imported:
    """デイケア終了予定の1件を読み直す。"""
    return fetch_daycare_end_imports([(ptid, record_id)])[(int(ptid), str(record_id))]


def fetch_discharge_contact_import(ptid: int, record_id: str) -> Imported:
    """退所1件と、退所日時点の利用者情報・病棟を読み直す。有効な長期入所の退所でなければ LookupError。"""
    rows = db.imedic_query("discharge_record.sql", ptid=int(ptid), record_id=str(record_id))
    if not rows:
        raise LookupError("退所の予定が i-MEDIC に見つかりません。")
    row = rows[0]
    discharge_date = row["discharge_date"]
    basic_row = _basic_rows_as_of([(int(ptid), discharge_date)]).get((int(ptid), discharge_date))
    if basic_row is None:
        raise LookupError("利用者が i-MEDIC に見つかりません。")
    basic = _basic_from_row(basic_row, {})
    recorded_on = _date_str(discharge_date)
    values = {
        DischargeContactImportKey.RESIDENT_ID: basic.get("resident_number"),
        DischargeContactImportKey.RESIDENT_NAME: basic.get("name"),
        DischargeContactImportKey.FLOOR: ward_to_floor(row.get("byoutou_name")),
        DischargeContactImportKey.DISCHARGE_DATE: recorded_on,
        DischargeContactImportKey.DISCHARGE_TIME: row.get("discharge_time"),
        DischargeContactImportKey.DESTINATION_KIND: _discharge_destination_label(row["next_kbn"]),
        DischargeContactImportKey.DESTINATION_NAME: row.get("next_facility"),
        DischargeContactImportKey.ADDRESS: basic.get("address"),
    }
    items = {
        key: ImportedValue(
            value=value,
            recorded_on=recorded_on,
            source_label="退所の予定",
            date_kind="退所日",
            status="present" if value not in (None, "") else "empty",
        )
        for key, value in values.items()
    }
    return Imported(basic=basic, diseases=[], items=items)


def fetch_visit_resident(ptid: int) -> Imported:
    """受診予定の利用者氏名・ID・フロアを値ごとの記録日とともに読む。"""
    imported = fetch_visit_residents([ptid]).get(ptid)
    if imported is None:
        raise LookupError("利用者が i-MEDIC に見つかりません。")
    return imported


def fetch_daily_log_counts(floor: str, wards: tuple[str, ...], day: dt.date) -> Imported:
    """施設業務日誌の人数を、そのフロア・その日付の時点で i-MEDIC から数える（取り置かない）。"""
    rows = db.imedic_query("daily_log_counts.sql", wards=list(wards), beddate=day)
    row = rows[0] if rows else {}
    items = {}
    for column in DAILY_LOG_COUNT_COLUMNS:
        count = _int(row.get(column))
        items[daily_log_import_key(column)] = ImportedValue(
            value=count, recorded_on=day.isoformat(), source_label="日次の在所記録", date_kind="基準日",
            status="present" if count is not None else "missing",
        )
    return Imported(basic={"floor": floor}, diseases=[], items=items)


def fetch_visit_ptid_range() -> dict[str, int | None]:
    """利用者ID体系の確認用に、個人情報を含まない件数と範囲だけを読む。"""
    rows = db.imedic_query("visit_ptid_range.sql")
    if not rows:
        return {"count": 0, "min": None, "max": None}
    row = rows[0]
    return {
        "count": _int(row.get("ptid_count")) or 0,
        "min": _int(row.get("min_ptid")),
        "max": _int(row.get("max_ptid")),
    }


def fetch_visit_catalog() -> tuple[list[str], dict[str, list[str]]]:
    rows = db.imedic_query("visit_catalog.sql")
    hospitals: set[str] = set()
    specialties: dict[str, set[str]] = {}
    for row in rows:
        hospital = _jsonable(row.get("hospital_name"))
        specialty = _jsonable(row.get("specialty_name"))
        if not hospital:
            continue
        hospitals.add(hospital)
        if specialty:
            specialties.setdefault(hospital, set()).add(specialty)
    return sorted(hospitals), {name: sorted(values) for name, values in specialties.items()}


def _put(values: dict[str, Any], key: str, value: Any) -> None:
    value = _jsonable(value)
    if value is not None and value != []:
        values[key] = value


def _integer_value(
    key: str, raw: Any, values: dict[str, Any], warnings: dict[str, str],
    limits: dict[str, tuple[int, int]] | None = None,
) -> int | None:
    if _is_missing(raw):
        return None
    value = _int(raw)
    bounds = (limits or {}).get(key)
    if value is not None and bounds and not bounds[0] <= value <= bounds[1]:
        value = None
    if value is None:
        _warning(key, raw, warnings)
        values[key] = None
    return value


def _number_value(
    key: str, raw: Any, values: dict[str, Any], warnings: dict[str, str],
) -> int | float | None:
    if _is_missing(raw):
        return None
    value = _num(raw)
    if key in ZERO_IS_MISSING and value == 0:
        return None
    bounds = NUMBER_LIMITS.get(key)
    if value is not None and bounds and not bounds[0] <= value <= bounds[1]:
        value = None
    if value is None:
        _warning(key, raw, warnings)
        values[key] = None
    return value


def _apply_value_rule(
    rule: dict[str, Any], basic_row: dict[str, Any], import_row: dict[str, Any],
    values: dict[str, Any], reference_values: dict[str, Any], warnings: dict[str, str],
    unreadable_keys: set[str],
) -> None:
    key = rule["key"]
    if key in unreadable_keys and not rule.get("read_when_date_unreadable"):
        return
    row = basic_row if rule.get("row") == "basic" else import_row
    raw = row.get(rule["column"])
    kind = rule["kind"]
    if kind == "raw":
        _put(values, key, raw)
        return
    if kind == "number":
        _put(values, key, _number_value(key, raw, values, warnings))
        return
    if kind == "integer":
        _put(values, key, _integer_value(key, raw, values, warnings, INTEGER_LIMITS))
        return
    if kind == "date":
        if _is_missing(raw):
            return
        value = _date_str(raw)
        if value is None:
            _warning(key, raw, warnings)
            values[key] = None
        else:
            _put(values, key, value)
        return
    if kind == "allowed":
        value = _half(raw)
        value = rule.get("aliases", {}).get(value, value)
        if value is not None and value not in rule["choices"]:
            _warning(key, raw, warnings)
            values[key] = None
        else:
            _put(values, key, value)
        return
    if kind == "choice":
        if _is_missing(raw):
            return
        code = _int(raw)
        mapping = rule["mapping"]
        if code is None or code not in mapping:
            _warning(key, raw, warnings)
            values[key] = None
            return
        value = mapping[code]
        if value in rule.get("reference_values", ()):
            reference_values[key] = value
        else:
            _put(values, key, value)
        return
    if kind == "boolean":
        value = _integer_value(key, raw, values, warnings)
        if value in (0, 1):
            _put(values, key, value == 1)
        elif value is not None:
            _warning(key, raw, warnings)
            values[key] = None
        return
    if kind == "coded":
        if _is_missing(raw):
            return
        code = _int(raw)
        if code is None or code not in rule["valid_codes"]:
            _warning(key, raw, warnings)
            values[key] = None
            return
        if code in rule.get("reference_mapping", {}):
            reference_values[key] = rule["reference_mapping"][code]
        elif code in rule.get("mapping", {}):
            _put(values, key, rule["mapping"][code])
        return
    if kind == "text_code":
        if _is_missing(raw):
            return
        value = rule["mapping"].get(str(raw).strip())
        if value is None:
            _warning(key, raw, warnings)
            values[key] = None
        elif rule.get("reference_all"):
            reference_values[key] = value
        else:
            _put(values, key, value)
        return
    raise ValueError(f"未対応の取り込み変換です: {kind}")


def _apply_bedsore_rule(
    row: dict[str, Any], rule: dict[str, Any], values: dict[str, Any],
    warnings: dict[str, str],
) -> None:
    main_key = rule["main_key"]
    other_key = rule["other_key"]
    raw = row.get(rule["main_column"])
    bedsore = _integer_value(main_key, raw, values, warnings)
    if bedsore is None and not _is_missing(raw):
        values[other_key] = None
        return
    if bedsore not in (None, 0, 1) and not _is_missing(raw):
        _warning(main_key, raw, warnings)
        values[main_key] = None
        values[other_key] = None
        return
    if bedsore == 0:
        values[main_key] = []
        values[other_key] = None
        return
    if bedsore != 1:
        return

    parts: list[str] = []
    other_parts: list[str] = []
    part_unknown = False
    configured_parts = (*rule["standard_parts"], *rule["other_parts"])
    for column, label in configured_parts:
        raw_part = row.get(column)
        flag = _int(raw_part)
        if flag == 1:
            (parts if column in {entry[0] for entry in rule["standard_parts"]} else other_parts).append(label)
        elif not _is_missing(raw_part) and flag not in (0, 1):
            part_unknown = True
    other_flag_raw = row.get(rule["other_flag_column"])
    other_flag = _int(other_flag_raw)
    other_note = row.get(rule["other_note_column"])
    if other_flag == 1 and not _is_missing(other_note):
        other_parts.append(str(other_note).strip())
    elif not _is_missing(other_flag_raw) and other_flag not in (0, 1):
        part_unknown = True
    if part_unknown:
        columns = tuple(column for column, _ in configured_parts) + (rule["other_flag_column"],)
        part_raw = {column: row.get(column) for column in columns}
        part_raw[rule["other_note_column"]] = other_note
        _warning(main_key, part_raw, warnings)
        values[main_key] = None
        values[other_key] = None
        return
    if other_parts:
        _put(values, other_key, "、".join(other_parts))
        parts.append("その他")
    else:
        values[other_key] = None
    _put(values, main_key, parts)


def _apply_elimination_rule(
    row: dict[str, Any], rule: dict[str, Any], values: dict[str, Any],
    warnings: dict[str, str], partial: dict[str, tuple[set[str], set[str]]],
) -> None:
    for column, option, source_rules in rule["values"]:
        raw = row.get(column)
        source_key = source_rules[0][0]
        code = _integer_value(source_key, raw, values, warnings)
        if code is None:
            if not _is_missing(raw):
                for other_source, _ in source_rules[1:]:
                    _warning(other_source, raw, warnings)
                    values[other_source] = None
            continue
        if code not in rule["valid_codes"]:
            for source, _ in source_rules:
                _warning(source, raw, warnings)
                values[source] = None
            continue
        for source, codes in source_rules:
            partial[source] = ({option}, set()) if code in codes else (set(), {option})

    raw = row.get(rule["catheter_column"])
    key = rule["catheter_key"]
    code = _integer_value(key, raw, values, warnings)
    if code in (0, 1):
        _put(values, key, "あり" if code == 1 else "なし")
    elif code is not None:
        _warning(key, raw, warnings)
        values[key] = None


def normalize_import(
    basic_row: dict[str, Any], import_row: dict[str, Any], disease_rows: list[dict[str, Any]],
) -> Imported:
    """i-MEDIC の行をアプリ側の値へ変換する。問い合わせや画面描画には依存しない。"""
    basic_warnings: dict[str, str] = {}
    basic = _basic_from_row(basic_row, basic_warnings)
    values: dict[str, Any] = {}
    reference_values: dict[str, Any] = {}
    warnings: dict[str, str] = {}
    partial: dict[str, tuple[set[str], set[str]]] = {}
    unreadable_keys: set[str] = set()

    for keys, _, _, _, _, measured_date_column, _ in SOURCE_UNITS:
        if measured_date_column is None:
            continue
        raw = import_row.get(measured_date_column)
        if not _is_missing(raw) and _date_str(raw) is None:
            for key in keys:
                if key not in unreadable_keys:
                    _warning(key, raw, warnings)
                values[key] = None
                unreadable_keys.add(key)

    for rule in VALUE_RULES:
        _apply_value_rule(rule, basic_row, import_row, values, reference_values, warnings, unreadable_keys)

    if BEDSORE_RULE["main_key"] not in unreadable_keys:
        _apply_bedsore_rule(import_row, BEDSORE_RULE, values, warnings)
    if ELIMINATION_RULE["catheter_key"] not in unreadable_keys:
        _apply_elimination_rule(import_row, ELIMINATION_RULE, values, warnings, partial)

    diseases: list[dict[str, Any]] = []
    disease_warnings: dict[str, str] = {}
    for row in disease_rows:
        kind = _jsonable(row.get("kind"))
        name = _jsonable(row.get("disease_name"))
        onset_date = _date_str(row.get("onset_date"))
        onset_unknown = kind == "current" and onset_date is not None and onset_date <= _UNKNOWN_DATE_LIMIT.isoformat()
        if not _is_missing(row.get("onset_date")) and onset_date is None:
            _warning("diseases.current", row.get("onset_date"), disease_warnings)
        if _is_missing(row.get("disease_name")):
            _warning("diseases.current" if kind == "current" else "diseases.past", row.get("disease_name"), disease_warnings)
        diseases.append({
            "kind": kind,
            "sequence": _int(row.get("seq")),
            "primary": bool(row.get("is_main")),
            "name": name,
            "onset_date": None if onset_unknown else onset_date,
            "onset_unknown": onset_unknown,
            "onset_text": _jsonable(row.get("onset_text")),
        })

    items: dict[str, ImportedValue] = {}
    for keys, date_column, present_column, label, date_kind, _, _ in SOURCE_UNITS:
        row = basic_row if keys[0] in BASIC_SOURCE_KEYS else import_row
        recorded_on = _date_str(row.get(date_column))
        source_present = bool(row.get(present_column)) or recorded_on is not None
        for key in keys:
            value = values.get(key)
            item_partial = partial.get(key)
            if key in warnings:
                status = "unreadable"
            elif item_partial is not None:
                status = "partial"
            elif key in values and value in (None, []):
                status = "empty"
            elif key in reference_values and value is None:
                status = "reference_only"
            elif key in values and value not in (None, [], ""):
                status = "present"
            elif source_present:
                status = "empty"
            else:
                status = "missing"
            items[key] = ImportedValue(
                value=value,
                recorded_on=recorded_on,
                source_label=label,
                date_kind=date_kind,
                status=status,
                reference_value=reference_values.get(key),
                partial=item_partial,
            )

    return Imported(
        basic=basic, diseases=diseases, items=items, warnings=warnings,
        basic_warnings=basic_warnings, disease_warnings=disease_warnings,
    )


def fetch(
    ptid: int, *, as_of_date: dt.date | None = None, strict_as_of: bool = False,
    age_as_of_date: dt.date | None = None,
) -> Imported:
    basic_row = _fetch_basic_row(
        ptid, as_of_date=as_of_date, strict_as_of=strict_as_of,
        age_as_of_date=age_as_of_date,
    )
    with db.imedic_cursor() as cur:
        import_rows = db.run_sql(
            cur, "summary_import.sql", ptid=ptid, as_of_date=as_of_date,
            as_of_strict=strict_as_of,
        )
        disease_rows = db.run_sql(cur, "summary_diseases.sql", ptid=ptid, as_of_date=as_of_date)
    return normalize_import(basic_row, import_rows[0] if import_rows else {}, disease_rows)


def fetch_discharge_info_event_date(ptid: int) -> dt.date | None:
    """退所という出来事の最新日を返す。在所中・日付未定なら None。"""
    rows = db.imedic_query("discharge_info_event.sql", ptid=ptid)
    value = _date_str(rows[0].get("event_date")) if rows else None
    return dt.date.fromisoformat(value) if value else None


def fetch_discharge_info_import(
    ptid: int, event_date: dt.date | None, as_of_date: dt.date,
) -> Imported:
    """退所情報提供書の新規作成時に、出来事の基準日で有効な記録を読む。"""
    imported = fetch(
        ptid, as_of_date=as_of_date, strict_as_of=True, age_as_of_date=as_of_date,
    )
    imported.basic["discharge_date"] = _date_str(event_date)
    if not imported.basic.get("care_level_in_effect"):
        imported.basic.update({
            "care_level": None, "care_level_code": None, "care_level_rank": None,
            "care_level_from": None, "care_level_until": None,
        })
    imported.items[ImportKey.DISCHARGE_DATE] = ImportedValue(
        value=_date_str(event_date), recorded_on=_date_str(event_date),
        source_label="入退所記録", date_kind="退所日",
        status="present" if event_date else "empty",
    )
    care_is_current = bool(imported.basic.get("care_level_in_effect"))
    for key, basic_key in (
        (DischargeImportKey.CARE_LEVEL_FROM, "care_level_from"),
        (DischargeImportKey.CARE_LEVEL_UNTIL, "care_level_until"),
        (DischargeImportKey.CARE_APPLICATION_DATE, "care_application_date"),
    ):
        value = imported.basic.get(basic_key) if care_is_current else None
        imported.items[key] = ImportedValue(
            value=value, recorded_on=as_of_date.isoformat(),
            source_label="介護保険認定", date_kind="基準日を含む有効期間",
            status="present" if value else "empty",
        )

    contexts = db.imedic_query(
        "discharge_info_context.sql", ptid=ptid, as_of_date=as_of_date,
    )
    context = contexts[0] if contexts else {}
    family_date = _date_str(context.get("make_ymd"))
    is_primary_caregiver = imported.basic.get("keyperson_primary_caregiver") is True
    family_living_together = (
        True if str(context.get("dokyo_kbn")) == "1"
        else False if str(context.get("dokyo_kbn")) == "2" else None
    )
    profile_values = {
        DischargeImportKey.FAMILY_NAME: imported.basic.get("key_person_name") if is_primary_caregiver else None,
        DischargeImportKey.FAMILY_RELATIONSHIP: imported.basic.get("key_person_relationship") if is_primary_caregiver else None,
        DischargeImportKey.FAMILY_AGE: context.get("kazoku_age") if is_primary_caregiver else None,
        DischargeImportKey.FAMILY_LIVING_TOGETHER: family_living_together if is_primary_caregiver else None,
        DischargeImportKey.FAMILY_PHONE: imported.basic.get("key_person_phone_1") if is_primary_caregiver else None,
    }
    for key, value in profile_values.items():
        source_label = "家族構成" if key in (
            DischargeImportKey.FAMILY_AGE, DischargeImportKey.FAMILY_LIVING_TOGETHER,
        ) else "利用者基本情報"
        recorded_on = family_date if source_label == "家族構成" else None
        imported.items[key] = ImportedValue(
            value=_jsonable(value), recorded_on=recorded_on,
            source_label=source_label, date_kind="登録日" if recorded_on else "現在値",
            status="present" if not _is_missing(value) else "missing",
        )
    hospitalization = db.imedic_query(
        "discharge_info_hospitalizations.sql", ptid=ptid, as_of_date=as_of_date,
    )
    hospital = hospitalization[0] if hospitalization else {}
    count = _int(hospital.get("hospitalization_count")) or 0
    hospital_values = {
        DischargeImportKey.HOSPITALIZED: "あり" if count else None,
        DischargeImportKey.HOSPITAL_FREQUENCY: "１回" if count == 1 else "２回以上" if count > 1 else None,
        DischargeImportKey.HOSPITAL_FROM: _date_str(hospital.get("hospitalization_from")),
        DischargeImportKey.HOSPITAL_UNTIL: _date_str(hospital.get("hospitalization_until")),
    }
    for key, value in hospital_values.items():
        imported.items[key] = ImportedValue(
            value=value,
            recorded_on=_date_str(hospital.get("hospitalization_until")),
            source_label="LIFE 科学的介護", date_kind="過去半年の記録",
            status="present" if not _is_missing(value) else "missing",
        )
    return imported
