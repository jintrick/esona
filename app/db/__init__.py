"""DB接続。i-MEDIC側は読み取り専用、独自データ側は読み書き。"""
from __future__ import annotations

import re
import os
import threading
import time
import uuid
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

import psycopg2
import psycopg2.extensions
import psycopg2.extras
import psycopg2.pool

from app import config
from app.db.connect_error import explain
from app.db.migrations import initialize_schema

_PARAM = re.compile(r"(?<!:):([a-z_][a-z0-9_]*)\b")


class ConnectError(psycopg2.OperationalError):
    """接続できなかった。理由は日本語で読める（PostgreSQL の原文が cp932 でも文字化けさせない）。"""


def _raise_readable(e: BaseException, s: config.DbSettings, what: str) -> None:
    problem = explain(e, what=what, host=s.host, port=s.port, user=s.user, dbname=s.name)
    raise ConnectError(problem.message) from e


def _connect(s: config.DbSettings, *, options: str | None = None, what: str = "独自データ用DB"):
    try:
        return psycopg2.connect(
            host=s.host, port=s.port, user=s.user, password=s.password, dbname=s.name,
            options=options, connect_timeout=10,
        )
    except (psycopg2.OperationalError, UnicodeDecodeError) as e:
        _raise_readable(e, s, what)


_IMEDIC_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=30000"
_imedic_pool: psycopg2.pool.ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()


def _pool() -> psycopg2.pool.ThreadedConnectionPool:
    """i-MEDIC 用の接続を使い回す（画面を開くたびに接続し直さない）。同時接続は最大4本に抑える。"""
    global _imedic_pool
    with _pool_lock:
        if _imedic_pool is None:
            s = config.imedic_db()
            _imedic_pool = psycopg2.pool.ThreadedConnectionPool(
                0, 4, host=s.host, port=s.port, user=s.user, password=s.password, dbname=s.name,
                options=_IMEDIC_OPTIONS, connect_timeout=10,
            )
        return _imedic_pool


@contextmanager
def imedic_cursor() -> Iterator[Any]:
    """i-MEDIC DBのカーソル。接続単位で読み取り専用を強制する。

    同じ with の中で複数のSQLを実行すれば、1本の接続で済む。
    """
    pool = _pool()
    try:
        conn = pool.getconn()
    except (psycopg2.OperationalError, UnicodeDecodeError) as e:
        _raise_readable(e, config.imedic_db(), "i-MEDIC")
    broken = False
    try:
        if conn.closed:
            raise psycopg2.InterfaceError("connection already closed")
        conn.set_session(readonly=True, autocommit=True)
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
    except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
        # 切断された接続は捨てる（DBの再起動後など）。時間切れで打ち切られただけなら接続は使い回せる。
        broken = not isinstance(e, psycopg2.extensions.QueryCanceledError)
        raise
    finally:
        pool.putconn(conn, close=broken or bool(conn.closed))


@contextmanager
def app_cursor(cursor: Any | None = None) -> Iterator[Any]:
    """独自データ用DBのカーソル。正常終了でコミット、例外でロールバック。"""
    if cursor is not None:
        yield cursor
        return
    conn = _connect(config.app_db())
    try:
        with conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
    finally:
        conn.close()


@lru_cache(maxsize=None)
def load_sql(name: str) -> str:
    """sql/ の検証済みSQLを読み、psqlの :name 形式を psycopg2 の %(name)s 形式に直す。"""
    text = (config.SQL_DIR / name).read_text(encoding="utf-8")
    if name == "summary_basic_batch.sql":
        # 1組分の読み方は summary_basic.sql の1か所だけに置き、組ごとの値を差し込む。
        basic = (config.SQL_DIR / "summary_basic.sql").read_text(encoding="utf-8")
        basic = "\n".join(ln for ln in basic.splitlines() if not ln.lstrip().startswith("--"))
        basic = (basic.strip().rstrip(";").replace(":ptid", "k.key_ptid")
                 .replace(":as_of_date", "k.key_as_of_date")
                 .replace(":as_of_strict", "k.key_as_of_strict")
                 .replace(":age_as_of_date", "k.key_age_as_of_date"))
        text = text.replace("__SUMMARY_BASIC__", basic)
    if name in ("calendar_admissions.sql", "admission_record.sql"):
        # 両方の SELECT で同じ入所記録を使う。i-MEDIC 側への定義追加は不要。
        admission_records = (config.SQL_DIR / "admission_records.cte.sql").read_text(encoding="utf-8")
        text = f"{admission_records}\n{text}"
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("--")]
    body = "\n".join(lines).strip().rstrip(";")
    body = re.sub(r"--[^\n]*", "", body)       # 行末コメント（: を含むことがある）
    body = body.replace("%", "%%")
    return _PARAM.sub(r"%(\1)s", body)


def run_sql(cur: Any, sql_file: str, **params: Any) -> list[dict[str, Any]]:
    """開いているカーソルで sql/ のSQLを実行する。"""
    cur.execute(load_sql(sql_file), params)
    return [dict(r) for r in cur.fetchall()]


# i-MEDIC に投げた問い合わせの本数とかかった秒数。移行などのバッチが、負荷を記録に残すのに使う。
imedic_stats = {"queries": 0, "seconds": 0.0}


def imedic_query(sql_file: str, **params: Any) -> list[dict[str, Any]]:
    """i-MEDIC に対してSQLを1本実行する。切断されていたら1回だけつなぎ直す。"""
    started = time.perf_counter()
    try:
        for attempt in (1, 2):
            try:
                with imedic_cursor() as cur:
                    return run_sql(cur, sql_file, **params)
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
                if attempt == 2 or isinstance(e, psycopg2.extensions.QueryCanceledError):
                    raise
        raise AssertionError("unreachable")
    finally:
        imedic_stats["queries"] += 1
        imedic_stats["seconds"] += time.perf_counter() - started


def init_app_db() -> None:
    from app.batch_log import default_log_path

    schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    run_id = uuid.uuid4().hex
    log_path = default_log_path()

    def record_result(stage: str, report: Any) -> None:
        converted_records = len({row_id for row_id, _ in report.converted})
        unresolved_records = len({row_id for row_id, _ in report.unresolved})
        with log_path.open("a", encoding="utf-8") as log:
            log.write(
                f"退所時指導書の値の変換 {run_id} {stage} "
                f"変換 {converted_records}件・{len(report.converted)}項目 "
                f"復元不能 {unresolved_records}件・{len(report.unresolved)}項目\n"
            )
            for row_id, key in report.unresolved:
                log.write(f"記録ID {row_id} 項目 {key}\n")
            log.flush()

    with app_cursor() as cur:
        report = initialize_schema(cur, schema)
        should_log = bool(os.environ.get("ESONA_LOG_DIR") or report.converted or report.unresolved)
        if should_log:
            record_result("予定", report)
    if should_log:
        try:
            record_result("確定", report)
        except OSError as exc:
            raise RuntimeError("値の変換は確定しましたが、記録ファイルへの確定結果の追記に失敗しました。") from exc
