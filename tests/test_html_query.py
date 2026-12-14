"""tests/html_query.py の、入力欄の値の規則。"""
import pytest
from bs4 import BeautifulSoup

from tests.html_query import field_value


def _page(html_text: str) -> BeautifulSoup:
    return BeautifulSoup(html_text, "html.parser")


def test_textarea_value_is_its_content_without_the_first_newline():
    page = _page('<textarea name="t">\n一行目&amp;\n二行目</textarea>')

    assert field_value(page, "t") == "一行目&\n二行目"


@pytest.mark.parametrize(("options", "expected"), [
    ('<option value="a">a</option><option value="b" selected>b</option><option value="c">c</option>', "b"),
    ('<option value="x">x</option><option value="y">y</option>', "x"),
    ('<option value="p" disabled>p</option><option value="q">q</option><option value="r">r</option>', "q"),
])
def test_select_value_is_the_option_the_browser_shows(options, expected):
    assert field_value(_page(f'<select name="s">{options}</select>'), "s") == expected


def test_radio_value_is_the_checked_one():
    radios = ('<input type="radio" name="r" value="1"><input type="radio" name="r" value="2" checked>'
              '<input type="radio" name="r" value="3">')

    assert field_value(_page(radios), "r") == "2"
    assert field_value(_page(radios.replace(" checked", "")), "r") == ""


def test_checkbox_value_is_sent_only_when_checked():
    assert field_value(_page('<input type="checkbox" name="c" value="yes" checked>'), "c") == "yes"
    assert field_value(_page('<input type="checkbox" name="c" value="yes">'), "c") == ""


def test_missing_and_ambiguous_names_are_not_read_as_a_value():
    page = _page('<input name="twice" value="1"><input name="twice" value="2">')

    assert field_value(page, "absent") is None
    with pytest.raises(AssertionError):
        field_value(page, "twice")
