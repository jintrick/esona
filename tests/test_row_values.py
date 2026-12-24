"""可変行（kind="rows"）の共通の仕組み。施設業務日誌を知らない架空の帳票「備品貸出票」で確かめる。"""
from __future__ import annotations

from dataclasses import replace

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from app import access_migration, db, main, store
from app.doctype import FORM_DEFINITIONS, FORM_SLUGS, FORMS, SLUG_OF, register_form_definitions
from app.forms.access_migration import AccessColumn, AccessMigration, AccessRows, AccessTable
from app.forms.definition import FormDefinition
from app.forms.input import bind_input
from app.forms.form_schema import FieldDefinition, FormSchema
from app.forms.input_layout import Control, Group, Section, ValueCondition
from app.forms.print_layout import PrintNode, resolve as resolve_print_layout, rows_part, value_part
from app.importer import Imported
from tests.html_query import field_value

LOAN_FIELDS = (
    FieldDefinition("item", "品名", maxlen=40),
    FieldDefinition("quantity", "数量", "number", unit="個"),
    FieldDefinition("lent_on", "貸出日", "date"),
    FieldDefinition("accessories", "付属品", "multi", options=("充電器", "ケース")),
    FieldDefinition("returned", "返却済み", "check"),
)
SCHEMA = FormSchema(key="loan_slip", title="備品貸出票", revised="", fields=(
    FieldDefinition("written_on", "記載日", "date"),
    FieldDefinition("loans", "貸出", "rows", row_fields=LOAN_FIELDS),
))
ACCESS = AccessMigration(
    primary_table="貸出", patient_number_column="利用者ID", access_id_column="ID",
    tables=(AccessTable("貸出", (), ()),),
    columns=(AccessColumn("記載日", "written_on", converter="date"),),
    row_groups=(AccessRows("loans", rows=tuple(
        (
            AccessColumn(f"品名{n}", "item"),
            AccessColumn(f"数量{n}", "quantity", converter="number"),
        )
        for n in range(1, 4)
    )),),
    access_id_type="integer", clear_unreadable_optional=True,
)
LOAN = FormDefinition(
    schema=SCHEMA, slug="loan_slip", access_migration=ACCESS,
    input_sections=(Section("貸出", (
        Group("記載日", (Control("written_on"),), key="written-on"),
        Group("貸出", (Control("loans"),), key="loans"),
    ), key="loans"),),
    print_sections=(rows_part("loans", "貸出", *(value_part(f.key, f.label) for f in LOAN_FIELDS)),),
)


LENDING = FieldDefinition("lending", "貸出あり", "check")
# 可変行のまとまりに表示条件を付けた版。
CONDITIONAL_LOAN = replace(
    LOAN,
    schema=replace(SCHEMA, fields=(*SCHEMA.fields, LENDING)),
    input_sections=(Section("貸出", (
        Group("貸出あり", (Control("lending"),), key="lending"),
        Group("貸出", (Control("loans"),), key="loans", visible_when=ValueCondition((("lending", (True,)),))),
    ), key="loans"),),
)


@pytest.fixture
def client(monkeypatch, request):
    loan = getattr(request, "param", LOAN)
    register_form_definitions((loan,))
    empty = Imported(basic={}, diseases=[], items={})
    monkeypatch.setattr(main.importer, "fetch", lambda _: empty)
    monkeypatch.setattr(main.store, "latest", lambda *args: None)
    monkeypatch.setattr(main, "_operator", lambda request: None)
    for mapping, key, value in (
        (FORM_DEFINITIONS, LOAN.key, loan), (FORMS, LOAN.key, loan.schema),
        (FORM_SLUGS, LOAN.slug, LOAN.key), (SLUG_OF, LOAN.key, LOAN.slug),
    ):
        monkeypatch.setitem(mapping, key, value)
    main._register_form_routes(LOAN.slug, LOAN.key)
    names = {f"{LOAN.slug}_{suffix}" for suffix in ("pick", "new", "create", "edit", "update", "print")}
    try:
        with TestClient(main.app) as test_client:
            yield test_client
    finally:
        main.app.router.routes[:] = [route for route in main.app.router.routes if route.name not in names]
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE form_type = %s", (LOAN.key,))


def test_rows_are_read_in_number_order_and_blank_rows_are_dropped():
    data = FormData([
        ("loans-10-item", "三脚"), ("loans-2-item", "延長コード"), ("loans-1-item", "   "), ("loans-1-quantity", ""),
        ("loans-0-quantity", "0"),
    ])
    bound = bind_input(LOAN, data)
    assert not bound.errors
    assert [(row["item"], row["quantity"]) for row in bound.values["loans"]] == [(None, 0), ("延長コード", None), ("三脚", None)]


def test_errors_point_at_the_row_left_after_blank_rows_are_dropped():
    data = FormData([("loans-0-item", ""), ("loans-1-item", "三脚"), ("loans-1-quantity", "二")])
    bound = bind_input(LOAN, data, retain_invalid_for_display=True)
    assert list(bound.errors.field_errors) == ["loans-0-quantity"]
    assert bound.invalid_values["loans"][0]["quantity"] == "二"


def test_removing_every_row_saves_an_empty_list():
    bound = bind_input(LOAN, FormData([]), previous_values={"loans": [{"item": "三脚"}]})
    assert bound.values["loans"] == []


def test_new_form_saves_reopens_and_prints_rows(client):
    url = main.summary_url(LOAN.key, 101)
    data = {
        "loans-0-item": "三脚", "loans-0-quantity": "2", "loans-0-accessories": "ケース",
        "loans-1-item": "延長コード", "loans-1-returned": "1",
    }
    rejected = client.post(url, data={**data, "loans-1-quantity": "二"})
    assert rejected.status_code == 422
    page = BeautifulSoup(rejected.text, "html.parser")
    assert field_value(page, "loans-1-quantity") == "二"
    assert page.select_one("#item-loans-1-quantity.has-error")
    assert page.select_one('.error-summary a[href="#item-loans-1-quantity"]')

    created = client.post(url, data=data, follow_redirects=False)
    assert created.status_code == 303, created.text
    summary_id = int(created.headers["location"].split("#")[0].rsplit("/", 1)[-1])
    rows = store.get(summary_id)["field_values"]["loans"]
    assert [row["item"] for row in rows] == ["三脚", "延長コード"]
    assert rows[0]["accessories"] == ["ケース"] and rows[1]["returned"] is True

    edit = BeautifulSoup(client.get(main.summary_url(LOAN.key, 101, summary_id)).text, "html.parser")
    assert field_value(edit, "loans-1-item") == "延長コード"
    printed = client.get(main.summary_url(LOAN.key, 101, summary_id, "print")).text
    for text in ("三脚", "延長コード", "ケース"):
        assert text in printed


@pytest.mark.parametrize("client", [CONDITIONAL_LOAN], indirect=True)
def test_rows_follow_the_display_condition_of_their_group(client):
    url = main.summary_url(LOAN.key, 101)

    def rows_group(response):
        page = BeautifulSoup(response.text, "html.parser")
        return page.select_one('[data-form-rows="loans"]').find_parent(class_="field-group")

    hidden = rows_group(client.get(url))
    assert hidden.has_attr("hidden") and "lending" in hidden["data-visible-when"]
    shown = rows_group(client.post(url, data={"lending": "1", "loans-0-quantity": "二"}))
    assert not shown.has_attr("hidden")


def test_printed_multiple_choices_of_a_row_are_separate_elements(client):
    printable = replace(LOAN, print_sections=(), print_structure=(
        PrintNode("row", rows_key="loans", identifier="loan-{row}",
                  children=(PrintNode("value", value_key="accessories"),)),
    ))
    form = resolve_print_layout(SCHEMA, ())
    document = printable.build_print_document(form, {"loans": [{"accessories": ["充電器", "ケース"]}]})
    html = "".join(str(main.templates.env.get_template("_ui.html").module.print_node(node, document.values))
                   for node in document.structure)
    page = BeautifulSoup(html, "html.parser")
    assert [item.get_text(strip=True) for item in page.select(".print-option")] == ["充電器", "ケース"]
    assert "、" not in page.get_text()


def test_access_column_groups_become_rows_without_the_empty_ones():
    record = access_migration.normalize_row(LOAN, ACCESS, {
        "ID": 1, "利用者ID": 5, "品名1": "三脚", "数量1": 2, "品名3": "延長コード",
    })
    assert [(row["item"], row["quantity"]) for row in record["values"]["loans"]] == [("三脚", 2), ("延長コード", None)]


def test_access_clears_only_the_cell_rejected_by_validation():
    checked = replace(LOAN, hooks=replace(LOAN.hooks, validate=lambda values: {
        f"loans-{index}-quantity": "多すぎます。"
        for index, row in enumerate(values.get("loans") or ()) if (row["quantity"] or 0) > 99
    }))
    record = access_migration.normalize_row(checked, ACCESS, {
        "ID": 1, "利用者ID": 5, "品名1": "三脚", "数量1": 2, "品名2": "延長コード", "数量2": 500,
    })
    assert [(row["item"], row["quantity"]) for row in record["values"]["loans"]] == [("三脚", 2), ("延長コード", None)]
    assert sum(record["warnings"].values()) == 1


def test_row_error_keeps_the_saved_source_of_the_whole_field():
    saved = {"loans": [{"item": "三脚"}]}
    state = {"loans": {"value": saved["loans"], "provenance": {"origin": "access"}}}
    errors = main.FormErrors.from_mapping({"loans-0-item": "誤り"})
    provenance = main._matching_provenance(LOAN, {"loans": [{"item": "別"}]}, state, errors=errors)
    assert provenance["loans"] == {"origin": "access"}


def test_wizard_form_with_rows_cannot_be_registered():
    with pytest.raises(ValueError):
        register_form_definitions((replace(LOAN, wizard=True),))
