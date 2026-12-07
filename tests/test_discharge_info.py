from __future__ import annotations

import datetime as dt
from dataclasses import replace
from html.parser import HTMLParser
from unittest.mock import patch

from app import access_migration
from app.doctype import FORM_DEFINITIONS
from app.doctype.discharge_info.discharge_info import FORM
from app.forms import input_layout, print_layout
from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.print_layout import PrintChoice, PrintNode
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


def test_cognition_option_labels_leave_radio_values_as_codes():
    form = input_layout.resolve(FORM.schema, FORM.input_sections)
    control = templates.env.get_template("_ui.html").module.field_control

    for key in (
        "cognition_supervision", "cognition_orientation", "cognition_memory", "cognition_execution",
    ):
        field = form.all_fields[key]
        parser = _PrintHtmlParser()
        parser.feed(control(field, "2"))

        option_values = set()
        selected_values = []
        for label in _nodes_with_tag(parser.root, "label"):
            radios = [
                node for node in _nodes_with_tag(label, "input")
                if node["attrs"].get("type") == "radio"
            ]
            if not radios or radios[0]["attrs"].get("name") != key:
                continue
            radio = radios[0]
            value = radio["attrs"].get("value", "")
            if not value:
                continue
            option_values.add(value)
            label_text = _node_text(label).strip()
            assert label_text and label_text != value
            if "checked" in radio["attrs"]:
                selected_values.append(value)

        assert option_values == set(field.options)
        assert selected_values == ["2"]


def test_choice_without_labels_displays_its_value():
    field = input_layout.resolve(FORM.schema, FORM.input_sections).all_fields["writer_floor"]
    parser = _PrintHtmlParser()
    parser.feed(templates.env.get_template("_ui.html").module.field_control(field, "2F"))

    visible_options = {}
    for label in _nodes_with_tag(parser.root, "label"):
        radios = [
            node for node in _nodes_with_tag(label, "input")
            if node["attrs"].get("type") == "radio"
        ]
        if radios and radios[0]["attrs"].get("name") == "writer_floor":
            value = radios[0]["attrs"].get("value", "")
            if value:
                visible_options[value] = _node_text(label).strip()

    assert visible_options == {value: value for value in field.options}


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


def _assert_selected_choices(cell, selected_values):
    if isinstance(selected_values, (list, tuple, set)):
        expected_values = list(selected_values)
    else:
        expected_values = [selected_values]
    options = _nodes_with_class(cell, "print-option")
    assert len(options) == len(expected_values)
    assert not _nodes_with_class(cell, "print-choice-mark")
    rendered_text = _node_text(cell)
    for value in expected_values:
        assert value in rendered_text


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
        "copay": "１割",
        "vision": "困難",
        "hearing": "問題なし",
        "glasses": "あり",
        "hearing_aid": "なし",
        "communication": "支障なし",
        "disability_pension": ["精神", "身体"],
        "pensions": ["その他", "国民年金"],
        "年金などの種類_その他詳細": "遺族年金",
        "intake_method": ["経口"],
        "swallowing": "あり",
        "food_allergy_none": "あり",
        "食物アレルギー": "アレルギー入力値",
        "main_food": "その他",
        "主食形態_その他詳細": "主食入力値",
        "side_food": "その他",
        "副食形態_その他詳細": "副食入力値",
        "water_thickening": "薄い",
        "dentures": ["部分義歯"],
        "dental_dirt": "あり",
        "gum_swelling": "あり",
        "歯肉の腫れ出血_詳細": "歯肉入力値",
        "chewing": "できる",
        "medication": "あり",
        "home_medical_guidance": "あり",
        "居宅療養管理指導_職種": "職種入力値",
        "drug_allergy": "あり",
        "薬剤アレルギー_詳細": "薬剤入力値",
        "drug_management": "自己管理",
        "薬剤アレルギー_自己管理方法": "管理方法入力値",
        "medication_assistance": "自立",
        "服薬介助_方法": "服薬方法入力値",
        "terminal_talk": "実施",
        "terminal_appendix": "別紙参照",
        "talk_reason": ["本人希望なし"],
        "terminal_attendees": ["本人", "家族"],
        "paralysis": ["右上肢"],
        "bedsore": "あり",
        "褥瘡等の部位深度大きさ等": "褥瘡入力値",
        "cognition_supervision": "1",
        "cognition_orientation": "4",
        "cognition_memory": "2",
        "cognition_execution": "3",
        "bedsore_response": ["クッション", "体位変換", "その他"],
        "褥瘡等への対応_体位変換_間隔": "2",
        "褥瘡等への対応_その他詳細": "保護材",
        "transfer": "自立",
        "mobility": "見守り",
        "outdoor_aids": ["その他"],
        "移動_屋外_その他詳細": "屋外入力値",
        "indoor_aids": ["杖"],
        "meal_assistance": "一部介助",
        "toileting": "全介助",
        "past_admissions": "あり",
        "admission_frequency": "２回以上",
        "conference": "希望あり",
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

    selected_choice_values = {
        "section-1-disability-handbook": ["精神", "身体"],
        "section-3-vision": "困難",
        "section-3-hearing": "問題なし",
        "section-3-glasses": "あり",
        "section-3-hearing-aid": "なし",
        "section-4-intake-method": ["経口"],
        "section-4-swallowing": "あり",
        "section-4-food-allergy": "あり",
        "section-4-main-food": "その他",
        "section-4-side-food": "その他",
        "section-4-water-thickening": "薄い",
        "section-4-dentures": ["部分義歯"],
        "section-4-dental-dirt": "あり",
        "section-4-gum-swelling": "あり",
        "section-4-chewing": "できる",
        "section-5-medication": "あり",
        "section-5-home-guidance": "あり",
        "section-5-drug-allergy": "あり",
        "section-5-management": "自己管理",
        "section-5-assistance": "自立",
        "section-7-bedsore-presence": "あり",
        "section-7-transfer": "自立",
        "section-7-mobility": "見守り",
        "section-7-outdoor-aids": ["その他"],
        "section-7-indoor-aids": ["杖"],
        "section-7-meal-assistance": "一部介助",
        "section-7-toileting": "全介助",
    }
    for field_id, selected_values in selected_choice_values.items():
        cell = _single_node_with_identifier(sections[0], field_id)
        _assert_selected_choices(cell, selected_values)

    detail_values = {
        "section-1-pension-types": "遺族年金",
        "section-4-food-allergy": "アレルギー入力値",
        "section-4-main-food": "主食入力値",
        "section-4-side-food": "副食入力値",
        "section-4-gum-swelling": "歯肉入力値",
        "section-5-home-guidance": "職種入力値",
        "section-5-drug-allergy": "薬剤入力値",
        "section-5-management": "管理方法入力値",
        "section-7-bedsore-presence": "褥瘡入力値",
        "section-7-bedsore-care": "保護材",
        "section-7-outdoor-aids": "屋外入力値",
    }
    for field_id, input_value in detail_values.items():
        cell = _single_node_with_identifier(sections[0], field_id)
        assert input_value in _node_text(cell)
        assert _nodes_with_class(cell, "print-value")
    interval_cell = _single_node_with_identifier(sections[0], "section-7-bedsore-care")
    assert any(
        "2" in _node_text(value)
        for value in _nodes_with_class(interval_cell, "print-value")
    )
    assert not _nodes_with_identifier(sections[0], "section-7-position-change-interval")

    family_cell = _single_node_with_identifier(sections[0], "section-2-primary-relationship")
    assert "長男" in _node_text(family_cell)
    assert "70" in _node_text(family_cell)

    cognition_group = _single_node_with_identifier(sections[0], "section-7-cognition")
    cognition_rows = [
        child for child in cognition_group["children"]
        if child["attrs"].get("data-print-role") == "row"
    ]
    assert len(cognition_rows) == 4
    for row in cognition_rows:
        cells = [
            child for child in row["children"]
            if child["attrs"].get("data-print-role") == "cell"
        ]
        assert len(cells) == 1
        assert not _nodes_with_class(cells[0], "print-choice-mark")
        assert not _nodes_with_class(cells[0], "print-choice-label")
        printed_values = _nodes_with_class(cells[0], "print-value")
        assert len(printed_values) == 1
        rendered_value = _node_text(printed_values[0]).strip()
        assert rendered_value
        assert rendered_value not in {"0", "1", "2", "3", "4"}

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

    for field_id in (
        "document-date-written", "document-date-discharge", "document-date-provided",
    ):
        assert _node_text(_single_node_with_identifier(sections[0], field_id)).strip()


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


def test_shared_form_validation_rejects_exclusive_multi_conflict_on_input_only():
    shared_form = FormDefinition(
        schema=FormSchema(
            key="sample",
            title="見本",
            revised="2026年12月4日",
            fields=(
                FieldDefinition("items", "項目A", "multi", ("A", "B", "該当なし"), exclusive_options=("該当なし",)),
                FieldDefinition("plain", "項目B", "multi", ("X", "Y")),
            ),
        )
    )

    errors = shared_form.validate({"items": ["A", "該当なし"], "plain": ["X", "Y"]})
    assert any("items" in error.fields for error in errors)
    assert not any("plain" in error.fields for error in errors)

    assert not shared_form.validate({"items": ["A", "B"], "plain": ["X", "Y"]})
    assert not shared_form.validate({"items": ["該当なし"], "plain": ["X", "Y"]})
    assert not shared_form.validate({"items": ["A", "該当なし"]}, include_input=False)


def test_discharge_access_migration_keeps_conflicting_exclusive_multi_values():
    migration = FORM.access_migration
    assert migration is not None
    row = {column: None for column in migration.source_columns}
    row.update({"ID": 10, "利用者ID": 12345, "last_update": dt.datetime(2026, 12, 1, 9)})
    row["障碍者手帳の有無_身体"] = True
    row["障碍者手帳の有無_なし"] = True

    values = access_migration.normalize_row(FORM, migration, row)

    assert values["values"]["disability_pension"] == ["身体", "なし"]
