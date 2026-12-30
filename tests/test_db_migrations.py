from __future__ import annotations

import datetime as dt
import logging
import re
import uuid

import psycopg2
import psycopg2.extras
import psycopg2.sql
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import config, db, doctype, importer
from app.db.migrations import LEGACY_BLOOD_PRESSURE_RAW_KEY, initialize_schema
from app.main import app


def _connect(settings, *, search_path: str | None = None):
    options = f"-c search_path={search_path}" if search_path else None
    return psycopg2.connect(
        host=settings.host,
        port=settings.port,
        user=settings.user,
        password=settings.password,
        dbname=settings.name,
        options=options,
    )


def _legacy_tables(cur):
    cur.execute("""
        CREATE TABLE summary (
            id bigserial PRIMARY KEY,
            form_type text NOT NULL CONSTRAINT summary_form_type_check CHECK (form_type IN ('kango', 'kaigo')),
            ptid bigint NOT NULL,
            written_on date,
            writer text NOT NULL DEFAULT '',
            field_values jsonb NOT NULL,
            imedic_snapshot jsonb NOT NULL,
            origin text NOT NULL DEFAULT 'app',
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz
        )
    """)
    cur.execute("""
        CREATE TABLE summary_revision (
            id bigserial PRIMARY KEY,
            summary_id bigint NOT NULL REFERENCES summary(id),
            written_on date,
            writer text NOT NULL DEFAULT '',
            field_values jsonb NOT NULL,
            imedic_snapshot jsonb NOT NULL,
            valid_from timestamptz NOT NULL,
            replaced_at timestamptz NOT NULL DEFAULT now()
        )
    """)


def test_discharge_copy_migration_preserves_history_and_reports_unrecoverable_values(monkeypatch, tmp_path):
    settings = config.app_db()
    schema_name = f"copy157_{uuid.uuid4().hex}"
    admin = _connect(settings)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute(psycopg2.sql.SQL("CREATE SCHEMA {}").format(psycopg2.sql.Identifier(schema_name)))
        monkeypatch.setenv("ESONA_LOG_DIR", str(tmp_path))
        monkeypatch.setattr(db, "_APP_OPTIONS", f"-c search_path={schema_name}")
        db.init_app_db()
        log_path = tmp_path / "esona.log"
        assert not log_path.exists()
        old = {
            "kango_fukuyaku": "粉砕、その他", "kango_vac_corona_date": "2026/3/4",
            "kango_gezai_pico": "なし", "kango_gezai_pico_drops": "1.5 滴",
            "kango_vac_haien_date": "個人情報を含む不正日付",
            "kango_gezai_senno_tabs": "2 不正単位", "future": "残す",
        }
        invalid_choice = "粉砕、選択肢にない値"
        with db.app_cursor() as cur:
            cur.execute("INSERT INTO summary (id, form_type, ptid, field_values) VALUES (%s, %s, %s, %s) RETURNING id",
                        (910011, "discharge_guidance", 9001, psycopg2.extras.Json(old)))
            row_id = cur.fetchone()["id"]
            cur.execute("INSERT INTO summary_revision (summary_id, field_values, imedic_snapshot, valid_from) "
                        "VALUES (%s, %s, '{}'::jsonb, now())", (row_id, psycopg2.extras.Json(old)))
            cur.execute("INSERT INTO summary (id, form_type, ptid, field_values) VALUES (%s, %s, %s, %s) RETURNING id",
                        (910012, "discharge_guidance", 9002, psycopg2.extras.Json({"kango_fukuyaku": invalid_choice})))
            invalid_id = cur.fetchone()["id"]
        from app import batch_log

        with monkeypatch.context() as patch:
            patch.setattr(batch_log, "default_log_path", lambda: tmp_path)
            with pytest.raises(OSError):
                db.init_app_db()
        with db.app_cursor() as cur:
            cur.execute("SELECT field_values FROM summary WHERE id = %s", (row_id,))
            assert cur.fetchone()["field_values"] == old
        before = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        db.init_app_db()
        with db.app_cursor() as cur:
            cur.execute("SELECT field_values FROM summary WHERE id = %s", (row_id,))
            migrated = cur.fetchone()["field_values"]
            cur.execute("SELECT field_values FROM summary_revision WHERE summary_id = %s", (row_id,))
            assert cur.fetchone()["field_values"] == old
            cur.execute("SELECT field_values FROM summary WHERE id = %s", (invalid_id,))
            assert cur.fetchone()["field_values"]["kango_fukuyaku"] == invalid_choice
        assert migrated["kango_fukuyaku"] == ["粉砕", "その他"]
        assert migrated["kango_vac_corona_date"] == "2026-03-04"
        assert migrated["kango_gezai_pico"] is False
        assert migrated["kango_gezai_pico_drops"] == 1.5
        assert migrated["kango_vac_haien_date"] == old["kango_vac_haien_date"]
        assert migrated["kango_gezai_senno_tabs"] == old["kango_gezai_senno_tabs"]
        assert migrated["future"] == old["future"]
        log = log_path.read_text(encoding="utf-8")[len(before):]
        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", log)
        log_lines = log.splitlines()
        for expected_id, expected_key in (
            (row_id, "kango_vac_haien_date"),
            (row_id, "kango_gezai_senno_tabs"),
            (invalid_id, "kango_fukuyaku"),
        ):
            assert any(str(expected_id) in line and expected_key in line for line in log_lines)
        assert old["kango_vac_haien_date"] not in log and invalid_choice not in log
        numbers = re.findall(r"(?<![\da-zA-Z])\d+(?![\da-zA-Z])", log)
        assert set(map(str, (1, 4, 2, 3))) <= set(numbers)
        before = log_path.read_text(encoding="utf-8")
        db.init_app_db()
        log = log_path.read_text(encoding="utf-8")[len(before):]
        numbers = re.findall(r"(?<![\da-zA-Z])\d+(?![\da-zA-Z])", log)
        assert set(map(str, (0, 2, 3))) <= set(numbers)
        with db.app_cursor() as cur:
            cur.execute("SELECT field_values FROM summary WHERE id = %s", (row_id,))
            assert cur.fetchone()["field_values"] == migrated
    finally:
        with admin.cursor() as cur:
            cur.execute(psycopg2.sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(psycopg2.sql.Identifier(schema_name)))
        admin.close()
def test_startup_migrates_legacy_summaries_repeatably_and_keeps_them_usable(monkeypatch, caplog, capsys):
    settings = config.app_db()
    schema_name = f"issue50_{uuid.uuid4().hex}"
    admin = _connect(settings)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute(psycopg2.sql.SQL("CREATE SCHEMA {}").format(psycopg2.sql.Identifier(schema_name)))

        connection = _connect(settings, search_path=schema_name)
        with connection:
            with connection.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                _legacy_tables(cur)
                cur.execute("""
                    CREATE TABLE nursing_care_assignment (
                        weekday smallint NOT NULL, ptid bigint NOT NULL, procedure_id smallint NOT NULL,
                        saved_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (weekday, ptid, procedure_id)
                    )
                """)
                cur.execute("INSERT INTO nursing_care_assignment (weekday, ptid, procedure_id) VALUES (1, 9001, 5)")
                old_snapshot = {
                    "basic": {
                        "ptid": 9001,
                        "pt_name": "見本 花子",
                        "pt_kana": "",
                        "pt_birthday": "1941-04-12",
                        "age": 85,
                        "sex": "女性",
                        "address": "",
                        "kaigodo_name": "要介護4",
                        "keyperson_name": "",
                        "keyperson_relationship": "長女",
                        "keyperson_tel1": "090-0000-0000",
                        "keyperson_tel2": "",
                        "future_basic_field": {"flag": True},
                    },
                    "diseases": [{
                        "kind": "current",
                        "seq": 1,
                        "is_main": True,
                        "disease_name": "高血圧症",
                        "onset_date": "1900-01-01",
                        "onset_text": "",
                        "future_disease_field": "保持する",
                    }],
                    "fetched_at": "2026-11-20T09:00:00",
                    "future_snapshot_field": ["保持する"],
                }
                cur.execute(
                    "INSERT INTO summary (id, form_type, ptid, writer, field_values, imedic_snapshot) "
                    "VALUES (1, 'kango', 9001, '', %s, %s)",
                    (psycopg2.extras.Json({"writer": "", "vital_bp": "120/80", "keika": "", "whitespace": " "}),
                     psycopg2.extras.Json(old_snapshot)),
                )
                cur.execute(
                    "INSERT INTO summary (id, form_type, ptid, writer, field_values, imedic_snapshot) "
                    "VALUES (2, 'kango', 9002, '', %s, %s)",
                    (psycopg2.extras.Json({"vital_bp": "120/x"}), psycopg2.extras.Json({"basic": {}})),
                )
                cur.execute(
                    "INSERT INTO summary_revision "
                    "(id, summary_id, writer, field_values, imedic_snapshot, valid_from) "
                    "VALUES (1, 1, '', %s, %s, %s)",
                    (psycopg2.extras.Json({"vital_bp": "118/78", "other": ""}),
                     psycopg2.extras.Json(old_snapshot), dt.datetime(2026, 11, 19)),
                )
                cur.execute(
                    "INSERT INTO summary_revision "
                    "(id, summary_id, writer, field_values, imedic_snapshot, valid_from) "
                    "VALUES (2, 2, '', %s, %s, %s)",
                    (psycopg2.extras.Json({"vital_bp": "120／80"}),
                     psycopg2.extras.Json({"basic": {}}), dt.datetime(2026, 11, 20)),
                )
                cur.execute("SELECT setval(pg_get_serial_sequence('summary', 'id'), (SELECT max(id) FROM summary))")
                cur.execute("SELECT setval(pg_get_serial_sequence('summary_revision', 'id'), (SELECT max(id) FROM summary_revision))")

                schema_sql = (config.ROOT / "app" / "db" / "schema.sql").read_text(encoding="utf-8")
                initialize_schema(cur, schema_sql)
                cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'summary' AND column_name = 'access_source_id'",
                    (schema_name,),
                )
                assert cur.fetchone()["column_name"] == "access_source_id"
                cur.execute(
                    "SELECT indexdef FROM pg_indexes WHERE schemaname = %s AND indexname = 'summary_access_source_idx'",
                    (schema_name,),
                )
                assert "UNIQUE INDEX" in cur.fetchone()["indexdef"]
                cur.execute("SELECT writer, field_values, field_provenance, imedic_snapshot FROM summary WHERE id = 1")
                migrated = dict(cur.fetchone())
                cur.execute("SELECT writer, field_values FROM summary WHERE id = 2")
                malformed = dict(cur.fetchone())
                cur.execute("SELECT writer, field_values, field_provenance, imedic_snapshot FROM summary_revision WHERE id = 1")
                revision = dict(cur.fetchone())
                cur.execute("SELECT field_values FROM summary_revision WHERE id = 2")
                malformed_revision = dict(cur.fetchone())

                cur.execute(
                    "SELECT table_name, is_nullable, column_default FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name IN ('summary', 'summary_revision') "
                    "AND column_name = 'writer'",
                    (schema_name,),
                )
                writer_columns = {row["table_name"]: row for row in cur.fetchall()}
                assert set(writer_columns) == {"summary", "summary_revision"}
                assert all(row["is_nullable"] == "YES" and row["column_default"] is None
                           for row in writer_columns.values())

                assert migrated["writer"] is None
                assert migrated["field_provenance"] == {}
                assert migrated["field_values"] == {
                    "writer": None,
                    "vital_bp_systolic": 120,
                    "vital_bp_diastolic": 80,
                    "keika": None,
                    "whitespace": " ",
                }
                assert migrated["imedic_snapshot"]["basic"]["name"] == "見本 花子"
                assert migrated["imedic_snapshot"]["basic"]["sex"] == "女"
                assert "pt_birthday" not in migrated["imedic_snapshot"]["basic"]
                disease = migrated["imedic_snapshot"]["diseases"][0]
                assert disease["onset_date"] is None and disease["onset_unknown"] is True
                assert disease["name"] == "高血圧症" and "disease_name" not in disease
                assert migrated["imedic_snapshot"]["basic"]["future_basic_field"] == {"flag": True}
                assert disease["future_disease_field"] == "保持する"
                assert migrated["imedic_snapshot"]["future_snapshot_field"] == ["保持する"]
                assert malformed["writer"] is None
                assert malformed["field_values"] == {
                    "vital_bp_systolic": None,
                    "vital_bp_diastolic": None,
                    LEGACY_BLOOD_PRESSURE_RAW_KEY: "120/x",
                }
                assert "120/x" not in caplog.text
                assert any(
                    record.levelno == logging.WARNING and re.search(r"(?<!\d)2(?!\d)", record.getMessage())
                    for record in caplog.records
                )
                captured = capsys.readouterr()
                assert "120/x" not in captured.out and "120/x" not in captured.err
                assert revision["writer"] is None
                assert revision["field_provenance"] == {}
                assert revision["field_values"] == {
                    "vital_bp_systolic": 118,
                    "vital_bp_diastolic": 78,
                    "other": None,
                }
                assert malformed_revision["field_values"] == {
                    "vital_bp_systolic": None,
                    "vital_bp_diastolic": None,
                    LEGACY_BLOOD_PRESSURE_RAW_KEY: "120／80",
                }

                initialize_schema(cur, schema_sql)
                cur.execute("SELECT writer, field_values, field_provenance, imedic_snapshot FROM summary WHERE id = 1")
                assert dict(cur.fetchone()) == migrated
                cur.execute("SELECT writer, field_values, field_provenance, imedic_snapshot FROM summary_revision WHERE id = 1")
                assert dict(cur.fetchone()) == revision
                cur.execute("SELECT field_values FROM summary WHERE id = 2")
                assert cur.fetchone()["field_values"] == malformed["field_values"]
                cur.execute("SELECT field_values FROM summary_revision WHERE id = 2")
                assert cur.fetchone()["field_values"] == malformed_revision["field_values"]

                for index, form_type in enumerate(doctype.FORM_DEFINITIONS):
                    savepoint = f"registered_form_{index}"
                    cur.execute(f"SAVEPOINT {savepoint}")
                    cur.execute(
                        "INSERT INTO summary (id, form_type, ptid, field_values, imedic_snapshot) "
                        "VALUES (%s, %s, %s, '{}'::jsonb, '{}'::jsonb)",
                        (10 + index, form_type, 9010 + index),
                    )
                    cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    cur.execute(f"RELEASE SAVEPOINT {savepoint}")

                cur.execute("SAVEPOINT invalid_form_type")
                with pytest.raises(psycopg2.errors.CheckViolation) as form_type_error:
                    cur.execute(
                        "INSERT INTO summary (id, form_type, ptid, field_values, imedic_snapshot) "
                        "VALUES (3, 'unknown', 9003, '{}'::jsonb, '{}'::jsonb)"
                    )
                assert form_type_error.value.diag.constraint_name == "summary_form_type_check"
                cur.execute("ROLLBACK TO SAVEPOINT invalid_form_type")
                cur.execute("SAVEPOINT invalid_origin")
                with pytest.raises(psycopg2.errors.CheckViolation) as origin_error:
                    cur.execute(
                        "INSERT INTO summary (id, form_type, ptid, field_values, imedic_snapshot, origin) "
                        "VALUES (3, 'kango', 9003, '{}'::jsonb, '{}'::jsonb, 'other')"
                    )
                assert origin_error.value.diag.constraint_name == "summary_origin_check"
                cur.execute("ROLLBACK TO SAVEPOINT invalid_origin")

                with monkeypatch.context() as patch:
                    patch.setitem(doctype.FORM_DEFINITIONS, "future_form", object())
                    initialize_schema(cur, schema_sql)
                    cur.execute(
                        "INSERT INTO summary (id, form_type, ptid, field_values, imedic_snapshot) "
                        "VALUES (4, 'future_form', 9004, '{}'::jsonb, '{}'::jsonb)"
                    )
                    cur.execute("DELETE FROM summary WHERE id = 4")

                initialize_schema(cur, schema_sql)
                cur.execute("SAVEPOINT unregistered_form")
                with pytest.raises(psycopg2.errors.CheckViolation) as unregistered_form_error:
                    cur.execute(
                        "INSERT INTO summary (id, form_type, ptid, field_values, imedic_snapshot) "
                        "VALUES (4, 'future_form', 9004, '{}'::jsonb, '{}'::jsonb)"
                    )
                assert unregistered_form_error.value.diag.constraint_name == "summary_form_type_check"
                cur.execute("ROLLBACK TO SAVEPOINT unregistered_form")
        connection.close()

        monkeypatch.setattr(db, "_APP_OPTIONS", f"-c search_path={schema_name}")
        monkeypatch.setattr(importer, "fetch_resident_directory", lambda: [
            {"ptid": 9001, "name": "見本 花子", "ward_name": "試験フロア", "room": "101", "in_residence": True},
        ])
        monkeypatch.setattr(importer, "current_operator", lambda *_: None)
        monkeypatch.setenv("DAILY_LOG_FLOORS", '{"試験フロア": ["試験フロア"]}')
        with TestClient(app) as client:
            legacy_edit = client.get("/ns_summary/9002/2")
            assert legacy_edit.status_code == 200
            assert "120/x" in legacy_edit.text
            assert 'name="vital_bp_systolic" value=""' in legacy_edit.text
            assert 'name="vital_bp_diastolic" value=""' in legacy_edit.text
            edit = client.get("/ns_summary/9001/1")
            printed = client.get("/ns_summary/9001/1/print")
            assert edit.status_code == 200
            assert 'name="vital_bp_systolic" value="120"' in edit.text
            assert 'name="vital_bp_diastolic" value="80"' in edit.text
            assert "発症日不詳" in edit.text
            assert printed.status_code == 200
            printed_page = BeautifulSoup(printed.text, "html.parser")
            for key, value in (("vital_bp_systolic", "120"), ("vital_bp_diastolic", "80")):
                assert printed_page.select_one(f'[data-print-id="{key}"] [data-print-role="value"]').get_text() == value

            version = re.search(r'name="_save_version" value="(\d+)"', edit.text).group(1)
            saved = client.post(
                "/ns_summary/9001/1",
                data={
                    "_save_version": version,
                    "written_on": "2026-11-24",
                    "vital_bp_systolic": "121",
                    "vital_bp_diastolic": "81",
                },
                follow_redirects=False,
            )
            assert saved.status_code == 303
            schedule_url = "/nursing-care-schedule/"
            scope = {"weekday": 1, "floor": "試験フロア"}
            schedule = client.get(schedule_url, params=scope)
            assert re.search(r'value="9001:5"[^>]*\bchecked\b', schedule.text)
            schedule_version = re.search(r'name="_save_version" value="(\d+)"', schedule.text).group(1)
            payload = {**scope, "resident": 9001, "_save_version": schedule_version}
            response = client.post(schedule_url, data={**payload, "selected": "9001:8"}, follow_redirects=False)
            assert response.status_code == 303

            db.init_app_db()
            assert client.post(schedule_url, data={**payload, "selected": "9001:5"}).status_code == 409
            schedule = client.get(schedule_url, params=scope)
            assert re.search(r'value="9001:8"[^>]*\bchecked\b', schedule.text)
            assert not re.search(r'value="9001:5"[^>]*\bchecked\b', schedule.text)
            stale = client.post("/ns_summary/9001/1", data={
                "_save_version": version, "vital_bp_systolic": "122", "vital_bp_diastolic": "82",
            })
            assert stale.status_code == 409
            assert 'name="vital_bp_systolic" value="121"' in client.get("/ns_summary/9001/1").text

        with _connect(settings, search_path=schema_name) as connection:
            with connection.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT writer, field_values FROM summary WHERE id = 1")
                current = dict(cur.fetchone())
                cur.execute("SELECT writer, field_values FROM summary_revision WHERE summary_id = 1 ORDER BY id")
                revisions = [dict(row) for row in cur.fetchall()]
                assert current["writer"] is None
                assert current["field_values"]["vital_bp_systolic"] == 121
                assert current["field_values"]["vital_bp_diastolic"] == 81
                assert len(revisions) == 2
                assert revisions[-1]["field_values"]["vital_bp_systolic"] == 120
                assert revisions[-1]["field_values"]["vital_bp_diastolic"] == 80
        connection.close()
    finally:
        try:
            with admin.cursor() as cur:
                cur.execute(psycopg2.sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(psycopg2.sql.Identifier(schema_name)))
        finally:
            admin.close()


def test_page_icon_migration_preserves_legacy_png_rows_and_is_idempotent(monkeypatch):
    from app import page_icons

    settings = config.app_db()
    schema_name = f"page_icon_{uuid.uuid4().hex}"
    admin = _connect(settings)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute(psycopg2.sql.SQL("CREATE SCHEMA {}").format(psycopg2.sql.Identifier(schema_name)))

        with _connect(settings, search_path=schema_name) as connection:
            with connection.cursor() as cur:
                cur.execute("""
                    CREATE TABLE page_icon (
                        page_key   text        PRIMARY KEY,
                        icon_192   bytea       NOT NULL,
                        icon_512   bytea       NOT NULL,
                        version    bigint      NOT NULL DEFAULT 0,
                        updated_at timestamptz NOT NULL DEFAULT now()
                    )
                """)
                cur.execute(
                    "INSERT INTO page_icon (page_key, icon_192, icon_512, version) "
                    "VALUES (%s, %s, %s, %s)",
                    ("home", psycopg2.Binary(b"legacy-192"), psycopg2.Binary(b"legacy-512"), 3),
                )

        monkeypatch.setattr(db, "_APP_OPTIONS", f"-c search_path={schema_name}")
        db.init_app_db()
        db.init_app_db()

        assert page_icons.get_icon_binary("home", 192) == b"legacy-192"
        assert page_icons.get_icon_binary("home", 512) == b"legacy-512"
        assert page_icons.get_svg_icon_binary("home") is None
        meta = page_icons.get_icon_metadata("home")
        assert meta is not None
        assert meta["version"] == 3
        assert meta["is_svg"] is False

        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>'
        new_version = page_icons.save_icon("home", svg_bytes, expected_version=3)
        assert new_version == 4
        assert page_icons.get_icon_binary("home", 192) is None
        assert page_icons.get_icon_binary("home", 512) is None
        assert page_icons.get_svg_icon_binary("home") == svg_bytes
    finally:
        with admin.cursor() as cur:
            cur.execute(psycopg2.sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(psycopg2.sql.Identifier(schema_name)))
        admin.close()
