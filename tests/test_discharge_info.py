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


def _single_node_with_identifier(node, identifier):
    matches = _nodes_with_identifier(node, identifier)
    assert len(matches) == 1
    return matches[0]


def _nodes_with_attribute(node, name, value):
    matches = []
    if node["attrs"].get(name) == value:
        matches.append(node)
    for child in node["children"]:
        matches.extend(_nodes_with_attribute(child, name, value))
    return matches


def _nodes_with_class(node, class_name):
    matches = []
    if class_name in node["attrs"].get("class", "").split():
        matches.append(node)
    for child in node["children"]:
        matches.extend(_nodes_with_class(child, class_name))
    return matches


def _nodes_with_tag(node, tag):
    matches = []
    if node.get("tag") == tag:
        matches.append(node)
    for child in node["children"]:
        matches.extend(_nodes_with_tag(child, tag))
    return matches


def _node_text(node):
    return node["text"] + "".join(_node_text(child) for child in node["children"])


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
        "main_food": "米飯",
        "cognition_supervision": "1",
        "cognition_orientation": "4",
        "cognition_memory": "2",
        "cognition_execution": "3",
        "bedsore_response": ["クッション", "体位変換", "その他"],
        "褥瘡等への対応_体位変換_間隔": "2",
        "褥瘡等への対応_その他詳細": "保護材",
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

    vision_cell = _single_node_with_identifier(sections[0], "section-3-vision")
    selected_vision = [
        option for option in _nodes_with_class(vision_cell, "print-option")
        if _node_text(_nodes_with_class(option, "print-choice-mark")[0]) == "■"
        and _node_text(_nodes_with_class(option, "print-choice-label")[0]) == "困難"
    ]
    assert len(selected_vision) == 1
    assert _nodes_with_class(selected_vision[0], "print-choice-mark")[0] is not _nodes_with_class(
        selected_vision[0], "print-choice-label",
    )[0]

    disability_cell = _single_node_with_identifier(sections[0], "section-1-disability-handbook")
    selected_disability = {
        _node_text(_nodes_with_class(option, "print-choice-label")[0])
        for option in _nodes_with_class(disability_cell, "print-option")
        if _node_text(_nodes_with_class(option, "print-choice-mark")[0]) == "■"
    }
    assert selected_disability == {"身体", "精神"}

    pensions_cell = _single_node_with_identifier(sections[0], "section-1-pension-types")
    pension_options = _nodes_with_class(pensions_cell, "print-option")
    pension_labels = [
        _node_text(_nodes_with_class(option, "print-choice-label")[0])
        for option in pension_options
    ]
    assert pension_labels.index("国民年金") < pension_labels.index("その他")
    assert "遺族年金" in _node_text(pensions_cell)
    main_food_cell = _single_node_with_identifier(sections[0], "section-4-main-food")
    assert "その他（ ）" in _node_text(main_food_cell)

    family_cell = _single_node_with_identifier(sections[0], "section-2-primary-relationship")
    assert "続柄：長男　70歳　同居" in _node_text(family_cell)

    cognition_group = _single_node_with_identifier(sections[0], "section-7-cognition")
    cognition_heading = _nodes_with_tag(cognition_group, "h2")
    assert len(cognition_heading) == 1
    assert _node_text(cognition_heading[0]) == "認知機能の状況"
    cognition_rows = [
        child for child in cognition_group["children"]
        if child["attrs"].get("data-print-role") == "row"
    ]
    assert [row["attrs"].get("data-print-id") for row in cognition_rows] == [
        "section-7-cognition-supervision-row",
        "section-7-cognition-orientation-row",
        "section-7-cognition-memory-row",
        "section-7-cognition-execution-row",
    ]
    cognition_expected = {
        "section-7-cognition-supervision": (
            "見守りの必要性", "1日1回様子を確認してもらえれば一人で過ごすことができる",
        ),
        "section-7-cognition-orientation": ("見当識", "自分の名前がわからない"),
        "section-7-cognition-memory": (
            "近時記憶", "思い出せないこともあるが、きっかけがあれば自分で思い出すこともある",
        ),
        "section-7-cognition-execution": (
            "遂行能力", "リモコンを認識しているが、リモコンの使い方が全く分からない",
        ),
    }
    for row, (cell_id, (label, expected_value)) in zip(cognition_rows, cognition_expected.items()):
        cells = [
            child for child in row["children"]
            if child["attrs"].get("data-print-role") == "cell"
        ]
        assert len(cells) == 1
        assert cells[0]["attrs"].get("data-print-id") == cell_id
        assert label in _node_text(cells[0])
        assert expected_value in _node_text(cells[0])
        assert not _nodes_with_class(cells[0], "print-choice-mark")

    bedsore_cell = _single_node_with_identifier(sections[0], "section-7-bedsore-care")
    bedsore_options = _nodes_with_class(bedsore_cell, "print-option")
    bedsore_labels = [
        _node_text(_nodes_with_class(option, "print-choice-label")[0])
        for option in bedsore_options
    ]
    interval_option = bedsore_options[bedsore_labels.index("体位変換")]
    other_option = bedsore_options[bedsore_labels.index("その他")]
    assert "（2時間毎）" in _node_text(interval_option)
    assert "保護材" in _node_text(other_option)
    assert bedsore_labels.index("体位変換") < bedsore_labels.index("その他")
    assert not _nodes_with_identifier(sections[0], "section-7-position-change-interval")

    field_values = {
        "section-9-hospital-1": "病院A",
        "section-9-doctor-1": "医師A",
        "section-9-hospital-2": "病院B",
        "section-9-doctor-2": "医師B",
    }
    for field_id, expected_value in field_values.items():
        assert expected_value in _node_text(_single_node_with_identifier(sections[0], field_id))
    for field_id, other_value in (
        ("section-9-hospital-1", "医師A"),
        ("section-9-doctor-1", "病院A"),
        ("section-9-hospital-2", "医師B"),
        ("section-9-doctor-2", "病院B"),
    ):
        assert other_value not in _node_text(_single_node_with_identifier(sections[0], field_id))

    assert "2026年12月1日" in _node_text(_single_node_with_identifier(sections[0], "document-date-written"))
    assert "2026年12月2日" in _node_text(_single_node_with_identifier(sections[0], "document-date-discharge"))
    assert "2026年12月3日時点" in _node_text(_single_node_with_identifier(sections[0], "document-consent-sentence"))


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
