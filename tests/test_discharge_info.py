from __future__ import annotations

import datetime as dt
from dataclasses import replace
from html.parser import HTMLParser
from unittest.mock import patch

from app import access_migration
from app.doctype import FORM_DEFINITIONS
from app.doctype.discharge_info.discharge_info import FORM
from app.forms.print_layout import PrintChoice, PrintNode
from app.forms import print_layout
from app.main import _fetch_for_form, templates


def test_discharge_info_keeps_complete_input_fields_and_shared_mapping():
    assert len(FORM.input_sections) == 10
    section_keys = [control.key for section in FORM.input_sections for group in section.groups for control in group.fields]
    assert len(section_keys) == len(set(section_keys))
    assert set(section_keys) == {
        key for key, field in FORM.schema.all_fields.items() if field.input_visible
    }
    migration = FORM.access_migration
    assert migration is not None
    assert migration.primary_table == "退所時情報提供書"
    assert migration.duplicate_rule.mode == "reject_all"
    assert migration.duplicate_rule.phase == "source"
    assert FORM_DEFINITIONS[FORM.key] is FORM


class _PrintHtmlParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = {"attrs": {}, "children": [], "text": ""}
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "children": [], "text": ""}
        self.stack[-1]["children"].append(node)
        void_elements = {
            "area", "base", "br", "col", "embed", "hr", "img", "input",
            "link", "meta", "param", "source", "track", "wbr",
        }
        if tag not in void_elements:
            self.stack.append(node)

    def handle_endtag(self, tag):
        while len(self.stack) > 1:
            node = self.stack.pop()
            if node["tag"] == tag:
                break

    def handle_data(self, data):
        self.stack[-1]["text"] += data


def _nodes_with_identifier(node, identifier):
    matches = []
    if node["attrs"].get("data-print-id") == identifier:
        matches.append(node)
    for child in node["children"]:
        matches.extend(_nodes_with_identifier(child, identifier))
    return matches


def _nodes_with_attribute(node, name, value):
    matches = []
    if node["attrs"].get(name) == value:
        matches.append(node)
    for child in node["children"]:
        matches.extend(_nodes_with_attribute(child, name, value))
    return matches


def _nodes_with_tag(node, tag):
    matches = []
    if node.get("tag") == tag:
        matches.append(node)
    for child in node["children"]:
        matches.extend(_nodes_with_tag(child, tag))
    return matches


def test_discharge_print_renders_form_rows_cells_and_print_values():
    resolved_form = print_layout.resolve(
        FORM.schema,
        FORM.print_sections,
        show_writer=FORM.show_writer,
        show_resident_basic=False,
    )
    values = {
        "written_on": "2026-12-01",
        "退所日": "2026-12-02",
        "情報提供日": "2026-12-03",
        "vision": "困難",
        "disability_pension": ["精神", "身体"],
        "pensions": ["その他", "国民年金"],
        "年金などの種類_その他詳細": "遺族年金",
        "主介護者_氏名": "見本 太郎",
        "主介護者_続柄": "長男",
        "主介護者_年齢": 70,
        "主介護者_同居": True,
        "かかりつけ病院1": "病院A",
        "かかりつけ病院1_医師名": "医師A",
        "かかりつけ病院2": "病院B",
        "かかりつけ病院2_医師名": "医師B",
    }
    print_context = {
        "basic.name": "見本 太郎",
        "basic.kana": "ミホン タロウ",
        "basic.ptid": 900000001,
        "basic.birth_date": "1940年4月1日",
        "basic.care_level": "要介護3",
        "facility.name": "見本施設",
        "facility.tel": "000-000-0000",
        "facility.fax": "000-000-0000",
    }
    print_document = FORM.build_print_document(
        resolved_form, values, print_context=print_context,
    )
    html = templates.env.get_template("print.html").render(
        form=resolved_form,
        summary={"ptid": 900000001, "id": 21},
        basic={"name": "見本 太郎"},
        diseases=[],
        values=values,
        print_doc=print_document,
    )
    parser = _PrintHtmlParser()
    parser.feed(html)

    identifiers = []

    def collect_identifiers(node):
        identifier = node["attrs"].get("data-print-id")
        if identifier:
            identifiers.append(identifier)
        for child in node["children"]:
            collect_identifiers(child)

    collect_identifiers(parser.root)
    assert len(identifiers) == len(set(identifiers))
    assert parser.root["children"]
    article = _nodes_with_attribute(parser.root, "data-print-form", "discharge-info")[0]
    sections = _nodes_with_attribute(article, "data-print-role", "document")
    assert len(sections) == 1
    assert len(_nodes_with_attribute(sections[0], "data-print-role", "section")) == 10
    assert not _nodes_with_tag(article, "table")
    assert len(_nodes_with_identifier(sections[0], "section-1")) == 1
    assert len(_nodes_with_identifier(sections[0], "section-10")) == 1

    communication_row = _nodes_with_identifier(sections[0], "section-3-communication-equipment")[0]
    assert [child["attrs"].get("data-print-id") for child in communication_row["children"]] == [
        "section-3-vision", "section-3-hearing", "section-3-glasses", "section-3-hearing-aid",
    ]
    doctor_row = _nodes_with_identifier(sections[0], "section-9-medical-providers")[0]
    assert [child["attrs"].get("data-print-id") for child in doctor_row["children"]] == [
        "section-9-hospital-1", "section-9-doctor-1", "section-9-hospital-2", "section-9-doctor-2",
    ]

    assert "■ 困難" in html
    assert "■ 身体" in html
    assert "■ 精神" in html
    assert html.index("■ 身体") < html.index("■ 精神")
    assert "■ 国民年金" in html
    assert "■ その他（遺族年金）" in html
    assert html.index("■ 国民年金") < html.index("■ その他（遺族年金）")
    assert "□ その他（ ）" in html
    assert "続柄：長男　70歳　同居" in html
    assert html.index("病院A") < html.index("医師A") < html.index("病院B") < html.index("医師B")
    assert "2026年12月1日" in html
    assert "2026年12月2日" in html
    assert "2026年12月3日時点" in html


def test_print_node_marks_members_of_multi_selection_and_keeps_scalar_values():
    node = PrintNode("choices", value_key="choices", choices=(PrintChoice("a", "A"), PrintChoice("b", "B")))
    assert node.selects({"choices": ["a", "b"]}, node.choices[0])
    assert node.selects({"choices": ["a", "b"]}, node.choices[1])
    assert not node.selects({"choices": ["a"]}, PrintChoice("b", "B"))
    assert node.selects({"choices": "a"}, PrintChoice("a", "A"))
    assert not node.selects({"choices": "a"}, PrintChoice("b", "B"))


def test_discharge_access_multi_choice_preserves_all_checked_values():
    migration = FORM.access_migration
    assert migration is not None
    row = {column: None for column in migration.source_columns}
    row.update({"ID": 9, "利用者ID": 12345, "last_update": dt.datetime(2026, 12, 1, 9)})
    row["障碍者手帳の有無_身体"] = True
    row["障碍者手帳の有無_精神"] = True

    values = access_migration.normalize_row(FORM, migration, row)

    assert values["values"]["disability_pension"] == ["身体", "精神"]


def test_event_date_callback_uses_past_date_and_clamps_missing_or_future_to_today():
    today = dt.date(2026, 12, 3)
    today_datetime = dt.datetime(2026, 12, 3, 12)
    fake_datetime = type("FakeDateTime", (), {"now": staticmethod(lambda _tz: today_datetime)})
    event_date = today - dt.timedelta(days=5)
    calls = []
    event_calls = []
    form = replace(
        FORM,
        fetch_import_event_date=lambda _ptid: event_calls.append(event_date) or event_date,
        fetch_import_at_date=lambda _ptid, event, as_of: calls.append((event, as_of)) or as_of,
    )
    with patch("app.main.dt.datetime", fake_datetime):
        assert _fetch_for_form(form, 900000001) == event_date
        event_date = today + dt.timedelta(days=1)
        assert _fetch_for_form(form, 900000001) == today
        event_date = None
        assert _fetch_for_form(form, 900000001) == today
    assert calls == [
        (today - dt.timedelta(days=5), today - dt.timedelta(days=5)),
        (today + dt.timedelta(days=1), today),
        (None, today),
    ]
    assert event_calls == [today - dt.timedelta(days=5), today + dt.timedelta(days=1), None]
