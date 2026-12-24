from bs4 import BeautifulSoup

from app.forms.form_rows import FormRow, FormRows
from app.forms.form_schema import FieldDefinition
from app.main import templates


def test_each_rows_values_and_errors_appear_only_in_that_row():
    rows = FormRows(
        "loans",
        (FieldDefinition("item", "品名"), FieldDefinition("quantity", "数量", kind="number")),
        (FormRow({"item": "車いす"}), FormRow({"item": "杖", "quantity": "x"}, {"quantity": ["架空の誤り"]})),
    )

    html = str(templates.env.get_template("_ui.html").module.form_rows(rows))

    soup = BeautifulSoup(html, "html.parser")
    template = soup.select_one("template").extract()
    first, second = soup.select("[data-row]")
    assert first.select_one('[name="loans-0-item"]')["value"] == "車いす"
    assert second.select_one('[name="loans-1-item"]')["value"] == "杖"
    assert second.select_one('[name="loans-1-quantity"]')["value"] == "x"
    assert "架空の誤り" not in first.get_text() and not first.select(".has-error")
    assert "架空の誤り" in second.get_text()
    assert [field["data-key"] for field in second.select(".has-error")] == ["loans-1-quantity"]
    assert [control["value"] for control in template.select("input")] == ["", ""]
    assert "架空の誤り" not in str(template) and "has-error" not in str(template)
