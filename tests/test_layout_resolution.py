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
from app.forms.printing import (
    format_field_pairs,
    format_field_summary,
    format_other_choice,
    format_presence_details,
    print_group_items,
)
from app.forms.print_layout import (
    PrintControl,
    PrintField,
    PrintGroup,
    PrintCell,
    PrintLine,
    PrintNoteList,
    PrintSection,
    ResolvedPrintGroup,
)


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
    print_sections = (PrintSection("概要", (PrintGroup("状態", (PrintControl("status"),)),)),)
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

    printed_form = printed.context["form"]
    printed_section_values = [
        (field.key, printed.context["values"][field.key])
        for section in printed_form.sections
        for group in section.groups
        for field in group.fields
    ]
    assert printed_section_values == [("status", "要確認"), ("note", "観察を継続")]


def test_input_and_print_layouts_reject_references_to_missing_fields():
    from app.forms import input_layout, print_layout
    schema = FormSchema(
        key="broken",
        title="不正な配置",
        revised="2026年1月1日",
        fields=(FieldDefinition("status", "状態"),),
    )
    input_sections = (
        Section("概要", (Group("欠落", (Control("missing"),)),)),
    )
    print_sections = (
        PrintSection("概要", (PrintGroup("欠落", (PrintControl("missing"),)),)),
    )

    with pytest.raises(ValueError):
        input_layout.resolve(schema, input_sections)
    with pytest.raises(ValueError):
        print_layout.resolve(schema, print_sections)


def test_build_print_sections_renders_notes_and_custom_group_formatters():
    from app.forms.printing import build_print_sections
    from app.forms import print_layout

    schema = FormSchema(
        key="fmt_probe",
        title="整形確認帳票",
        revised="2026年1月1日",
        fields=(
            FieldDefinition("enabled", "実施", kind="check"),
            FieldDefinition("detail", "内容"),
        ),
    )
    sections = (
        PrintSection(
            "案内",
            notes=(
                PrintNoteList(("区分A", "区分B")),
                PrintNoteList(("注意書き1", "注意書き2"), bulleted=True),
            ),
        ),
        PrintSection(
            "詳細",
            (
                PrintGroup(
                    "実施内容",
                    (PrintControl("enabled"), PrintControl("detail")),
                    formatter=lambda values, fields: [
                        PrintCell("detail", f"{fields['detail'].label}: {values.get('detail') or ''}")
                    ]
                    if values.get("enabled")
                    else [],
                ),
            ),
        ),
    )
    resolved = print_layout.resolve(
        schema,
        sections,
        print_title="整形確認帳票　特別版",
        show_address=True,
        show_keyperson=True,
        show_writer=True,
    )
    assert resolved.print_title == "整形確認帳票　特別版"
    assert resolved.show_address is True
    assert resolved.show_keyperson is True
    assert resolved.show_writer is True

    omitted = build_print_sections(resolved, {"enabled": False, "detail": "残っている値"})
    assert [(s.title, s.values) for s in omitted] == [("案内", ()), ("詳細", ())]
    assert omitted[0].notes == sections[0].notes

    shown = build_print_sections(resolved, {"enabled": True, "detail": "実施済みの内容"})
    assert shown[1].values == ("内容: 実施済みの内容",)


def test_custom_print_formatter_cannot_read_fields_by_position():
    from app.forms import print_layout
    from app.forms.printing import build_print_sections

    schema = FormSchema(
        key="position_probe",
        title="位置参照確認帳票",
        revised="2026年1月1日",
        fields=(FieldDefinition("detail", "内容"),),
    )
    sections = (
        PrintSection(
            "内容",
            (
                PrintGroup(
                    "内容",
                    (PrintControl("detail"),),
                    formatter=lambda _values, fields: str(fields[0]),
                ),
            ),
        ),
    )
    resolved = print_layout.resolve(schema, sections)

    with pytest.raises(KeyError):
        build_print_sections(resolved, {"detail": "記載"})


def test_print_title_field_formats_era_month_and_skips_missing_fallback():
    from app.forms.printing import build_print_sections, format_header_value
    from app.forms import print_layout

    schema = FormSchema(
        key="hdr_probe",
        title="見出し項目確認",
        revised="2026年1月1日",
        fields=(
            FieldDefinition("target_date", "対象月", kind="date"),
            FieldDefinition("note", "備考"),
        ),
    )
    sections = (PrintSection("本文", (PrintGroup("備考", (PrintControl("note"),)),)),)
    resolved = print_layout.resolve(schema, sections, print_title_field="target_date")

    assert resolved.show_address is False and resolved.show_keyperson is False and resolved.show_writer is False
    assert [s.title for s in build_print_sections(resolved, {"target_date": "2026-11-05", "note": "本文"})] == ["本文"]
    assert format_header_value(resolved, {"target_date": "2026-11-05"}) == "令和8年11月分"

    with pytest.raises(ValueError):
        print_layout.resolve(schema, sections, print_title_field="missing")
    with pytest.raises(ValueError):
        print_layout.resolve(schema, sections, past_history_note_field="missing")


def test_common_print_sections_support_when_and_past_history_note():
    from app.forms.printing import build_print_sections
    from app.forms import print_layout

    schema = FormSchema(
        key="common_probe",
        title="共通確認帳票",
        revised="2026年1月1日",
        fields=(
            FieldDefinition("flag", "有無", kind="choice", options=("あり", "なし")),
            FieldDefinition("cond_val", "条件項目"),
            FieldDefinition("past_note", "既往メモ"),
        ),
    )
    sections = (
        PrintSection(
            "条件付き",
            (PrintGroup("条件項目", (PrintControl("cond_val"),)),),
            when=lambda v: v.get("flag") != "なし",
        ),
        PrintSection("本文", (PrintGroup("", (PrintControl("flag"),)),)),
    )
    resolved = print_layout.resolve(schema, sections, past_history_note_field="past_note")
    form_def = FormDefinition(schema=schema, print_sections=sections, past_history_note_field="past_note")

    hidden_doc = form_def.build_print_document(
        resolved, {"flag": "なし", "cond_val": "非表示", "past_note": "備考メモ"}
    )
    assert [(s.title, s.values) for s in hidden_doc.sections] == [("本文", ("なし",))]
    assert hidden_doc.past_history_note == "備考メモ"

    assert [s.values for s in build_print_sections(resolved, {})] == [(), ()]


def test_print_callout_field_allows_section_reuse_and_rejects_missing_field():
    from app.forms import print_layout

    schema = FormSchema(
        key="callout_probe",
        title="枠表示確認帳票",
        revised="2026年1月1日",
        fields=(
            FieldDefinition("status", "状態", kind="choice", options=("安定", "要確認")),
            FieldDefinition("note", "備考"),
        ),
    )
    sections = (
        PrintSection("概要", (PrintGroup("状態", (PrintControl("status"),)),)),
    )
    resolved = print_layout.resolve(schema, sections, print_callout_field="status")
    form_def = FormDefinition(schema=schema, print_sections=sections, print_callout_field="status")

    doc = form_def.build_print_document(resolved, {"status": "要確認", "note": "経過観察"})
    assert doc.callout_value == "要確認"
    assert doc.sections[0].values == ("要確認",)
    assert doc.sections[1].values == ("経過観察",)

    with pytest.raises(ValueError):
        print_layout.resolve(schema, sections, print_callout_field="missing")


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



# --- まとまりの名前は宣言だけで決まる（Issue #114） ---

def _printed_page(
    fields: tuple[FieldDefinition, ...],
    sections: tuple[PrintSection, ...],
    values: dict,
    provenance: dict | None = None,
    source_keys: dict[str, str] | None = None,
) -> BeautifulSoup:
    """架空の帳票の全区分を、共通の印刷処理とテンプレートで描く。"""
    from app.forms import print_layout

    schema = FormSchema(key="print_probe", title="印刷確認帳票", revised="2026年1月1日", fields=fields)
    form = FormDefinition(schema=schema, print_sections=sections, source_keys=source_keys or {})
    document = form.build_print_document(print_layout.resolve(schema, sections), values, provenance)
    report_section = main.templates.env.get_template("_ui.html").module.report_section
    return BeautifulSoup("".join(str(report_section(section)) for section in document.sections), "html.parser")


def _only(page, name: str):
    found = page.select(f'[data-print-id="{name}"]')
    assert len(found) == 1, f"{name} の要素が {len(found)} 個あります"
    return found[0]


def _printed_texts(
    fields: tuple[FieldDefinition, ...],
    groups: tuple[PrintGroup, ...],
    values: dict,
    provenance: dict | None = None,
    source_keys: dict[str, str] | None = None,
) -> list[str]:
    """架空の帳票の1区分を描き、区分の見出しより後の文字を取り出す。"""
    page = _printed_page(fields, (PrintSection("架空区分", groups),), values, provenance, source_keys)
    texts = list(page.stripped_strings)
    assert texts[0] == "架空区分"
    return texts[1:]


def _after(texts: list[str], text: str) -> str:
    """ある文字（名前）のすぐ後に出る文字（その名前の値）。"""
    return texts[texts.index(text) + 1]


def _imedic_source(recorded_on: str, **extra) -> dict:
    return {"origin": "imedic", "recorded_on": recorded_on, "source_label": "架空記録",
            "date_kind": "記録日", "status": "present", **extra}


def _memo_line(values, _fields):
    return PrintLine((PrintCell("memo", values["memo"], "甲"),), key="memo-line")


_NAME_SHAPES = {
    "cell": ({}, "値"),
    "formatter-cells": ({"formatter": lambda values, _fields: [PrintCell("memo", values["memo"], "甲")]}, "値"),
    "formatter-line": ({"formatter": _memo_line}, "値"),
}


@pytest.mark.parametrize("shape", sorted(_NAME_SHAPES))
def test_named_print_group_shows_its_name_whatever_the_formatter_shape(shape):
    options, value_text = _NAME_SHAPES[shape]
    fields = (FieldDefinition("memo", "項目の名前"),)
    controls = (PrintControl("memo"),)

    named = _printed_texts(fields, (PrintGroup("架空名", controls, **options),), {"memo": value_text})
    unnamed = _printed_texts(fields, (PrintGroup("", controls, **options),), {"memo": value_text})

    assert named.count("架空名") == 1
    assert named.index("架空名") < named.index(value_text)
    assert [text for text in named if text != "架空名"] == unnamed


_PARALYSIS_FIELDS = (
    FieldDefinition("mahi_x", "架空の麻痺 あり", kind="check"),
    FieldDefinition("mahi_x_note", "架空の麻痺 備考"),
)
_PARALYSIS_GROUP = PrintGroup(
    "架空の麻痺",
    (PrintControl("mahi_x", short="あり"), PrintControl("mahi_x_note", short="備考")),
    key="paralysis",
)


def _dated_source_keys() -> dict[str, str]:
    from app.importer import DATED_SOURCE_KEYS

    dated = sorted(DATED_SOURCE_KEYS)
    return {"mahi_x": dated[0], "mahi_x_note": dated[1]}


def test_print_omits_provenance_notes_while_keeping_values_and_states():
    from app.importer import DATED_SOURCE_KEYS

    dated = sorted(DATED_SOURCE_KEYS)
    fields = _PARALYSIS_FIELDS + (
        FieldDefinition("prev_memo", "前回引き継ぎメモ"),
        FieldDefinition("multi_wear", "複数選択項目", kind="multi", options=("オムツ", "パッド")),
        FieldDefinition("measured_on", "項目側の名前", kind="date"),
    )
    sections = (
        PrintSection("架空区分", (
            _PARALYSIS_GROUP,
            PrintGroup("前回メモ", (PrintControl("prev_memo"),), key="prev-group"),
            PrintGroup("複数選択", (PrintControl("multi_wear"),), key="multi-group"),
            PrintGroup("架空日時", (PrintControl("measured_on"),), key="measured"),
        )),
    )
    values = {
        "mahi_x": True,
        "mahi_x_note": "右上肢",
        "prev_memo": "前回からの引き継ぎ文",
        "multi_wear": ["オムツ", "パッド"],
        "measured_on": None,
    }
    provenance = {
        "mahi_x": _imedic_source("2025-04-17"),
        "mahi_x_note": _imedic_source("2026-09-23"),
        "prev_memo": {"origin": "prev", "recorded_on": "2026-10-18", "source_label": "前回サマリー",
                      "date_kind": "記載日", "status": "present"},
        "multi_wear": {
            "origin": "imedic", "status": "partial",
            "selections": {
                "オムツ": _imedic_source("2026-11-20", source_label="排せつ支援計画", date_kind="評価日"),
                "パッド": {"origin": "prev", "recorded_on": "2026-10-18", "source_label": "前回サマリー",
                           "date_kind": "記載日", "status": "present"},
            },
        },
        "measured_on": _imedic_source("2026-12-01", status="missing"),
    }
    source_keys = {
        **_dated_source_keys(),
        "prev_memo": dated[2],
        "multi_wear": dated[3],
        "measured_on": dated[0],
    }

    page = _printed_page(fields, sections, values, provenance, source_keys)

    assert page.select('dd[data-print-role="note"]') == []
    full_text = page.get_text()
    for forbidden in ("i-MEDIC", "前回サマリー", "記録日", "記載日", "評価日", "2025", "2026"):
        assert forbidden not in full_text

    assert _only(page, "paralysis").select_one("h3").get_text() == "架空の麻痺"
    assert _only(page, "mahi_x").get_text() == "あり"
    assert _only(page, "mahi_x_note").get_text() == "右上肢"
    assert _only(page, "prev_memo").get_text() == "前回からの引き継ぎ文"
    assert [li.get_text() for li in _only(page, "multi_wear").select("ul > li")] == ["オムツ", "パッド"]

    assert _only(page, "measured").select_one("h3").get_text() == "架空日時"
    without_value = _only(page, "measured_on")
    assert without_value.get_text() == ""
    state = without_value.find_next_sibling()
    assert state is not None and state["data-print-role"] == "state"
    assert state.get_text().strip() == "記録なし"


def test_nurse_info_print_omits_empty_source_status_and_reference():
    from app.doctype import FORM_DEFINITIONS
    from app.forms import print_layout

    form = FORM_DEFINITIONS["nurse_info"]
    resolved = print_layout.resolve(form.schema, form.print_sections)
    values = {"height": None, "gengo": None}
    provenance = {
        "height": _imedic_source("2026-12-01", status="missing"),
        "gengo": _imedic_source("2026-12-01", status="reference_only", reference_value="部分床"),
    }
    document = form.build_print_document(resolved, values, provenance)
    report_section = main.templates.env.get_template("_ui.html").module.report_section
    page = BeautifulSoup("".join(str(report_section(section)) for section in document.sections), "html.parser")

    assert page.select('dd[data-print-role="state"]') == []
    assert page.select('dd[data-print-role="reference"]') == []
    assert page.select('dd[data-print-role="note"]') == []


def test_access_migrated_record_prints_like_a_record_without_sources():
    values = {"mahi_x": True, "mahi_x_note": None}
    access = {
        key: {"origin": "access", "recorded_on": "2026-01-01", "source_label": "Access 架空表",
              "date_kind": "記録日", "status": "empty" if values[key] is None else "present", "note": ""}
        for key in values
    }

    migrated = _printed_texts(_PARALYSIS_FIELDS, (_PARALYSIS_GROUP,), values, access, _dated_source_keys())
    plain = _printed_texts(_PARALYSIS_FIELDS, (_PARALYSIS_GROUP,), values)

    assert migrated == plain
    assert plain[0] == "架空の麻痺"


def test_empty_value_with_only_a_source_keeps_the_group_name():
    from app.importer import DATED_SOURCE_KEYS

    fields = (FieldDefinition("measured_on", "項目側の名前", kind="date"),)
    page = _printed_page(
        fields,
        (PrintSection("架空区分", (PrintGroup("架空日時", (PrintControl("measured_on"),), key="measured"),)),),
        {"measured_on": None},
        {"measured_on": _imedic_source("2025-04-17", status="missing")},
        {"measured_on": sorted(DATED_SOURCE_KEYS)[0]},
    )

    assert _only(page, "measured").select_one("h3").get_text() == "架空日時"
    state = _only(page, "measured_on").find_next_sibling(attrs={"data-print-role": "state"})
    assert state is not None and state.get_text().strip() == "記録なし"


@pytest.mark.parametrize("dated", [False, True])
def test_reference_value_prints_apart_from_the_empty_value(dated):
    from app.importer import DATED_SOURCE_KEYS

    fields = (FieldDefinition("tooth", "項目側の名前", kind="choice", options=("上", "下")),)
    source_key = sorted(DATED_SOURCE_KEYS)[0] if dated else "fictional_undated_source"
    page = _printed_page(
        fields,
        (PrintSection("架空区分", (PrintGroup("架空の歯", (PrintControl("tooth"),), key="teeth"),)),),
        {"tooth": None},
        {"tooth": _imedic_source("2025-04-17", status="reference_only", reference_value="部分床")},
        {"tooth": source_key},
    )

    assert _only(page, "teeth").select_one("h3").get_text() == "架空の歯"
    cell = _only(page, "tooth")
    assert cell.get_text() == ""
    reference = cell.find_next_sibling()
    assert (reference["data-print-role"], reference.get_text()) == ("reference", "部分床")
    assert page.select('dd[data-print-role="state"]') == []
    assert page.select('dd[data-print-role="note"]') == []


@pytest.mark.parametrize(("checked", "expected_text", "expected_unchecked"), [
    (True, "該当", False),
    (False, "なし", True),
])
def test_check_field_is_printed_with_state_distinguishing_checked_unchecked_and_none(
    checked, expected_text, expected_unchecked
):
    """チェック項目は True/False ともに項目名と状態の欄として出て、未入力(None)は出ない。"""
    fields = (
        FieldDefinition("trouble", "架空の障害 あり", kind="check"),
        FieldDefinition("trouble_note", "架空の障害 備考"),
    )
    group = PrintGroup("架空の障害", (
        PrintControl("trouble", short="障害", checked="該当"), PrintControl("trouble_note", short="備考"),
    ))
    page = _printed_page(fields, (PrintSection("架空区分", (group,)),), {"trouble": checked, "trouble_note": "軽度"})

    assert _only(page, "trouble_note").get_text() == "軽度"
    cell = _only(page, "trouble")
    assert (cell.find_previous_sibling("dt").get_text(), cell.get_text()) == ("障害", expected_text)
    if expected_unchecked:
        assert cell.get("data-print-state") == "unchecked"
    else:
        assert not cell.has_attr("data-print-state")

    none_page = _printed_page(
        fields, (PrintSection("架空区分", (group,)),), {"trouble": None, "trouble_note": "軽度"},
    )
    assert none_page.select('[data-print-id="trouble"]') == []


def test_each_selected_choice_of_a_multi_value_is_its_own_element():
    fields = (FieldDefinition("parts", "部位", kind="multi", options=("甲", "乙", "丙")),)
    page = _printed_page(
        fields, (PrintSection("区分", (PrintGroup("", (PrintControl("parts"),)),)),), {"parts": ["甲", "丙"]},
    )

    assert [choice.get_text() for choice in _only(page, "parts").select("li")] == ["甲", "丙"]


# --- 区分・まとまり・行・欄の名前（data-print-id） ---

@pytest.mark.parametrize("reverse", [False, True])
def test_print_id_selects_one_section_group_and_field_wherever_they_are_placed(reverse):
    fields = (
        FieldDefinition("a", "甲"), FieldDefinition("b", "乙"), FieldDefinition("memo", "記録", kind="textarea"),
    )
    sections = (
        PrintSection("第一", (PrintGroup(
            "まとまり", (PrintControl("a"), PrintControl("b")), formatter=format_field_pairs, key="pair-group",
        ),), key="first"),
        PrintSection("第二", (PrintGroup("", (PrintControl("memo"),), key="memo-group"),), key="second"),
    )
    page = _printed_page(fields, tuple(reversed(sections)) if reverse else sections,
                         {"a": "甲の値", "b": "乙の値", "memo": "長い文章"})

    assert _only(page, "second").select_one("h2").get_text() == "第二"
    group = _only(page, "pair-group")
    assert "まとまり" in group.get_text()
    _only(page, "a")
    _only(page, "b")
    assert _only(group, "a").get_text() == "甲の値"
    assert _only(group, "b").get_text() == "乙の値"
    memo = _only(page, "memo")
    assert memo["data-print-role"] == "cell" and memo.get_text() == "長い文章"


def _fields_of(*keys: str) -> tuple[FieldDefinition, ...]:
    return tuple(
        FieldDefinition(key, f"項目{key}", "choice", options=("値a", "値b")) if key == "choice"
        else FieldDefinition(key, f"項目{key}")
        for key in keys
    )


@pytest.mark.parametrize(("formatter", "keys", "values"), [
    (None, ("a", "b"), ("値a", "値b")),
    (format_field_summary, ("a", "b"), ("値a", "値b")),
    (format_other_choice, ("choice", "choice_other"), ("値a", "値b")),
    (format_presence_details, ("a", "b"), ("値a", "値b")),
])
def test_values_shown_on_one_line_are_separate_fields_wrapped_by_a_row(formatter, keys, values):
    given = dict(zip(keys, values))
    if "choice" in given:
        given["choice"] = [given["choice"], "その他"]
    group = PrintGroup(
        "まとまり", tuple(PrintControl(key, short=short) for key, short in zip(keys, ("甲", "乙"))),
        formatter=formatter, key="joined",
    )
    page = _printed_page(_fields_of(*keys), (PrintSection("区分", (group,)),), given)

    assert _only(page, "joined").select_one("h3").get_text() == "まとまり"
    row = _only(page, "joined-row")
    assert row["data-print-role"] == "row"
    assert [cell["data-print-id"] for cell in row.select('[data-print-role="cell"]')] == list(keys)
    for key, value, short in zip(keys, values, ("甲", "乙")):
        cell = _only(row, key)
        assert cell.get_text() == value
        name = cell.find_previous_sibling()
        assert (name.name, name.get_text()) == ("dt", short)
    # 項目の間に、区切りの文字を置かない
    assert not "".join(row.find_all(string=True, recursive=False)).strip()


@pytest.mark.parametrize("formatter", [None, format_field_summary, format_presence_details])
@pytest.mark.parametrize("values", [{"a": "値a", "b": "値b"}, {"a": "値a", "b": None}, {"a": None, "b": "値b"}])
def test_a_row_defined_by_the_group_stays_a_row_however_many_fields_have_values(formatter, values):
    group = PrintGroup("まとまり", (PrintControl("a"), PrintControl("b")), formatter=formatter, key="joined")
    page = _printed_page(_fields_of("a", "b"), (PrintSection("区分", (group,)),), values)

    row = _only(page, "joined-row")
    assert row["data-print-role"] == "row"
    assert [cell["data-print-id"] for cell in row.select('[data-print-role="cell"]')] == [
        key for key, value in values.items() if value
    ]


@pytest.mark.parametrize(("selected", "other"), [(["値a", "その他"], "記述"), (["その他"], "記述"), (["その他"], None)])
def test_other_stays_in_the_cell_of_the_choice_and_the_text_prints_in_its_own_cell(selected, other):
    fields = (
        FieldDefinition("choice", "選択", "multi", options=("値a", "その他")),
        FieldDefinition("choice_other", "記述"),
    )
    group = PrintGroup(
        "まとまり", (PrintControl("choice"), PrintControl("choice_other")),
        formatter=format_other_choice, key="other-choice",
    )
    page = _printed_page(fields, (PrintSection("区分", (group,)),), {"choice": selected, "choice_other": other})

    assert [item.get_text() for item in _only(page, "choice").select("li")] == selected
    assert [cell.get_text() for cell in page.select('[data-print-id="choice_other"]')] == ([other] if other else [])


def test_rows_from_one_formatter_are_selected_by_their_own_names():
    def two_lines(values, _fields):
        return [
            PrintLine((PrintCell("a", values["a"]),), key="first-line", name="一行目"),
            PrintLine((PrintCell("b", values["b"]),), key="second-line", name="二行目"),
        ]

    group = PrintGroup("", (PrintControl("a"), PrintControl("b")), formatter=two_lines, key="lines")
    page = _printed_page(_fields_of("a", "b"), (PrintSection("区分", (group,)),), {"a": "値a", "b": "値b"})

    for line, name, own, other in (("first-line", "一行目", "a", "b"), ("second-line", "二行目", "b", "a")):
        row = _only(page, line)
        assert row.select_one("dt").get_text() == name
        _only(row, own)
        assert not row.select(f'[data-print-id="{other}"]')


def test_sections_left_out_of_print_are_decided_by_the_definition_not_the_heading():
    sections = (
        PrintSection("記載", (PrintGroup("", (PrintControl("a"),)),), key="not-printed", printed=False),
        PrintSection("記載", (PrintGroup("", (PrintControl("b"),)),), key="printed-record"),
    )
    page = _printed_page(_fields_of("a", "b"), sections, {"a": "値a", "b": "値b"})

    assert not page.select('[data-print-id="not-printed"]')
    _only(page, "printed-record")


def test_unchecked_check_fields_are_printed_across_all_common_group_formats():
    """共通印刷の単一・複数・format_field_summary・format_presence_details で未チェック(False)が
    data-print-state="unchecked" 付きで出て、True と None と CSS セレクタで区別できる。
    """
    fields = (
        FieldDefinition("single_false", "単一未", kind="check"),
        FieldDefinition("single_true", "単一済", kind="check"),
        FieldDefinition("single_none", "単一未入力", kind="check"),
        FieldDefinition("multi_false", "複数未", kind="check"),
        FieldDefinition("multi_true", "複数済", kind="check"),
        FieldDefinition("multi_none", "複数未入力", kind="check"),
        FieldDefinition("summary_false", "概要未", kind="check"),
        FieldDefinition("summary_true", "概要済", kind="check"),
        FieldDefinition("summary_none", "概要未入力", kind="check"),
        FieldDefinition("presence_false", "有無未", kind="check"),
        FieldDefinition("presence_detail", "付随", kind="text"),
        FieldDefinition("presence_none_flag", "有無未入力", kind="check"),
        FieldDefinition("presence_none_detail", "有無未入力付随", kind="text"),
    )
    sections = (
        PrintSection("区分", (
            PrintGroup("単一未", (PrintControl("single_false"),), key="g-sf"),
            PrintGroup("単一済", (PrintControl("single_true"),), key="g-st"),
            PrintGroup("単一未入力", (PrintControl("single_none"),), key="g-sn"),
            PrintGroup("複数", (
                PrintControl("multi_false"), PrintControl("multi_true"), PrintControl("multi_none"),
            ), key="g-m"),
            PrintGroup("概要", (
                PrintControl("summary_false"), PrintControl("summary_true"), PrintControl("summary_none"),
            ), formatter=format_field_summary, key="g-sum"),
            PrintGroup("有無未", (
                PrintControl("presence_false"), PrintControl("presence_detail"),
            ), formatter=format_presence_details, key="g-pf"),
            PrintGroup("有無未入力", (
                PrintControl("presence_none_flag"), PrintControl("presence_none_detail"),
            ), formatter=format_presence_details, key="g-pn"),
        )),
    )
    values = {
        "single_false": False, "single_true": True, "single_none": None,
        "multi_false": False, "multi_true": True, "multi_none": None,
        "summary_false": False, "summary_true": True, "summary_none": None,
        "presence_false": False, "presence_detail": "出ない付随",
        "presence_none_flag": None, "presence_none_detail": "出ない付随2",
    }
    page = _printed_page(fields, sections, values)

    for key in ("single_false", "multi_false", "summary_false", "presence_false"):
        cells = page.select(f'dd[data-print-role="cell"][data-print-id="{key}"][data-print-state="unchecked"]')
        assert len(cells) == 1, key
        assert cells[0].get_text() == "なし"

    for key in ("single_true", "multi_true", "summary_true"):
        cells = page.select(f'dd[data-print-role="cell"][data-print-id="{key}"]:not([data-print-state="unchecked"])')
        assert len(cells) == 1, key
        assert cells[0].get_text() == "あり"

    for key in ("single_none", "multi_none", "summary_none", "presence_detail", "presence_none_flag", "presence_none_detail"):
        assert page.select(f'[data-print-id="{key}"]') == [], key


def test_print_group_items_rejects_undefined_key_unless_marked_derived():
    fields = (PrintField(FieldDefinition("known", "既知項目"), "既知", ()),)

    undeclared = ResolvedPrintGroup(
        "未定義確認",
        fields,
        formatter=lambda _v, _f: [PrintCell("missing_key", "値")],
        key="g-undeclared",
    )
    with pytest.raises(KeyError):
        print_group_items(undeclared, {})

    derived_cell = PrintCell("derived_period_from", "2024/3/11", "開始", derived=True)
    derived_group = ResolvedPrintGroup(
        "派生欄確認",
        fields,
        formatter=lambda _v, _f: [derived_cell],
        key="g-derived",
    )
    assert print_group_items(derived_group, {}) == [derived_cell]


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
