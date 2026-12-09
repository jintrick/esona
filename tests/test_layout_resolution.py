"""新しく登録する帳票が、既定の共通入力画面へ項目を渡すことを確認する。"""

from __future__ import annotations

from fastapi import Request
from fastapi.testclient import TestClient
import pytest

from app import main
from app.doctype import FORM_DEFINITIONS, FORM_SLUGS, FORMS, SLUG_OF, register_form_definitions
from app.forms.definition import FormDefinition
from app.forms.form_schema import FieldDefinition, FormSchema
from app.importer import Imported
from app.forms.input_layout import Control, Group, Section, ValueCondition
from app.forms.print_layout import (
    PrintControl,
    PrintGroup,
    PrintNoteList,
    PrintPair,
    PrintRow,
    PrintSection,
    RenderedPrintSection,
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


def test_rendered_print_section_blocks_preserve_order_across_row_kinds():
    section = RenderedPrintSection(
        "混合セクション",
        (
            PrintRow("項目A", "値A"),
            PrintRow("項目B", "値B"),
            PrintRow(text="小見出し", layout="subheading"),
            PrintRow(text="独立段落", layout="paragraph"),
            PrintRow(
                layout="pair-list",
                pair_list_layout="vitals",
                pairs=(PrintPair("", "2026/11/5 9:05"), PrintPair("BT", "36.5℃")),
            ),
            PrintRow("自由記述", "複数行の記述", layout="multiline"),
        ),
    )

    blocks = section.blocks

    assert [(b.kind, b.pair_list_layout, b.text) for b in blocks] == [
        ("pair_list", "", ""),
        ("subheading", "", "小見出し"),
        ("paragraph", "", "独立段落"),
        ("pair_list", "vitals", ""),
        ("pair_list", "", ""),
    ]
    assert [(r.label, r.text, r.layout) for r in blocks[0].rows] == [
        ("項目A", "値A", "inline"),
        ("項目B", "値B", "inline"),
    ]
    assert [(r.label, r.text, r.layout) for r in blocks[3].rows] == [
        ("", "2026/11/5 9:05", "value-only"),
        ("BT", "36.5℃", "inline"),
    ]
    assert [(r.label, r.text, r.layout) for r in blocks[4].rows] == [
        ("自由記述", "複数行の記述", "multiline"),
    ]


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
                    formatter=lambda values, fields: f"{fields['detail'].label}: {values.get('detail') or ''}"
                    if values.get("enabled")
                    else "",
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
    assert [(s.title, s.rows) for s in omitted] == [
        (
            "案内",
            (
                PrintRow(layout="notes", items=("区分A", "区分B"), bulleted=False),
                PrintRow(layout="notes", items=("注意書き1", "注意書き2"), bulleted=True),
            ),
        ),
        ("詳細", ()),
    ]
    assert [(b.kind, b.items, b.bulleted) for b in omitted[0].blocks] == [
        ("notes", ("区分A", "区分B"), False),
        ("notes", ("注意書き1", "注意書き2"), True),
    ]

    shown = build_print_sections(resolved, {"enabled": True, "detail": "実施済みの内容"})
    assert shown[1].rows == (
        PrintRow("実施内容", "内容: 実施済みの内容", "inline"),
    )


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


def test_common_print_sections_support_when_subheading_and_section_pair_list():
    from app.forms.printing import build_print_sections
    from app.forms import print_layout

    schema = FormSchema(
        key="common_probe",
        title="共通確認帳票",
        revised="2026年1月1日",
        fields=(
            FieldDefinition("flag", "有無", kind="choice", options=("あり", "なし")),
            FieldDefinition("cond_val", "条件項目"),
            FieldDefinition("when_text", "日時"),
            FieldDefinition("val_a", "項目A", kind="number", unit="kg"),
            FieldDefinition("past_note", "既往メモ"),
        ),
    )
    sections = (
        PrintSection(
            "条件付き",
            (PrintGroup("条件項目", (PrintControl("cond_val"),)),),
            when=lambda v: v.get("flag") != "なし",
        ),
        PrintSection(
            "横並びまとめ",
            (
                PrintGroup("日時", (PrintControl("when_text"),), layout="value-only"),
                PrintGroup(
                    "値",
                    (PrintControl("val_a"),),
                    formatter=lambda values, _fields: [("重さ", f"{values['val_a']}kg")]
                    if values.get("val_a")
                    else [],
                ),
            ),
            pair_list_layout="vitals",
        ),
        PrintSection(
            "小見出し付き",
            (
                PrintGroup(
                    "メモ群",
                    (PrintControl("flag"),),
                    layout="paragraph",
                    subheading="小見出し",
                    formatter=lambda values, _fields: [f"状態: {values['flag']}"]
                    if values.get("flag")
                    else [],
                ),
            ),
        ),
    )
    resolved = print_layout.resolve(schema, sections, past_history_note_field="past_note")
    form_def = FormDefinition(schema=schema, print_sections=sections, past_history_note_field="past_note")

    hidden_doc = form_def.build_print_document(
        resolved, {"flag": "なし", "cond_val": "非表示", "when_text": "10:00", "val_a": 50, "past_note": "備考メモ"}
    )
    assert [s.title for s in hidden_doc.sections] == ["横並びまとめ", "小見出し付き"]
    assert hidden_doc.past_history_note == "備考メモ"
    assert hidden_doc.sections[0].blocks[0].pair_list_layout == "vitals"
    assert [(r.label, r.text, r.layout) for r in hidden_doc.sections[0].blocks[0].rows] == [
        ("", "10:00", "value-only"),
        ("重さ", "50kg", "inline"),
    ]
    assert [(b.kind, b.text) for b in hidden_doc.sections[1].blocks] == [
        ("subheading", "小見出し"),
        ("paragraph", "状態: なし"),
    ]

    empty_sections = build_print_sections(resolved, {})
    assert [s.rows for s in empty_sections] == [(), (), ()]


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
    assert doc.sections[0].rows == (PrintRow("状態", "要確認", "inline"),)
    assert doc.sections[1].rows == (PrintRow("備考", "経過観察", "inline"),)

    with pytest.raises(ValueError):
        print_layout.resolve(schema, sections, print_callout_field="missing")


def test_print_template_loads_declared_stylesheets_after_shared_print_css(monkeypatch):
    from html.parser import HTMLParser
    import re
    from app.main import _render_print

    class _StylesheetLinkParser(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.hrefs: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag.lower() != "link":
                return
            attr_map = {name.lower(): value for name, value in attrs}
            rel_tokens = (attr_map.get("rel") or "").lower().split()
            href = attr_map.get("href")
            if "stylesheet" in rel_tokens and href:
                self.hrefs.append(href)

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
        parser = _StylesheetLinkParser()
        parser.feed(response.body.decode("utf-8"))
        parser.close()
        return [href for href in parser.hrefs if href.startswith("/static/css/pages/")]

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


def _print_probe_form(*groups: PrintGroup) -> FormDefinition:
    schema = FormSchema(
        key="print_label_probe",
        title="印刷の名前の確認",
        revised="2026年12月",
        fields=(FieldDefinition("memo", "備考"), FieldDefinition("other", "その他")),
    )
    return FormDefinition(schema=schema, print_sections=(PrintSection("区分", groups),))


@pytest.mark.parametrize("layout", ["paragraph", "value-only"])
def test_registering_rejects_named_print_group_whose_name_would_not_print(layout):
    form = _print_probe_form(PrintGroup("名前の例", (PrintControl("memo"),), layout=layout))

    with pytest.raises(ValueError) as error:
        register_form_definitions((form,))

    assert "print_label_probe" in str(error.value)
    assert "名前の例" in str(error.value)


def test_registering_accepts_print_groups_that_lose_no_name():
    form = _print_probe_form(
        PrintGroup("", (PrintControl("memo"),), layout="paragraph"),
        PrintGroup("名前の例", (PrintControl("other"),), layout="multiline"),
    )

    assert register_form_definitions((form,)) == {"print_label_probe": form}
