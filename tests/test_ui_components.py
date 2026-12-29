"""値と単位の部品（ui.with_unit）を使う共通部品が、描画された HTML で単位を正しく表示することを確かめる。

DB を使わず、テンプレートの部品マクロを直接描画する。
"""

from bs4 import BeautifulSoup

from app.main import templates


def _render(source: str) -> BeautifulSoup:
    html = templates.env.from_string('{% import "_ui.html" as ui %}' + source).render()
    return BeautifulSoup(html, "html.parser")


def test_number_field_with_unit_puts_the_unit_next_to_the_input():
    soup = _render('{{ ui.field_control({"key": "weight", "kind": "number", "unit": "kg"}, "50.0") }}')

    wrapper = soup.select_one(".with-unit")
    assert wrapper.select_one("input[name='weight']") is not None
    assert wrapper.select_one(".unit").get_text() == "kg"


def test_number_field_without_unit_shows_no_unit_element():
    soup = _render('{{ ui.field_control({"key": "weight", "kind": "number", "unit": ""}, "") }}')

    assert soup.select_one("input[name='weight']") is not None
    assert soup.select_one(".unit") is None


def test_calculated_field_shows_the_unit_only_when_given():
    with_unit = _render('{{ ui.field_control({"key": "days", "kind": "calculated", "unit": "日分"}, 7) }}')
    assert with_unit.select_one(".with-unit [data-calculated='days']").get_text() == "7"
    assert with_unit.select_one(".with-unit .unit").get_text() == "日分"

    without_unit = _render('{{ ui.field_control({"key": "name", "kind": "calculated"}, "三郷 一郎") }}')
    assert without_unit.select_one("[data-calculated='name']").get_text() == "三郷 一郎"
    assert without_unit.select_one(".unit") is None


def test_copy_value_text_joins_the_value_and_the_unit():
    soup = _render('{{ ui.copy_value("計算結果", "41.67", "mL/min") }}')

    output = soup.select_one("[data-copy-text]")
    assert output.get_text() == "41.67mL/min"
    assert output["data-unit"] == "mL/min"


def test_copy_value_without_a_value_has_no_unit_text():
    soup = _render('{{ ui.copy_value("計算結果", "", "mL/min") }}')

    output = soup.select_one("[data-copy-text]")
    assert output.get_text() == ""
    assert output.select_one(".unit").get_text() == ""


def test_stat_shows_the_value_and_the_unit_only_when_given():
    with_unit = _render('{{ ui.stat("在所者", 193, "名") }}')
    value = with_unit.select_one(".stat__value .with-unit")
    assert value.find(string=True, recursive=False) == "193"
    assert value.select_one(".unit").get_text() == "名"

    without_unit = _render('{{ ui.stat("在所者", 193) }}')
    value = without_unit.select_one(".stat__value .with-unit")
    assert value.find(string=True, recursive=False) == "193"
    assert without_unit.select_one(".unit") is None


def test_with_unit_wraps_any_content_and_marks_the_unit():
    soup = _render('{% call ui.with_unit("mg/dL") %}<input name="creatinine">{% endcall %}')

    wrapper = soup.select_one("[data-ui='with_unit']")
    assert wrapper.select_one("input[name='creatinine']") is not None
    assert wrapper.select_one(".unit").get_text() == "mg/dL"
