from __future__ import annotations

import datetime as dt
import ast
import html
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from app import db, importer, store
from app.doctype import FORM_DEFINITIONS
from app.forms import population
from app.main import _matching_provenance, _parse, app


def test_registered_forms_only_use_published_import_values():
    sources = {
        source
        for form in FORM_DEFINITIONS.values()
        for source in form.source_keys.values()
    }
    assert sources <= importer.PUBLISHED_IMPORT_KEYS


def test_import_and_provenance_paths_use_shared_declarations_without_named_items():
    root = Path(__file__).resolve().parents[1]
    import_keys = importer.IMPORTED_KEYS
    form_keys = {form.key for form in FORM_DEFINITIONS.values()}
    forbidden = import_keys | form_keys

    def strings(tree):
        return {
            node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }

    def function_tree(path, name):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return next(
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
        )

    declared_keys = {
        value for name, value in vars(importer.ImportKey).items()
        if name.isupper() and isinstance(value, str)
    }
    assert declared_keys == import_keys
    source_unit_keys = {key for keys, *_ in importer.SOURCE_UNITS for key in keys}
    assert source_unit_keys == import_keys
    value_rule_keys = {rule["key"] for rule in importer.VALUE_RULES}
    special_rule_keys = {
        importer.BEDSORE_RULE["main_key"], importer.BEDSORE_RULE["other_key"],
        *importer.ELIMINATION_SOURCE_KEYS,
    }
    assert value_rule_keys | special_rule_keys == import_keys

    importer_functions = (
        "normalize_import", "_apply_value_rule", "_apply_bedsore_rule", "_apply_elimination_rule",
        "_put", "_integer_value", "_number_value", "_warning",
    )
    importer_path = root / "app" / "importer.py"
    for name in importer_functions:
        tree = function_tree(importer_path, name)
        assert not (strings(tree) & forbidden), name
        assert not any(
            isinstance(node, ast.Name) and node.id == "ImportKey"
            for node in ast.walk(tree)
        ), name

    shared_paths = (
        root / "app" / "forms" / "population.py",
        root / "app" / "forms" / "printing.py",
        root / "app" / "forms" / "provenance.py",
    )
    for path in shared_paths:
        assert not (strings(ast.parse(path.read_text(encoding="utf-8"))) & forbidden), path

    main_path = root / "app" / "main.py"
    for name in ("_source_text", "_input_source_refs", "_render_form"):
        assert not (strings(function_tree(main_path, name)) & forbidden), name
    template = (root / "app" / "templates" / "form.html").read_text(encoding="utf-8")
    assert not any(re.search(rf"(?<![A-Za-z0-9_]){re.escape(key)}(?![A-Za-z0-9_])", template)
                   for key in forbidden)

    for form in FORM_DEFINITIONS.values():
        source_fields = set(form.source_keys)
        for section in form.print_sections:
            section_fields = {
                control.key for group in section.groups for control in group.fields
            }
            if source_fields.intersection(section_fields):
                assert section.when is None, (form.key, section.title, section.when)
            for group in section.groups:
                if source_fields.intersection(control.key for control in group.fields):
                    assert group.formatter is None or group.formatter.__module__ == "app.forms.printing", (
                        form.key, group.label, group.formatter
                    )


def test_imported_values_use_application_keys_and_represent_unknown_onset_without_a_date():
    basic_row = {
        "ptid": 42,
        "pt_name": "見本 花子",
        "pt_kana": "",
        "pt_birthday": dt.date(1941, 4, 12),
        "age": 85,
        "sex_code": "9",
        "address": "",
        "kaigodo_name": "要介護4",
        "keyperson_name": "",
        "keyperson_relationship": None,
        "keyperson_tel1": "",
        "keyperson_tel2": None,
        "admission_date": dt.date(2025, 1, 2),
        "discharge_date": None,
    }
    import_row = {
        "ninchi_do": "自立",
        "bp_high": "120",
        "bp_low": "80",
        "bp_date": dt.date(2026, 11, 20),
        "bedsore": 0,
        "jokuso_eval_date": dt.date(2026, 11, 20),
    }
    diseases = [
        {"kind": "current", "seq": 1, "is_main": True, "disease_name": "高血圧症",
         "onset_date": dt.date(1900, 1, 1), "onset_text": None},
        {"kind": "past", "seq": 1, "is_main": False, "disease_name": "肺炎",
         "onset_date": None, "onset_text": ""},
    ]

    imported = importer.normalize_import(basic_row, import_row, diseases)

    assert imported.basic["name"] == "見本 花子"
    assert imported.basic["kana"] is None
    assert imported.basic["sex"] is None
    assert imported.basic["address"] is None
    assert "pt_birthday" not in imported.basic
    assert imported.values["vital_bp_systolic"] == 120
    assert imported.values["vital_bp_diastolic"] == 80
    assert imported.values["ninchi"] == "なし"
    assert imported.values["jokuso_part"] == []
    assert imported.values["jokuso_other"] is None
    assert imported.diseases[0]["onset_date"] is None
    assert imported.diseases[0]["onset_unknown"] is True
    assert imported.diseases[1]["onset_text"] is None
    assert "disease_name" not in imported.diseases[0]
    assert "basic.sex" in imported.basic_warnings


def test_import_items_keep_empty_record_date_and_source_separate_from_value():
    imported = importer.normalize_import(
        {"ptid": 42},
        {
            "jokuso_record_date": dt.date(2026, 11, 20),
            "jokuso_present": True,
            "bedsore": None,
        },
        [],
    )

    item = imported.items["jokuso_part"]
    assert item.status == "empty"
    assert item.value is None
    assert item.recorded_on == "2026-11-20"
    assert item.source_label == "褥瘡対策ケア計画"


def test_population_uses_newer_record_and_newer_empty_record_clears_previous_value():
    form = FORM_DEFINITIONS["kango"]
    previous = {
        "written_on": dt.date(2026, 11, 20),
        "field_values": {"vital_bt": 37},
    }

    newer = importer.normalize_import(
        {"ptid": 42}, {"bt": "36.5", "bt_date": dt.date(2026, 11, 21), "bt_present": True}, [],
    )
    values, _, _, provenance = population.initial_values(form, newer, previous)
    assert values["vital_bt"] == 36.5
    assert provenance["vital_bt"]["recorded_on"] == "2026-11-21"

    same_day = importer.normalize_import(
        {"ptid": 42}, {"bt": "36.5", "bt_date": dt.date(2026, 11, 20), "bt_present": True}, [],
    )
    values, _, _, provenance = population.initial_values(form, same_day, previous)
    assert values["vital_bt"] == 37
    assert provenance["vital_bt"]["origin"] == "prev"

    newer_empty = importer.normalize_import(
        {"ptid": 42}, {"bt": None, "bt_date": dt.date(2026, 11, 21), "bt_present": True}, [],
    )
    values, _, _, provenance = population.initial_values(form, newer_empty, previous)
    assert values["vital_bt"] is None
    assert provenance["vital_bt"]["status"] == "empty"

    older_empty = importer.normalize_import(
        {"ptid": 42}, {"bt": None, "bt_date": dt.date(2026, 11, 19), "bt_present": True}, [],
    )
    values, _, _, provenance = population.initial_values(form, older_empty, previous)
    assert values["vital_bt"] == 37
    assert provenance["vital_bt"]["origin"] == "prev"


def test_newer_reference_only_choice_replaces_older_previous_value():
    form = FORM_DEFINITIONS["kango"]
    previous = {
        "written_on": dt.date(2026, 11, 20),
        "field_values": {"irou": "なし"},
    }
    imported = importer.normalize_import(
        {"ptid": 42},
        {
            "eiyo_record_date": dt.date(2026, 11, 22),
            "eiyo_present": True,
            "enteral_nutrition": 1,
        },
        [],
    )

    values, origin, _, provenance = population.initial_values(form, imported, previous)

    assert values["irou"] == "あり"
    assert origin["irou"] == "imedic"
    assert provenance["irou"]["status"] == "reference_only"
    assert provenance["irou"]["recorded_on"] == "2026-11-22"

    older = importer.normalize_import(
        {"ptid": 42},
        {
            "eiyo_record_date": dt.date(2026, 11, 19),
            "eiyo_present": True,
            "enteral_nutrition": 1,
        },
        [],
    )
    values, origin, _, provenance = population.initial_values(form, older, previous)
    assert values["irou"] == "なし"
    assert origin["irou"] == "prev"
    assert provenance["irou"]["origin"] == "prev"


def test_saved_empty_value_uses_summary_date_and_keeps_its_saved_origin():
    form = FORM_DEFINITIONS["kango"]
    previous = {
        "written_on": dt.date(2026, 11, 21),
        "field_values": {"vital_bt": None},
        "field_provenance": {
            "vital_bt": {
                "origin": "imedic", "recorded_on": None, "source_label": "バイタル",
                "date_kind": "測定日", "status": "missing", "note": "",
            },
        },
    }
    older_import = importer.normalize_import(
        {"ptid": 42}, {"bt": "36.5", "bt_date": dt.date(2026, 11, 20), "bt_present": True}, [],
    )

    values, origin, _, provenance = population.initial_values(form, older_import, previous)

    assert values["vital_bt"] is None
    assert origin["vital_bt"] == provenance["vital_bt"]["origin"] == "imedic"
    assert provenance["vital_bt"]["status"] == "missing"

    newer_import = importer.normalize_import(
        {"ptid": 42}, {"bt": "36.8", "bt_date": dt.date(2026, 11, 22), "bt_present": True}, [],
    )
    values, origin, _, provenance = population.initial_values(form, newer_import, previous)
    assert values["vital_bt"] == 36.8
    assert origin["vital_bt"] == provenance["vital_bt"]["origin"] == "imedic"


def test_cleared_imported_value_becomes_a_dated_previous_empty():
    form = FORM_DEFINITIONS["kango"]
    imported = importer.normalize_import(
        {"ptid": 42}, {"bt": 37.0, "bt_date": dt.date(2026, 11, 20), "bt_present": True}, [],
    )
    values, errors = _parse(form, FormData([("written_on", "2026-11-24")]))
    assert values["vital_bt"] is None
    assert not errors
    provenance = _matching_provenance(
        form, values,
        json.dumps({
            "vital_bt": {
                "value": 37.0,
                "provenance": {
                    "origin": "imedic", "recorded_on": "2026-11-20",
                    "source_label": "バイタル", "date_kind": "測定日", "status": "present",
                },
            },
        }),
        recorded_on=values["written_on"],
    )
    assert provenance["vital_bt"] == {
        "origin": "prev", "recorded_on": "2026-11-24", "source_label": "前回サマリー",
        "date_kind": "記載日", "status": "empty", "note": "",
    }

    previous = {
        "written_on": dt.date(2026, 11, 24),
        "field_values": {"vital_bt": values["vital_bt"]},
        "field_provenance": provenance,
    }
    chosen, origin, _, saved_provenance = population.initial_values(form, imported, previous)
    assert chosen["vital_bt"] is None
    assert origin["vital_bt"] == saved_provenance["vital_bt"]["origin"] == "prev"
    assert saved_provenance["vital_bt"]["status"] == "empty"


def test_new_source_field_uses_the_shared_population_and_print_paths(monkeypatch):
    from dataclasses import replace

    from app.forms.form_schema import FieldDefinition, FormSchema
    from app.main import _render_form, _render_print
    from app.doctype import SLUG_OF
    from starlette.requests import Request

    base_form = FORM_DEFINITIONS["kango"]
    new_field = FieldDefinition("new_test_field", "追加項目", kind="textarea", maxlen=120)
    schema = FormSchema(
        key="test",
        title="テスト帳票",
        revised="",
        fields=(*base_form.fields, new_field),
    )
    form = replace(
        base_form,
        schema=schema,
        source_keys={**base_form.source_keys, "new_test_field": "vital_bt"},
    )
    monkeypatch.setitem(SLUG_OF, "test", "test")
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})
    previous = {
        "written_on": dt.date(2026, 11, 21),
        "field_values": {"new_test_field": "前回値"},
    }
    older_import = importer.normalize_import(
        {"ptid": 42}, {"bt": "36.5", "bt_date": dt.date(2026, 11, 20)}, [],
    )
    values, origin, offers, provenance = population.initial_values(form, older_import, previous)
    assert values["new_test_field"] == "前回値"
    assert offers == {}
    assert origin["new_test_field"] == "prev"
    assert provenance["new_test_field"]["recorded_on"] == "2026-11-21"

    imported = importer.normalize_import(
        {"ptid": 42}, {"bt": "36.5", "bt_date": dt.date(2026, 11, 22)}, [],
    )
    values, _, _, provenance = population.initial_values(form, imported, previous)
    assert values["new_test_field"] == 36.5
    assert provenance["new_test_field"]["recorded_on"] == "2026-11-22"

    input_page = _render_form(
        request, form, 42, values, {}, imp=imported, provenance=provenance,
    )
    printed_page = _render_print(
        request, form, {"id": 43, "ptid": 42}, values, imported.basic, imported.diseases, provenance,
    )
    assert "<textarea" in input_page.body.decode()
    assert "36.5" in input_page.body.decode()
    assert "i-MEDIC（バイタル） 測定日 2026/11/22" in input_page.body.decode()
    assert "36.5" in printed_page.body.decode()
    assert "i-MEDIC（バイタル） 測定日 2026/11/22" in printed_page.body.decode()

    # 同じ値と出典を持っていても、新しい取り込み元は宣言なしでは補足を出さない。
    form_without_source_text = replace(form, source_keys={"new_test_field": "new_source"})
    field_provenance = {"new_test_field": provenance["new_test_field"]}
    input_page = _render_form(
        request, form_without_source_text, 42, values, {}, imp=imported, provenance=field_provenance,
    )
    printed_page = _render_print(
        request, form_without_source_text, {"id": 43, "ptid": 42}, values,
        imported.basic, imported.diseases, field_provenance,
    )
    for page in (input_page, printed_page):
        body = page.body.decode()
        assert "36.5" in body
        assert "i-MEDIC（バイタル）" not in body
        assert "測定日 2026/11/22" not in body

    newer_empty = importer.normalize_import(
        {"ptid": 42}, {"bt": None, "bt_date": dt.date(2026, 11, 22), "bt_present": True}, [],
    )
    values, _, _, provenance = population.initial_values(form, newer_empty, previous)
    assert values["new_test_field"] is None
    assert provenance["new_test_field"]["status"] == "empty"
    assert provenance["new_test_field"]["recorded_on"] == "2026-11-22"
    empty_input_page = _render_form(
        request, form, 42, values, {}, imp=newer_empty, provenance=provenance,
    )
    empty_print_page = _render_print(
        request, form, {"id": 43, "ptid": 42}, values,
        newer_empty.basic, newer_empty.diseases, provenance,
    )
    assert re.search(r'<textarea[^>]*name="new_test_field"[^>]*>\s*</textarea>', empty_input_page.body.decode())
    assert "i-MEDIC（バイタル） 測定日 2026/11/22" in empty_input_page.body.decode()
    assert "空欄" in empty_print_page.body.decode()
    assert "i-MEDIC（バイタル） 測定日 2026/11/22" in empty_print_page.body.decode()


def test_declared_added_fields_survive_post_print_edit_update_and_error_redisplay(monkeypatch):
    from app import main
    from app.forms.definition import FormDefinition
    from app.forms.form_schema import FieldDefinition, FormSchema
    from app.doctype import SLUG_OF

    imported = importer.normalize_import(
        {"ptid": 42, "pt_name": "見本 花子"},
        {
            "bt": 36.5, "bt_date": dt.date(2026, 11, 20), "bt_present": True,
            "reha_record_date": dt.date(2026, 11, 21), "reha_present": True,
            "paralysis": 0,
        },
        [],
    )
    schema = FormSchema(
        key="test", title="テスト帳票", revised="",
        fields=(
            FieldDefinition("written_on", "記載日", kind="date"),
            FieldDefinition("writer_floor", "フロア"),
            FieldDefinition("writer", "記載者"),
            FieldDefinition("new_test_field", "追加項目", kind="number"),
            FieldDefinition("new_test_check", "追加チェック", kind="check"),
            FieldDefinition("new_missing_field", "追加の記録なし"),
        ),
    )
    form = FormDefinition(
        schema=schema,
        slug="test_summary",
        source_keys={
            "new_test_field": "vital_bt",
            "new_test_check": "mahi",
            "new_missing_field": "vital_spo2",
        },
    )
    previous = {
        "id": 40, "form_type": "test", "ptid": 42,
        "written_on": dt.date(2026, 11, 20),
        "field_values": {"new_test_field": 37.0},
        "field_provenance": {},
        "imedic_snapshot": {"basic": imported.basic, "diseases": []},
    }
    saved = {}
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "latest", lambda *args: previous)
    monkeypatch.setattr(importer, "fetch", lambda ptid: imported)
    monkeypatch.setattr("app.main._operator", lambda request: {
        "display_name": "見本職員", "occurred_at": "2026-11-24T08:15:00",
        "terminal_name": "端末A", "default_ward": "1F",
    })

    def create(form_type, ptid, values, snapshot, provenance):
        saved.update({
            "id": 43, "form_type": form_type, "ptid": ptid,
            "written_on": values.get("written_on"), "field_values": values,
            "field_provenance": provenance, "imedic_snapshot": snapshot,
        })
        return 43

    def get(summary_id):
        return saved if summary_id == 43 else None

    def update(summary_id, values, snapshot, provenance):
        saved.update(
            written_on=values.get("written_on"), field_values=values,
            field_provenance=provenance,
        )

    monkeypatch.setattr(store, "create", create)
    monkeypatch.setattr(store, "get", get)
    monkeypatch.setattr(store, "update", update)
    monkeypatch.setitem(main.FORM_DEFINITIONS, "test", form)
    monkeypatch.setitem(SLUG_OF, "test", "test_summary")
    route_count = len(app.router.routes)
    main._register_form_routes("test_summary", "test")

    def state_from(page):
        hidden = re.search(
            r'<input type="hidden" name="_provenance_state" value="([^"]*)"', page.text
        )
        assert hidden
        return html.unescape(hidden.group(1))

    try:
        with TestClient(app) as client:
            initial = client.get("/test_summary/42")
            assert initial.status_code == 200
            assert re.search(r'name="new_test_field"[^>]*value="37(?:\.0)?"', initial.text)
            assert "前回サマリー 記載日 2026/11/20" in initial.text
            assert "なし" in initial.text
            assert "i-MEDIC（LIFE リハビリ） 評価日 2026/11/21" in initial.text
            assert "i-MEDIC（バイタル） 記録なし" in initial.text
            assert "この端末（端末A）で i-MEDIC を最後に操作した職員" in initial.text

            failed_create = client.post("/test_summary/42", data={
                "_provenance_state": state_from(initial), "written_on": "2026-11-24",
                "new_test_field": "not-a-number", "writer": "見本職員", "writer_floor": "1F",
            })
            assert failed_create.status_code == 422
            assert "前回サマリー 記載日 2026/11/20" in failed_create.text
            assert "i-MEDIC（LIFE リハビリ） 評価日 2026/11/21" in failed_create.text
            assert "この端末（端末A）で i-MEDIC を最後に操作した職員" in failed_create.text

            created = client.post("/test_summary/42", data={
                "_provenance_state": state_from(failed_create), "written_on": "2026-11-24",
                "new_test_field": "37", "writer": "見本職員", "writer_floor": "1F",
            }, follow_redirects=False)
            assert created.status_code == 303
            assert saved["field_provenance"]["new_test_field"]["origin"] == "prev"
            assert saved["field_provenance"]["new_test_check"]["status"] == "present"
            assert saved["field_values"]["new_test_check"] is False
            assert saved["field_provenance"]["new_missing_field"]["status"] == "missing"

            printed = client.get("/test_summary/42/43/print")
            assert printed.status_code == 200
            assert "37 （前回サマリー 記載日 2026/11/20）" in printed.text
            assert "なし （i-MEDIC（LIFE リハビリ） 評価日 2026/11/21）" in printed.text
            assert "記録なし （i-MEDIC（バイタル） 記録なし）" in printed.text

            edit = client.get("/test_summary/42/43")
            assert edit.status_code == 200
            assert "前回サマリー 記載日 2026/11/20" in edit.text
            updated = client.post("/test_summary/42/43", data={
                "written_on": "2026-11-24", "new_test_field": "37",
                "writer": "見本職員", "writer_floor": "1F",
            }, follow_redirects=False)
            assert updated.status_code == 303
            assert saved["field_provenance"]["new_test_field"]["origin"] == "prev"
            assert saved["field_provenance"]["new_test_check"]["status"] == "present"
            assert saved["field_provenance"]["new_missing_field"]["status"] == "missing"

            failed_update = client.post("/test_summary/42/43", data={
                "written_on": "2026-11-24", "new_test_field": "not-a-number",
                "writer": "見本職員", "writer_floor": "1F",
            })
            assert failed_update.status_code == 422
            assert "前回サマリー 記載日 2026/11/20" in failed_update.text
            assert "i-MEDIC（LIFE リハビリ） 評価日 2026/11/21" in failed_update.text
            assert "i-MEDIC（バイタル） 記録なし" in failed_update.text
    finally:
        del app.router.routes[route_count:]


def test_reference_values_use_the_shared_provenance_annotation():
    from app.forms.provenance import format_source

    imported = importer.normalize_import(
        {"ptid": 42},
        {
            "jokuso_record_date": dt.date(2026, 11, 20),
            "jokuso_eval_date": dt.date(2026, 11, 20), "jokuso_present": True,
            "bedsore": 0, "adl_turning_over": 2,
            "kagaku_record_date": dt.date(2026, 11, 21), "kagaku_present": True,
            "denture": 1, "meal_form_cd": "50",
            "eiyo_record_date": dt.date(2026, 11, 22), "eiyo_present": True,
            "enteral_nutrition": 1,
        },
        [],
    )

    expected = {
        "adl_turning_over": "見守り",
        "gishi": "あり",
        "shushoku": "常食",
        "irou": "あり",
    }
    for key, reference_value in expected.items():
        item = imported.items[key]
        assert item.status == "reference_only"
        assert item.reference_value == reference_value
        assert f"参考値 {reference_value}" in format_source({
            "origin": "imedic", "source_label": item.source_label,
            "recorded_on": item.recorded_on, "date_kind": item.date_kind,
            "status": item.status, "reference_value": item.reference_value,
            "show_source_text": True,
        })


def test_enteral_nutrition_zero_is_a_value_and_null_is_empty_or_missing():
    recorded_on = dt.date(2026, 11, 22)
    zero = importer.normalize_import(
        {"ptid": 42},
        {"eiyo_record_date": recorded_on, "eiyo_present": True, "enteral_nutrition": 0},
        [],
    ).items["irou"]
    assert zero.value == "なし"
    assert zero.status == "present"
    assert zero.reference_value is None

    recorded_null = importer.normalize_import(
        {"ptid": 42},
        {"eiyo_record_date": recorded_on, "eiyo_present": True, "enteral_nutrition": None},
        [],
    ).items["irou"]
    assert recorded_null.value is None
    assert recorded_null.status == "empty"

    no_record = importer.normalize_import({"ptid": 42}, {}, []).items["irou"]
    assert no_record.value is None
    assert no_record.status == "missing"


def test_missing_import_source_survives_form_submission_and_print(monkeypatch):
    imported = importer.normalize_import(
        {"ptid": 42, "pt_name": "見本 花子"}, {}, [],
    )
    assert imported.items["vital_bt"].status == "missing"
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "latest", lambda *args: None)
    monkeypatch.setattr(importer, "fetch", lambda ptid: imported)
    monkeypatch.setattr("app.main._operator", lambda request: None)
    saved = {}

    def create(form_type, ptid, values, snapshot, provenance):
        saved.update({
            "id": 44, "form_type": form_type, "ptid": ptid, "field_values": values,
            "field_provenance": provenance, "imedic_snapshot": snapshot,
        })
        return 44

    monkeypatch.setattr(store, "create", create)
    monkeypatch.setattr(store, "get", lambda summary_id: saved if summary_id == 44 else None)

    with TestClient(app) as client:
        input_page = client.get("/ns_summary/42?blank=1")
        assert input_page.status_code == 200
        assert "i-MEDIC（バイタル） 記録なし" in input_page.text
        hidden = re.search(
            r'<input type="hidden" name="_provenance_state" value="([^"]*)"', input_page.text
        )
        assert hidden
        state = html.unescape(hidden.group(1))
        created = client.post("/ns_summary/42", data={
            "_provenance_state": state, "written_on": "2026-11-24",
        }, follow_redirects=False)
        assert created.status_code == 303
        assert saved["field_provenance"]["vital_bt"]["status"] == "missing"

        printed = client.get("/ns_summary/42/44/print")
        assert printed.status_code == 200
        assert "i-MEDIC（バイタル） 記録なし" in printed.text


def test_changed_submitted_value_drops_only_its_import_provenance():
    form = FORM_DEFINITIONS["kango"]
    state = {
        "vital_bt": {
            "value": 36.5,
            "provenance": {"origin": "imedic", "recorded_on": "2026-11-20"},
        },
        "vital_p": {
            "value": 72,
            "provenance": {"origin": "imedic", "recorded_on": "2026-11-19"},
        },
    }

    kept = _matching_provenance(form, {"vital_bt": 36.8, "vital_p": 72}, json.dumps(state))

    assert set(kept) == {"vital_p"}


def test_source_and_record_date_survive_create_print_and_clear_after_edit(monkeypatch):
    imported = importer.normalize_import(
        {
            "ptid": 42, "pt_name": "見本 花子", "pt_kana": "ミホン ハナコ",
            "pt_birthday": dt.date(1941, 4, 12), "sex_code": "2",
        },
        {"bt": "36.5", "bt_date": dt.date(2026, 11, 20)},
        [],
    )
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "latest", lambda *args: None)
    monkeypatch.setattr(importer, "fetch", lambda ptid: imported)
    monkeypatch.setattr("app.main._operator", lambda request: None)
    saved = {}

    def create(form_type, ptid, values, snapshot, provenance):
        saved.update({
            "id": 43, "form_type": form_type, "ptid": ptid, "field_values": values,
            "field_provenance": provenance, "imedic_snapshot": snapshot,
        })
        return 43

    def get(summary_id):
        return saved if summary_id == 43 else None

    def update(summary_id, values, snapshot, provenance):
        saved.update(field_values=values, field_provenance=provenance)

    monkeypatch.setattr(store, "create", create)
    monkeypatch.setattr(store, "get", get)
    monkeypatch.setattr(store, "update", update)

    with TestClient(app) as client:
        response = client.get("/ns_summary/42?blank=1")
        assert response.status_code == 200
        assert "i-MEDIC（バイタル） 測定日 2026/11/20" in response.text
        hidden = re.search(
            r'<input type="hidden" name="_provenance_state" value="([^"]*)"', response.text
        )
        assert hidden
        state = html.unescape(hidden.group(1))
        created = client.post("/ns_summary/42", data={
            "_provenance_state": state, "written_on": "2026-11-24", "vital_bt": "36.5",
        }, follow_redirects=False)
        assert created.status_code == 303
        printed = client.get("/ns_summary/42/43/print")
        assert "i-MEDIC（バイタル）" in printed.text
        assert "2026/11/20" in printed.text

        changed = client.post("/ns_summary/42/43", data={
            "written_on": "2026-11-24", "vital_bt": "36.8",
        }, follow_redirects=False)
        assert changed.status_code == 303
        assert "vital_bt" not in saved["field_provenance"]
        printed_after_edit = client.get("/ns_summary/42/43/print")
        assert "36.8℃（i-MEDIC（バイタル）" not in printed_after_edit.text


def test_sql_declares_date_and_row_presence_for_each_import_source():
    from app.config import SQL_DIR

    basic_sql = (SQL_DIR / "summary_basic.sql").read_text(encoding="utf-8")
    import_sql = (SQL_DIR / "summary_import.sql").read_text(encoding="utf-8")
    sql = basic_sql + import_sql

    expected_date_expressions = {
        "admission_record_date": "io.record_date",
        "discharge_record_date": "io.record_date",
        "netakiri_record_date": "(SELECT record_date FROM jiritu WHERE jiritu_kbn = 35)",
        "ninchi_record_date": "(SELECT record_date FROM jiritu WHERE jiritu_kbn = 36)",
        "hdsr_record_date": "life_hdsr.record_date",
        "height_date": "CASE WHEN vital_height.record_present THEN vital_height.record_date ELSE body.record_date END",
        "weight_date": "CASE WHEN vw.record_date IS NOT NULL AND (body_weight.record_date IS NULL OR vw.record_date >= body_weight.record_date) THEN vw.record_date ELSE body_weight.record_date END",
        "bt_date": "(SELECT record_date FROM vital WHERE kensaid = '900000003')",
        "bp_high_date": "(SELECT record_date FROM vital WHERE kensaid = '900000001')",
        "bp_low_date": "(SELECT record_date FROM vital WHERE kensaid = '900000002')",
        "pulse_date": "(SELECT record_date FROM vital WHERE kensaid = '900000004')",
        "spo2_date": "spo2.record_date",
        "jokuso_record_date": "jokuso.record_date",
        "haisetu_record_date": "haisetu_sien.record_date",
        "bath_record_date": "nyuyoku.record_date",
        "stool_record_date": "haiben.record_date",
        "reha_record_date": "life_reha.record_date",
        "kagaku_record_date": "life_kagaku.record_date",
        "eiyo_record_date": "life_eiyo.record_date",
    }

    def split_ctes(statement: str):
        starts = list(re.finditer(r"(?m)^(?:WITH\s+)?([a-z_][a-z_0-9]*) AS \($", statement))
        blocks = {}
        closing_positions = []
        for start in starts:
            closing = re.search(r"(?m)^\)(?:,)?$", statement[start.end():])
            assert closing, f"CTE close missing for {start.group(1)}"
            end = start.end() + closing.start()
            blocks[start.group(1)] = statement[start.end():end]
            closing_positions.append(end + len(closing.group(0)))
        return blocks, statement[max(closing_positions):]

    def output_expressions(final_select: str) -> dict[str, str]:
        projection = final_select.lstrip()[len("SELECT"):]
        depth = 0
        single_quote = False
        double_quote = False
        projection_end = None
        for index, char in enumerate(projection):
            if char == "'" and not double_quote:
                if single_quote and index + 1 < len(projection) and projection[index + 1] == "'":
                    continue
                single_quote = not single_quote
            elif char == '"' and not single_quote:
                double_quote = not double_quote
            elif not single_quote and not double_quote:
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                elif depth == 0 and re.match(r"\s+FROM\b", projection[index:], re.IGNORECASE):
                    projection_end = index
                    break
        assert projection_end is not None
        expressions = []
        start = 0
        depth = 0
        single_quote = False
        double_quote = False
        for index, char in enumerate(projection[:projection_end]):
            if char == "'" and not double_quote:
                if single_quote and index + 1 < projection_end and projection[index + 1] == "'":
                    continue
                single_quote = not single_quote
            elif char == '"' and not single_quote:
                double_quote = not double_quote
            elif not single_quote and not double_quote:
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                elif char == "," and depth == 0:
                    expressions.append(projection[start:index].strip())
                    start = index + 1
        expressions.append(projection[start:projection_end].strip())
        result = {}
        for expression in expressions:
            expression = re.sub(r"--[^\n]*", "", expression).strip()
            alias = re.search(r"\bAS\s+([a-z_][a-z_0-9]*)\s*$", expression, re.IGNORECASE)
            if alias:
                result[alias.group(1).lower()] = " ".join(expression[:alias.start()].split()).lower()
            else:
                column = re.fullmatch(r"(?:[a-z_][a-z_0-9]*\.)?([a-z_][a-z_0-9]*)", expression)
                if column:
                    result[column.group(1).lower()] = " ".join(expression.split()).lower()
        return result

    reserved = {
        "AS", "ON", "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "FULL", "CROSS",
        "GROUP", "ORDER", "LIMIT", "UNION", "OFFSET", "FETCH",
    }

    def cte_aliases(final_select: str, blocks: dict[str, str]) -> dict[str, str]:
        aliases = {}
        for match in re.finditer(
            r"\b(?:FROM|JOIN)\s+([a-z_][a-z_0-9]*)(?:\s+(?:AS\s+)?([a-z_][a-z_0-9]*))?",
            final_select, re.IGNORECASE,
        ):
            source = match.group(1).lower()
            if source not in blocks:
                continue
            alias = (match.group(2) or source).lower()
            if alias.upper() in reserved:
                alias = source
            aliases[alias] = source
        return aliases

    def source_ctes(expression: str, blocks: dict[str, str], aliases: dict[str, str]) -> set[str]:
        found = set()
        for match in re.finditer(
            r"\b(?:FROM|JOIN)\s+([a-z_][a-z_0-9]*)", expression, re.IGNORECASE,
        ):
            source = match.group(1).lower()
            if source in blocks:
                found.add(source)
        for alias in re.findall(r"\b([a-z_][a-z_0-9]*)\s*\.", expression):
            if alias.lower() in aliases:
                found.add(aliases[alias.lower()])
        return found

    statement_parts = {
        "basic": split_ctes(basic_sql),
        "import": split_ctes(import_sql),
    }
    output_by_statement = {
        name: output_expressions(final_select)
        for name, (_, final_select) in statement_parts.items()
    }
    aliases_by_statement = {
        name: cte_aliases(final_select, blocks)
        for name, (blocks, final_select) in statement_parts.items()
    }

    for statement in (basic_sql, import_sql):
        blocks, _ = split_ctes(statement)
        for name, body in blocks.items():
            if not re.search(r"\bAS\s+record_date\b", body, re.IGNORECASE):
                continue
            if name == "nyuyoku":
                assert re.search(r"max\([^)]*\) AS record_date", body, re.IGNORECASE)
                continue
            chooses_row = re.search(
                r"\b(?:DISTINCT\s+ON|LIMIT\s+1|ROW_NUMBER\s*\()", body, re.IGNORECASE,
            )
            if not chooses_row:
                continue
            order = re.search(r"\bORDER\s+BY\s+([^\n)]+)", body, re.IGNORECASE)
            assert order, name
            first_order = order.group(1).split(",", 1)[0].strip()
            assert re.match(r"(?:[a-z_][a-z_0-9]*\.)?record_date\s+DESC\b", first_order, re.IGNORECASE), (
                name, first_order,
            )

    value_columns = {rule["key"]: (rule["column"],) for rule in importer.VALUE_RULES}
    for output_column, _, rules in importer.ELIMINATION_VALUE_RULES:
        for key, _ in rules:
            value_columns[key] = (output_column,)
    value_columns[importer.ELIMINATION_RULE["catheter_key"]] = (
        importer.ELIMINATION_RULE["catheter_column"],
    )
    bedsore_parts = tuple(column for column, _ in (
        *importer.BEDSORE_RULE["standard_parts"], *importer.BEDSORE_RULE["other_parts"],
    ))
    value_columns[importer.BEDSORE_RULE["main_key"]] = (
        importer.BEDSORE_RULE["main_column"], *bedsore_parts,
        importer.BEDSORE_RULE["other_flag_column"], importer.BEDSORE_RULE["other_note_column"],
    )
    value_columns[importer.BEDSORE_RULE["other_key"]] = (
        importer.BEDSORE_RULE["other_note_column"],
    )
    assert set(value_columns) == importer.IMPORTED_KEYS

    for keys, date_column, present_column, _, _, _, _ in importer.SOURCE_UNITS:
        assert date_column in expected_date_expressions, date_column
        statement_name = "basic" if date_column in ("admission_record_date", "discharge_record_date") else "import"
        blocks, _ = statement_parts[statement_name]
        outputs = output_by_statement[statement_name]
        actual_expression = outputs.get(date_column)
        assert actual_expression is not None, date_column
        expected_expression = " ".join(expected_date_expressions[date_column].split()).lower()
        assert actual_expression == expected_expression, (date_column, actual_expression)
        present_expression = outputs.get(present_column)
        assert present_expression is not None, present_column
        aliases = aliases_by_statement[statement_name]
        date_sources = source_ctes(actual_expression, blocks, aliases)
        present_sources = source_ctes(present_expression, blocks, aliases)
        assert date_sources and present_sources == date_sources, (
            date_column, present_column, date_sources, present_sources,
        )
        for key in keys:
            for value_column in value_columns[key]:
                value_expression = outputs.get(value_column)
                assert value_expression is not None, (key, value_column)
                value_sources = source_ctes(value_expression, blocks, aliases)
                assert value_sources == date_sources, (
                    key, value_column, date_column, date_sources, value_sources,
                )


def test_formatted_vital_rows_show_only_each_values_own_source_date():
    from app.forms import print_layout
    from app.forms.printing import build_print_sections

    form = FORM_DEFINITIONS["kango"]
    resolved_form = print_layout.resolve(
        form.schema, form.print_sections, print_title=form.print_title,
        print_title_field=form.print_title_field, print_callout_field=form.print_callout_field,
        past_history_note_field=form.past_history_note_field,
        choice_groups=form.print_choice_groups, show_address=form.show_address,
        show_diseases=form.show_diseases, show_keyperson=form.show_keyperson,
        show_writer=form.show_writer,
    )
    values = {
        "vital_bt": 36.5,
        "vital_bp_systolic": 120,
        "vital_bp_diastolic": None,
        "vital_p": 72,
        "vital_spo2": 98,
    }
    provenance = {
        "vital_bt": {"origin": "imedic", "recorded_on": "2026-11-20", "source_label": "バイタル", "date_kind": "測定日", "status": "present"},
        "vital_bp_systolic": {"origin": "imedic", "recorded_on": "2026-11-21", "source_label": "バイタル", "date_kind": "測定日", "status": "present"},
        "vital_bp_diastolic": {"origin": "imedic", "recorded_on": "2026-11-22", "source_label": "バイタル", "date_kind": "測定日", "status": "empty"},
        "vital_p": {"origin": "imedic", "recorded_on": "2026-11-23", "source_label": "バイタル", "date_kind": "測定日", "status": "present"},
        "vital_spo2": {"origin": "imedic", "recorded_on": "2026-11-24", "source_label": "バイタル", "date_kind": "測定日", "status": "present"},
    }
    sections = build_print_sections(resolved_form, values, form.apply_source_display_policy(provenance))
    vital_rows = {}
    for section in sections:
        for row in section.rows:
            if row.pairs:
                vital_rows.update({pair.label: pair.text for pair in row.pairs})
            elif row.label:
                vital_rows[row.label] = row.text

    expected_dates = {
        "BT": "2026/11/20",
        "最高血圧": "2026/11/21",
        "最低血圧": "2026/11/22",
        "P": "2026/11/23",
        "SpO2": "2026/11/24",
    }
    for label, expected_date in expected_dates.items():
        assert expected_date in vital_rows[label]
        assert all(date == expected_date or date not in vital_rows[label] for date in expected_dates.values())
    assert "空欄" in vital_rows["最低血圧"]


def test_print_includes_admission_and_discharge_dates_with_their_sources():
    from app.forms import print_layout

    form = FORM_DEFINITIONS["kango"]
    resolved = print_layout.resolve(form.schema, form.print_sections)
    values = {"stay_from": "2024-10-01", "stay_to": "2024-12-31"}
    provenance = {
        "stay_from": {
            "origin": "imedic", "recorded_on": "2024-09-30",
            "source_label": "入退所記録", "date_kind": "記録日", "status": "present",
        },
        "stay_to": {
            "origin": "imedic", "recorded_on": "2024-09-30",
            "source_label": "入退所記録", "date_kind": "記録日", "status": "present",
        },
    }

    sections = form.build_print_document(resolved, values, provenance).sections
    rows = [row for section in sections for row in section.rows]
    text = " ".join(f"{row.label} {row.text}" for row in rows)

    assert "入所期間" in [section.title for section in sections]
    assert "2024/10/1" in text
    assert "2024/12/31" in text
    assert "2024/9/30" in text


def test_bedsore_without_other_parts_clears_previous_other_value():
    basic_row = {"ptid": 42}
    import_row = {
        "bedsore": 1,
        "jokuso_record_date": dt.date(2026, 11, 20),
        "jokuso_present": True,
        "bedsore_sacral": 0,
        "bedsore_heel": 0,
        "bedsore_other": 0,
        "bedsore_ischium": 0,
        "bedsore_coccyx": 0,
        "bedsore_iliac": 0,
        "bedsore_trochanter": 0,
    }

    imported = importer.normalize_import(basic_row, import_row, [])
    previous = {"written_on": dt.date(2025, 1, 1), "field_values": {"jokuso_other": "以前の部位"}}

    values, _, _, _ = population.initial_values(FORM_DEFINITIONS["kango"], imported, previous)

    assert values["jokuso_other"] is None


def test_unreadable_values_keep_previous_and_render_as_escaped_warnings(monkeypatch):
    basic_row = {
        "ptid": 42,
        "pt_name": "見本 花子",
        "pt_kana": "ミホン ハナコ",
        "pt_birthday": dt.date(1941, 4, 12),
        "age": 85,
        "sex_code": "1",
    }
    imported = importer.normalize_import(
        basic_row,
        {"bp_high": "120/80", "bp_low": "bad", "thicken": "<script>alert(1)</script>"},
        [],
    )
    previous = {"field_values": {"vital_bp_systolic": 110, "vital_bp_diastolic": 70, "toromi": "強(3.0%)"}}

    values, _, _, _ = population.initial_values(FORM_DEFINITIONS["kango"], imported, previous)

    assert values["vital_bp_systolic"] == 110
    assert values["vital_bp_diastolic"] == 70
    assert values["toromi"] == "強(3.0%)"
    assert "vital_bp_systolic" in imported.warnings
    assert "toromi" in imported.warnings

    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "latest", lambda *args: None)
    monkeypatch.setattr(importer, "fetch", lambda ptid: imported)
    monkeypatch.setattr("app.main._operator", lambda request: None)
    with TestClient(app) as client:
        response = client.get("/ns_summary/42?blank=1")

    assert response.status_code == 200
    assert "i-MEDIC の値を読み取れませんでした" in response.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
    assert "<script>alert(1)</script>" not in response.text


def test_unreadable_dates_keep_previous_values_and_render_field_warnings(monkeypatch):
    basic_row = {
        "ptid": 42,
        "pt_name": "見本 花子",
        "pt_kana": "ミホン ハナコ",
        "pt_birthday": dt.date(1941, 4, 12),
        "age": 85,
        "sex_code": "1",
        "admission_date": "bad-admission-date",
        "discharge_date": "bad-discharge-date",
    }
    import_row = {
        "ninchi_do": "自立",
        "hdsr_score": "21",
        "hdsr_date": "bad-hdsr-date",
        "height_cm": "152",
        "height_date": "bad-height-date",
        "weight_kg": "48",
        "weight_date": "bad-weight-date",
        "bt": "36.5",
        "bt_date": "bad-bt-date",
        "bt_time": "09:05",
        "bp_high": "120",
        "bp_low": "80",
        "bp_high_date": "bad-bp-date",
        "bp_low_date": "bad-bp-date",
        "pulse": "72",
        "pulse_date": "bad-pulse-date",
        "spo2": "95",
        "spo2_date": "bad-spo2-date",
    }
    imported = importer.normalize_import(basic_row, import_row, [])
    previous = {"field_values": {
        "stay_from": "2025-01-01", "stay_to": "2025-02-01", "hdsr": 20,
        "height": 150, "weight": 50, "vital_date": "2026-01-01", "vital_bt": 37,
        "vital_bp_systolic": 110, "vital_bp_diastolic": 70, "vital_p": 60, "vital_spo2": 90,
    }}

    values, _, _, _ = population.initial_values(FORM_DEFINITIONS["kango"], imported, previous)

    assert values["ninchi"] == "なし"
    assert values["stay_from"] == "2025-01-01"
    assert values["stay_to"] == "2025-02-01"
    assert values["hdsr"] == 20
    assert values["height"] == 150
    assert values["weight"] == 50
    assert values["vital_date"] == "2026-01-01"
    assert values["vital_bt"] == 37
    assert values["vital_bp_systolic"] == 110
    assert values["vital_bp_diastolic"] == 70
    assert values["vital_p"] == 60
    assert values["vital_spo2"] == 90
    for key in (
        "admission_date", "discharge_date", "hdsr", "hdsr_date", "height", "weight",
        "vital_date", "vital_bt", "vital_bp_systolic", "vital_bp_diastolic", "vital_p", "vital_spo2",
    ):
        assert key in imported.warnings

    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "latest", lambda *args: None)
    monkeypatch.setattr(importer, "fetch", lambda ptid: imported)
    monkeypatch.setattr("app.main._operator", lambda request: None)
    with TestClient(app) as client:
        response = client.get("/ns_summary/42?blank=1")

    assert response.status_code == 200
    warning_by_field = {
        "stay_from": "bad-admission-date",
        "stay_to": "bad-discharge-date",
        "hdsr": "bad-hdsr-date",
        "hdsr_date": "bad-hdsr-date",
        "height": "bad-height-date",
        "weight": "bad-weight-date",
        "vital_date": "bad-bt-date",
        "vital_bt": "bad-bt-date",
        "vital_bp_systolic": "bad-bp-date",
        "vital_bp_diastolic": "bad-bp-date",
        "vital_p": "bad-pulse-date",
        "vital_spo2": "bad-spo2-date",
    }
    group_starts = list(re.finditer(r'<div class="field-group(?: [^"]*)?">', response.text))
    for field_key, raw in warning_by_field.items():
        field_marker = f'data-key="{field_key}"'
        field_position = response.text.index(field_marker)
        group_index = max(index for index, match in enumerate(group_starts) if match.start() < field_position)
        group_start = group_starts[group_index].start()
        group_end = group_starts[group_index + 1].start() if group_index + 1 < len(group_starts) else len(response.text)
        group_html = response.text[group_start:group_end]
        assert field_marker in group_html
        messages = re.search(r'<div class="field-group__messages">(.*?)</div>', group_html, flags=re.DOTALL)
        assert messages is not None
        assert raw in messages.group(1)


def test_blood_pressure_inputs_reject_non_numeric_and_non_finite_values():
    form = FORM_DEFINITIONS["kango"]

    invalid, invalid_errors = _parse(form, FormData([("vital_bp_systolic", "120/80")]))
    finite, finite_errors = _parse(form, FormData([("vital_bp_systolic", "120")]))
    infinite, infinite_errors = _parse(form, FormData([("vital_bp_diastolic", "inf")]))

    assert invalid.get("vital_bp_systolic") is None
    assert "vital_bp_systolic" in invalid_errors
    assert finite["vital_bp_systolic"] == 120
    assert "vital_bp_systolic" not in finite_errors
    assert infinite.get("vital_bp_diastolic") is None
    assert "vital_bp_diastolic" in infinite_errors
