"""One form definition with its form-specific presentation and business rules."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from collections.abc import Mapping
from typing import Any

from app import config
from app.forms.definition import FormDefinition, FormHooks
from app.forms.errors import FormErrors
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import (
    PrintCell,
    PrintControl,
    PrintField,
    PrintGroup,
    PrintItem,
    PrintLine,
    PrintNoteList,
    PrintSection,
)
from app.forms.printing import display, era_month, field_text, unchecked_line

SPECIFIED_DISEASE = FormSchema(
    key="specified_disease",
    title="所定疾患施設療養費",
    revised="2024年4月1日",
    fields=(
        FieldDefinition(key="doctor_name", label="医師名", maxlen=40),
        FieldDefinition(
            key="disease_name",
            label="病名",
            kind="choice",
            options=("尿路感染症", "肺炎", "帯状疱疹", "蜂窩織炎", "慢性心不全の増悪"),
        ),
        FieldDefinition(key="diagnosis_date", label="診断日", kind="date"),
        FieldDefinition(key="treatment_from", label="治療期間 開始", kind="date"),
        FieldDefinition(key="treatment_to", label="治療期間 終了", kind="date"),
        FieldDefinition(key="report_month", label="対象報告年月", kind="calculated"),
        FieldDefinition(
            key="drug_1",
            label="投薬1",
            kind="choice",
            options=(
                "クラリスロマイシン錠２００ｍｇ",
                "セファクロルカプセル２５０ｍｇ",
                "セフカペンピボキシル塩酸塩錠１００ｍｇ",
                "レボフロキサシン錠５００ｍｇ",
                "レボフロキサシン錠２５０ｍｇ",
                "ミノサイクリン塩酸塩錠１００ｍｇ",
                "バクトラミン配合錠",
                "バラシクロビル錠５００ｍｇ",
                "フラジール内服錠２５０ｍｇ",
            ),
        ),
        FieldDefinition(
            key="drug_1_days", label="投薬1 投与日数", kind="calculated", unit="日分"
        ),
        FieldDefinition(
            key="drug_1_delay", label="投薬1 開始日遅延", kind="number", unit="日"
        ),
        FieldDefinition(key="drug_1_period", label="投薬1 投与期間", kind="calculated"),
        FieldDefinition(
            key="drug_2",
            label="投薬2",
            kind="choice",
            options=(
                "クラリスロマイシン錠２００ｍｇ",
                "セファクロルカプセル２５０ｍｇ",
                "セフカペンピボキシル塩酸塩錠１００ｍｇ",
                "レボフロキサシン錠５００ｍｇ",
                "レボフロキサシン錠２５０ｍｇ",
                "ミノサイクリン塩酸塩錠１００ｍｇ",
                "バクトラミン配合錠",
                "バラシクロビル錠５００ｍｇ",
                "フラジール内服錠２５０ｍｇ",
            ),
        ),
        FieldDefinition(
            key="drug_2_days", label="投薬2 投与日数", kind="calculated", unit="日分"
        ),
        FieldDefinition(
            key="drug_2_delay", label="投薬2 開始日遅延", kind="number", unit="日"
        ),
        FieldDefinition(key="drug_2_period", label="投薬2 投与期間", kind="calculated"),
        FieldDefinition(
            key="urine_test", label="尿検査（ウロペーパー） 実施", kind="check"
        ),
        FieldDefinition(
            key="urine_blood",
            label="尿検査（ウロペーパー） 潜血",
            kind="choice",
            options=("－", "＋", "＋＋", "＋＋＋"),
        ),
        FieldDefinition(
            key="urine_leukocyte",
            label="尿検査（ウロペーパー） 白血球",
            kind="choice",
            options=("－", "＋", "＋＋", "＋＋＋"),
        ),
        FieldDefinition(
            key="urine_protein",
            label="尿検査（ウロペーパー） 蛋白",
            kind="choice",
            options=("－", "＋", "＋＋", "＋＋＋"),
        ),
        FieldDefinition(key="blood_test", label="血液検査", kind="check"),
        FieldDefinition(key="blood_test_note", label="血液検査の内容", maxlen=255),
        FieldDefinition(key="other_test", label="その他検査", kind="check"),
        FieldDefinition(key="other_test_note", label="その他検査の内容", maxlen=255),
        FieldDefinition(
            key="lactec_d_used", label="ラクテックD 500ml 実施", kind="check"
        ),
        FieldDefinition(
            key="lactec_d_amount",
            label="ラクテックD 500ml 本数",
            kind="number",
            unit="本/日",
        ),
        FieldDefinition(
            key="lactec_d_days",
            label="ラクテックD 500ml 日数",
            kind="number",
            unit="日間",
        ),
        FieldDefinition(
            key="lactec_d_delay",
            label="ラクテックD 500ml 開始日遅延",
            kind="number",
            unit="日",
        ),
        FieldDefinition(
            key="lactec_d_period", label="ラクテックD 500ml 期間", kind="calculated"
        ),
        FieldDefinition(key="lactec_used", label="ラクテック 500ml 実施", kind="check"),
        FieldDefinition(
            key="lactec_amount",
            label="ラクテック 500ml 本数",
            kind="number",
            unit="本/日",
        ),
        FieldDefinition(
            key="lactec_days", label="ラクテック 500ml 日数", kind="number", unit="日間"
        ),
        FieldDefinition(
            key="lactec_delay",
            label="ラクテック 500ml 開始日遅延",
            kind="number",
            unit="日",
        ),
        FieldDefinition(
            key="lactec_period", label="ラクテック 500ml 期間", kind="calculated"
        ),
        FieldDefinition(
            key="ceftriaxone_used",
            label="生食100ml＋セフトリアキソンNa 実施",
            kind="check",
        ),
        FieldDefinition(
            key="ceftriaxone_amount",
            label="生食100ml＋セフトリアキソンNa 量",
            kind="number",
            unit="g/日",
        ),
        FieldDefinition(
            key="ceftriaxone_days",
            label="生食100ml＋セフトリアキソンNa 日数",
            kind="number",
            unit="日間",
        ),
        FieldDefinition(
            key="ceftriaxone_delay",
            label="生食100ml＋セフトリアキソンNa 開始日遅延",
            kind="number",
            unit="日",
        ),
        FieldDefinition(
            key="ceftriaxone_period",
            label="生食100ml＋セフトリアキソンNa 期間",
            kind="calculated",
        ),
        FieldDefinition(key="unasyn_used", label="ユナスピン 実施", kind="check"),
        FieldDefinition(
            key="unasyn_amount", label="ユナスピン 量", kind="number", unit="g"
        ),
        FieldDefinition(
            key="unasyn_times", label="ユナスピン 回数", kind="number", unit="回/日"
        ),
        FieldDefinition(
            key="unasyn_days", label="ユナスピン 日数", kind="number", unit="日間"
        ),
        FieldDefinition(
            key="unasyn_delay", label="ユナスピン 開始日遅延", kind="number", unit="日"
        ),
        FieldDefinition(
            key="unasyn_period", label="ユナスピン 期間", kind="calculated"
        ),
        FieldDefinition(
            key="other_infusion_used", label="点滴その他 実施", kind="check"
        ),
        FieldDefinition(key="other_infusion_note", label="点滴その他 内容", maxlen=255),
        FieldDefinition(key="oxygen_used", label="酸素 実施", kind="check"),
        FieldDefinition(key="oxygen_flow", label="酸素 流量", kind="number", unit="ℓ"),
        FieldDefinition(
            key="oxygen_device",
            label="酸素 デバイス",
            kind="choice",
            options=("マスク", "カニューラ"),
        ),
        FieldDefinition(key="nebulizer_used", label="ネブライザー 実施", kind="check"),
        FieldDefinition(
            key="nebulizer_times",
            label="ネブライザー 回数",
            kind="number",
            unit="回/日",
        ),
        FieldDefinition(
            key="nebulizer_days", label="ネブライザー 日数", kind="number", unit="日間"
        ),
        FieldDefinition(
            key="nebulizer_saline", label="ネブライザー 生食", kind="number", unit="ml"
        ),
        FieldDefinition(
            key="nebulizer_bisolvon",
            label="ネブライザー ビソルボン",
            kind="number",
            unit="ml",
        ),
        FieldDefinition(
            key="nebulizer_benetolin",
            label="ネブライザー ベネトリン",
            kind="number",
            unit="ml",
        ),
        FieldDefinition(
            key="other_procedure_used", label="処置その他 実施", kind="check"
        ),
        FieldDefinition(
            key="other_procedure_note", label="処置その他 内容", maxlen=255
        ),
        FieldDefinition(key="written_on", label="記載 記載日", kind="date"),
        FieldDefinition(
            key="writer_floor",
            label="記載 フロア",
            kind="choice",
            options=("1F", "2F", "3F", "4F"),
        ),
        FieldDefinition(key="writer", label="記載 記載者", maxlen=40),
    ),
)

INPUT_LAYOUT = (
        Section(
            "診断・治療",
            (
                Group(
                    "医師名",
                    (Control("doctor_name", size="m"),),
                    key="doctor",
                ),
                Group(
                    "病名",
                    (Control("disease_name"),),
                    key="disease",
                ),
                Group(
                    "診断日",
                    (Control("diagnosis_date"),),
                    key="diagnosis-date",
                ),
                Group(
                    "治療期間",
                    (
                        Control("treatment_from", short="開始"),
                        Control("treatment_to", short="終了"),
                    ),
                    key="treatment-period",
                ),
                Group(
                    "対象報告年月",
                    (Control("report_month"),),
                    key="report-month",
                ),
            ),
            key="diagnosis-and-treatment",
        ),
        Section(
            "投薬",
            (
                Group(
                    "投薬1",
                    (
                        Control(
                            "drug_1",
                            size="l",
                            option_groups=(
                                ("抗菌薬（内服）", (0, 1, 2, 3, 4, 5)),
                                ("特定感染症治療薬（内服）", (6, 7, 8)),
                            ),
                        ),
                        Control("drug_1_days", short="投与日数"),
                        Control("drug_1_delay", short="開始日遅延", size="s"),
                        Control("drug_1_period", short="投与期間"),
                    ),
                    key="drug-1",
                ),
                Group(
                    "投薬2",
                    (
                        Control(
                            "drug_2",
                            size="l",
                            option_groups=(
                                ("抗菌薬（内服）", (0, 1, 2, 3, 4, 5)),
                                ("特定感染症治療薬（内服）", (6, 7, 8)),
                            ),
                        ),
                        Control("drug_2_days", short="投与日数"),
                        Control("drug_2_delay", short="開始日遅延", size="s"),
                        Control("drug_2_period", short="投与期間"),
                    ),
                    key="drug-2",
                ),
            ),
            key="medication",
        ),
        Section(
            "検査",
            (
                Group(
                    "尿検査（ウロペーパー）",
                    (
                        Control("urine_test", short="実施"),
                        Control("urine_blood", short="潜血"),
                        Control("urine_leukocyte", short="白血球"),
                        Control("urine_protein", short="蛋白"),
                    ),
                    key="urine-test",
                ),
                Group(
                    "血液検査",
                    (Control("blood_test"),),
                    key="blood-test",
                ),
                Group(
                    "血液検査の内容",
                    (Control("blood_test_note"),),
                    key="blood-test-note",
                ),
                Group(
                    "その他検査",
                    (Control("other_test"),),
                    key="other-test",
                ),
                Group(
                    "その他検査の内容",
                    (Control("other_test_note"),),
                    key="other-test-note",
                ),
            ),
            key="tests",
        ),
        Section(
            "点滴",
            (
                Group(
                    "ラクテックD 500ml",
                    (
                        Control("lactec_d_used", short="実施"),
                        Control("lactec_d_amount", short="本数"),
                        Control("lactec_d_days", short="日数"),
                        Control("lactec_d_delay", short="開始日遅延"),
                        Control("lactec_d_period", short="期間"),
                    ),
                    key="lactec-d",
                ),
                Group(
                    "ラクテック 500ml",
                    (
                        Control("lactec_used", short="実施"),
                        Control("lactec_amount", short="本数"),
                        Control("lactec_days", short="日数"),
                        Control("lactec_delay", short="開始日遅延"),
                        Control("lactec_period", short="期間"),
                    ),
                    key="lactec",
                ),
                Group(
                    "生食100ml＋セフトリアキソンNa",
                    (
                        Control("ceftriaxone_used", short="実施"),
                        Control("ceftriaxone_amount", short="量"),
                        Control("ceftriaxone_days", short="日数"),
                        Control("ceftriaxone_delay", short="開始日遅延"),
                        Control("ceftriaxone_period", short="期間"),
                    ),
                    key="ceftriaxone",
                ),
                Group(
                    "ユナスピン",
                    (
                        Control("unasyn_used", short="実施"),
                        Control("unasyn_amount", short="量"),
                        Control("unasyn_times", short="回数"),
                        Control("unasyn_days", short="日数"),
                        Control("unasyn_delay", short="開始日遅延"),
                        Control("unasyn_period", short="期間"),
                    ),
                    key="unasyn",
                ),
                Group(
                    "点滴その他",
                    (
                        Control("other_infusion_used", short="実施"),
                        Control("other_infusion_note", short="内容"),
                    ),
                    key="other-infusion",
                ),
            ),
            key="infusions",
        ),
        Section(
            "処置",
            (
                Group(
                    "酸素",
                    (
                        Control("oxygen_used", short="実施"),
                        Control("oxygen_flow", short="流量"),
                        Control("oxygen_device", short="デバイス"),
                    ),
                    key="oxygen",
                ),
                Group(
                    "ネブライザー",
                    (
                        Control("nebulizer_used", short="実施"),
                        Control("nebulizer_times", short="回数"),
                        Control("nebulizer_days", short="日数"),
                        Control("nebulizer_saline", short="生食"),
                        Control("nebulizer_bisolvon", short="ビソルボン"),
                        Control("nebulizer_benetolin", short="ベネトリン"),
                    ),
                    key="nebulizer",
                ),
                Group(
                    "処置その他",
                    (
                        Control("other_procedure_used", short="実施"),
                        Control("other_procedure_note", short="内容"),
                    ),
                    key="other-procedure",
                ),
            ),
            key="procedures",
        ),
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
    )
def _format_period(values: Mapping[str, Any], fields: Mapping[str, PrintField]) -> PrintLine:
    start = display(fields["treatment_from"], values.get("treatment_from"))
    end = display(fields["treatment_to"], values.get("treatment_to"))
    if not (start or end):
        return PrintLine(())
    # 期間は開始と終了の組なので、片方が空でも両方の欄を置く。
    return PrintLine((PrintCell("treatment_from", start), PrintCell("treatment_to", end)))


def _period_cells(prefix: str, period: tuple[str, str] | None) -> tuple[PrintCell, ...]:
    if not period:
        return ()
    return (
        PrintCell(f"{prefix}_period_from", period[0], "開始", derived=True),
        PrintCell(f"{prefix}_period_to", period[1], "終了", derived=True),
    )


def _format_drug(prefix: str):
    def _formatter(values: Mapping[str, Any], fields: Mapping[str, PrintField]) -> list[PrintItem]:
        drug = values.get(prefix)
        if not drug:
            return []
        days = field_text(fields[f"{prefix}_days"], values)
        items: list[PrintItem] = [PrintCell(prefix, str(drug), "薬剤名")]
        if period_cells := _period_cells(prefix, _drug_period(values, prefix)):
            items.append(PrintLine(period_cells, name="期間"))
        if days:
            items.append(PrintCell(f"{prefix}_days", days, "日数"))
        return items

    return _formatter


def _format_urine_test(values: Mapping[str, Any], fields: Mapping[str, PrintField]) -> PrintLine:
    if not values.get("urine_test"):
        return unchecked_line("urine_test", values, fields)
    return PrintLine(tuple(
        PrintCell(key, text, fields[key].short)
        for key in ("urine_blood", "urine_leukocyte", "urine_protein")
        if (text := field_text(fields[key], values))
    ))


def _format_checked_note(flag_key: str, note_key: str, *, show_done: bool = False):
    """内容があれば内容の欄を、無くて show_done なら実施の欄に状態の文字を出す。"""
    def _formatter(values: Mapping[str, Any], fields: Mapping[str, PrintField]) -> PrintLine:
        if not values.get(flag_key):
            return unchecked_line(flag_key, values, fields)
        if note := field_text(fields[note_key], values).strip():
            return PrintLine((PrintCell(note_key, note),))
        return PrintLine((PrintCell(flag_key, fields[flag_key].checked),) if show_done else ())

    return _formatter


def _done(used_key: str, fields: Mapping[str, PrintField], cells: list[PrintCell]) -> PrintLine:
    """内容の欄が1つも無ければ、実施の欄に状態の文字を出す。"""
    return PrintLine(tuple(cells) or (PrintCell(used_key, fields[used_key].checked),))


def _format_infusion(prefix: str):
    def _formatter(values: Mapping[str, Any], fields: Mapping[str, PrintField]) -> PrintLine:
        used_key = f"{prefix}_used"
        if not values.get(used_key):
            return unchecked_line(used_key, values, fields)
        cells: list[PrintCell] = []
        if amount := field_text(fields[f"{prefix}_amount"], values):
            cells.append(PrintCell(f"{prefix}_amount", amount))
        cells.extend(_period_cells(prefix, _infusion_period(values, prefix)))
        return _done(used_key, fields, cells)

    return _formatter


def _format_unasyn(values: Mapping[str, Any], fields: Mapping[str, PrintField]) -> PrintLine:
    if not values.get("unasyn_used"):
        return unchecked_line("unasyn_used", values, fields)
    cells: list[PrintCell] = []
    if amount := field_text(fields["unasyn_amount"], values):
        cells.append(PrintCell("unasyn_amount", amount))
    if times := field_text(fields["unasyn_times"], values):
        cells.append(PrintCell("unasyn_times", times))
    cells.extend(_period_cells("unasyn", _infusion_period(values, "unasyn")))
    return _done("unasyn_used", fields, cells)


def _format_oxygen(values: Mapping[str, Any], fields: Mapping[str, PrintField]) -> PrintLine:
    if not values.get("oxygen_used"):
        return unchecked_line("oxygen_used", values, fields)
    cells: list[PrintCell] = []
    if flow := field_text(fields["oxygen_flow"], values):
        cells.append(PrintCell("oxygen_flow", flow))
    if device := field_text(fields["oxygen_device"], values):
        cells.append(PrintCell("oxygen_device", device))
    return _done("oxygen_used", fields, cells)


def _format_nebulizer(values: Mapping[str, Any], fields: Mapping[str, PrintField]) -> PrintLine:
    if not values.get("nebulizer_used"):
        return unchecked_line("nebulizer_used", values, fields)
    cells: list[PrintCell] = []
    for key, name in (
        ("nebulizer_times", ""),
        ("nebulizer_days", ""),
        ("nebulizer_saline", "生食"),
        ("nebulizer_bisolvon", "ビソルボン"),
        ("nebulizer_benetolin", "ベネトリン"),
    ):
        if text := field_text(fields[key], values):
            cells.append(PrintCell(key, text, name))
    return _done("nebulizer_used", fields, cells)


PRINT_LAYOUT = (
        PrintSection(
            "算定要件",
            notes=(
                PrintNoteList(
                    (
                        "所定疾患施設療養費（Ⅰ）239単位（1日1回、連続する7日を限度とする）",
                        "所定疾患施設療養費（Ⅱ）480単位（1日1回、連続する10日を限度とする）",
                    ),
                ),
                PrintNoteList(
                    (
                        "肺炎等により治療を必要とする状態となった入所者に対し、治療管理として投薬、検査、注射、処置等が行われた場合に算定する。",
                        "緊急時施設療養費と同時に算定することはできない。",
                        "肺炎、尿路感染症、帯状疱疹、蜂窩織炎　の４つが対象となる状態である。",
                        "肺炎及び尿路感染症については、検査を実施した場合のみ算定できる。",
                        "診療録に次の記載が必要である。【診断名】【診断日】【診断の根拠】【実施した投薬/検査/注射/処置の内容等】（医療機関で実施したものも含む）",
                        "所定疾患施設療養費（Ⅱ）の算定に当たっては、医師が感染症対策に関する内容を含む研修を受講している、または感染症対策に関する十分な経験を有していなければならない。",
                    ),
                    bulleted=True,
                ),
            ),
            key="billing-requirements",
        ),
        PrintSection(
            "診断・治療",
            (
                PrintGroup("医師名", (PrintControl("doctor_name"),), key="doctor"),
                PrintGroup("病名", (PrintControl("disease_name"),), key="diagnosis-name"),
                PrintGroup("診断日", (PrintControl("diagnosis_date"),), key="diagnosis-day"),
                PrintGroup(
                    "治療期間",
                    (
                        PrintControl("treatment_from", short="開始"),
                        PrintControl("treatment_to", short="終了"),
                    ),
                    formatter=_format_period,
                    key="treatment-period",
                ),
            ),
            key="diagnosis-and-treatment",
        ),
        PrintSection(
            "投薬",
            (
                PrintGroup(
                    "",
                    (
                        PrintControl("drug_1"),
                        PrintControl("drug_1_days", short="投与日数"),
                        PrintControl("drug_1_delay", short="開始日遅延"),
                        PrintControl("drug_1_period", short="投与期間"),
                    ),
                    formatter=_format_drug("drug_1"),
                    key="medication-1",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("drug_2"),
                        PrintControl("drug_2_days", short="投与日数"),
                        PrintControl("drug_2_delay", short="開始日遅延"),
                        PrintControl("drug_2_period", short="投与期間"),
                    ),
                    formatter=_format_drug("drug_2"),
                    key="medication-2",
                ),
            ),
            key="medication",
        ),
        PrintSection(
            "検査",
            (
                PrintGroup(
                    "尿検査（ウロペーパー）",
                    (
                        PrintControl("urine_test", short="実施"),
                        PrintControl("urine_blood", short="潜血"),
                        PrintControl("urine_leukocyte", short="白血球"),
                        PrintControl("urine_protein", short="蛋白"),
                    ),
                    formatter=_format_urine_test,
                    key="urine-examination",
                ),
                PrintGroup(
                    "血液検査",
                    (PrintControl("blood_test", checked="実施"), PrintControl("blood_test_note")),
                    formatter=_format_checked_note("blood_test", "blood_test_note", show_done=True),
                    key="blood-examination",
                ),
                PrintGroup(
                    "",
                    (PrintControl("other_test"), PrintControl("other_test_note")),
                    formatter=_format_checked_note("other_test", "other_test_note"),
                    key="other-examinations",
                ),
            ),
            key="tests",
        ),
        PrintSection(
            "点滴",
            (
                PrintGroup(
                    "ラクテックD 500ml",
                    (
                        PrintControl("lactec_d_used", short="実施"),
                        PrintControl("lactec_d_amount", short="本数"),
                        PrintControl("lactec_d_days", short="日数"),
                        PrintControl("lactec_d_delay", short="開始日遅延"),
                        PrintControl("lactec_d_period", short="期間"),
                    ),
                    formatter=_format_infusion("lactec_d"),
                    key="infusion-lactec-d",
                ),
                PrintGroup(
                    "ラクテック 500ml",
                    (
                        PrintControl("lactec_used", short="実施"),
                        PrintControl("lactec_amount", short="本数"),
                        PrintControl("lactec_days", short="日数"),
                        PrintControl("lactec_delay", short="開始日遅延"),
                        PrintControl("lactec_period", short="期間"),
                    ),
                    formatter=_format_infusion("lactec"),
                    key="infusion-lactec",
                ),
                PrintGroup(
                    "生食100ml＋セフトリアキソンNa",
                    (
                        PrintControl("ceftriaxone_used", short="実施"),
                        PrintControl("ceftriaxone_amount", short="量"),
                        PrintControl("ceftriaxone_days", short="日数"),
                        PrintControl("ceftriaxone_delay", short="開始日遅延"),
                        PrintControl("ceftriaxone_period", short="期間"),
                    ),
                    formatter=_format_infusion("ceftriaxone"),
                    key="infusion-saline-ceftriaxone",
                ),
                PrintGroup(
                    "ユナスピン",
                    (
                        PrintControl("unasyn_used", short="実施"),
                        PrintControl("unasyn_amount", short="量"),
                        PrintControl("unasyn_times", short="回数"),
                        PrintControl("unasyn_days", short="日数"),
                        PrintControl("unasyn_delay", short="開始日遅延"),
                        PrintControl("unasyn_period", short="期間"),
                    ),
                    formatter=_format_unasyn,
                    key="infusion-unasyn",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("other_infusion_used", short="実施"),
                        PrintControl("other_infusion_note", short="内容"),
                    ),
                    formatter=_format_checked_note("other_infusion_used", "other_infusion_note"),
                    key="infusion-other",
                ),
            ),
            key="infusions",
        ),
        PrintSection(
            "処置",
            (
                PrintGroup(
                    "酸素",
                    (
                        PrintControl("oxygen_used", short="実施"),
                        PrintControl("oxygen_flow", short="流量"),
                        PrintControl("oxygen_device", short="デバイス"),
                    ),
                    formatter=_format_oxygen,
                    key="oxygen-therapy",
                ),
                PrintGroup(
                    "ネブライザー",
                    (
                        PrintControl("nebulizer_used", short="実施"),
                        PrintControl("nebulizer_times", short="回数"),
                        PrintControl("nebulizer_days", short="日数"),
                        PrintControl("nebulizer_saline", short="生食"),
                        PrintControl("nebulizer_bisolvon", short="ビソルボン"),
                        PrintControl("nebulizer_benetolin", short="ベネトリン"),
                    ),
                    formatter=_format_nebulizer,
                    key="nebulizer",
                ),
                PrintGroup(
                    "",
                    (
                        PrintControl("other_procedure_used", short="実施"),
                        PrintControl("other_procedure_note", short="内容"),
                    ),
                    formatter=_format_checked_note("other_procedure_used", "other_procedure_note"),
                    key="other-procedures",
                ),
            ),
            key="procedures",
        ),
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
    )
SOURCE_KEYS = {}
CARRY_OVERRIDES = {
        "doctor_name": "none",
        "diagnosis_date": "none",
        "treatment_from": "none",
        "treatment_to": "none",
        "report_month": "none",
        "drug_1_days": "none",
        "drug_1_delay": "none",
        "drug_1_period": "none",
        "drug_2_days": "none",
        "drug_2_delay": "none",
        "drug_2_period": "none",
        "lactec_d_amount": "none",
        "lactec_d_days": "none",
        "lactec_d_delay": "none",
        "lactec_d_period": "none",
        "lactec_amount": "none",
        "lactec_days": "none",
        "lactec_delay": "none",
        "lactec_period": "none",
        "ceftriaxone_amount": "none",
        "ceftriaxone_days": "none",
        "ceftriaxone_delay": "none",
        "ceftriaxone_period": "none",
        "unasyn_amount": "none",
        "unasyn_times": "none",
        "unasyn_days": "none",
        "unasyn_delay": "none",
        "unasyn_period": "none",
        "nebulizer_days": "none",
        "written_on": "none",
        "writer_floor": "none",
        "writer": "none",
    }

_ANTIBIOTICS_ORAL = (
    "クラリスロマイシン錠２００ｍｇ", "セファクロルカプセル２５０ｍｇ",
    "セフカペンピボキシル塩酸塩錠１００ｍｇ", "レボフロキサシン錠５００ｍｇ",
    "レボフロキサシン錠２５０ｍｇ", "ミノサイクリン塩酸塩錠１００ｍｇ",
)
DISEASE_DRUGS: dict[str, tuple[str, ...]] = {
    "帯状疱疹": ("バラシクロビル錠５００ｍｇ",),
    "肺炎": _ANTIBIOTICS_ORAL,
    "尿路感染症": (*_ANTIBIOTICS_ORAL, "バクトラミン配合錠"),
    "蜂窩織炎": (*_ANTIBIOTICS_ORAL, "バクトラミン配合錠"),
    "慢性心不全の増悪": (),   # 投薬は算定対象外（requirement_errors で拒否する）
}

_INFUSION_OR_OXYGEN_DISEASES = frozenset({"慢性心不全の増悪"})
_TEST_REQUIRED_DISEASES = frozenset({"肺炎", "尿路感染症"})
_INFUSION_USED_KEYS = (
    "lactec_d_used", "lactec_used", "ceftriaxone_used", "unasyn_used", "other_infusion_used", "oxygen_used",
)
_TEST_USED_KEYS = ("urine_test", "blood_test", "other_test")
_MAX_TREATMENT_DAYS = 7


_DAY_FIELDS = {
    "drug_1_delay", "drug_2_delay",
    "lactec_d_days", "lactec_d_delay", "lactec_days", "lactec_delay",
    "ceftriaxone_days", "ceftriaxone_delay", "unasyn_days", "unasyn_delay",
    "nebulizer_days", "nebulizer_times", "unasyn_times",
}

_PERIOD_FIELDS = {
    "lactec_d_days", "lactec_d_delay", "lactec_days", "lactec_delay",
    "ceftriaxone_days", "ceftriaxone_delay", "unasyn_days", "unasyn_delay",
    "nebulizer_days",
}


def _date(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _number(value: Any, default: int = 0) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return int(number) if math.isfinite(number) and number.is_integer() else default


def _ymd(value: dt.date | None) -> str:
    return f"{value.year}/{value.month}/{value.day}" if value else ""


def _date_after(value: dt.date, days: int) -> dt.date:
    return value + dt.timedelta(days=days)


def initialize(values: dict[str, Any], today: dt.date | None = None) -> None:
    """新規記録の治療期間を初期化する。前回の期間は carry=none で除外済み。"""
    today = today or dt.date.today()
    if values.get("diagnosis_date"):
        values["treatment_from"] = values["diagnosis_date"]
    values.setdefault("treatment_to", today.isoformat())


def _drug_period(values: Mapping[str, Any], prefix: str) -> tuple[str, str] | None:
    start = _date(values.get("treatment_from"))
    end = _date(values.get("treatment_to"))
    if not (start and end and end >= start):
        return None
    delay = _number(values.get(f"{prefix}_delay"))
    try:
        return _ymd(_date_after(start, delay)), _ymd(_date_after(end, delay))
    except OverflowError:
        return None


def _infusion_period(values: Mapping[str, Any], prefix: str) -> tuple[str, str] | None:
    start = _date(values.get("treatment_from"))
    end = _date(values.get("treatment_to"))
    if not (start and end):
        return None
    delay = _number(values.get(f"{prefix}_delay"))
    days = _number(values.get(f"{prefix}_days"))
    try:
        treatment_start = _date_after(start, delay)
        treatment_end = end if days == 0 else _date_after(treatment_start, days - 1)
        return _ymd(treatment_start), _ymd(treatment_end)
    except OverflowError:
        return None


def calculate(values: dict[str, Any], today: dt.date | None = None) -> dict[str, Any]:
    """入力値から表示専用の報告年月、投薬日数・各実施期間を求める。"""
    today = today or dt.date.today()
    start = _date(values.get("treatment_from"))
    end = _date(values.get("treatment_to"))
    inclusive_days = (end - start).days + 1 if start and end and end >= start else None
    result: dict[str, Any] = {"report_month": era_month(_date(values.get("diagnosis_date")))}

    for number in (1, 2):
        prefix = f"drug_{number}"
        result[f"{prefix}_days"] = inclusive_days if inclusive_days is not None else ""
        period = _drug_period(values, prefix)
        result[f"{prefix}_period"] = f"{period[0]} ～ {period[1]}" if period else ""

    for key in ("lactec_d", "lactec", "ceftriaxone", "unasyn"):
        period = _infusion_period(values, key)
        result[f"{key}_period"] = f"{period[0]} ～ {period[1]}" if period else ""
    return result


def with_calculated(values: dict[str, Any], today: dt.date | None = None) -> dict[str, Any]:
    return {**values, **calculate(values, today)}


def disease_drugs_json() -> str:
    """入力画面の警告が読む、病名ごとの目安。表の正本は DISEASE_DRUGS の1か所だけ。"""
    return json.dumps({k: list(v) for k, v in DISEASE_DRUGS.items()}, ensure_ascii=False)


def requirement_errors(values: dict[str, Any]) -> FormErrors:
    """算定要件に関わる入力の不備（保存を止める）。医師の判断に関わる薬剤の目安は含めない。

    - 慢性心不全の増悪では投薬を算定しない: 投薬1・2のいずれかに入力があれば、その欄にエラー。
    - 慢性心不全の増悪では点滴（その他を含む）か酸素が必要: 無ければ病名の欄にエラー。
      ネブライザー・処置その他は数えない。
    - 肺炎・尿路感染症では尿・血液・その他の検査が必要: 無ければ尿検査の欄にエラー。
    - 治療期間は連続7日まで（開始日・終了日を含む日数）: 超えれば終了日の欄にエラー。
    """
    errors = FormErrors()
    disease = str(values.get("disease_name") or "")
    if disease in _INFUSION_OR_OXYGEN_DISEASES:
        for number in (1, 2):
            if values.get(f"drug_{number}"):
                errors.add_error(f"drug_{number}", "慢性心不全の増悪では投薬は算定対象外です。薬剤を外してください。")
        if not any(values.get(key) for key in _INFUSION_USED_KEYS):
            errors.add_error("disease_name", "慢性心不全の増悪では、点滴（その他を含む）か酸素の実施が必要です。")
    if disease in _TEST_REQUIRED_DISEASES and not any(values.get(key) for key in _TEST_USED_KEYS):
        errors.add_error("urine_test", "この病名では、尿検査・血液検査・その他検査のいずれかが必要です。")
    start, end = _date(values.get("treatment_from")), _date(values.get("treatment_to"))
    if start and end and end >= start and (end - start).days + 1 > _MAX_TREATMENT_DAYS:
        errors.add_error("treatment_to", f"治療期間は連続{_MAX_TREATMENT_DAYS}日までです。")
    return errors


def validate(values: dict[str, Any]) -> FormErrors:
    """期間計算の前提となる数値と日付、および算定要件を検証する。"""
    errors = FormErrors()
    for key, value in values.items():
        if not key.endswith(("_days", "_delay", "_amount", "_times", "_flow", "_saline",
                             "_bisolvon", "_benetolin")) or value in (None, ""):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            errors.add_error(key, "数値で入力してください。")
            continue
        if not math.isfinite(number) or number < 0:
            errors.add_error(key, "0以上の有限な数値を入力してください。")
        elif (key in _DAY_FIELDS or key in _PERIOD_FIELDS) and not number.is_integer():
            errors.add_error(key, "日数・遅延日数は整数で入力してください。")
    start, end = _date(values.get("treatment_from")), _date(values.get("treatment_to"))
    if start and end and end < start:
        errors.add_error("treatment_to", "治療期間の終了日は開始日以降にしてください。")
    elif start and end:
        for number in (1, 2):
            key = f"drug_{number}_delay"
            try:
                delay = _number(values.get(key))
                _date_after(start, delay)
                _date_after(end, delay)
            except OverflowError:
                errors.add_error(key, "日付の範囲を超える遅延日数は指定できません。")
        for key in ("lactec_d", "lactec", "ceftriaxone", "unasyn"):
            delay = _number(values.get(f"{key}_delay"))
            try:
                procedure_start = _date_after(start, delay)
            except OverflowError:
                errors.add_error(f"{key}_delay", "日付の範囲を超える遅延日数は指定できません。")
                continue
            days = _number(values.get(f"{key}_days"))
            if days:
                try:
                    _date_after(procedure_start, days - 1)
                except OverflowError:
                    errors.add_error(f"{key}_days", "日付の範囲を超える日数は指定できません。")
    errors.extend(requirement_errors(values))
    return errors


def initialize_new(values: dict[str, Any], origin: dict[str, str], operator: dict[str, Any] | None) -> None:
    if operator and operator.get("doctor") is True:
        values["doctor_name"] = operator["display_name"]
        origin["doctor_name"] = "imedic"
    else:
        values["doctor_name"] = config.specified_disease_doctor_name()
    initialize(values)

def input_context() -> dict[str, Any]:
    return {"disease_drugs": disease_drugs_json()}


FORM = FormDefinition(
    schema=SPECIFIED_DISEASE,
    slug="specified_disease",
    print_title="所定疾患施設療養費　対象者報告",
    print_title_field="report_month",
    print_callout_field="disease_name",
    input_sections=INPUT_LAYOUT,
    print_sections=PRINT_LAYOUT,
    print_stylesheets=("css/pages/print-specified_disease.css",),
    carry_overrides=CARRY_OVERRIDES,
    hooks=FormHooks(
        initialize=initialize_new,
        validate=validate,
        prepare_values=with_calculated,
        input_context=input_context,
    ),
    input_note="診断日を入力すると治療開始日に初期値が入ります。治療期間の変更に応じて投薬日数・期間も計算します。",
    input_scripts=("js/specified-disease.js",),
    # 年齢は保存時のスナップショットではなく、表示・印刷時点の年齢を優先する。
    current_basic_fields=("age",),
)
