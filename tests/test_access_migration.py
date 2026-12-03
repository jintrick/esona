"""Shared Access migration behavior and local runtime resolution."""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import access_admission_import, access_migration, access_reader, db, importer, store
from app.doctype import FORM_DEFINITIONS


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
    }
    for column in FORM_DEFINITIONS["admission"].fields:
        admission.setdefault(column.key, None)
    ride = {
        "ID": 901,
        "入所ID": 702,
        "last_update": dt.datetime(2026, 11, 24, 16, 35),
        "出発日時_迎": None,
        "出発日時_送": None,
        "車椅子_迎": None,
        "車椅子_送": None,
        "行き先_迎": None,
        "行き先_送": None,
        "同乗者_迎": None,
        "同乗者_送": None,
        "備考_迎": None,
        "備考_送": None,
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
    definitions = dict(FORM_DEFINITIONS)
    definitions["admission"] = replace(
        definitions["admission"], fetch_external_import=lambda *_args: imported,
    )
    monkeypatch.setattr(access_migration, "FORM_DEFINITIONS", definitions)

    assert FORM_DEFINITIONS["kango"].access_migration is None
    assert access_migration.run(Path("fictional.mdb")) == 0

    assert read_calls == [["受診予定", "入所", "送迎"]]
    assert [(form_type, len(rows)) for form_type, rows, _ in writes] == [
        ("visit", 1), ("admission", 1),
    ]
    assert writes[0][1][0]["source_id"] == "legacy:受診予定:FICTIONAL-VISIT-01"
    assert writes[1][1][0]["source_id"] == "legacy:入所:702"
    output = capsys.readouterr().out
    assert "受診予定: 対象 1件 / 移した 1件 / 移行済みで飛ばした 0件 / 移さない 0件" in output
    assert "入所: 対象 1件 / 移した 1件 / 移行済みで飛ばした 0件 / 移さない 0件" in output

    writes.clear()

    def fail_admission_save(rows, form_type, **kwargs):
        if form_type == "admission":
            raise RuntimeError("simulated admission write failure")
        writes.append((form_type, rows, kwargs))
        return len(rows)

    monkeypatch.setattr(store, "import_access_rows", fail_admission_save)
    with pytest.raises(RuntimeError, match="入所を独自データ用DBへ保存できませんでした"):
        access_migration.run(Path("fictional.mdb"))

    failure_output = capsys.readouterr().out
    assert [(form_type, len(rows)) for form_type, rows, _ in writes] == [("visit", 1)]
    assert "今回の失敗前に保存済みの帳票: 受診予定 1件" in failure_output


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
    assert "受診予定: 対象 1件 / 移した 0件 / 移行済みで飛ばした 1件 / 移さない 0件" in capsys.readouterr().out


def test_all_forms_are_prepared_before_the_first_form_is_written(monkeypatch):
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

    with pytest.raises(RuntimeError, match="保存は開始していません"):
        access_migration.run(Path("fictional.mdb"))

    assert writes == []


def test_access_runtime_uses_bundle_wheels_next_to_the_shared_worktree(monkeypatch, tmp_path):
    repository_root = tmp_path / "esona"
    common_dir = repository_root / ".git"
    app_root = repository_root / ".gh-maestro" / "worktrees" / "issue-27"
    wheels = tmp_path / "esona_bundle" / "wheels"
    wheels.mkdir(parents=True)
    (wheels / "python-3.12.10-embed-win32.zip").touch()
    (wheels / "pyodbc-5.5.0-cp312-cp312-win32.whl").touch()
    monkeypatch.delenv("ESONA_WHEELS_DIR", raising=False)
    monkeypatch.setattr(access_reader, "HERE", app_root)
    monkeypatch.setattr("trial_setup.access_runtime_ready", lambda _runtime: False)
    monkeypatch.setattr(
        access_migration.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout=str(common_dir), stderr="",
        ),
    )
    runtime_calls = []
    monkeypatch.setattr(
        "trial_setup.prepare_access_runtime",
        lambda runtime_root, wheels_dir: runtime_calls.append((runtime_root, wheels_dir)),
    )

    assert access_migration._wheels_directory(app_root) == wheels
    access_migration._prepare_access_runtime()
    assert runtime_calls == [(app_root / "runtime" / "access32", wheels)]


def test_ready_access_runtime_skips_wheels_discovery(monkeypatch):
    app_root = Path("worktree")
    monkeypatch.setattr(access_reader, "HERE", app_root)
    monkeypatch.setattr("trial_setup.access_runtime_ready", lambda _runtime: True)
    monkeypatch.setattr(
        access_migration, "_wheels_directory",
        lambda _root: (_ for _ in ()).throw(AssertionError("wheels should not be searched")),
    )
    monkeypatch.setattr(
        "trial_setup.prepare_access_runtime",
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
        access_migration.subprocess,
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
