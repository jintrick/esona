from __future__ import annotations

import datetime as dt
from dataclasses import replace
from unittest.mock import patch

from app import access_migration
from app.doctype import FORM_DEFINITIONS
from app.doctype.discharge_info.discharge_info import FORM
from app.doctype.discharge_info.schema import SECTIONS
from app.forms.print_layout import PrintChoice, PrintNode
from app.main import _fetch_for_form


def test_discharge_info_has_ten_complete_structural_sections_and_shared_mapping():
    assert len(FORM.input_sections) == 10
    section_keys = [control.key for section in FORM.input_sections for group in section.groups for control in group.fields]
    assert len(section_keys) == len(set(section_keys))
    assert set(section_keys) == {
        key for key, field in FORM.schema.all_fields.items() if field.input_visible
    }
    assert tuple(node.label for node in FORM.print_structure) == tuple(title for title, _keys in SECTIONS)
    printed_fields = {
        node.value_key: node
        for section in FORM.print_structure
        for node in section.children
        if node.value_key
    }
    assert tuple(choice.value for choice in printed_fields["disability_pension"].choices) == (
        "身体", "精神", "知的", "なし",
    )
    assert tuple(choice.value for choice in printed_fields["主介護者_同居"].choices) == (True,)
    migration = FORM.access_migration
    assert migration is not None
    assert migration.primary_table == "退所時情報提供書"
    assert migration.duplicate_rule.mode == "reject_all"
    assert migration.duplicate_rule.phase == "source"
    assert FORM_DEFINITIONS[FORM.key] is FORM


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
