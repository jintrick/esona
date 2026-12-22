"""app/backup.py。取得と復元は、開発用 PostgreSQL の使い捨ての DB で確かめる。"""
import datetime as dt
import uuid
from dataclasses import replace
from pathlib import Path

import psycopg2
import pytest

from app import backup, config

TODAY = dt.date(2026, 6, 15)


def test_keeps_recent_days_and_the_last_backup_of_each_recent_month():
    dates = {TODAY - dt.timedelta(days=n) for n in range(500)}
    kept = dates - backup.dates_to_delete(dates, TODAY)
    assert {TODAY - dt.timedelta(days=n) for n in range(30)} <= kept
    assert dt.date(2026, 2, 28) in kept and dt.date(2026, 2, 27) not in kept
    assert dt.date(2025, 7, 31) in kept and dt.date(2025, 6, 30) not in kept


def test_warning(tmp_path):
    assert "設定されていません" in backup.warning(tmp_path, TODAY)
    backup.set_destination(tmp_path, tmp_path)
    assert backup.warning(tmp_path, TODAY) == ""
    status = tmp_path / backup.STATUS_FILE
    status.write_text('{"last_success": "2026-06-14"}', encoding="utf-8")
    assert backup.warning(tmp_path, TODAY) == ""
    assert "取れていません" in backup.warning(tmp_path, TODAY + dt.timedelta(days=1))


def test_failure_is_shown_until_a_backup_succeeds(tmp_path, monkeypatch):
    backup.set_destination(tmp_path, tmp_path / "unplugged")
    settings = config.DbSettings("127.0.0.1", 5432, "u", "p", "x")
    backup.run_if_due(tmp_path, settings, TODAY, lambda _line: None)
    assert "保存先が開けません" in backup.warning(tmp_path, TODAY)


@pytest.fixture
def database(monkeypatch):
    bin_dir = Path("C:/PostgreSQL/13/bin")
    if bin_dir.is_dir():
        monkeypatch.setenv("ESONA_PG_BIN", str(bin_dir))
    base = config.app_db()
    settings = replace(base, name=f"esona_app_test_backup_{uuid.uuid4().hex[:8]}")

    def connect(name):
        conn = psycopg2.connect(host=base.host, port=base.port, user=base.user, password=base.password, dbname=name)
        conn.autocommit = True
        return conn

    admin = connect("postgres")
    with admin.cursor() as cur:
        cur.execute(f'CREATE DATABASE "{settings.name}"')
    try:
        yield settings, connect
    finally:
        with admin.cursor() as cur:
            cur.execute("SELECT datname FROM pg_database WHERE starts_with(datname, %s)", (settings.name,))
            for (name,) in cur.fetchall():
                cur.execute(f'DROP DATABASE "{name}"')
        admin.close()


def _execute(connect, name, statement):
    conn = connect(name)
    try:
        with conn.cursor() as cur:
            cur.execute(statement)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


@pytest.mark.slow
def test_restore_brings_back_the_backed_up_rows_and_keeps_the_replaced_database(database, tmp_path):
    settings, connect = database
    _execute(connect, settings.name, "CREATE TABLE memo (v text); INSERT INTO memo VALUES ('before')")
    folder = tmp_path / "nas"
    folder.mkdir()
    backup.set_destination(tmp_path, folder)
    dump = backup.take(tmp_path, settings, TODAY)
    _execute(connect, settings.name, "UPDATE memo SET v = 'after'")

    previous = backup.restore(dump, settings, dt.datetime(2026, 6, 15, 9, 0))

    assert _execute(connect, settings.name, "SELECT v FROM memo") == [("before",)]
    assert _execute(connect, previous, "SELECT v FROM memo") == [("after",)]


@pytest.mark.slow
def test_a_broken_backup_file_leaves_the_database_as_it_was(database, tmp_path):
    settings, connect = database
    _execute(connect, settings.name, "CREATE TABLE memo (v text); INSERT INTO memo VALUES ('kept')")
    broken = tmp_path / "broken.dump"
    broken.write_bytes(b"not a dump")
    with pytest.raises(backup.BackupError):
        backup.restore(broken, settings, dt.datetime(2026, 6, 15, 9, 0))
    assert _execute(connect, settings.name, "SELECT v FROM memo") == [("kept",)]


@pytest.mark.slow
def test_takes_one_backup_a_day(database, tmp_path):
    settings, _connect = database
    folder = tmp_path / "nas"
    folder.mkdir()
    backup.set_destination(tmp_path, folder)
    lines = []
    backup.run_if_due(tmp_path, settings, TODAY, lines.append)
    backup.run_if_due(tmp_path, settings, TODAY, lines.append)
    assert len(lines) == 1 and list(backup.backups(folder, settings.name)) == [TODAY]
