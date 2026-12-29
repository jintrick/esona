"""療養録（完全版）の印刷の構造と値（Issue #379）。

様式の欄（表題・基本情報・保険・公費・備考）は PrintNode で、同じ列の行が並ぶ一覧表はテンプレート
（_ryoyoroku_parts.html）で描く。見た目は css/pages/ryoyoroku.css が持つ。
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from app.forms.print_layout import PrintNode
from app.forms.printing import _ymd, wareki

# 様式の行数。件数が超えた場合は、行を足して全件を出す。
MINIMUM_CERTIFICATION_ROWS = 5
MINIMUM_DISEASE_ROWS = 10
MINIMUM_PAST_DISEASE_ROWS = 10

_PREFIX = "ryoyoroku-"


def _cell(name: str, label: str, value_key: str = "", *children: PrintNode) -> PrintNode:
    return PrintNode("cell", identifier=_PREFIX + name, label=label, value_key=value_key, children=children)


def _text(role: str, text: str) -> PrintNode:
    return PrintNode(role, text=text)


def _value(value_key: str) -> PrintNode:
    return PrintNode("value", value_key=value_key)


def _row(name: str, *children: PrintNode) -> PrintNode:
    return PrintNode("row", identifier=_PREFIX + name, children=children)


def _group(name: str, *children: PrintNode) -> PrintNode:
    return PrintNode("group", identifier=_PREFIX + name, children=children)


def _section(name: str, label: str, *children: PrintNode) -> PrintNode:
    return PrintNode("section", identifier=_PREFIX + name, label=label, children=children)


def _padded(rows: list[dict[str, Any]], minimum: int) -> list[dict[str, Any]]:
    return rows + [{} for _ in range(minimum - len(rows))]


def _top_nodes(public_expense_count: int) -> tuple[PrintNode, ...]:
    name = _cell(
        "name", "氏名", "",
        PrintNode("value", identifier=_PREFIX + "name-kana", label="フリガナ", value_key="kana"),
        PrintNode("value", identifier=_PREFIX + "name-value", value_key="name", value_suffix="様"),
    )
    birth = _cell(
        "birth", "生年月日", "",
        _value("birth_date"),
        _group("age", _value("age"), _text("unit", "才")),
    )
    public_expenses = tuple(
        _group(
            f"public-expense-{number}",
            _cell(f"public-payer-{number}", "負担者番号", f"payer-{number}"),
            _cell(f"public-recipient-{number}", "受給者番号", f"recipient-{number}"),
        )
        for number in range(1, max(public_expense_count, 1) + 1)
    )
    return (
        _row(
            "header",
            PrintNode("heading", identifier=_PREFIX + "title", text="療養録"),
            _cell("printed-on", "印刷日", "printed_on"),
        ),
        _section(
            "basic", "",
            _row(
                "basic-1", _cell("id", "ID", "resident_number"), name, _cell("sex", "性別", "sex"), birth,
                _cell("care-level", "要介護度", "care_level"),
            ),
            _row(
                "basic-2",
                _cell("address", "住所", "", _text("prefix", "〒"), _value("zip"), _value("address")),
                _cell("phone", "電話", "phone"),
            ),
        ),
        _group(
            "insurance-1",
            _section(
                "care-insurance", "介護保険",
                _cell("care-insurer-number", "保険者番号", "insurer_number"),
                _cell("care-insured-number", "被保険者番号", "insured_number"),
                _cell("meal-charge", "食事標準負担額"),
            ),
            _section(
                "elderly-health", "老人保健",
                _cell("elderly-municipality-number", "市町村番号"),
                _cell("elderly-recipient-number", "受給者番号"),
                _cell("elderly-copayment", "窓口負担"),
            ),
        ),
        _group(
            "insurance-2",
            _section(
                "health-insurance", "健康保険",
                _cell("health-insurer-number", "保険者番号"),
                _cell("health-symbol-number", "記号・番号", "", _value(""), _text("separator", "・"), _value("")),
                _cell("health-expiry", "有効期限"),
                _cell("health-insured-name", "被保険者氏名"),
                _cell("health-acquired", "資格取得"),
            ),
            _section("public-expense", "公費", *public_expenses),
        ),
    )


_MEMO_NODES = (
    _section("memo", "備考", PrintNode("value", identifier=_PREFIX + "memo-value", value_key="memo")),
)


def build(record: dict[str, Any], today: dt.date) -> dict[str, Any]:
    """importer.fetch_ryoyoroku の値から、テンプレートに渡す印刷の内容を組み立てる。"""
    basic = record["basic"]
    values: dict[str, Any] = {
        "printed_on": _ymd(today.isoformat()),
        "resident_number": basic.get("resident_number"),
        "kana": basic.get("kana"),
        "name": basic.get("name"),
        "sex": basic.get("sex"),
        "birth_date": wareki(basic.get("birth_date")),
        "age": basic.get("age"),
        "care_level": basic.get("care_level"),
        "address": basic.get("address"),
        "zip": record["zip"],
        "phone": record["phone"],
        "insurer_number": record["insurer_number"],
        "insured_number": record["insured_number"],
        "memo": record["memo"],
    }
    for number, expense in enumerate(record["public_expenses"], start=1):
        values[f"payer-{number}"] = expense["payer"]
        values[f"recipient-{number}"] = expense["recipient"]

    certifications = [
        {
            "care_level": item["care_level"], "certified_on": _ymd(item["certified_on"]),
            "starts_on": _ymd(item["starts_on"]), "ends_on": _ymd(item["ends_on"]), "note": item["note"],
        }
        for item in record["certifications"]
    ]
    diseases = [
        {"kind": "主" if item["primary"] else "副", "name": item["name"], "started_on": _ymd(item["started_on"])}
        for item in record["diseases"]
    ]
    return {
        "top": _top_nodes(len(record["public_expenses"])),
        "memo": _MEMO_NODES,
        "values": values,
        "certifications": _padded(certifications, MINIMUM_CERTIFICATION_ROWS),
        "diseases": _padded(diseases, MINIMUM_DISEASE_ROWS),
        "past_diseases": _padded(record["past_diseases"], MINIMUM_PAST_DISEASE_ROWS),
        "contacts": record["contacts"],
    }
