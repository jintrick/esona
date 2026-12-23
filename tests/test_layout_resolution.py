"""新しく登録する帳票が、既定の共通入力画面へ項目を渡すことを確認する。"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup
from fastapi import Request
from fastapi.testclient import TestClient
import pytest

from app import main
from app.doctype import FORM_DEFINITIONS, FORM_SLUGS, FORMS, SLUG_OF, register_form_definitions
from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition, FormSchema
from app.importer import Imported
from app.forms.input_layout import Control, Group, Section, ValueCondition, resolve as resolve_input_layout
from app.forms.print_layout import PrintPart, group_part, value_part


def test_new_form_registration_renders_schema_fields_in_the_common_screens(monkeypatch):
    monkeypatch.setattr(main.db, "init_app_db", lambda: None)
    schema = FormSchema(
        key="route_probe",
        title="登録確認帳票",
        revised="2026年1月1日",
        fields=(
            FieldDefinition("status", "状態", kind="choice", options=("安定", "要確認")),
            FieldDefinition("note", "備考", kind="textarea", maxlen=120),
        ),
    )
    form = FormDefinition(schema=schema, slug="route_probe")
    empty_import = Imported(basic={}, diseases=[], items={})
    monkeypatch.setattr(main.importer, "fetch", lambda _: empty_import)
    monkeypatch.setattr(main.store, "latest", lambda *args: None)
    monkeypatch.setattr(main, "_operator", lambda request: None)
    monkeypatch.setitem(FORM_DEFINITIONS, form.key, form)
    monkeypatch.setitem(FORMS, form.key, schema)
    monkeypatch.setitem(FORM_SLUGS, form.slug, form.key)
    monkeypatch.setitem(SLUG_OF, form.key, form.slug)
    main._register_form_routes(form.slug, form.key)
    saved_summary = {
        "id": 5,
        "ptid": 101,
        "form_type": form.key,
        "field_values": {"status": "要確認", "note": "保存済み"},
        "imedic_snapshot": {"basic": {}, "diseases": []},
    }
    monkeypatch.setattr(main.store, "get", lambda _: saved_summary)

    route_names = {f"{form.slug}_{suffix}" for suffix in ("pick", "new", "create", "edit", "update", "print")}
    try:
        with TestClient(main.app) as client:
            response = client.get(main.summary_url(form.key, 101) + "?blank=1")
            printed = client.get(main.summary_url(form.key, 101, 5, "print"))
    finally:
        main.app.router.routes[:] = [
            route for route in main.app.router.routes if route.name not in route_names
        ]

    assert response.status_code == 200
    rendered_form = response.context["form"]
    assert tuple(rendered_form.all_fields) == ("status", "note")
    assert rendered_form.all_fields["status"].options == ("安定", "要確認")
    assert rendered_form.all_fields["note"].maxlen == 120
    assert response.context["values"].get("status", "") == ""
    assert response.context["values"].get("note", "") == ""
    assert printed.status_code == 200
    printed_form = printed.context["form"]
    assert tuple(printed_form.all_fields) == ("status", "note")
    assert printed_form.all_fields["status"].options == ("安定", "要確認")
    assert printed_form.all_fields["note"].maxlen == 120
    assert printed.context["values"] == {"status": "要確認", "note": "保存済み"}
    assert "登録確認帳票" in printed.text
    assert "要確認" in printed.text
    assert "保存済み" in printed.text


def test_partial_layouts_keep_unspecified_schema_fields(monkeypatch):
    from app.main import _render_form, _render_print

    schema = FormSchema(
        key="partial_probe",
        title="一部配置",
        revised="2026年1月1日",
        fields=(
            FieldDefinition("status", "状態", kind="choice", options=("安定", "要確認")),
            FieldDefinition("note", "備考", kind="textarea", maxlen=120),
        ),
    )
    input_sections = (Section("概要", (Group("状態", (Control("status"),)),)),)
    print_sections = (value_part("status", "状態"),)
    form = FormDefinition(schema=schema, input_sections=input_sections, print_sections=print_sections)
    monkeypatch.setitem(SLUG_OF, schema.key, "partial_probe")
    imported = Imported(basic={}, diseases=[], items={})
    response = _render_form(
        Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/",
                "headers": [],
                "query_string": b"",
            }
        ),
        form,
        101,
        {"status": "要確認", "note": "観察を継続"},
        {},
        imp=imported,
    )
    printed = _render_print(
        Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/",
                "headers": [],
                "query_string": b"",
            }
        ),
        form,
        {"id": 5, "ptid": 101},
        {"status": "要確認", "note": "観察を継続"},
        {},
        [],
    )

    assert response.status_code == 200
    rendered_form = response.context["form"]
    assert tuple(rendered_form.all_fields) == ("status", "note")
    assert rendered_form.all_fields["status"].options == ("安定", "要確認")
    assert response.context["values"] == {"status": "要確認", "note": "観察を継続"}
    assert response.context["form"].sections[-1].title == "その他"
    input_section_values = [
        (field.key, response.context["values"][field.key])
        for section in rendered_form.sections
        for group in section.groups
        for field in group.fields
    ]
    assert input_section_values == [("status", "要確認"), ("note", "観察を継続")]

    page = BeautifulSoup(printed.body, "html.parser")
    assert page.select_one('[data-print-id="status"] [data-print-role="value"]').get_text() == "要確認"
    assert page.select_one('[data-print-id="note"] [data-print-role="value"]').get_text() == "観察を継続"

def test_input_and_print_layouts_reject_references_to_missing_fields():
    from app.forms import input_layout, print_layout

    schema = FormSchema("broken", "不正な配置", "2026年1月1日", (FieldDefinition("status", "状態"),))
    with pytest.raises(ValueError):
        input_layout.resolve(schema, (Section("概要", (Group("欠落", (Control("missing"),)),)),))
    with pytest.raises(ValueError):
        print_layout.resolve(schema, (value_part("missing", "欠落"),))


def test_print_title_and_callout_use_the_supplied_values():
    from app.forms import print_layout
    from app.forms.printing import format_header_value

    schema = FormSchema("headers", "見出し", "2026年1月1日", (
        FieldDefinition("target", "対象月", kind="date"),
        FieldDefinition("status", "状態"),
    ))
    parts = (value_part("status", "状態"),)
    resolved = print_layout.resolve(schema, parts, print_title_field="target", print_callout_field="status")
    document = FormDefinition(schema=schema, print_sections=parts).build_print_document(
        resolved, {"target": "2026-11-05", "status": "要確認"}
    )
    assert format_header_value(resolved, {"target": "2026-11-05"}) == "令和8年11月分"
    assert document.callout_value == "要確認"
    assert next(part for part in document.parts if part.key == "status").value == "要確認"
    with pytest.raises(ValueError):
        print_layout.resolve(schema, parts, print_title_field="missing")

def test_print_template_loads_declared_stylesheets_after_shared_print_css(monkeypatch):
    from app.main import _render_print

    schema = FormSchema(
        key="css_probe",
        title="印刷CSS確認帳票",
        revised="2026年1月1日",
        fields=(FieldDefinition("note", "備考"),),
    )
    monkeypatch.setitem(SLUG_OF, schema.key, "css_probe")

    def render_page_stylesheets(stylesheets: tuple[str, ...]) -> list[str]:
        form = FormDefinition(schema=schema, print_stylesheets=stylesheets)
        response = _render_print(
            Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/",
                    "headers": [],
                    "query_string": b"",
                }
            ),
            form,
            {"id": 5, "ptid": 101},
            {"note": "本文"},
            {},
            [],
        )
        assert response.status_code == 200
        page = BeautifulSoup(response.body.decode("utf-8"), "html.parser")
        return [link["href"] for link in page.select('link[rel~="stylesheet"][href]')
                if link["href"].startswith("/static/css/pages/")]

    plain_links = render_page_stylesheets(())
    assert [href.split("?", 1)[0] for href in plain_links] == ["/static/css/pages/print.css"]

    extra_stylesheets = ("css/pages/summary-form.css", "css/pages/calendar.css")
    styled_links = render_page_stylesheets(extra_stylesheets)
    assert [href.split("?", 1)[0] for href in styled_links] == [
        "/static/css/pages/print.css",
        *(f"/static/{path}" for path in extra_stylesheets),
    ]
    assert all(re.search(r"\?v=\d+$", href) for href in styled_links)


def test_wizard_rejects_callable_field_visibility_but_regular_forms_keep_it():
    schema = FormSchema(
        key="wizard_condition",
        title="条件の確認",
        revised="2026年12月",
        fields=(
            FieldDefinition("trigger", "条件", kind="choice", options=("表示", "非表示")),
            FieldDefinition("answer", "回答"),
        ),
    )
    condition = lambda values: values.get("trigger") == "表示"
    sections = (Section("", (
        Group("条件", (Control("trigger"),), key="trigger"),
        Group("回答", (Control("answer", visible_when=condition),), key="answer"),
    )),)

    ordinary = main.input_layout.resolve(schema, sections)
    assert ordinary.all_fields["answer"].visible_when({"trigger": "表示"})
    with pytest.raises(ValueError):
        main.input_layout.resolve(schema, sections, wizard=True)


def test_wizard_rejects_page_conditions_that_depend_on_current_or_later_pages():
    schema = FormSchema(
        key="wizard_page_condition",
        title="ページ条件の確認",
        revised="2026年12月",
        fields=(
            FieldDefinition("first", "先行"),
            FieldDefinition("later", "後続"),
        ),
    )
    sections = (Section("", (
        Group("先行", (Control("first"),), key="first"),
        Group("後続", (Control("later"),), visible_when=ValueCondition((("later", ("値",)),)), key="later"),
    )),)
    with pytest.raises(ValueError):
        main.input_layout.resolve(schema, sections, wizard=True)


@pytest.mark.parametrize("source_key", ["current", "later", "missing"])
def test_registering_wizard_rejects_invalid_page_condition_references(source_key):
    schema = FormSchema(
        key="wizard_registration_condition",
        title="登録時のページ条件確認",
        revised="2026年12月",
        fields=(
            FieldDefinition("first", "先行"),
            FieldDefinition("current", "現在"),
            FieldDefinition("later", "後続"),
        ),
    )
    sections = (Section("入力", (
        Group("先行", (Control("first"),), key="first"),
        Group(
            "現在", (Control("current"),),
            visible_when=ValueCondition(((source_key, ("値",)),)), key="current",
        ),
        Group("後続", (Control("later"),), key="later"),
    )),)
    form = FormDefinition(schema=schema, input_sections=sections, wizard=True)

    with pytest.raises(ValueError):
        register_form_definitions((form,))


def test_registering_wizard_rejects_callable_page_conditions():
    schema = FormSchema(
        key="wizard_page_callable",
        title="ページ分岐の確認",
        revised="2026年12月",
        fields=(FieldDefinition("first", "先行"), FieldDefinition("later", "後続")),
    )
    def show_later(_values):
        return True

    sections = (Section("", (
        Group("先行", (Control("first"),), key="first"),
        Group("後続", (Control("later"),), visible_when=show_later, key="later"),
    )),)
    form = FormDefinition(schema=schema, input_sections=sections, wizard=True)
    with pytest.raises(ValueError):
        register_form_definitions((form,))


def test_wizard_rejects_field_conditions_that_depend_on_later_pages():
    schema = FormSchema(
        key="wizard_field_condition",
        title="項目の表示条件の確認",
        revised="2026年12月",
        fields=(FieldDefinition("first", "先行"), FieldDefinition("later", "後続")),
    )
    sections = (Section("", (
        Group("先行", (Control("first", visible_when=ValueCondition((("later", ("値",)),))),), key="first"),
        Group("後続", (Control("later"),), key="later"),
    )),)
    with pytest.raises(ValueError):
        main.input_layout.resolve(schema, sections, wizard=True)


def test_wizard_rejects_gates_that_cannot_be_answered_on_the_same_page():
    schema = FormSchema(
        key="wizard_gate",
        title="ゲートの確認",
        revised="2026年12月",
        fields=(FieldDefinition("first", "先行"), FieldDefinition("later", "後続")),
    )
    sections = (Section("", (
        Group("先行", (Control("first"),), key="first"),
        Group("後続", (Control("later"),), gates=("first",), key="later"),
    )),)
    with pytest.raises(ValueError):
        main.input_layout.resolve(schema, sections, wizard=True)



def _printed_page(fields, parts, values, provenance=None, source_keys=None, *, show_source=True):
    from app.forms import print_layout

    schema = FormSchema("print_probe", "印刷確認帳票", "2026年1月1日", fields)
    form = FormDefinition(schema=schema, print_sections=parts, source_keys=source_keys or {},
                          print_empty_source_status=show_source)
    document = form.build_print_document(print_layout.resolve(schema, parts), values, provenance)
    report_section = main.templates.env.get_template("_ui.html").module.report_section
    return BeautifulSoup("".join(str(report_section(part)) for part in document.parts), "html.parser")


def test_print_keeps_reference_and_state_without_source_or_recording_date():
    from app.importer import DATED_SOURCE_KEYS

    fields = (FieldDefinition("reference", "参考欄"), FieldDefinition("missing", "未記録欄"))
    parts = (group_part("example", "区分", value_part("reference", "参考欄"),
                        value_part("missing", "未記録欄")),)
    source = {"origin": "imedic", "recorded_on": "2026-11-05", "source_label": "架空記録",
              "date_kind": "評価日", "status": "missing"}
    provenance = {"reference": {**source, "reference_value": "架空参考値"}, "missing": source}
    dated = sorted(DATED_SOURCE_KEYS)[0]
    page = _printed_page(fields, parts, {"reference": None, "missing": None}, provenance,
                         {"reference": dated, "missing": dated})
    reference = page.select_one('[data-print-id="reference"]')
    assert reference.select_one('[data-print-role="value"]').get_text() == ""
    assert reference.select_one('[data-print-role="reference"]').get_text() == "架空参考値"
    assert page.select_one('[data-print-id="missing"] [data-print-role="state"]').get_text() == "記録なし"
    assert "架空記録" not in page.get_text() and "2026-11-05" not in page.get_text()


def test_reference_and_state_can_be_omitted_for_the_form():
    from app.importer import DATED_SOURCE_KEYS

    fields = (FieldDefinition("field", "項目"),)
    source = {"origin": "imedic", "status": "missing", "reference_value": "架空参考値"}
    page = _printed_page(fields, (value_part("field", "項目"),), {"field": None}, {"field": source},
                         {"field": sorted(DATED_SOURCE_KEYS)[0]}, show_source=False)
    assert not page.select('[data-print-role="reference"], [data-print-role="state"]')


def test_nurse_info_omits_reference_and_state_in_its_print():
    from app.forms import print_layout

    form = FORM_DEFINITIONS["nurse_info"]
    resolved = print_layout.resolve(form.schema, form.print_sections)
    provenance = {"height": {"origin": "imedic", "status": "reference_only", "reference_value": "参考値"},
                  "weight": {"origin": "imedic", "status": "missing"}}
    document = form.build_print_document(resolved, {"height": None, "weight": None}, provenance)
    macro = main.templates.env.get_template("_ui.html").module.report_section
    page = BeautifulSoup("".join(str(macro(part)) for part in document.parts), "html.parser")
    assert not page.select('[data-print-role="reference"], [data-print-role="state"]')


def test_access_source_alone_does_not_create_a_printed_state():
    fields = (FieldDefinition("item", "項目"),)
    parts = (value_part("item", "項目"),)
    provenance = {"item": {"origin": "access", "status": "empty", "source_label": "架空表"}}
    page = _printed_page(fields, parts, {"item": None}, provenance)
    assert not page.select('[data-print-role="reference"], [data-print-role="state"]')
    assert "架空表" not in page.get_text()

def test_common_print_distinguishes_empty_none_unchecked_and_zero():
    fields = (FieldDefinition("empty", "空"), FieldDefinition("none", "なし", kind="choice"),
              FieldDefinition("check", "確認", kind="check"), FieldDefinition("zero", "数", kind="number", unit="回"))
    parts = (group_part("group", "区分", *(value_part(field.key, field.label) for field in fields)),)
    page = _printed_page(fields, parts, {"empty": None, "none": "なし", "check": False, "zero": 0})
    assert page.select_one('[data-print-id="empty"]')["data-print-state"] == "empty"
    assert page.select_one('[data-print-id="none"]')["data-print-state"] == "none"
    check = page.select_one('[data-print-id="check"]')
    assert check["data-print-state"] == "unchecked"
    assert check.select_one('[data-print-role="value"]').get_text() == "なし"
    zero = page.select_one('[data-print-id="zero"]')
    assert zero.select_one('[data-print-role="value"]').get_text() == "0"
    assert zero.select_one('[data-print-role="unit"]').get_text() == "回"


def test_group_with_only_hidden_values_has_hidden_attribute_and_keeps_data():
    fields = (FieldDefinition("flag", "状態"), FieldDefinition("detail", "内容"))
    parts = (group_part("group", "区分",
                        value_part("detail", "内容", visible_when=lambda values: values.get("flag") != "なし")),)
    page = _printed_page(fields, parts, {"flag": "なし", "detail": "保存済み"})
    group = page.select_one('[data-print-id="group"]')
    assert group["data-print-hidden"] == "true"
    assert group.select_one('[data-print-id="detail"] [data-print-role="value"]').get_text() == "保存済み"


def test_unknown_external_values_are_rejected_even_in_an_empty_record_list():
    from app.forms.print_layout import PrintPart

    with pytest.raises(ValueError, match="unknown-external"):
        _printed_page((), (PrintPart("outside", "外部値", value_key="unknown-external", external=True),), {})
    with pytest.raises(ValueError, match="ordinary"):
        _printed_page((FieldDefinition("ordinary", "通常欄"),),
                      (PrintPart("outside", "外部値", value_key="ordinary", external=True),),
                      {"ordinary": "保存値"})
    record = PrintPart("current-diseases", "現病名", record_source="current-diseases", records=((
        PrintPart("typo", "病名", value_key="typo", external=True),
    ),))
    with pytest.raises(ValueError, match="typo"):
        _printed_page((), (record,), {})


def test_external_ruby_and_suffix_follow_the_part_definition():
    from app.forms import print_layout

    schema = FormSchema("ruby_probe", "確認", "2026", ())
    part = print_layout.PrintPart("other-name", "名前", value_key="resident-name", external=True,
                                  ruby_key="resident-kana", suffix="殿")
    form = FormDefinition(schema=schema, print_sections=(part,), show_resident_basic=False)
    resolved = print_layout.resolve(schema, (part,), show_resident_basic=False)
    document = form.build_print_document(resolved, {}, print_context={
        "resident-name": "架空 花子", "resident-kana": "カクウ ハナコ",
    })
    page = BeautifulSoup(str(main.templates.env.get_template("_ui.html").module.report_section(document.parts[0])),
                         "html.parser")
    ruby = page.select_one('[data-print-role="value"]')
    assert ruby.select_one("rb").get_text() == "架空 花子"
    assert ruby.select_one("rt").get_text() == "カクウ ハナコ"
    assert ruby.find_next_sibling().get_text() == "殿"
    unknown = print_layout.PrintPart("other-name", "名前", value_key="resident-name", external=True,
                                    ruby_key="unknown-reading")
    with pytest.raises(ValueError, match="unknown-reading"):
        form.build_print_document(print_layout.resolve(schema, (unknown,), show_resident_basic=False), {})


def test_nursing_disease_records_keep_names_and_onset_values():
    form = FORM_DEFINITIONS["kango"]
    request = Request({"type": "http", "app": main.app, "method": "GET", "path": "/", "headers": [],
                       "query_string": b"", "router": main.app.router, "root_path": "", "scheme": "http",
                       "server": ("testserver", 80)})
    diseases = [{"kind": "current", "name": "架空病", "onset_date": "2020-04-01"},
                {"kind": "past", "name": "架空既往"}]
    response = main._render_print(request, form, {"id": 1, "ptid": 1}, {},
                                  {"resident_number": "6080"}, diseases, {})
    page = BeautifulSoup(response.body, "html.parser")
    for kind, name, onset in (("current", "架空病", "2020/4"), ("past", "架空既往", "")):
        row = page.select_one(f'[data-print-id="{kind}-diseases-1"]')
        assert row.select_one(f'[data-print-id="{kind}-diseases-1-name"] [data-print-role="value"]').get_text() == name
        assert row.select_one(f'[data-print-id="{kind}-diseases-1-onset"] [data-print-role="value"]').get_text() == onset


@pytest.mark.parametrize("one_drug", [False, True])
def test_unselected_medication_records_have_hidden_attributes(one_drug):
    """投薬区分と各記録に付く HTML 属性を確認する。"""

    form = FORM_DEFINITIONS["specified_disease"]
    values = form.prepare_values({"treatment_from": "2024-03-10", "treatment_to": "2024-03-12",
                                  **({"drug_1": "架空薬"} if one_drug else {})})
    request = Request({"type": "http", "app": main.app, "method": "GET", "path": "/", "headers": [],
                       "query_string": b"", "router": main.app.router, "root_path": "", "scheme": "http",
                       "server": ("testserver", 80)})
    response = main._render_print(request, form, {"id": 1, "ptid": 1}, values, {}, [], {})
    page = BeautifulSoup(response.body, "html.parser")
    section = page.select_one('[data-print-id="medication"]')
    records = [section.select_one(f':scope > ol > li[data-print-id="medication-{n}"]') for n in (1, 2)]
    assert all(record is not None and record.get("data-print-role") == "row" for record in records)
    assert records[0].get("data-print-hidden") == (None if one_drug else "true")
    assert records[1].get("data-print-hidden") == "true"
    assert section.get("data-print-hidden") == (None if one_drug else "true")
    if one_drug:
        assert records[0].select_one('[data-print-id="drug_1"] [data-print-role="value"]').get_text() == "架空薬"

def test_common_print_keeps_multiple_choices_and_hidden_details():
    fields = (FieldDefinition("flag", "有無", kind="choice"),
              FieldDefinition("choice", "選択", kind="multi"), FieldDefinition("detail", "内容"))
    parts = (group_part("group", "区分", value_part("flag", "有無", part="presence"),
                        value_part("choice", "選択"), value_part("detail", "内容"), state_key="flag"),)
    page = _printed_page(fields, parts, {"flag": "なし", "choice": ["甲", "乙"], "detail": "残した値"})
    assert page.select_one('[data-print-id="group"]')["data-print-state"] == "none"
    assert [node.get_text() for node in page.select('[data-print-id="choice"] li')] == ["甲", "乙"]
    assert page.select_one('[data-print-id="detail"] [data-print-role="value"]').get_text() == "残した値"

def _kango_print(values):
    form = FORM_DEFINITIONS["kango"]
    request = Request({"type": "http", "app": main.app, "method": "GET", "path": "/",
                       "headers": [], "query_string": b"", "router": main.app.router,
                       "root_path": "", "scheme": "http", "server": ("testserver", 80)})
    response = main._render_print(request, form, {"id": 1, "ptid": 1}, values,
                                  {"resident_number": "6080"}, [], {})
    return BeautifulSoup(response.body, "html.parser")


@pytest.mark.parametrize(("checked", "expected"), [(False, ""), (True, "未接種")])
def test_vaccine_status_requires_an_unvaccinated_check(checked, expected):
    page = _kango_print({"vac_corona_none": checked, "vac_corona_date": "2026-11-05"})
    status = page.select_one('[data-print-id="vac_corona_none"]')
    assert status.select_one('[data-print-role="value"]').get_text() == expected
    assert status["data-print-state"] == ("filled" if checked else "unchecked")
    assert page.select_one('[data-print-id="vac_corona_date"] [data-print-role="value"]').get_text() == "2026/11/5"


@pytest.mark.parametrize("value", ["あり", "なし"])
def test_catheter_and_gastrostomy_presence_survives_empty_details(value):
    page = _kango_print({"balloon": value, "irou": value})
    for key in ("balloon", "irou"):
        assert page.select_one(f'[data-print-id="{key}"] [data-print-role="value"]').get_text() == value


def test_bowel_details_and_other_text_survive_missing_dates_and_other_selections():
    page = _kango_print({"haiben_form": "軟便", "haiben_amount": "少量", "shushoku": "常食",
                         "shushoku_other": "残した補足", "irou": "なし", "irou_note": "残した情報"})
    for key, expected in (("haiben_form", "軟便"), ("haiben_amount", "少量"),
                          ("shushoku_other", "残した補足"), ("irou_note", "残した情報")):
        assert page.select_one(f'[data-print-id="{key}"] [data-print-role="value"]').get_text() == expected
    assert page.select_one('[data-print-id="gastrostomy"]')["data-print-state"] == "none"
    assert not page.select_one('[data-print-id="shushoku_other"]').has_attr("data-print-hidden")

def test_input_layout_preserves_explicit_keys_and_does_not_fabricate_missing_names():
    schema = FormSchema(
        "sample",
        "見本",
        "2026-12-18",
        (
            FieldDefinition("alpha", "項目A"),
            FieldDefinition("beta", "項目B"),
            FieldDefinition("gamma", "項目C"),
            FieldDefinition("extra", "未配置項目"),
        ),
    )

    default_form = resolve_input_layout(schema)
    assert [s.key for s in default_form.sections] == ["fields"]
    assert [g.print_id for g in default_form.sections[0].groups] == [
        "group-alpha", "group-beta", "group-gamma", "group-extra",
    ]

    explicit = resolve_input_layout(
        schema,
        (
            Section("区分1", (
                Group("まとまり1", (Control("alpha"), Control("beta")), key="pair"),
                Group("名前なし", (Control("gamma"),)),
            ), key="first-sec"),
            Section("名前なし区分", ()),
        ),
    )
    assert explicit.sections[0].key == "first-sec"
    assert explicit.sections[0].groups[0].print_id == "group-pair"
    assert explicit.sections[0].groups[1].print_id == ""
    assert explicit.sections[1].key == ""
    assert explicit.sections[2].key == "other"
    assert explicit.sections[2].groups[0].print_id == "group-extra"

    reordered = resolve_input_layout(
        schema,
        (
            Section("名前なし区分", ()),
            Section("区分1", (
                Group("名前なし", (Control("gamma"),)),
                Group("まとまり1", (Control("extra"), Control("alpha"), Control("beta")), key="pair"),
            ), key="first-sec"),
        ),
    )
    assert reordered.sections[1].key == "first-sec"
    assert reordered.sections[1].groups[1].print_id == "group-pair"
