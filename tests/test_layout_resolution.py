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
from app.forms.input_layout import Control, Group, Section, ValueCondition
from app.forms.printing import format_field_pairs
from app.forms.print_layout import (
    PrintControl,
    PrintGroup,
    PrintNoteList,
    PrintPair,
    PrintRow,
    PrintSection,
    RenderedPrintGroup,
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
    group = RenderedPrintGroup(
        rows=(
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

    blocks = group.blocks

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
    assert [(b.kind, b.items, b.bulleted) for b in omitted[0].note_blocks] == [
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
                PrintGroup("", (PrintControl("when_text"),), layout="value-only"),
                PrintGroup(
                    "",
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
                    "",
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
    pair_lists = [block for group in hidden_doc.sections[0].groups for block in group.blocks]
    assert [block.pair_list_layout for block in pair_lists] == ["vitals", "vitals"]
    assert [(r.label, r.text, r.layout) for block in pair_lists for r in block.rows] == [
        ("", "10:00", "value-only"),
        ("重さ", "50kg", "inline"),
    ]
    assert [(b.kind, b.text) for group in hidden_doc.sections[1].groups for b in group.blocks] == [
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

def _printed_texts(
    fields: tuple[FieldDefinition, ...],
    groups: tuple[PrintGroup, ...],
    values: dict,
    provenance: dict | None = None,
    source_keys: dict[str, str] | None = None,
    **section_options,
) -> list[str]:
    """架空の帳票の1区分を、共通の印刷処理とテンプレートで描き、区分の見出しより後の文字を取り出す。"""
    from app.forms import print_layout

    schema = FormSchema(key="label_probe", title="名前確認帳票", revised="2026年1月1日", fields=fields)
    sections = (PrintSection("架空区分", groups, **section_options),)
    form = FormDefinition(schema=schema, print_sections=sections, source_keys=source_keys or {})
    resolved = print_layout.resolve(schema, sections)
    document = form.build_print_document(resolved, values, provenance)
    report_section = main.templates.env.get_template("_ui.html").module.report_section
    texts: list[str] = []
    for section in document.sections:
        if section.title == "架空区分":
            rendered = BeautifulSoup(str(report_section(section)), "html.parser")
            texts.extend(rendered.stripped_strings)
    assert texts[0] == "架空区分"
    return texts[1:]


def _after(texts: list[str], text: str) -> str:
    """ある文字（名前）のすぐ後に出る文字（その名前の値）。"""
    return texts[texts.index(text) + 1]


def _date_numbers(iso: str) -> set[int]:
    """年月日の数字。表記（区切りや「年」「月」）に依らず、日付が出ているかを確かめるのに使う。"""
    return {int(part) for part in iso.split("-")}


def _numbers_in(text: str) -> set[int]:
    return {int(number) for number in re.findall(r"\d+", text)}


def _imedic_source(recorded_on: str, **extra) -> dict:
    return {"origin": "imedic", "recorded_on": recorded_on, "source_label": "架空記録",
            "date_kind": "記録日", "status": "present", **extra}


def _pairs_of_memo(values, _fields):
    return [PrintPair("甲", values.get("memo") or ""), PrintPair("乙", "固定の値")]


_NAME_SHAPES = {
    "paragraph": (
        (FieldDefinition("memo", "項目の名前", kind="textarea"),),
        {"layout": "paragraph"}, {"memo": "長い文章"}, "長い文章",
    ),
    "value-only": (
        (FieldDefinition("memo", "項目の名前"),),
        {"layout": "value-only"}, {"memo": "短い値"}, "短い値",
    ),
    "text-list": (
        (FieldDefinition("memo", "項目の名前"),),
        {"formatter": lambda values, _fields: ["一行目", "二行目"] if values.get("memo") else []},
        {"memo": "x"}, "一行目",
    ),
    "pairs": (
        (FieldDefinition("memo", "項目の名前"),),
        {"formatter": _pairs_of_memo}, {"memo": "組の値"}, "組の値",
    ),
    "pair-list": (
        (FieldDefinition("memo", "項目の名前"),),
        {"layout": "pair-list", "formatter": _pairs_of_memo}, {"memo": "組の値"}, "組の値",
    ),
    "group-pair-list-layout": (
        (FieldDefinition("memo", "項目の名前"),),
        {"pair_list_layout": "vitals", "formatter": _pairs_of_memo}, {"memo": "組の値"}, "組の値",
    ),
}


@pytest.mark.parametrize("shape", sorted(_NAME_SHAPES))
def test_named_print_group_shows_its_name_whatever_the_layout_or_formatter_shape(shape):
    fields, options, values, value_text = _NAME_SHAPES[shape]
    controls = tuple(PrintControl(field.key) for field in fields)

    named = _printed_texts(fields, (PrintGroup("架空名", controls, **options),), values)
    unnamed = _printed_texts(fields, (PrintGroup("", controls, **options),), values)

    assert named.count("架空名") == 1
    assert named.index("架空名") < named.index(value_text)
    assert [text for text in named if text != "架空名"] == unnamed


def test_named_groups_in_a_section_pair_list_keep_their_names_and_pairs():
    fields = (FieldDefinition("memo", "項目の名前"), FieldDefinition("when", "日時"))
    groups = (
        PrintGroup("", (PrintControl("when"),)),
        PrintGroup("架空の測定", (PrintControl("memo"),), formatter=_pairs_of_memo),
        PrintGroup("架空の組", (PrintControl("memo"),), layout="pair-list", formatter=_pairs_of_memo),
    )

    texts = _printed_texts(
        fields, groups, {"memo": "組の値", "when": "朝"}, pair_list_layout="vitals", repeat_fields=True,
    )
    measured = texts.index("架空の測定")
    listed = texts.index("架空の組")

    assert texts[:measured] == ["朝"]
    assert texts[measured + 1:listed] == ["甲", "組の値", "乙", "固定の値"]
    assert texts[listed + 1:] == ["甲", "組の値", "乙", "固定の値"]


_PARALYSIS_FIELDS = (
    FieldDefinition("mahi_x", "架空の麻痺 あり", kind="check"),
    FieldDefinition("mahi_x_note", "架空の麻痺 備考"),
)
_PARALYSIS_GROUP = PrintGroup(
    "架空の麻痺",
    (PrintControl("mahi_x", short="あり"), PrintControl("mahi_x_note", short="備考")),
)


def _dated_source_keys() -> dict[str, str]:
    from app.importer import DATED_SOURCE_KEYS

    dated = sorted(DATED_SOURCE_KEYS)
    return {"mahi_x": dated[0], "mahi_x_note": dated[1]}


def test_group_with_different_record_dates_keeps_its_name_above_each_items_date():
    texts = _printed_texts(
        _PARALYSIS_FIELDS, (_PARALYSIS_GROUP,),
        {"mahi_x": True, "mahi_x_note": "右上肢"},
        {"mahi_x": _imedic_source("2025-04-17"), "mahi_x_note": _imedic_source("2026-09-23")},
        _dated_source_keys(),
    )

    assert texts.count("架空の麻痺") == 1
    assert texts.index("架空の麻痺") < texts.index("あり") < texts.index("備考")
    checked = _numbers_in(_after(texts, "あり"))
    note = _after(texts, "備考")
    assert "右上肢" in note
    assert _date_numbers("2025-04-17") <= checked
    assert not _date_numbers("2026-09-23") & checked
    assert _date_numbers("2026-09-23") <= _numbers_in(note)
    assert not _date_numbers("2025-04-17") & _numbers_in(note)


def test_group_with_one_record_date_stays_one_named_row():
    texts = _printed_texts(
        _PARALYSIS_FIELDS, (_PARALYSIS_GROUP,),
        {"mahi_x": True, "mahi_x_note": "右上肢"},
        {"mahi_x": _imedic_source("2025-04-17"), "mahi_x_note": _imedic_source("2025-04-17")},
        _dated_source_keys(),
    )

    assert texts[0] == "架空の麻痺"
    assert "備考" not in texts
    value = _after(texts, "架空の麻痺")
    assert "右上肢" in value
    assert _date_numbers("2025-04-17") <= _numbers_in(value)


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
    texts = _printed_texts(
        fields,
        (PrintGroup("架空日時", (PrintControl("measured_on"),)),),
        {"measured_on": None},
        {"measured_on": _imedic_source("2025-04-17", status="missing")},
        {"measured_on": sorted(DATED_SOURCE_KEYS)[0]},
    )

    assert texts[0] == "架空日時"
    assert _date_numbers("2025-04-17") <= _numbers_in(_after(texts, "架空日時"))
    assert all("項目側の名前" not in text for text in texts)


def test_reference_value_from_an_undated_source_prints_under_the_group_name():
    fields = (FieldDefinition("tooth", "項目側の名前", kind="choice", options=("上", "下")),)
    texts = _printed_texts(
        fields,
        (PrintGroup("架空の歯", (PrintControl("tooth"),)),),
        {"tooth": None},
        {"tooth": _imedic_source("2025-04-17", status="reference_only", reference_value="部分床")},
        {"tooth": "fictional_undated_source"},
    )

    assert texts == ["架空の歯", "部分床"]


@pytest.mark.parametrize("checked", [False, True])
def test_joined_group_prints_a_check_short_only_when_it_is_checked(checked):
    fields = (
        FieldDefinition("trouble", "架空の障害 あり", kind="check"),
        FieldDefinition("trouble_note", "架空の障害 備考"),
    )
    texts = _printed_texts(
        fields,
        (PrintGroup("架空の障害", (PrintControl("trouble", short="あり"), PrintControl("trouble_note", short="備考"))),),
        {"trouble": checked, "trouble_note": "軽度"},
    )

    value = _after(texts, "架空の障害")
    assert "軽度" in value
    assert ("あり" in value) is checked


# --- 区分・まとまり・欄の名前（data-print-id） ---

def _printed_page(fields: tuple[FieldDefinition, ...], sections: tuple[PrintSection, ...], values: dict) -> BeautifulSoup:
    """架空の帳票の全区分を、共通の印刷処理とテンプレートで描く。"""
    from app.forms import print_layout

    schema = FormSchema(key="name_probe", title="名前確認帳票", revised="2026年1月1日", fields=fields)
    form = FormDefinition(schema=schema, print_sections=sections)
    document = form.build_print_document(print_layout.resolve(schema, sections), values)
    report_section = main.templates.env.get_template("_ui.html").module.report_section
    return BeautifulSoup("".join(str(report_section(section)) for section in document.sections), "html.parser")


def _only(page, name: str):
    found = page.select(f'[data-print-id="{name}"]')
    assert len(found) == 1, f"{name} の要素が {len(found)} 個あります"
    return found[0]


@pytest.mark.parametrize("reverse", [False, True])
def test_print_id_selects_one_section_group_and_field_wherever_they_are_placed(reverse):
    fields = (
        FieldDefinition("a", "甲"), FieldDefinition("b", "乙"), FieldDefinition("memo", "記録", kind="textarea"),
    )
    sections = (
        PrintSection("第一", (PrintGroup(
            "まとまり", (PrintControl("a"), PrintControl("b")), formatter=format_field_pairs, key="pair-group",
        ),), key="first"),
        PrintSection("第二", (PrintGroup("", (PrintControl("memo"),), layout="paragraph", key="memo-group"),),
                     key="second"),
    )
    page = _printed_page(fields, tuple(reversed(sections)) if reverse else sections,
                         {"a": "甲の値", "b": "乙の値", "memo": "長い文章"})

    assert _only(page, "second").select_one("h2").get_text() == "第二"
    group = _only(page, "pair-group")
    assert "まとまり" in group.get_text()
    _only(page, "a")
    _only(page, "b")
    assert "甲の値" in _only(group, "a").get_text()
    assert "乙の値" in _only(group, "b").get_text()
    assert "長い文章" in _only(page, "memo").get_text()


def test_print_id_is_not_repeated_when_one_field_prints_as_several_rows():
    sections = (PrintSection("区分", (PrintGroup(
        "", (PrintControl("memo"),), formatter=lambda values, _fields: ["一行目", "二行目"], key="list-group",
    ),), key="only"),)

    page = _printed_page((FieldDefinition("memo", "記録"),), sections, {"memo": "x"})

    names = [node["data-print-id"] for node in page.select("[data-print-id]")]
    assert len(names) == len(set(names))
    group = _only(page, "list-group")
    assert "一行目" in group.get_text() and "二行目" in group.get_text()
