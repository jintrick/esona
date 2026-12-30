"""腎機能低下時の抗菌薬・抗ウイルス薬の用法用量一覧、CCr 読み取り、および警告判定。

用法用量一覧（表・注記・資料名・改訂年月）はこのモジュールに 1 か所だけ定義し、
利用者のページの警告と根拠のページ（/renal-dose-guide/）の両方で使用する。
"""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.importer import CcrRecord, Prescription, UnreadablePrescription


@dataclass(frozen=True)
class CcrParseResult:
    value: float
    value_text: str
    quote: str


# 元の文字列と文字インデックスを 1 対 1 で一致させるため、長さが変わる NFKC は使わない。
_TRANS_MAP: dict[int, int] = {0x3000: 0x0020}
for _code in range(0xFF01, 0xFF5F):
    _half = _code - 0xFEE0
    if ord("A") <= _half <= ord("Z"):
        _half += 32
    _TRANS_MAP[_code] = _half
for _code in range(ord("A"), ord("Z") + 1):
    _TRANS_MAP[_code] = _code + 32

_TERM_RE = re.compile(r"(?<![a-z])(?:ccre|ccr)(?![a-z])|クレアチニンクリアランス|ｸﾚｱﾁﾆﾝｸﾘｱﾗﾝｽ")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_PARENS_RE = re.compile(r"\([^)]*\)")
_OTHER_LAB_RE = re.compile(r"[a-z]+|クレアチニン|血清|尿素|推算|クリアランス|体重")


def parse_ccr_from_text(text: str) -> CcrParseResult | None:
    """経過記録の本文から CCr の値と引用文を読み取る。複数ある場合は最後の記載を返す。"""
    if not text:
        return None
    norm = text.translate(_TRANS_MAP)
    last_result: CcrParseResult | None = None
    for match in _TERM_RE.finditer(norm):
        term_start, term_end = match.start(), match.end()
        line_end = len(text)
        for sep in ("。", "\r", "\n"):
            idx = text.find(sep, term_end)
            if idx != -1 and idx < line_end:
                line_end = idx
        tail_norm = norm[term_end:line_end]
        num_match = _NUM_RE.search(tail_norm)
        if num_match is None:
            continue
        between = _PARENS_RE.sub("", tail_norm[: num_match.start()])
        if _OTHER_LAB_RE.search(between):
            continue
        value_text = num_match.group(0)
        quote = text[term_start:line_end].strip()
        last_result = CcrParseResult(
            value=float(value_text),
            value_text=value_text,
            quote=quote,
        )
    return last_result


@dataclass(frozen=True)
class RegimenRule:
    condition_label: str
    matches: Callable[[float], bool]
    dosage: str
    is_highest: bool = False


@dataclass(frozen=True)
class PurposeRule:
    purpose: str | None
    regimens: tuple[RegimenRule, ...]


@dataclass(frozen=True)
class DrugGuideEntry:
    prefix7: str
    drug_name: str
    standard_spec: str
    standard_prefix9: tuple[str, ...]
    purposes: tuple[PurposeRule, ...]
    missing_below_10_note: str | None = None


MAIN_GUIDE_TITLE = "腎機能低下時における抗菌薬・抗ウイルス薬の用法用量一覧（2026年6月、2026年12月改訂）"
MAIN_GUIDE_NOTES: tuple[str, ...] = (
    "※1 施設内では原則1日2回（1日2000mg）から開始、症例によって3回（1日3000mg）から、としている。",
    "※2 予防投与中にインフルエンザ陽性となった場合は、予防が無効と判断し、治療の用法用量及び治療期間に切り替える。",
)

PERAMIVIR_GUIDE_TITLE = "ラピアクタの腎機能に応じた用法用量（薬剤科、2024年1月26日）"
PERAMIVIR_GUIDE_NOTES: tuple[str, ...] = (
    "※ ラピアクタ1瓶=15mL。処方は表記のV数でお願いします。",
    "※※ ＜参考＞インフルエンザが重症化しやすいハイリスク群: 慢性呼吸器疾患（喘息、慢性閉塞性肺疾患=COPDなど）、"
    "慢性心疾患、糖尿病などの代謝性疾患、腎機能障害、免疫不全状態（自己免疫疾患、ステロイド内服など）、"
    "重症筋無力症など、妊婦、乳幼児、高齢者、肥満など",
)


DRUG_GUIDES: tuple[DrugGuideEntry, ...] = (
    DrugGuideEntry(
        prefix7="6132005",
        drug_name="セファクロル",
        standard_spec="250mg/Cap",
        standard_prefix9=("6132005M1",),
        purposes=(
            PurposeRule(
                purpose=None,
                regimens=(
                    RegimenRule("CCr≧50", lambda c: c >= 50, "1回1～2Cap 1日3回", is_highest=True),
                    RegimenRule("CCr10~50", lambda c: 10 <= c < 50, "1回1Cap 1日3回"),
                    RegimenRule("CCr<10", lambda c: c < 10, "1回1Cap 1日2回"),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6132016",
        drug_name="セフカペン",
        standard_spec="100mg/錠",
        standard_prefix9=("6132016F2",),
        purposes=(
            PurposeRule(
                purpose=None,
                regimens=(
                    RegimenRule("CCr≧50", lambda c: c >= 50, "1回1錠 1日3回", is_highest=True),
                    RegimenRule("CCr10~50", lambda c: 10 <= c < 50, "1回1錠 1日2回"),
                    RegimenRule("CCr<10", lambda c: c < 10, "1回1錠 1日1回"),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6149003",
        drug_name="クラリスロマイシン",
        standard_spec="200mg/錠",
        standard_prefix9=("6149003F2",),
        purposes=(
            PurposeRule(
                purpose=None,
                regimens=(
                    RegimenRule("CCr≧50", lambda c: c >= 50, "1回1錠 1日2回", is_highest=True),
                    RegimenRule("CCr10~50", lambda c: 10 <= c < 50, "1回1錠 1日1～2回"),
                    RegimenRule("CCr<10", lambda c: c < 10, "1回1錠 1日1回"),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6152005",
        drug_name="ミノサイクリン",
        standard_spec="100mg/錠",
        standard_prefix9=("6152005F2", "6152005M2"),
        purposes=(
            PurposeRule(
                purpose=None,
                regimens=(
                    RegimenRule("すべての区分", lambda _c: True, "1回1錠 1日1～2回", is_highest=True),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6139504",
        drug_name="ユナスピン",
        standard_spec="3g/V",
        standard_prefix9=("6139504F3", "6139504G2"),
        purposes=(
            PurposeRule(
                purpose=None,
                regimens=(
                    RegimenRule("CCr≧50", lambda c: c >= 50, "1回1V 1日2～4回", is_highest=True),
                    RegimenRule("CCr10~50", lambda c: 10 <= c < 50, "1回1V 1日2回"),
                    RegimenRule("CCr<10", lambda c: c < 10, "1回1V 1日1回"),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6132419",
        drug_name="セフトリアキソン",
        standard_spec="1g/V",
        standard_prefix9=("6132419F2", "6132419G1"),
        purposes=(
            PurposeRule(
                purpose=None,
                regimens=(
                    RegimenRule("CCr≧50 と CCr10~50", lambda c: c >= 10, "1回1～2V 1日1～2回", is_highest=True),
                    RegimenRule("CCr<10", lambda c: c < 10, "1回1～2V 1日1回"),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6241013",
        drug_name="レボフロキサシン",
        standard_spec="500mg/錠",
        standard_prefix9=("6241013F3", "6241013F5", "6241013F7"),
        purposes=(
            PurposeRule(
                purpose=None,
                regimens=(
                    RegimenRule("CCr>50", lambda c: c > 50, "1回1錠 1日1回", is_highest=True),
                    RegimenRule(
                        "20≦CCr≦50",
                        lambda c: 20 <= c <= 50,
                        "初日 1回1錠 1日1回、2日目から 1回0.5錠 1日1回",
                    ),
                    RegimenRule(
                        "CCr<20",
                        lambda c: c < 20,
                        "初日 1回1錠 1日1回、3日目から 1回0.5錠 2日に1回",
                    ),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6290100",
        drug_name="バクトラミン",
        standard_spec="",
        standard_prefix9=("6290100F2",),
        purposes=(
            PurposeRule(
                purpose=None,
                regimens=(
                    RegimenRule("CCr>30", lambda c: c > 30, "1回2錠 1日2回", is_highest=True),
                    RegimenRule("15≦CCr≦30", lambda c: 15 <= c <= 30, "1回1錠 1日2回"),
                    RegimenRule("CCr<15", lambda c: c < 15, "投与しないことが望ましいが、するとしたら 1回2錠 1日1回"),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6250019",
        drug_name="バラシクロビル",
        standard_spec="500mg/錠",
        standard_prefix9=("6250019F1", "6250019F2"),
        purposes=(
            PurposeRule(
                purpose="単純疱疹",
                regimens=(
                    RegimenRule("CCr≧30", lambda c: c >= 30, "1回1錠 1日2回 5日間", is_highest=True),
                    RegimenRule("CCr<30", lambda c: c < 30, "1回1錠 1日1回 5日間"),
                ),
            ),
            PurposeRule(
                purpose="帯状疱疹",
                regimens=(
                    RegimenRule("CCr>50", lambda c: c > 50, "1回2錠 1日3回※1 7日間", is_highest=True),
                    RegimenRule("30≦CCr<50", lambda c: 30 <= c < 50, "1回2錠 1日2回 7日間"),
                    RegimenRule("10≦CCr<30", lambda c: 10 <= c < 30, "1回2錠 1日1回 7日間"),
                    RegimenRule("CCr<10", lambda c: c < 10, "1回1錠 1日1回 7日間"),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6250021",
        drug_name="タミフル",
        standard_spec="75mg/Cap",
        standard_prefix9=("6250021M1",),
        purposes=(
            PurposeRule(
                purpose="治療",
                regimens=(
                    RegimenRule("CCr>30", lambda c: c > 30, "1回1Cap 1日2回 5日間", is_highest=True),
                    RegimenRule("10<CCr≦30", lambda c: 10 < c <= 30, "1回1Cap 1日1回 5日間"),
                    RegimenRule("CCr≦10", lambda c: c <= 10, "1回1Cap 単回投与（1Cap飲ませたら終了）"),
                ),
            ),
            PurposeRule(
                purpose="予防",
                regimens=(
                    RegimenRule("CCr>30", lambda c: c > 30, "1回1Cap 1日1回 7～10日間", is_highest=True),
                    RegimenRule("10<CCr≦30", lambda c: 10 < c <= 30, "1回1Cap 2日に1回 7～10日間"),
                    RegimenRule("CCr≦10", lambda c: c <= 10, "1回1Cap 単回投与（1Cap飲ませたら終了）"),
                ),
            ),
        ),
    ),
    DrugGuideEntry(
        prefix7="6250405",
        drug_name="ラピアクタ",
        standard_spec="150mgバイアル（15mL）",
        standard_prefix9=("6250405A1",),
        purposes=(
            PurposeRule(
                purpose="通常の場合",
                regimens=(
                    RegimenRule("CCr≧50", lambda c: c >= 50, "300mg（2V；30mL）", is_highest=True),
                    RegimenRule("30≦CCr<50", lambda c: 30 <= c < 50, "100mg（0.7V；10mL）"),
                    RegimenRule("10≦CCr<30", lambda c: 10 <= c < 30, "50mg（0.3V；5mL）"),
                ),
            ),
            PurposeRule(
                purpose="重症化する恐れのある場合",
                regimens=(
                    RegimenRule("CCr≧50", lambda c: c >= 50, "600mg（4V；60mL）", is_highest=True),
                    RegimenRule("30≦CCr<50", lambda c: 30 <= c < 50, "200mg（1.3V；20mL）"),
                    RegimenRule("10≦CCr<30", lambda c: 10 <= c < 30, "100mg（0.7V；10mL）"),
                ),
            ),
        ),
        missing_below_10_note="一覧に CCr 10 未満の用量の記載がありません。",
    ),
)

_GUIDE_BY_PREFIX7: dict[str, DrugGuideEntry] = {entry.prefix7: entry for entry in DRUG_GUIDES}

# 用法用量一覧ページ用（表1 と 表2 を分ける）
MAIN_GUIDE_ROWS: tuple[tuple[str, str, tuple[RegimenRule, ...]], ...] = tuple(
    (
        f"{entry.drug_name}{('（' + p.purpose + '）') if p.purpose else ''}"
        f"{'※2' if entry.drug_name == 'タミフル' and p.purpose == '治療' else ''}"
        f"{(' ' + entry.standard_spec) if entry.standard_spec else ''}",
        p.purpose or "",
        p.regimens,
    )
    for entry in DRUG_GUIDES
    if entry.prefix7 != "6250405"
    for p in entry.purposes
)

_PERAMIVIR_GUIDE = _GUIDE_BY_PREFIX7["6250405"]
PERAMIVIR_GUIDE_ROWS: tuple[tuple[str, str, str], ...] = tuple(
    (normal.condition_label, normal.dosage, severe.dosage)
    for normal, severe in zip(
        _PERAMIVIR_GUIDE.purposes[0].regimens,
        _PERAMIVIR_GUIDE.purposes[1].regimens,
        strict=True,
    )
)


@dataclass(frozen=True)
class DrugWarning:
    prescription: Prescription
    guide_entry: DrugGuideEntry
    spec_note: str | None
    dosage_summary: str


@dataclass(frozen=True)
class UnreadableTargetDrug:
    prescription: UnreadablePrescription
    guide_entry: DrugGuideEntry


@dataclass(frozen=True)
class RenalDoseWarnings:
    ccr: CcrRecord
    is_stale: bool
    warnings: tuple[DrugWarning, ...]
    unreadable_targets: tuple[UnreadableTargetDrug, ...]

    @property
    def has_any(self) -> bool:
        return bool(self.warnings or self.unreadable_targets)


def _one_year_later(d: dt.date) -> dt.date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:
        return d.replace(year=d.year + 1, day=28)


def is_ccr_stale(recorded_date: dt.date, today: dt.date) -> bool:
    """記載日から 1 年以上経過しているか（ちょうど 1 年後の応当日を含む）。"""
    return today >= _one_year_later(recorded_date)


def _matching_regimens(entry: DrugGuideEntry, purpose: PurposeRule, ccr_value: float) -> list[RegimenRule]:
    matched = [r for r in purpose.regimens if r.matches(ccr_value)]
    # バラシクロビル（帯状疱疹）の CCr 50 は一覧のどの区分にも該当しないため、両方の用量を表示する。
    if not matched and entry.prefix7 == "6250019" and purpose.purpose == "帯状疱疹" and ccr_value == 50:
        return [r for r in purpose.regimens if r.condition_label in ("CCr>50", "30≦CCr<50")]
    return matched


def _evaluate_entry_dosage(entry: DrugGuideEntry, ccr_value: float) -> str | None:
    """警告が必要なら用法・用量の説明文を返す。不要なら None。"""
    if entry.missing_below_10_note and ccr_value < 10:
        return entry.missing_below_10_note

    purpose_matches: list[tuple[PurposeRule, list[RegimenRule]]] = []
    needs_reduction = False
    for purpose in entry.purposes:
        matched = _matching_regimens(entry, purpose, ccr_value)
        purpose_matches.append((purpose, matched))
        if any(not r.is_highest for r in matched):
            needs_reduction = True

    if not needs_reduction:
        return None

    parts: list[str] = []
    for purpose, matched in purpose_matches:
        if not matched:
            continue
        if len(matched) == 1:
            dosage_text = matched[0].dosage
        else:
            dosage_text = " / ".join(f"{r.condition_label}: {r.dosage}" for r in matched)
        if purpose.purpose:
            parts.append(f"{purpose.purpose} {dosage_text}")
        else:
            parts.append(dosage_text)
    return "、".join(parts)


def is_active_prescription(p: Prescription, today: dt.date) -> bool:
    """本日が服用期間に含まれる、または本日より後に開始する有効な処方かどうか。"""
    if p.is_eye_drops:
        return False
    if p.end_date is not None:
        return p.end_date >= today
    return p.start_date >= today


def evaluate_warnings(
    ccr: CcrRecord | None,
    prescriptions: Sequence[Prescription],
    unreadable: Sequence[UnreadablePrescription],
    today: dt.date,
) -> RenalDoseWarnings | None:
    """警告対象がある場合は RenalDoseWarnings を返す。無ければ None。"""
    if ccr is None:
        return None

    warnings: list[DrugWarning] = []
    for p in prescriptions:
        if not is_active_prescription(p, today):
            continue
        code = p.drug_price_code or ""
        if len(code) < 7:
            continue
        entry = _GUIDE_BY_PREFIX7.get(code[:7])
        if entry is None:
            continue
        dosage_summary = _evaluate_entry_dosage(entry, ccr.value)
        if dosage_summary is None:
            continue
        spec_note: str | None = None
        if entry.standard_spec and len(code) >= 9 and code[:9] not in entry.standard_prefix9:
            spec_note = f"一覧の用量は {entry.standard_spec} のものです"
        warnings.append(
            DrugWarning(
                prescription=p,
                guide_entry=entry,
                spec_note=spec_note,
                dosage_summary=dosage_summary,
            )
        )

    unreadable_targets: list[UnreadableTargetDrug] = []
    for u in unreadable:
        code = u.drug_price_code or ""
        if len(code) < 7:
            continue
        entry = _GUIDE_BY_PREFIX7.get(code[:7])
        if entry is None:
            continue
        if _evaluate_entry_dosage(entry, ccr.value) is None:
            continue
        unreadable_targets.append(UnreadableTargetDrug(prescription=u, guide_entry=entry))

    if not warnings and not unreadable_targets:
        return None

    return RenalDoseWarnings(
        ccr=ccr,
        is_stale=is_ccr_stale(ccr.recorded_date, today),
        warnings=tuple(warnings),
        unreadable_targets=tuple(unreadable_targets),
    )
