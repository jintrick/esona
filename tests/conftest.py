"""pytest 共通設定。テストではアプリ用 DB を実行ごとに一意な名前で作成し、終了時に削除する。"""
from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from functools import lru_cache

import psycopg2
import psycopg2.sql
import pytest

from app import config, db

TEST_APP_DB_PREFIX = "resona_app_test"
TEST_APP_DB_NAME = f"{TEST_APP_DB_PREFIX}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
# .env を読み込む app.config の import 後にテスト用 DB 名で上書きする。
os.environ["APP_DB_NAME"] = TEST_APP_DB_NAME


def _connect_admin(settings: config.DbSettings):
    conn = psycopg2.connect(
        host=settings.host,
        port=settings.port,
        user=settings.user,
        password=settings.password,
        dbname="postgres",
        connect_timeout=10,
    )
    conn.autocommit = True
    return conn


@pytest.fixture(scope="session", autouse=True)
def prepare_test_app_db() -> Iterator[None]:
    """テスト一式の開始時に1回だけ一意なテスト用 DB を作成して初期化し、終了時に削除する。"""
    settings = config.app_db()
    assert settings.name == TEST_APP_DB_NAME

    admin = _connect_admin(settings)
    try:
        with admin.cursor() as cur:
            cur.execute(
                psycopg2.sql.SQL("CREATE DATABASE {}").format(
                    psycopg2.sql.Identifier(TEST_APP_DB_NAME)
                )
            )
    finally:
        admin.close()

    try:
        db.init_app_db()
        yield
    finally:
        admin = _connect_admin(settings)
        try:
            with admin.cursor() as cur:
                cur.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = %s AND pid <> pg_backend_pid()",
                    (TEST_APP_DB_NAME,),
                )
                cur.execute(
                    psycopg2.sql.SQL("DROP DATABASE IF EXISTS {}").format(
                        psycopg2.sql.Identifier(TEST_APP_DB_NAME)
                    )
                )
        finally:
            admin.close()

@pytest.fixture
def resident_number():
    """Read the display number independently of the application's importer."""
    @lru_cache(maxsize=None)
    def find(ptid):
        with db.imedic_cursor() as cur:
            cur.execute("""
                SELECT min(pt_num) AS pt_num
                FROM tbl_ptcnv
                WHERE ptid = %s AND pt_num ~ '^[0-9]+$'
                HAVING count(DISTINCT pt_num) = 1
                   AND count(DISTINCT ptid) = 1
                   AND (SELECT count(DISTINCT x.ptid) FROM tbl_ptcnv x
                        WHERE x.pt_num = min(tbl_ptcnv.pt_num)) = 1
            """, (ptid,))
            row = cur.fetchone()
        return row["pt_num"] if row else None
    return find


@pytest.fixture
def resident_id_rows(monkeypatch):
    """Supply explicit correspondence rows while leaving other queries untouched."""
    original = db.imedic_query

    def install(pairs):
        def query(name, **params):
            if name == "resident_ids.sql":
                return [{"ptid": ptid, "pt_num": number} for ptid, number in pairs]
            return original(name, **params)
        monkeypatch.setattr(db, "imedic_query", query)

    return install
