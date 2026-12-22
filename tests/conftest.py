"""pytest 共通設定。テストではアプリ用 DB を実行ごとに一意な名前で作成し、終了時に削除する。"""
from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import psycopg2
import psycopg2.sql
import pytest

from app import config, db

TEST_APP_DB_PREFIX = "esona_app_test"
TEST_APP_DB_NAME = f"{TEST_APP_DB_PREFIX}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
# .env を読み込む app.config の import 後にテスト用 DB 名で上書きする。
os.environ["APP_DB_NAME"] = TEST_APP_DB_NAME


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "slow: 外部プロセスの起動や DB の作り直しで本質的に遅いテスト。ふだんの全件から外す。",
    )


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
