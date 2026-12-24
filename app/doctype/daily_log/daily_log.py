"""施設業務日誌（1フロア・1日分）。記録は利用者ではなく「フロアと日付」ごとに1件（ADR 0022）。

i-MEDIC から数えられる人数は取り込み値として入り、職員が直せる。看護処置等の人数は、看護処置状況の
割り当てから新規作成のときに入る（ADR 0020）。受診状況・外出外泊・転入転出は、職員が可変行に入力する（#68 で取り込む）。
"""
from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app import config, importer, nursing_care_schedule
from app.forms.definition import FormDefinition, FormHooks
from app.doctype.daily_log.access_mapping import ACCESS_MIGRATION
from app.forms.errors import FormErrors
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section
from app.forms.print_layout import PrintNode
from app.forms.printing import format_print_date
from app.nursing_care_schedule import PROCEDURES

FORM_KEY = "daily_log"
# 印刷の様式にある行の枠の数。入力の行数には上限が無い。
PRINT_ROWS = 5

# 人数の欄: (項目キー = sql/daily_log_counts.sql の列名, 項目名)
COUNT_FIELDS = (
    ("total", "入所者総数"),
    ("admit_male", "入所 男"), ("admit_female", "入所 女"),
    ("stay_male", "ショートステイ 男"), ("stay_female", "ショートステイ 女"),
    ("care_support1", "要支援1"), ("care_support2", "要支援2"),
    ("care_level1", "要介護1"), ("care_level2", "要介護2"), ("care_level3", "要介護3"),
    ("care_level4", "要介護4"), ("care_level5", "要介護5"), ("care_applying", "申請中"),
    ("moved_in_facility", "入所"), ("moved_out_facility", "退所"),
    ("transfer_in", "転入"), ("transfer_out", "転出"),
    ("rescue_stretcher", "担送"), ("rescue_wheelchair", "護送"), ("rescue_walking", "独歩"),
    ("bedridden_j1", "J1"), ("bedridden_j2", "J2"), ("bedridden_a1", "A1"), ("bedridden_a2", "A2"),
    ("bedridden_b1", "B1"), ("bedridden_b2", "B2"), ("bedridden_c1", "C1"), ("bedridden_c2", "C2"),
    ("dementia_none", "自立"), ("dementia_1", "Ⅰ"), ("dementia_2a", "Ⅱa"), ("dementia_2b", "Ⅱb"),
    ("dementia_3a", "Ⅲa"), ("dementia_3b", "Ⅲb"), ("dementia_4", "Ⅳ"), ("dementia_m", "Ｍ"),
)
COUNT_KEYS = tuple(key for key, _label in COUNT_FIELDS)
LABELS = dict(COUNT_FIELDS)

STAFF_FIELDS = ("nurse_staff", "care_staff")
PROCEDURE_KEYS = {number: f"procedure_{number}" for number in PROCEDURES}
VISIT_KINDS = ("定期", "臨時")
OUTING_KINDS = ("外出", "外泊")
TRANSFER_KINDS = ("転入", "転出")


def _row_fields(kind_label: str, kinds: tuple[str, ...], *columns: tuple[str, str]) -> tuple[FieldDefinition, ...]:
    return (
        FieldDefinition("kind", kind_label, "choice", options=kinds),
        *(FieldDefinition(key, label, maxlen=255) for key, label in (("room", "居室"), ("resident", "利用者名"), *columns)),
    )


# 可変行の区分: (項目キー, 区分名, 1行分の欄)
ROW_TABLES = (
    ("visit", "受診状況", _row_fields("定期/臨時", VISIT_KINDS,
                                     ("hospital", "受診医療機関"), ("department", "診療科"), ("result", "結果"))),
    ("outing", "外出・外泊", _row_fields("外出/外泊", OUTING_KINDS, ("period", "期間"))),
    ("transfer", "転入・転出", _row_fields("転入/転出", TRANSFER_KINDS, ("destination", "転入・転出先"))),
)
CALCULATED_KEYS = (
    "care_weighted_total", "nurse_per_staff", "care_per_staff",
    "visit_regular_count", "visit_temporary_count", "outing_count", "overnight_count",
)

FIELDS: tuple[FieldDefinition, ...] = (
    FieldDefinition("floor", "フロア", "calculated", input_visible=False),
    FieldDefinition("log_date", "日付", "calculated", input_visible=False),
    FieldDefinition("manager_care", "責任者 介護", maxlen=40),
    FieldDefinition("manager_nursing", "責任者 看護", maxlen=40),
    FieldDefinition("nurse_staff", "看護スタッフ数", "number", unit="名"),
    FieldDefinition("care_staff", "介護スタッフ数", "number", unit="名"),
    FieldDefinition("recreation", "レクリエーション・行事・その他", "textarea", maxlen=255, rows=4),
    *(FieldDefinition(key, label, "number", unit="名") for key, label in COUNT_FIELDS),
    FieldDefinition("care_weighted_total", "介護度加重合計", "calculated", unit="点"),
    FieldDefinition("nurse_per_staff", "看護一人当たり", "calculated", unit="点"),
    FieldDefinition("care_per_staff", "介護一人当たり", "calculated", unit="点"),
    FieldDefinition("visit_regular_count", "受診 定期の件数", "calculated"),
    FieldDefinition("visit_temporary_count", "受診 臨時の件数", "calculated"),
    FieldDefinition("outing_count", "外出の件数", "calculated"),
    FieldDefinition("overnight_count", "外泊の件数", "calculated"),
    *(FieldDefinition(prefix, title, "rows", row_fields=row_fields) for prefix, title, row_fields in ROW_TABLES),
    *(
        FieldDefinition(PROCEDURE_KEYS[number], f"看護処置 {name}", "number", unit="名")
        for number, name in PROCEDURES.items()
    ),
)
SCHEMA = FormSchema(key=FORM_KEY, title="施設業務日誌", revised="", fields=FIELDS)

# 介護度加重合計の重み（要介護N × N の2乗）
_WEIGHTS = (("care_level1", 1), ("care_level2", 4), ("care_level3", 9), ("care_level4", 16), ("care_level5", 25))


def _number(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except ArithmeticError:
        return None


def _plain(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def _per_staff(total: Decimal | None, staff: Decimal | None) -> int | float | None:
    if total is None or staff is None or staff == 0:
        return None
    return _plain((total / staff).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def calculate(values: dict[str, Any]) -> dict[str, Any]:
    """入力値から求める欄。保存・印刷に入り、入力画面では打つ間に同じ式で求め直す（static/js/daily-log.js）。"""
    levels = [_number(values.get(key)) for key, _weight in _WEIGHTS]
    weighted = None if all(level is None for level in levels) else sum(
        (level or Decimal(0)) * weight for level, (_key, weight) in zip(levels, _WEIGHTS, strict=True)
    )
    result: dict[str, Any] = {
        "care_weighted_total": None if weighted is None else _plain(weighted),
        "nurse_per_staff": _per_staff(weighted, _number(values.get("nurse_staff"))),
        "care_per_staff": _per_staff(weighted, _number(values.get("care_staff"))),
    }
    for key, prefix, kind in (
        ("visit_regular_count", "visit", "定期"), ("visit_temporary_count", "visit", "臨時"),
        ("outing_count", "outing", "外出"), ("overnight_count", "outing", "外泊"),
    ):
        result[key] = sum(row.get("kind") == kind for row in values.get(prefix) or ())
    return result


def with_calculated(values: dict[str, Any]) -> dict[str, Any]:
    """計算欄を加え、記載日の列には日誌の日付を入れる。何度通しても同じ結果になる。"""
    return {**values, **calculate(values), "written_on": values.get("log_date")}


def validate_input(values: dict[str, Any]) -> FormErrors:
    """入力画面からの登録・更新だけで断る。Access からの移行は、設定に無いフロアの行も移す。"""
    errors = FormErrors()
    floor = values.get("floor")
    if floor is not None and floor not in config.daily_log_floors():
        errors.add_error("floor", "設定にないフロアです。")
    return errors


def validate(values: dict[str, Any]) -> FormErrors:
    errors = FormErrors()
    for key in (*COUNT_KEYS, *STAFF_FIELDS, *PROCEDURE_KEYS.values()):
        value = _number(values.get(key))
        if value is None:
            continue
        if value < 0:
            errors.add_error(key, "0以上で入力してください。")
        elif key not in STAFF_FIELDS and value != value.to_integral_value():   # スタッフ数は 1.5 のような小数を許す
            errors.add_error(key, "整数で入力してください。")
    return errors


def print_extras(values: dict[str, Any]) -> dict[str, str]:
    """印刷の値。日付の部分と、0 も欄に出すための数の文字。配置や装飾は行わない。"""
    day = values.get("log_date")
    extras = {
        "print.era_year": format_print_date(day, "era_year"),
        "print.month": format_print_date(day, "month"),
        "print.day": format_print_date(day, "day"),
        "print.weekday_name": format_print_date(day, "weekday_name"),
    }
    for key in (*COUNT_KEYS, *STAFF_FIELDS, *PROCEDURE_KEYS.values(), *CALCULATED_KEYS):
        value = values.get(key)
        extras[key] = "" if value is None or value == "" else str(value)
    return extras


def fetch_import(floor: str, wards: tuple[str, ...], day: dt.date) -> importer.Imported:
    return importer.fetch_daily_log_counts(floor, wards, day)


def fetch_procedure_defaults(wards: tuple[str, ...], day: dt.date) -> dict[str, int]:
    """看護処置等の初期値。その日付の曜日の割り当てを、フロアの病棟の現在の在所者について数える。"""
    counts = nursing_care_schedule.count_floor_procedures(day.isoweekday(), importer.fetch_resident_directory(), wards)
    return {PROCEDURE_KEYS[number]: count for number, count in counts.items()}


# ---------------------------------------------------------------------------
# 入力画面の配置。区分と並びは印刷様式の順。
# ---------------------------------------------------------------------------
def _controls(*keys: str) -> tuple[Control, ...]:
    return tuple(Control(key) for key in keys)


def _group(key: str, label: str, *keys: str) -> Group:
    return Group(label, _controls(*keys), key=key)


# 可変行の欄の幅。書いていない欄は既定の幅。
_ROW_SIZES = {"room": "xs", "resident": "s", "hospital": "m", "department": "s"}


def _row_columns(row_fields: tuple[FieldDefinition, ...]) -> tuple[Control, ...]:
    return tuple(Control(field.key, size=_ROW_SIZES.get(field.key, "")) for field in row_fields)


_ROW_COLUMNS = {prefix: _row_columns(row_fields) for prefix, _, row_fields in ROW_TABLES}

INPUT_LAYOUT = (
    Section("責任者", (_group("managers", "責任者", "manager_care", "manager_nursing"),), key="managers"),
    Section("入所者数・要介護度", (
        _group("total", "入所者総数", "total"),
        _group("admit", "入所", "admit_male", "admit_female"),
        _group("stay", "ショートステイ", "stay_male", "stay_female"),
        _group("care-levels", "要介護度", "care_support1", "care_support2", "care_level1", "care_level2",
               "care_level3", "care_level4", "care_level5", "care_applying"),
        _group("care-weighted-total", "介護度加重合計", "care_weighted_total"),
    ), key="population-and-care"),
    Section("入退所等人数・救護区分・寝たきり度", (
        _group("movement", "入退所等人数", "moved_in_facility", "moved_out_facility", "transfer_in", "transfer_out"),
        _group("rescue", "救護区分", "rescue_stretcher", "rescue_wheelchair", "rescue_walking"),
        _group("bedridden", "障害高齢者の日常生活自立度（寝たきり度）", "bedridden_j1", "bedridden_j2", "bedridden_a1",
               "bedridden_a2", "bedridden_b1", "bedridden_b2", "bedridden_c1", "bedridden_c2"),
    ), key="movement-and-adl"),
    Section("認知度・フロアの負担の度合い", (
        _group("dementia", "認知症高齢者の日常生活自立度（認知度）", "dementia_none", "dementia_1", "dementia_2a", "dementia_2b",
               "dementia_3a", "dementia_3b", "dementia_4", "dementia_m"),
        _group("staff", "スタッフ数", "nurse_staff", "care_staff"),
        _group("burden-per-staff", "スタッフ一人当たりの介護度加重合計", "nurse_per_staff", "care_per_staff"),
    ), key="dementia-and-staff"),
    Section("レクリエーション・行事・その他", (_group("recreation", "レクリエーション・行事・その他", "recreation"),), key="recreation-section"),
    *(
        Section(title, (
            Group(title, (Control(prefix, columns=_ROW_COLUMNS[prefix]),), key=f"{prefix}-rows"),
            *((_group(f"{prefix}-counts", "件数", *counts),) if counts else ()),
        ), key=prefix)
        for prefix, title, counts in (
            ("visit", "受診状況", ("visit_regular_count", "visit_temporary_count")),
            ("outing", "外出・外泊", ("outing_count", "overnight_count")),
            ("transfer", "転入・転出", ()),
        )
    ),
    Section("看護処置等", (_group("procedures", "看護処置等", *PROCEDURE_KEYS.values()),), key="procedures"),
)


# ---------------------------------------------------------------------------
# 印刷の構造（出す項目・並び・まとまり・文字だけ。位置・大きさ・罫線は CSS）。
# 区分と行・欄・文字は legacy/excel/施設業務日誌.xls の印刷範囲（B1:AT43）のとおり。
# 未登録警告と、印刷範囲外の補助セルは持たない。
# ---------------------------------------------------------------------------
def _text(identifier: str, text: str) -> PrintNode:
    return PrintNode("cell", identifier=identifier, children=(PrintNode("text", text=text),))


def _blank(identifier: str) -> PrintNode:
    return PrintNode("cell", identifier=identifier)


def _value_cell(identifier: str, key: str) -> PrintNode:
    return PrintNode("cell", identifier=identifier, children=(PrintNode("value", value_key=key),))


def _number_cell(identifier: str, key: str, unit: str = "名") -> PrintNode:
    return PrintNode("cell", identifier=identifier, children=(PrintNode("value", value_key=key), PrintNode("unit", text=unit)))


def _row(identifier: str, *cells: PrintNode) -> PrintNode:
    return PrintNode("row", identifier=identifier, children=tuple(cells))


def _headings(identifier: str, keys: tuple[str, ...], labels: dict[str, str] | None = None) -> PrintNode:
    names = {**LABELS, **(labels or {})}
    return _row(identifier, *(_text(f"{identifier}-{key}", names[key]) for key in keys))


def _values(identifier: str, keys: tuple[str, ...]) -> PrintNode:
    return _row(identifier, *(_number_cell(f"{identifier}-{key}", key) for key in keys))


def _heading_row(identifier: str, text: str) -> PrintNode:
    """区分の見出し。どの区分も、見出しは行の中の欄として持つ。"""
    return _row(f"{identifier}-heading", _text(f"{identifier}-heading-cell", text))


def _variable_rows(prefix: str) -> tuple[PrintNode, ...]:
    """区分の見出し・欄の名前・行。行は様式の枠の数まで空で補い、超える分は下に伸びる。"""
    title, row_fields = next((title, fields) for key, title, fields in ROW_TABLES if key == prefix)
    return (
        _heading_row(prefix, title),
        _row(f"{prefix}-columns", *(_text(f"{prefix}-column-{f.key}", f.label) for f in row_fields)),
        PrintNode("row", identifier=f"{prefix}-row-{{row}}", rows_key=prefix, minimum_rows=PRINT_ROWS, children=tuple(
            _value_cell(f"{prefix}-{{row}}-{f.key}", f.key) for f in row_fields
        )),
    )


_PROCEDURE_ROWS = (
    (1, 4, 7, 10, 13),
    (2, 5, 8, 11, None),
    (3, 6, 9, 12, None),
)
# 印刷の項目名（Excel の表記）。esona の項目名と違うものだけ書く。
_PROCEDURE_PRINT_LABELS = {3: "皮膚処置", 5: "腎・膀胱瘻", 13: "尿道ｶﾃｰﾃﾙ留置"}


def _procedure_cell(number: int | None, row_number: int, column_number: int) -> PrintNode:
    identifier = f"procedure-{row_number}-{column_number}"
    if number is None:   # 右端の予備の枠（項目名なし）
        return PrintNode("cell", identifier=identifier, children=(PrintNode("value", text=""), PrintNode("unit", text="名")))
    return PrintNode("cell", identifier=identifier, children=(
        PrintNode("text", text=_PROCEDURE_PRINT_LABELS.get(number, PROCEDURES[number])),
        PrintNode("value", value_key=PROCEDURE_KEYS[number]), PrintNode("unit", text="名"),
    ))


PRINT_STRUCTURE = (
    PrintNode("document", identifier="daily-log-content", children=(
        PrintNode("header", identifier="document-heading", children=(
            _row("document-title",
                 _blank("heading-left-blank"),
                 _text("title-open-bracket", "【"), _value_cell("title-floor", "floor"),
                 _text("title-close-bracket", "】"),
                 PrintNode("heading", text="フロア★日誌", identifier="document-title-text"),
                 _blank("heading-right-blank")),
            _row("approval-headings",
                 _text("approval-care-director-label", "介護看護部長"),
                 _text("approval-floor-manager-label", "フロア責任者")),
            _row("approval-stamps",
                 _blank("approval-care-director-stamp"), _blank("approval-floor-manager-stamp")),
        )),
        PrintNode("section", identifier="date-and-managers", children=(
            _row("date-and-managers-row",
                 _value_cell("date-era-year", "print.era_year"),
                 _value_cell("date-month", "print.month"), _text("date-month-label", "月"),
                 _value_cell("date-day", "print.day"), _text("date-day-label", "日"),
                 _text("date-open-bracket", "（"), _value_cell("date-weekday", "print.weekday_name"),
                 _text("date-weekday-label", "）曜日"),
                 _text("manager-care-label", "介護："), _value_cell("manager-care", "manager_care"),
                 _text("manager-nursing-label", "看護："), _value_cell("manager-nursing", "manager_nursing")),
        )),
        PrintNode("section", identifier="population", children=(
            _row("population-headings", _text("population-total-heading", "入所者総数"),
                 _text("population-admit-heading", "入所"), _text("population-stay-heading", "ショートステイ"),
                 _text("population-care-heading", "要介護度")),
            _row("population-columns",
                 _blank("population-column-total"),   # 縦に結合した「入所者総数」の下
                 _text("population-column-admit_male", "男"), _text("population-column-admit_female", "女"),
                 _text("population-column-stay_male", "男S"), _text("population-column-stay_female", "女S"),
                 *(_text(f"population-column-{key}", LABELS[key]) for key in (
                     "care_support1", "care_support2", "care_level1", "care_level2", "care_level3",
                     "care_level4", "care_level5", "care_applying")),
                 _text("population-column-care_weighted_total", "介護度加重合計")),
            _row("population-values",
                 _number_cell("population-total", "total"),
                 *(_number_cell(f"population-{key}", key) for key in (
                     "admit_male", "admit_female", "stay_male", "stay_female", "care_support1", "care_support2",
                     "care_level1", "care_level2", "care_level3", "care_level4", "care_level5", "care_applying")),
                 _number_cell("population-care_weighted_total", "care_weighted_total", "点")),
        )),
        PrintNode("section", identifier="movement-rescue-bedridden", children=(
            _row("movement-headings", _text("movement-heading", "入退所等人数"),
                 _text("rescue-heading", "救護区分"),
                 _text("bedridden-heading", "障害高齢者の日常生活自立度(寝たきり度）")),
            _headings("movement-columns", (
                "moved_in_facility", "moved_out_facility", "transfer_in", "transfer_out", "rescue_stretcher",
                "rescue_wheelchair", "rescue_walking", "bedridden_j1", "bedridden_j2", "bedridden_a1",
                "bedridden_a2", "bedridden_b1", "bedridden_b2", "bedridden_c1", "bedridden_c2")),
            _values("movement-values", (
                "moved_in_facility", "moved_out_facility", "transfer_in", "transfer_out", "rescue_stretcher",
                "rescue_wheelchair", "rescue_walking", "bedridden_j1", "bedridden_j2", "bedridden_a1",
                "bedridden_a2", "bedridden_b1", "bedridden_b2", "bedridden_c1", "bedridden_c2")),
        )),
        PrintNode("section", identifier="recreation-dementia-burden", children=(
            PrintNode("group", identifier="recreation", children=(
                _heading_row("recreation", "レクリエーション・行事・その他"),
                _row("recreation-values", _value_cell("recreation-value", "recreation")),
            )),
            PrintNode("group", identifier="dementia-burden", children=(
                _heading_row("dementia", "認知症高齢者の日常生活自立度（認知度）"),
                _headings("dementia-columns", (
                    "dementia_none", "dementia_1", "dementia_2a", "dementia_2b", "dementia_3a",
                    "dementia_3b", "dementia_4", "dementia_m")),
                _values("dementia-values", (
                    "dementia_none", "dementia_1", "dementia_2a", "dementia_2b", "dementia_3a",
                    "dementia_3b", "dementia_4", "dementia_m")),
                _heading_row("burden", "フロアの負担の度合い　- スタッフ一人当たりの介護度加重合計"),
                _row("burden-columns", _text("burden-nurse-staff-heading", "看護スタッフ数"),
                     _text("burden-nurse-per-staff-heading", "看護一人当たり"),
                     _text("burden-care-staff-heading", "介護スタッフ数"),
                     _text("burden-care-per-staff-heading", "介護一人当たり")),
                _row("burden-values", _number_cell("burden-nurse-staff", "nurse_staff"),
                     _number_cell("burden-nurse-per-staff", "nurse_per_staff", "点"),
                     _number_cell("burden-care-staff", "care_staff"),
                     _number_cell("burden-care-per-staff", "care_per_staff", "点")),
            )),
        )),
        PrintNode("section", identifier="visit-section",
                  children=_variable_rows("visit")),
        PrintNode("section", identifier="outing-transfer", children=(
            PrintNode("group", identifier="outing",
                      children=_variable_rows("outing")),
            PrintNode("group", identifier="transfer",
                      children=_variable_rows("transfer")),
        )),
        PrintNode("section", identifier="procedures", children=(
            _heading_row("procedures", "看護処置等"),
            *(
                _row(f"procedure-row-{row_number}", *(
                    _procedure_cell(number, row_number, column_number)
                    for column_number, number in enumerate(numbers, start=1)
                ))
                for row_number, numbers in enumerate(_PROCEDURE_ROWS, start=1)
            ),
        )),
        PrintNode("group", identifier="document-footer", children=(
            _row("document-footer-row", PrintNode("cell", identifier="document-footer-facility", children=(
                PrintNode("text", text="介護老人保健施設　"), PrintNode("value", value_key="facility.name"),
            ))),
        )),
    )),
)

FORM = FormDefinition(
    schema=SCHEMA,
    slug="daily_log",
    subject="floor_day",
    show_in_dashboard=False,
    show_in_resident=False,
    show_resident_basic=False,
    print_sections=(),
    print_structure=PRINT_STRUCTURE,
    print_document_identifier="daily-log",
    print_complete_structure=True,
    print_stylesheets=("css/pages/print-daily_log.css",),
    input_sections=INPUT_LAYOUT,
    source_keys={key: importer.daily_log_import_key(key) for key in COUNT_KEYS},
    carry_overrides={key: "none" for key in (*CALCULATED_KEYS, "floor", "log_date")},
    hooks=FormHooks(
        validate=validate,
        validate_input=validate_input,
        prepare_input=with_calculated,
        prepare_values=with_calculated,
        print_extras=print_extras,
    ),
    input_scripts=("js/daily-log.js", "js/daily-log-nursing-care.js", "js/daily-log-residents.js"),
    input_template="daily_log_form.html",
    fetch_floor_day_import=fetch_import,
    fetch_floor_day_defaults=fetch_procedure_defaults,
    access_migration=ACCESS_MIGRATION,
)
