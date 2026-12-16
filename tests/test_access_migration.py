"""Shared Access migration behavior and local runtime resolution."""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import access_admission_import, access_migration, access_reader, db, importer, repo_paths, store
from app.doctype import FORM_DEFINITIONS
from app.forms.definition import FormDefinition
from app.forms.form_schema import FormSchema
from facility import trial_setup


# One entry is required for every registered form. A tuple declares the Access
# tables with records; None explicitly declares that no Access records exist.
ACCESS_FORM_INVENTORY = {
    "visit": ("受診予定",),
    "admission": ("入所", "送迎"),
    "kango": ("看護サマリー",),
    "kaigo": ("介護サマリー",),
    "specified_disease": None,
    "waiting_list": None,
    "discharge_info": ("退所時情報提供書",),
    "discharge_guidance": ("退所時指導書",),
    "nurse_info": ("看護師情報提供書",),
    "daily_log": ("日次レポート",),
}

# Access tables known to contain records whose esona forms have not been added.
UNIMPLEMENTED_ACCESS_REPORTS = (
    "看護処置状況",
    "看護処置状況_月",
    "看護処置状況_火",
    "看護処置状況_水",
    "看護処置状況_木",
    "看護処置状況_金",
    "看護処置状況_土",
    "看護処置状況_日",
    "採血表",
    "受診予定DC",
    "通所",
    "LIFE_利用者情報",
)


def _access_inventory_issues(forms, inventory=ACCESS_FORM_INVENTORY):
    problems = []
    form_keys = set(forms)
    inventory_keys = set(inventory)
    for form_key in sorted(form_keys - inventory_keys):
        problems.append(f"{form_key} は Access 記録の有無が一覧にありません")
    for form_key in sorted(inventory_keys - form_keys):
        problems.append(f"一覧の {form_key} は帳票として登録されていません")

    for form_key in sorted(form_keys & inventory_keys):
        form = forms[form_key]
        expected_tables = inventory[form_key]
        migration = form.access_migration
        actual_tables = tuple(table.name for table in migration.tables) if migration else ()
        if expected_tables is None:
            if migration is not None:
                problems.append(f"{form_key} は Access 記録なしの宣言ですが、移行対応表があります")
            continue
        if migration is None:
            problems.append(f"{form_key} は Access 記録ありの宣言ですが、対応表がありません")
        elif set(actual_tables) != set(expected_tables):
            problems.append(f"{form_key} の対応表が一覧の Access 表と一致しません")
    return problems


def test_access_form_inventory_requires_record_status_and_exact_mapping():
    assert _access_inventory_issues(FORM_DEFINITIONS) == []

    without_discharge_mapping = dict(FORM_DEFINITIONS)
    without_discharge_mapping["discharge_info"] = replace(
        without_discharge_mapping["discharge_info"], access_migration=None,
    )
    assert any("discharge_info" in issue for issue in _access_inventory_issues(without_discharge_mapping))

    unclassified_report = FormDefinition(schema=FormSchema("new_report", "別名の帳票", "", ()))
    with_unclassified_report = {**FORM_DEFINITIONS, "new_report": unclassified_report}
    assert any("new_report" in issue for issue in _access_inventory_issues(with_unclassified_report))

    no_access_record_report = FormDefinition(schema=FormSchema("new_form", "Access 記録なし帳票", "", ()))
    with_declared_no_access_record = {**FORM_DEFINITIONS, "new_form": no_access_record_report}
    declared_inventory = {**ACCESS_FORM_INVENTORY, "new_form": None}
    assert _access_inventory_issues(with_declared_no_access_record, declared_inventory) == []


def test_one_read_imports_each_form_with_a_mapping_and_omits_unmapped_forms(monkeypatch, capsys):
    visit = {
        "ID": "FICTIONAL-VISIT-01",
        "last_update": dt.datetime(2026, 11, 24, 16, 30),
        "利用者ID": 421,
        "定期か緊急": "緊急",
        "病院名": "見本病院",
        "科": "内科",
        "受診日": dt.datetime(2026, 12, 3),
        "予定月": None,
        "受診内容": "検査",
        "診療情報提供書": True,
        "予約時間": dt.datetime(2026, 12, 3, 10, 30),
        "出発時間": dt.datetime(2026, 12, 3, 9, 45),
        "送迎方法": "家族送迎",
        "車椅子": "車椅子",
        "公用車手配": False,
        "家族待合せ場所": "病院",
        "備考": None,
        "入力者名": "架空職員",
        "create_date": dt.datetime(2026, 10, 9, 8, 15),
    }
    admission = {
        "ID": 702,
        "last_update": dt.datetime(2026, 11, 24, 16, 30),
        "利用者ID": 421,
        "入所日時": dt.datetime(2026, 11, 25, 10),
        "待機": False,
        "キャンセル": True,
        "到着時刻": "10:20",
        "抗原検査": "10:25",
        "入所時送迎": "家族",
        "退所時送迎": "家族",
    }
    for column in FORM_DEFINITIONS["admission"].fields:
        admission.setdefault(column.key, None)
    ride = {
        "ID": 901,
        "入所ID": 702,
        "last_update": dt.datetime(2026, 11, 24, 16, 35),
        "出発日時_迎": None,
        "出発日時_送": None,
        "車椅子_迎": "普通",
        "車椅子_送": "リクライニング",
        "行き先_迎": "移行後の迎え先",
        "行き先_送": "移行後の送り先",
        "同乗者_迎": None,
        "同乗者_送": None,
        "備考_迎": "移行後の迎え備考",
        "備考_送": "移行後の送り備考",
    }
    rows_by_table = {"受診予定": [visit], "入所": [admission], "送迎": [ride]}
    read_calls = []

    def read_tables(_path, specs, **_kwargs):
        read_calls.append([spec["table"] for spec in specs])
        return [rows_by_table[spec["table"]] for spec in specs]

    monkeypatch.setattr(access_reader, "read_tables", read_tables)
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
    monkeypatch.setattr(
        importer,
        "fetch_visit_residents",
        lambda _ptids: {
            9001: SimpleNamespace(
                basic={"ptid": 9001, "name": "架空利用者"},
                diseases=[],
                items={},
            )
        },
    )
    monkeypatch.setattr(
        importer,
        "fetch_admission_import_candidates",
        lambda _records: [{
            "ptid": 9001,
            "admission_date": dt.date(2026, 11, 25),
            "is_cancelled": True,
            "match_status": "matched",
            "candidate_count": 1,
            "record_ids": ["history-702"],
        }],
    )
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "access_source_ids", lambda _ids: set())
    monkeypatch.setattr(store, "existing_external_record_keys", lambda *_args: set())
    writes = []
    monkeypatch.setattr(
        store,
        "import_access_rows",
        lambda rows, form_type, **kwargs: writes.append((form_type, rows, kwargs)) or len(rows),
    )
    imported = SimpleNamespace(
        basic={"ptid": 9001}, diseases=[], items={}, external_state={"cancelled": True},
    )
    definitions = {
        key: FORM_DEFINITIONS[key]
        for key in ("visit", "admission")
    }
    definitions["admission"] = replace(
        definitions["admission"], fetch_external_imports=lambda keys: {(int(p), str(r)): imported for p, r in keys},
    )
    monkeypatch.setattr(access_migration, "FORM_DEFINITIONS", definitions)

    assert access_migration.run(Path("fictional.mdb")) == 0

    assert read_calls == [["受診予定", "入所", "送迎"]]
    assert [(form_type, len(rows)) for form_type, rows, _ in writes] == [
        ("visit", 1), ("admission", 1),
    ]
    assert writes[0][1][0]["source_id"] == "legacy:受診予定:FICTIONAL-VISIT-01"
    assert writes[1][1][0]["source_id"] == "legacy:入所:702"
    migrated_admission = writes[1][1][0]["values"]
    assert migrated_admission["admission_transport"] == "家族"
    assert migrated_admission["discharge_transport"] == "家族"
    assert migrated_admission["pickup_destination"] == "移行後の迎え先"
    assert migrated_admission["pickup_wheelchair"] == "普通"
    assert migrated_admission["pickup_notes"] == "移行後の迎え備考"
    assert migrated_admission["dropoff_destination"] == "移行後の送り先"
    assert migrated_admission["dropoff_wheelchair"] == "リクライニング"
    assert migrated_admission["dropoff_notes"] == "移行後の送り備考"
    capsys.readouterr()

    writes.clear()

    def fail_admission_save(rows, form_type, **kwargs):
        if form_type == "admission":
            raise RuntimeError("simulated admission write failure")
        writes.append((form_type, rows, kwargs))
        return len(rows)

    monkeypatch.setattr(store, "import_access_rows", fail_admission_save)
    with pytest.raises(RuntimeError):
        access_migration.run(Path("fictional.mdb"))

    capsys.readouterr()
    assert [(form_type, len(rows)) for form_type, rows, _ in writes] == [("visit", 1)]


def test_mapping_added_to_a_form_definition_is_discovered_without_migration_registration(
    monkeypatch,
):
    from app import importer

    base = FORM_DEFINITIONS["visit"]
    future = replace(
        base,
        schema=replace(base.schema, key="future_form"),
        slug="future_form",
    )
    row = {
        "ID": "FUTURE-01",
        "last_update": dt.datetime(2026, 11, 24, 16, 30),
        "利用者ID": 421,
        "定期か緊急": "緊急",
        "病院名": "見本病院",
        "科": "内科",
        "受診日": dt.datetime(2026, 12, 3),
        "予定月": None,
        "送迎方法": "家族送迎",
        "create_date": dt.datetime(2026, 10, 9, 8, 15),
    }
    monkeypatch.setattr(access_migration, "FORM_DEFINITIONS", {"future_form": future})
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[row]])
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
    monkeypatch.setattr(
        importer, "fetch_visit_residents",
        lambda _ptids: {9001: SimpleNamespace(basic={"ptid": 9001}, diseases=[], items={})},
    )
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "access_source_ids", lambda _ids: set())
    written = []
    monkeypatch.setattr(
        store, "import_access_rows",
        lambda rows, form_type, **_kwargs: written.append((form_type, rows)) or len(rows),
    )

    assert access_migration.run(Path("fictional.mdb")) == 0
    assert [(form_type, len(rows)) for form_type, rows in written] == [("future_form", 1)]


def test_nursing_summary_keeps_access_diseases_vitals_and_measurements():
    form = FORM_DEFINITIONS["kango"]
    migration = form.access_migration
    source_row = {
        "ID": 71,
        "last_update": dt.datetime(2025, 7, 12, 8, 30),
        "利用者ID": 421,
        "記載日": "2025/7/12",
        "記載者": "架空職員",
        "次回受診予定_1_日付": "2025/7/12",
        "次回受診予定_2_日付": "未定",
        "次回受診予定_3_日付": "7/12",
        "感染症_HBs抗原_陽性": True,
        "身長": Decimal("158.5"),
        "体重": 52.4,
        "最終バイタル_測定日": dt.datetime(2025, 7, 11),
        "最終バイタル_測定時": 7,
        "最終バイタル_測定分": 5,
        "最終バイタル_BT": Decimal("36.4"),
        "最終バイタル_BP": "128/76",
        "最終バイタル_P": 68,
        "最終バイタル_SPO2": 97,
        "現病名1": "架空の現病名",
        "現病名1_発症日": dt.date(2019, 6, 1),
        "既往歴1": "架空の既往歴",
        "既往歴1_発症日": "2017/8",
    }

    normalized = access_migration.normalize_row(form, migration, source_row)
    normalized["ptid"] = 9001
    imported = SimpleNamespace(
        basic={"ptid": 9001, "name": "架空利用者"},
        diseases=[{"kind": "current", "name": "別の現在病名"}],
        items={},
    )
    normalized["imported"] = imported
    saved = access_migration._build_saved_rows(
        form, migration, {"rows": [normalized]},
    )[0]

    assert saved["values"]["height"] == 158.5
    assert saved["values"]["weight"] == 52.4
    assert saved["values"]["written_on"] == "2025-07-12"
    assert saved["values"]["jushin_1_date"] == "2025/7/12"
    assert saved["values"]["jushin_2_date"] == "未定"
    assert saved["values"]["jushin_3_date"] == "7/12"
    assert saved["values"]["inf_hbs"] == "＋"
    assert saved["values"]["vital_time"] == "07:05"
    assert saved["values"]["vital_bp_systolic"] == 128
    assert saved["values"]["vital_bp_diastolic"] == 76
    assert saved["values"]["vital_bt"] == 36.4
    assert saved["values"]["vital_p"] == 68
    assert saved["values"]["vital_spo2"] == 97
    assert saved["snapshot"]["diseases"] == [
        {
            "kind": "current", "sequence": 1, "primary": False,
            "name": "架空の現病名", "onset_date": "2019-06-01",
            "onset_unknown": False, "onset_text": None,
        },
        {
            "kind": "past", "sequence": 1, "primary": False,
            "name": "架空の既往歴", "onset_date": None,
            "onset_unknown": False, "onset_text": "2017/8",
        },
    ]


def test_nursing_summary_migration_skips_zero_disease_names_and_converts_excel_onset_numbers(
    monkeypatch, tmp_path,
):
    mdb_path = tmp_path / "fictional.mdb"
    mdb_path.write_bytes(b"placeholder")
    row = {
        "ID": 72,
        "last_update": dt.datetime(2025, 7, 12, 8, 30),
        "利用者ID": 421,
        "記載日": "2025/7/12",
        "記載者": "架空職員",
        "現病名1": "0", "現病名1_発症日": dt.date(2020, 1, 1),
        "現病名2": " 0 ", "現病名2_発症日": None,
        "現病名3": "架空の現病名", "現病名3_発症日": dt.date(2019, 6, 1),
        "現病名4": None, "現病名4_発症日": dt.date(2018, 1, 1),
        "既往歴1": "架空の脳幹出血", "既往歴1_発症日": "44465",
        "既往歴2": "架空A", "既往歴2_発症日": "398",
        "既往歴3": "架空B", "既往歴3_発症日": "3654",
        "既往歴4": "架空C", "既往歴4_発症日": "1951",
        "既往歴5": "架空D", "既往歴5_発症日": "2013.7",
        "既往歴6": "架空E", "既往歴6_発症日": "2017/8",
        "既往歴7": "架空F", "既往歴7_発症日": "不明",
        "既往歴8": "0", "既往歴8_発症日": "44465",
        "既往歴9": None, "既往歴9_発症日": "2017/8",
    }
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, specs, **_kwargs: [[row] for _ in specs])
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
    monkeypatch.setattr(
        importer, "fetch_visit_residents",
        lambda _ptids: {9001: SimpleNamespace(basic={"ptid": 9001, "name": "架空利用者"}, diseases=[], items={})},
    )
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "access_source_ids", lambda _ids: set())
    monkeypatch.setattr(store, "existing_external_record_keys", lambda *_args: set())
    writes = []
    monkeypatch.setattr(
        store, "import_access_rows",
        lambda rows, form_type, **kwargs: writes.append((form_type, rows)) or len(rows),
    )
    monkeypatch.setattr(access_migration, "FORM_DEFINITIONS", {"kango": FORM_DEFINITIONS["kango"]})

    assert access_migration.run(mdb_path) == 0

    assert [form_type for form_type, _ in writes] == ["kango"]
    diseases = writes[0][1][0]["snapshot"]["diseases"]

    def past(sequence, onset_text):
        return {
            "kind": "past", "sequence": sequence, "primary": False,
            "name": {1: "架空の脳幹出血", 2: "架空A", 3: "架空B", 4: "架空C", 5: "架空D", 6: "架空E", 7: "架空F"}[sequence],
            "onset_date": None, "onset_unknown": False, "onset_text": onset_text,
        }

    assert diseases == [
        {
            "kind": "current", "sequence": 3, "primary": False, "name": "架空の現病名",
            "onset_date": "2019-06-01", "onset_unknown": False, "onset_text": None,
        },
        past(1, "2021/9/26"),
        past(2, "発症日不詳"),
        past(3, "発症日不詳"),
        past(4, "1951"),
        past(5, "2013.7"),
        past(6, "2017/8"),
        past(7, "不明"),
    ]


def test_nurse_info_migration_saves_split_vitals_and_single_presence_choices(monkeypatch, tmp_path):
    mdb_path = tmp_path / "fictional.mdb"
    mdb_path.write_bytes(b"placeholder")
    base = {
        "last_update": dt.datetime(2025, 2, 10, 9, 0),
        "利用者ID": 421,
        "記載日": "2025/2/10",
        "記載者": "架空看護師",
        "最終バイタル_BT": "36.4",
        "最終バイタル_BP": "128/76",
        "最終バイタル_P": "68",
        "最終バイタル_SPO2": "97",
        "最終バイタル_測定日": dt.datetime(2025, 2, 9),
        "最終バイタル_測定時": 7,
        "最終バイタル_測定分": 5,
    }
    one_side = {
        **base, "ID": 81, "記載者_フロア_3F": True,
        "視覚障害_あり": True, "視覚障害_なし": False,
        "聴覚障害_あり": False, "聴覚障害_なし": True,
        "言語障害_あり": False, "言語障害_なし": False,
    }
    neither = {**base, "ID": 82, "最終バイタル_BP": None, "最終バイタル_測定時": None, "最終バイタル_測定分": None}
    # 数を文字で持つ列に、数として読めない文字がある行は、その欄だけ空にして移す。
    unreadable = {**base, "ID": 83, "最終バイタル_BT": "36.4℃", "最終バイタル_P": "", "最終バイタル_SPO2": " ９７ "}
    monkeypatch.setattr(
        access_reader, "read_tables",
        lambda _path, specs, **_kwargs: [[one_side, neither, unreadable] for _ in specs],
    )
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
    monkeypatch.setattr(
        importer, "fetch_visit_residents",
        lambda _ptids: {9001: SimpleNamespace(basic={"ptid": 9001, "name": "架空利用者"}, diseases=[], items={})},
    )
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "access_source_ids", lambda _ids: set())
    monkeypatch.setattr(store, "existing_external_record_keys", lambda *_args: set())
    writes = []
    monkeypatch.setattr(
        store, "import_access_rows",
        lambda rows, form_type, **kwargs: writes.append((form_type, rows)) or len(rows),
    )
    monkeypatch.setattr(access_migration, "FORM_DEFINITIONS", {"nurse_info": FORM_DEFINITIONS["nurse_info"]})

    assert access_migration.run(mdb_path) == 0

    assert [form_type for form_type, _ in writes] == ["nurse_info"]
    saved = {row["source_id"].rsplit(":", 1)[-1]: row["values"] for row in writes[0][1]}
    first, second, third = saved["81"], saved["82"], saved["83"]
    assert (first["vital_bp_systolic"], first["vital_bp_diastolic"]) == (128, 76)
    assert (first["vital_date"], first["vital_time"]) == ("2025-02-09", "07:05")
    assert (first["vital_bt"], first["vital_p"], first["vital_spo2"]) == (36.4, 68, 97)
    assert first["writer_floor"] == "3F"
    assert (first["shiryoku"], first["choryoku"]) == ("あり", "なし")
    # あり／なし のどちらも立っていない欄・記載者のフロアは空。
    assert first.get("gengo") is None
    assert all(second.get(key) is None for key in ("shiryoku", "choryoku", "gengo", "writer_floor"))
    assert second.get("vital_bp_systolic") is None and second.get("vital_time") is None
    assert second["vital_date"] == "2025-02-09"
    assert third.get("vital_bt") is None and third.get("vital_p") is None
    assert third["vital_spo2"] == 97


def test_discharge_guidance_migration_moves_staff_input_and_leaves_nursing_copy_empty():
    db.init_app_db()
    nursing_summary = store.create(
        "kango", 9001, {"written_on": "2025-07-01", "allergy_drug": "移行で写してはいけない値"},
        {"basic": {}, "diseases": []},
    )
    try:
        form = FORM_DEFINITIONS["discharge_guidance"]
        migration = form.access_migration
        source_row = {
            "ID": 31,
            "last_update": dt.datetime(2025, 7, 12, 8, 30),
            "利用者ID": 421,
            "記載日": dt.datetime(2025, 7, 12),
            "記載者": "架空職員",
            "医師名": "架空医師",
            "薬剤師名": None,
            "指導内容_医師薬剤師": "架空の指導",
            "相談員名": None,
            "指導内容_相談員": None,
            "指導内容_介護支援専門員": None,
        }
        normalized = access_migration.normalize_row(form, migration, source_row)
        normalized["ptid"] = 9001
        normalized["imported"] = SimpleNamespace(
            basic={"ptid": 9001, "name": "架空利用者"}, diseases=[], items={},
        )
        saved = access_migration._build_saved_rows(form, migration, {"rows": [normalized]})[0]
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary WHERE id = %s", (nursing_summary,))

    assert saved["values"]["written_on"] == "2025-07-12"
    assert saved["values"]["医師名"] == "架空医師"
    assert saved["values"]["指導内容_医師薬剤師"] == "架空の指導"
    assert saved["values"].get("kango_allergy_drug") is None
    assert saved["provenance"]["kango_allergy_drug"]["origin"] != "saved_form"


def test_care_summary_checkbox_groups_restore_single_and_multiple_choices():
    form = FORM_DEFINITIONS["kaigo"]
    normalized = access_migration.normalize_row(
        form,
        form.access_migration,
        {
            "ID": 82,
            "last_update": dt.datetime(2025, 7, 12, 8, 30),
            "利用者ID": 421,
            "記載日": dt.datetime(2025, 7, 12),
            "記載者": "架空職員",
            "食事_介助_自立": False,
            "食事_介助_一部介助": True,
            "口腔ケア_義歯_総義歯": True,
            "口腔ケア_義歯_上": True,
            "口腔ケア_義歯_下": True,
            "排せつ_有無_尿意": True,
            "排せつ_日中_着用_オムツ": True,
            "排せつ_日中_着用_パッド": True,
            "排せつ_日中_手段_トイレ": True,
            "排せつ_夜間_手段_オムツ交換": True,
            "移動_方法_歩行": True,
            "移動_方法_車いす": True,
            "起居移乗_寝返り_自立": " FALSE ",
            "起居移乗_起き上がり_一部介助": " tRuE ",
        },
    )

    assert normalized["values"]["shokuji_kaijo"] == "一部介助"
    assert normalized["values"]["gishi"] == "総義歯"
    assert normalized["values"]["gishi_pos"] == ["上", "下"]
    assert normalized["values"]["nyoi"] is True
    assert normalized["values"]["hai_day_wear"] == ["オムツ", "パッド"]
    assert normalized["values"]["hai_day_how"] == ["トイレ"]
    assert normalized["values"]["hai_night_how"] == ["オムツ交換"]
    assert normalized["values"]["ido_how"] == ["歩行", "車いす"]
    assert normalized["values"]["okiagari"] == "一部介助"


def test_single_choice_group_with_several_checks_takes_first_and_warns():
    form = FORM_DEFINITIONS["kaigo"]
    normalized = access_migration.normalize_row(
        form,
        form.access_migration,
        {
            "ID": 87,
            "last_update": dt.datetime(2025, 7, 12, 8, 30),
            "利用者ID": 421,
            "記載日": dt.datetime(2025, 7, 12),
            "食事_介助_自立": True,
            "食事_介助_全介助": True,
        },
    )

    assert normalized["values"]["shokuji_kaijo"] == "自立"
    assert normalized["warnings"] == {"shokuji_kaijoの複数チェックのため先頭を採用": 1}


def test_nursing_summary_clears_unrecognized_optional_summary_choice():
    form = FORM_DEFINITIONS["kango"]

    normalized = access_migration.normalize_row(
        form,
        form.access_migration,
        {
            "ID": 83,
            "last_update": dt.datetime(2025, 7, 12, 8, 30),
            "利用者ID": 421,
            "記載日": "2025/7/12",
            "寝たきり度": "架空の未対応値",
        },
    )

    assert normalized["values"]["netakiri"] is None
    assert normalized["warnings"] == {"寝たきり度を読めず空にした": 1}


def test_nursing_summary_still_rejects_missing_required_written_date():
    form = FORM_DEFINITIONS["kango"]

    with pytest.raises(access_migration.RowRejected, match="なし"):
        access_migration.normalize_row(
            form,
            form.access_migration,
            {
                "ID": 86,
                "last_update": dt.datetime(2025, 7, 12, 8, 30),
                "利用者ID": 421,
                "記載日": "",
            },
        )


def test_nursing_summary_clears_unreadable_optional_values_and_reports_counts(capsys):
    form = FORM_DEFINITIONS["kango"]
    migration = form.access_migration
    plan = access_migration.plan_migration(
        form,
        migration,
        [
            {
                "ID": 85,
                "last_update": dt.datetime(2025, 7, 12, 8, 30),
                "利用者ID": 421,
                "記載日": "2025/7/12",
                "身長": "架空の読めない値",
                "最終バイタル_BP": "架空の読めない値",
                "最終バイタル_測定時": 25,
                "最終バイタル_測定分": None,
            },
        ],
        {},
        {421: [9001]},
    )

    assert len(plan["records"]) == 1
    assert plan["records"][0]["values"]["height"] is None
    assert plan["records"][0]["values"]["vital_bp_systolic"] is None
    assert plan["records"][0]["values"]["vital_bp_diastolic"] is None
    assert plan["records"][0]["values"]["vital_time"] is None
    assert plan["warnings"] == {
        "身長を読めず空にした": 1,
        "血圧を読めず空にした": 1,
        "測定時刻を読めず空にした": 1,
    }

    preview = access_migration._prepare_preview(
        migration,
        plan,
        {"residents": {9001: SimpleNamespace()}},
        set(),
        set(),
    )
    assert preview["warnings"] == {
        "身長を読めず空にした": 1,
        "血圧を読めず空にした": 1,
        "測定時刻を読めず空にした": 1,
    }


def test_care_summary_clears_unrecognized_optional_string_checkbox_value():
    form = FORM_DEFINITIONS["kaigo"]

    normalized = access_migration.normalize_row(
        form,
        form.access_migration,
        {
            "ID": 84,
            "last_update": dt.datetime(2025, 7, 12, 8, 30),
            "利用者ID": 421,
            "記載日": dt.datetime(2025, 7, 12),
            "起居移乗_起き上がり_一部介助": "架空の未対応値",
        },
    )

    assert normalized["values"]["okiagari"] is None
    assert normalized["warnings"] == {
        "起居移乗_起き上がり_一部介助を読めず空にした": 1,
    }


def test_boolean_converter_normalizes_text_values():
    assert access_migration._boolean_value(" True ", "check") is True
    assert access_migration._boolean_value("fAlSe", "check") is False
    assert access_migration._boolean_value("", "check") is None
    assert access_migration._boolean_value("  ", "check") is None


def test_existing_access_source_is_counted_before_patient_matching_or_row_conversion(
    monkeypatch, capsys,
):
    from app.doctype.visit.visit import FORM as visit_form

    row = {"ID": "IMPORTED-01", "利用者ID": "invalid patient number"}
    source_id = "legacy:受診予定:IMPORTED-01"
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[row]])
    source_checks = []
    monkeypatch.setattr(
        store, "access_source_ids",
        lambda source_ids: source_checks.append(source_ids) or {source_id},
    )
    monkeypatch.setattr(
        importer, "fetch_access_patient_matches",
        lambda _numbers: pytest.fail("already imported rows must not be matched"),
    )
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(
        store, "import_access_rows",
        lambda *_args, **_kwargs: pytest.fail("already imported rows must not be written"),
    )

    assert access_migration.run(Path("fictional.mdb"), forms=(visit_form,)) == 0

    assert source_checks == [[source_id]]


def test_all_forms_are_prepared_before_the_first_form_is_written(monkeypatch):
    monkeypatch.setattr(
        access_migration,
        "FORM_DEFINITIONS",
        {key: FORM_DEFINITIONS[key] for key in ("visit", "admission")},
    )
    visit = {
        "ID": "PREP-FAIL-VISIT",
        "last_update": dt.datetime(2026, 11, 24, 16, 30),
        "利用者ID": 421,
        "定期か緊急": "緊急",
        "病院名": "見本病院",
        "科": "内科",
        "受診日": dt.datetime(2026, 12, 3),
        "予定月": None,
        "送迎方法": "家族送迎",
        "create_date": dt.datetime(2026, 10, 9, 8, 15),
    }
    monkeypatch.setattr(access_reader, "read_tables", lambda _path, _specs, **_kwargs: [[visit], [], []])
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
    monkeypatch.setattr(
        importer, "fetch_visit_residents",
        lambda _ptids: {9001: SimpleNamespace(basic={"ptid": 9001}, diseases=[], items={})},
    )
    monkeypatch.setattr(importer, "fetch_admission_import_candidates", lambda _records: [])
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(store, "access_source_ids", lambda _ids: set())
    writes = []
    monkeypatch.setattr(
        store, "import_access_rows",
        lambda *_args, **_kwargs: writes.append(True) or 1,
    )
    build_saved_rows = access_migration._build_saved_rows

    def fail_admission_preparation(form, migration, preview):
        if form.key == "admission":
            raise ValueError("simulated preparation failure")
        return build_saved_rows(form, migration, preview)

    monkeypatch.setattr(access_migration, "_build_saved_rows", fail_admission_preparation)

    with pytest.raises(RuntimeError):
        access_migration.run(Path("fictional.mdb"))

    assert writes == []


def test_access_runtime_uses_repository_wheels_next_to_the_shared_worktree(monkeypatch, tmp_path):
    repository_root = tmp_path / "esona"
    common_dir = repository_root / ".git"
    app_root = repository_root / ".gh-maestro" / "worktrees" / "issue-27"
    bundle_wheels = tmp_path / "esona_bundle" / "wheels"
    bundle_wheels.mkdir(parents=True)
    monkeypatch.delenv("ESONA_WHEELS_DIR", raising=False)
    monkeypatch.setattr(access_reader, "HERE", app_root)
    monkeypatch.setattr(trial_setup, "access_runtime_ready", lambda _runtime: False)
    monkeypatch.setattr(
        repo_paths.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout=str(common_dir), stderr="",
        ),
    )

    with pytest.raises(FileNotFoundError):
        access_migration._wheels_directory(app_root)

    wheels = repository_root / "wheels"
    wheels.mkdir(parents=True)
    (wheels / "python-3.12.10-embed-win32.zip").touch()
    (wheels / "pyodbc-5.5.0-cp312-cp312-win32.whl").touch()
    runtime_calls = []
    monkeypatch.setattr(
        trial_setup,
        "prepare_access_runtime",
        lambda runtime_root, wheels_dir: runtime_calls.append((runtime_root, wheels_dir)),
    )

    assert access_migration._wheels_directory(app_root) == wheels
    access_migration._prepare_access_runtime()
    assert runtime_calls == [(app_root / "runtime" / "access32", wheels)]


def test_ready_access_runtime_skips_wheels_discovery(monkeypatch):
    app_root = Path("worktree")
    monkeypatch.setattr(access_reader, "HERE", app_root)
    monkeypatch.setattr(trial_setup, "access_runtime_ready", lambda _runtime: True)
    monkeypatch.setattr(
        access_migration, "_wheels_directory",
        lambda _root: (_ for _ in ()).throw(AssertionError("wheels should not be searched")),
    )
    monkeypatch.setattr(
        trial_setup,
        "prepare_access_runtime",
        lambda *_args: (_ for _ in ()).throw(AssertionError("runtime should not be reinstalled")),
    )

    access_migration._prepare_access_runtime()


def test_worktree_batch_loads_workspace_env_when_it_has_no_local_env(monkeypatch, tmp_path):
    tracked_keys = ("IMEDIC_DB_NAME", "APP_DB_NAME")
    original_values = {key: os.environ.get(key) for key in tracked_keys}
    repository_root = tmp_path / "esona"
    common_dir = repository_root / ".git"
    app_root = repository_root / ".gh-maestro" / "worktrees" / "issue-27"
    env_file = repository_root / ".env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text(
        "IMEDIC_DB_NAME=imedic_dev\nAPP_DB_NAME=resona_app_dev\n",
        encoding="utf-8",
    )
    for key in tracked_keys:
        monkeypatch.setenv(key, "temporary-value")
    monkeypatch.delenv("IMEDIC_DB_NAME", raising=False)
    monkeypatch.delenv("APP_DB_NAME", raising=False)
    monkeypatch.setattr(
        repo_paths.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout=str(common_dir), stderr="",
        ),
    )

    access_migration._load_development_environment(app_root)

    assert os.environ["IMEDIC_DB_NAME"] == "imedic_dev"
    assert os.environ["APP_DB_NAME"] == "resona_app_dev"

    monkeypatch.undo()
    assert {key: os.environ.get(key) for key in tracked_keys} == original_values


def test_access_source_lookup_returns_empty_before_app_schema_is_created(monkeypatch):
    from contextlib import nullcontext

    class Cursor:
        fetch_count = 0

        def execute(self, _query):
            pass

        def fetchone(self):
            self.fetch_count += 1
            return {"summary_table": None}

    cursor = Cursor()
    monkeypatch.setattr(db, "app_cursor", lambda: nullcontext(cursor))

    assert store.access_source_ids(["legacy:受診予定:NEW-01"]) == set()
    assert cursor.fetch_count == 1


def _make_fictional_mapped_form(
    key: str,
    title: str,
    primary_table: str,
) -> FormDefinition:
    from app.forms.access_migration import AccessColumn, AccessMigration, AccessTable
    from app.forms.form_schema import FieldDefinition

    return FormDefinition(
        schema=FormSchema(
            key,
            title,
            title,
            (FieldDefinition("note", "メモ", "text"),),
        ),
        access_migration=AccessMigration(
            primary_table=primary_table,
            patient_number_column="利用者ID",
            access_id_column="ID",
            access_id_type="integer",
            tables=(AccessTable(primary_table, ("ID", "利用者ID", "メモ"), ("ID", "利用者ID", "メモ")),),
            columns=(AccessColumn("メモ", "note"),),
        ),
    )


def test_form_selector_dialog_lists_only_mapped_forms_starts_unselected_and_toggles_selection():
    import tkinter as tk

    form_alpha = _make_fictional_mapped_form("fictional_alpha", "架空帳票A", "架空帳票A")
    form_beta = _make_fictional_mapped_form("fictional_beta", "架空帳票B", "架空表B")
    form_gamma = _make_fictional_mapped_form("fictional_gamma", "架空帳票C", "架空帳票C")
    unmapped_form = FormDefinition(
        schema=FormSchema("fictional_unmapped", "対応表なし架空帳票", "", ()),
        access_migration=None,
    )
    definitions = access_migration._forms_with_mappings(
        (form_alpha, unmapped_form, form_beta, form_gamma),
    )

    root = tk.Tk()
    root.withdraw()
    try:
        dialog = access_migration._build_form_selector_dialog(root, definitions)

        assert list(dialog["checkbuttons"]) == [
            "fictional_alpha",
            "fictional_beta",
            "fictional_gamma",
        ]
        assert "fictional_unmapped" not in dialog["checkbuttons"]
        assert "架空帳票A" in str(dialog["checkbuttons"]["fictional_alpha"].cget("text"))
        beta_text = str(dialog["checkbuttons"]["fictional_beta"].cget("text"))
        assert "架空帳票B" in beta_text
        assert "架空表B" in beta_text
        assert {key: var.get() for key, var in dialog["vars"].items()} == {
            "fictional_alpha": False,
            "fictional_beta": False,
            "fictional_gamma": False,
        }
        assert str(dialog["start_button"].cget("state")) == "disabled"

        dialog["select_all_button"].invoke()
        assert all(var.get() for var in dialog["vars"].values())
        assert str(dialog["start_button"].cget("state")) == "normal"

        dialog["clear_all_button"].invoke()
        assert not any(var.get() for var in dialog["vars"].values())
        assert str(dialog["start_button"].cget("state")) == "disabled"

        dialog["checkbuttons"]["fictional_alpha"].invoke()
        assert str(dialog["start_button"].cget("state")) == "normal"
        dialog["checkbuttons"]["fictional_gamma"].invoke()
        dialog["start_button"].invoke()

        assert dialog["get_result"]() == (form_alpha, form_gamma)
    finally:
        root.destroy()


def test_form_selector_dialog_cancel_returns_none_and_empty_confirm_does_not_submit():
    import tkinter as tk

    form_alpha = _make_fictional_mapped_form("fictional_alpha", "架空帳票A", "架空帳票A")
    form_beta = _make_fictional_mapped_form("fictional_beta", "架空帳票B", "架空帳票B")
    definitions = access_migration._forms_with_mappings((form_alpha, form_beta))

    root = tk.Tk()
    root.withdraw()
    try:
        dialog = access_migration._build_form_selector_dialog(root, definitions)
        dialog["start_button"].invoke()
        assert dialog["get_result"]() is None

        dialog["checkbuttons"]["fictional_alpha"].invoke()
        dialog["close_button"].invoke()
        assert dialog["get_result"]() is None
    finally:
        root.destroy()


def test_main_aborts_without_changes_when_no_forms_selected(monkeypatch, tmp_path):
    mdb_path = tmp_path / "sample.mdb"
    mdb_path.write_bytes(b"placeholder")
    log_path = tmp_path / "esona.log"
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"２Fフロア": ["２Fフロア"]}')

    existing_id = store.create_floor_day(
        "daily_log",
        "２Fフロア",
        dt.date(2026, 11, 12),
        {"floor": "２Fフロア", "log_date": "2026-11-12", "manager_care": "既存の記録"},
        {"basic": {}, "diseases": []},
        {},
    )
    assert existing_id is not None

    try:
        monkeypatch.setattr(access_migration, "_choose_forms", lambda: None)
        monkeypatch.setattr(
            access_migration,
            "_prepare_access_runtime",
            lambda *_args: (_ for _ in ()).throw(AssertionError("runtime should not be prepared")),
        )
        monkeypatch.setattr(
            access_reader,
            "read_tables",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("Access should not be read")),
        )
        monkeypatch.setattr(
            store,
            "import_access_rows",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("DB should not be written")),
        )

        code = access_migration.main(["--path", str(mdb_path)], log_path=log_path)

        assert code == 0
        preserved = store.get(existing_id)
        assert preserved is not None
        assert preserved["field_values"]["manager_care"] == "既存の記録"
        assert log_path.is_file()
        assert log_path.read_text(encoding="utf-8").strip()
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary_revision WHERE summary_id = %s", (existing_id,))
            cur.execute("DELETE FROM summary WHERE id = %s", (existing_id,))


def _sample_visit_and_daily_log_rows(monkeypatch):
    monkeypatch.setenv("DAILY_LOG_FLOORS", '{"２Fフロア": ["２Fフロア"]}')
    floor = "２Fフロア"
    visit_row = {
        "ID": "SELECTIVE-VISIT-01",
        "last_update": dt.datetime(2026, 11, 24, 16, 30),
        "利用者ID": 421,
        "定期か緊急": "緊急",
        "病院名": "見本病院",
        "科": "内科",
        "受診日": dt.datetime(2026, 12, 3),
        "予定月": None,
        "受診内容": "検査",
        "診療情報提供書": True,
        "予約時間": dt.datetime(2026, 12, 3, 10, 30),
        "出発時間": dt.datetime(2026, 12, 3, 9, 45),
        "送迎方法": "家族送迎",
        "車椅子": "車椅子",
        "公用車手配": False,
        "家族待合せ場所": "病院",
        "備考": None,
        "入力者名": "架空職員",
        "create_date": dt.datetime(2026, 10, 9, 8, 15),
    }
    daily_log_row = {
        "レポートID": 501,
        "フロア": floor,
        "日付": dt.datetime(2026, 11, 10),
        "責任者_介護": "架空介護",
        "責任者_看護": "架空看護",
    }
    for source in FORM_DEFINITIONS["daily_log"].access_migration.columns:
        daily_log_row.setdefault(source.column, None)
    return visit_row, daily_log_row, floor


def test_main_runs_form_selection_on_dev_path_logs_selected_form_and_preserves_unselected_records(
    monkeypatch, tmp_path,
):
    mdb_path = tmp_path / "sample.mdb"
    mdb_path.write_bytes(b"placeholder")
    log_path = tmp_path / "esona.log"
    visit_row, daily_log_row, floor = _sample_visit_and_daily_log_rows(monkeypatch)

    existing_id = store.create_floor_day(
        "daily_log",
        floor,
        dt.date(2026, 11, 10),
        {"floor": floor, "log_date": "2026-11-10", "manager_care": "既存の記録"},
        {"basic": {}, "diseases": []},
        {},
    )
    assert existing_id is not None

    try:
        read_tables_calls = []
        rows_by_table = {"受診予定": [visit_row], "日次レポート": [daily_log_row]}

        def fake_read_tables(_path, specs, **_kwargs):
            read_tables_calls.append([spec["table"] for spec in specs])
            return [rows_by_table[spec["table"]] for spec in specs]

        monkeypatch.setattr(access_reader, "read_tables", fake_read_tables)
        monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
        monkeypatch.setattr(
            importer,
            "fetch_visit_residents",
            lambda _ptids: {
                9001: SimpleNamespace(
                    basic={"ptid": 9001, "name": "架空利用者"},
                    diseases=[],
                    items={},
                )
            },
        )
        monkeypatch.setattr(access_migration, "_prepare_access_runtime", lambda *_args: None)
        choose_calls = []
        monkeypatch.setattr(
            access_migration,
            "_choose_forms",
            lambda: (choose_calls.append(True) or (FORM_DEFINITIONS["visit"],)),
        )

        code = access_migration.main(["--path", str(mdb_path)], log_path=log_path)

        assert code == 0
        assert choose_calls == [True]
        assert read_tables_calls == [["受診予定"]]

        preserved = store.get(existing_id)
        assert preserved is not None
        assert preserved["field_values"]["manager_care"] == "既存の記録"
        with db.app_cursor() as cur:
            cur.execute("SELECT form_type, access_source_id FROM summary ORDER BY id")
            rows = [(row["form_type"], row["access_source_id"]) for row in cur.fetchall()]
        assert ("daily_log", None) in rows
        assert ("visit", "legacy:受診予定:SELECTIVE-VISIT-01") in rows

        content = log_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        assert any("受診予定" in line and "1件" in line for line in lines)
        assert any(line.startswith("受診予定:") and "1件" in line for line in lines)
        assert "日次レポート" not in content
    finally:
        with db.app_cursor() as cur:
            cur.execute(
                "DELETE FROM summary_revision WHERE summary_id IN ("
                "SELECT id FROM summary WHERE id = %s OR access_source_id = %s)",
                (existing_id, "legacy:受診予定:SELECTIVE-VISIT-01"),
            )
            cur.execute(
                "DELETE FROM summary WHERE id = %s OR access_source_id = %s",
                (existing_id, "legacy:受診予定:SELECTIVE-VISIT-01"),
            )


def test_staged_and_reordered_migration_produces_identical_records(monkeypatch):
    visit_row, daily_log_row, _floor = _sample_visit_and_daily_log_rows(monkeypatch)
    rows_by_table = {"受診予定": [visit_row], "日次レポート": [daily_log_row]}

    monkeypatch.setattr(
        access_reader,
        "read_tables",
        lambda _path, specs, **_kwargs: [rows_by_table[spec["table"]] for spec in specs],
    )
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
    monkeypatch.setattr(
        importer,
        "fetch_visit_residents",
        lambda _ptids: {
            9001: SimpleNamespace(
                basic={"ptid": 9001, "name": "架空利用者"},
                diseases=[],
                items={},
            )
        },
    )

    visit_form = FORM_DEFINITIONS["visit"]
    daily_log_form = FORM_DEFINITIONS["daily_log"]

    def snapshot_summary_rows():
        with db.app_cursor() as cur:
            cur.execute(
                """
                SELECT form_type, ptid, subject_floor, subject_date, access_source_id, field_values
                FROM summary
                ORDER BY form_type, access_source_id
                """
            )
            return [
                (
                    row["form_type"],
                    row["ptid"],
                    row["subject_floor"],
                    row["subject_date"],
                    row["access_source_id"],
                    row["field_values"],
                )
                for row in cur.fetchall()
            ]

    def reset_summary():
        with db.app_cursor() as cur:
            cur.execute("TRUNCATE summary RESTART IDENTITY CASCADE")

    try:
        reset_summary()
        assert access_migration.run(Path("fictional.mdb"), forms=(visit_form, daily_log_form)) == 0
        all_at_once = snapshot_summary_rows()

        reset_summary()
        assert access_migration.run(Path("fictional.mdb"), forms=(visit_form,)) == 0
        assert access_migration.run(Path("fictional.mdb"), forms=(daily_log_form,)) == 0
        visit_then_daily = snapshot_summary_rows()

        reset_summary()
        assert access_migration.run(Path("fictional.mdb"), forms=(daily_log_form,)) == 0
        assert access_migration.run(Path("fictional.mdb"), forms=(visit_form,)) == 0
        daily_then_visit = snapshot_summary_rows()

        assert len(all_at_once) == 2
        assert visit_then_daily == all_at_once
        assert daily_then_visit == all_at_once
    finally:
        reset_summary()


@pytest.mark.parametrize("floor_setting", [None, "not json"])
def test_missing_floor_setting_skips_daily_log_with_guidance_and_keeps_other_forms(
    monkeypatch, tmp_path, floor_setting,
):
    from app import batch_log, config

    visit_row, daily_log_row, floor = _sample_visit_and_daily_log_rows(monkeypatch)
    if floor_setting is None:
        monkeypatch.delenv("DAILY_LOG_FLOORS")
    else:
        monkeypatch.setenv("DAILY_LOG_FLOORS", floor_setting)
    rows_by_table = {"受診予定": [visit_row], "日次レポート": [daily_log_row]}
    monkeypatch.setattr(
        access_reader,
        "read_tables",
        lambda _path, specs, **_kwargs: [rows_by_table[spec["table"]] for spec in specs],
    )
    monkeypatch.setattr(importer, "fetch_access_patient_matches", lambda _numbers: {421: [9001]})
    monkeypatch.setattr(
        importer,
        "fetch_visit_residents",
        lambda _ptids: {9001: SimpleNamespace(basic={"ptid": 9001, "name": "架空利用者"}, diseases=[], items={})},
    )
    visit_form = FORM_DEFINITIONS["visit"]
    daily_log_form = FORM_DEFINITIONS["daily_log"]
    log_path = tmp_path / "esona.log"
    try:
        with batch_log.BatchLogger("test", log_path, app_root=tmp_path) as log:
            code = access_migration.run(Path("fictional.mdb"), log, forms=(visit_form, daily_log_form))
        content = log_path.read_text(encoding="utf-8")

        assert code == 0
        with db.app_cursor() as cur:
            cur.execute("SELECT form_type FROM summary WHERE access_source_id = %s", ("legacy:受診予定:SELECTIVE-VISIT-01",))
            assert [row["form_type"] for row in cur.fetchall()] == ["visit"]
            cur.execute("SELECT count(*) AS n FROM summary WHERE form_type = %s", ("daily_log",))
            assert cur.fetchone()["n"] == 0
        assert "DAILY_LOG_FLOORS" in content
        assert str(config.ROOT / ".env") in content
        assert floor in content
        assert "設定に無いフロア" not in content
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary_revision WHERE summary_id IN (SELECT id FROM summary WHERE access_source_id = %s)",
                        ("legacy:受診予定:SELECTIVE-VISIT-01",))
            cur.execute("DELETE FROM summary WHERE access_source_id = %s", ("legacy:受診予定:SELECTIVE-VISIT-01",))


def test_daily_log_moves_on_rerun_after_floor_setting_is_added(monkeypatch):
    _visit_row, daily_log_row, floor = _sample_visit_and_daily_log_rows(monkeypatch)
    monkeypatch.delenv("DAILY_LOG_FLOORS")
    rows_by_table = {"日次レポート": [daily_log_row]}
    monkeypatch.setattr(
        access_reader,
        "read_tables",
        lambda _path, specs, **_kwargs: [rows_by_table[spec["table"]] for spec in specs],
    )
    daily_log_form = FORM_DEFINITIONS["daily_log"]
    try:
        assert access_migration.run(Path("fictional.mdb"), forms=(daily_log_form,)) == 0
        with db.app_cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM summary WHERE form_type = %s", ("daily_log",))
            assert cur.fetchone()["n"] == 0

        monkeypatch.setenv("DAILY_LOG_FLOORS", '{"%s": ["%s"]}' % (floor, floor))
        assert access_migration.run(Path("fictional.mdb"), forms=(daily_log_form,)) == 0
        with db.app_cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM summary WHERE form_type = %s", ("daily_log",))
            assert cur.fetchone()["n"] == 1
    finally:
        with db.app_cursor() as cur:
            cur.execute("DELETE FROM summary_revision WHERE summary_id IN (SELECT id FROM summary WHERE form_type = %s)", ("daily_log",))
            cur.execute("DELETE FROM summary WHERE form_type = %s", ("daily_log",))
