"""DB接続の使い回し。"""
from __future__ import annotations

import psycopg2
import pytest

from app import config, db


def _backend_pid(cursor_context) -> int:
    with cursor_context() as cur:
        cur.execute("SELECT pg_backend_pid() AS pid")
        return cur.fetchone()["pid"]


CURSORS = pytest.mark.parametrize(
    ("cursor_context", "settings"),
    [(db.imedic_cursor, config.imedic_db), (db.app_cursor, config.app_db)],
    ids=["imedic", "app"],
)


@CURSORS
def test_consecutive_uses_share_one_connection(cursor_context, settings):
    assert _backend_pid(cursor_context) == _backend_pid(cursor_context)


@CURSORS
def test_connection_cut_by_the_server_is_replaced_before_use(cursor_context, settings):
    pid = _backend_pid(cursor_context)
    s = settings()
    admin = psycopg2.connect(host=s.host, port=s.port, user=s.user, password=s.password, dbname=s.name)
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(%s)", (pid,))
            assert cur.fetchone()[0]
    finally:
        admin.close()
    assert _backend_pid(cursor_context) != pid


def test_reused_imedic_connection_still_refuses_writes():
    _backend_pid(db.imedic_cursor)
    with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction), db.imedic_cursor() as cur:
        cur.execute("CREATE TABLE must_not_exist (id integer)")


def test_failed_use_is_rolled_back_and_does_not_leak_into_the_next_use():
    with db.app_cursor() as cur:
        cur.execute("CREATE TABLE connection_reuse (v integer)")
    try:
        with pytest.raises(RuntimeError), db.app_cursor() as cur:
            cur.execute("INSERT INTO connection_reuse VALUES (1)")
            raise RuntimeError
        with db.app_cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM connection_reuse")
            assert cur.fetchone()["n"] == 0
    finally:
        with db.app_cursor() as cur:
            cur.execute("DROP TABLE connection_reuse")
