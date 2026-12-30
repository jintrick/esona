"""DB接続。i-MEDIC側は読み取り専用、独自データ側は読み書き。"""
from __future__ import annotations

import re
import threading
import time
from contextlib import ExitStack, contextmanager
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


# standard_conforming_strings が off の接続先では、SQL の '\1' が制御文字になり、処方の量などが壊れる。
_IMEDIC_OPTIONS = (
    "-c default_transaction_read_only=on -c statement_timeout=30000 -c standard_conforming_strings=on"
)
_IMEDIC_MAX_CONNECTIONS = 4
_APP_OPTIONS: str | None = None
_APP_MAX_CONNECTIONS = 100
_KEPT_CONNECTIONS = 4


class _ConnectionPool(psycopg2.pool.ThreadedConnectionPool):
    """最初は接続せず、使い終わった接続を _KEPT_CONNECTIONS 本まで残して使い回す。"""

    def __init__(self, s: config.DbSettings, options: str | None, maxconn: int) -> None:
        # keepalives は、使っていない間に経路上の機器が黙って接続を切るのを防ぐ。
        super().__init__(
            0, maxconn, host=s.host, port=s.port, user=s.user, password=s.password, dbname=s.name,
            options=options, connect_timeout=10, keepalives_idle=60, keepalives_interval=10,
        )
        # psycopg2 は、返された接続を minconn 本まで残し、それを超える分は切断する。
        # 0 のままだと1本も残らない。最初から minconn 本を接続させないため、作ったあとで決める。
        self.minconn = _KEPT_CONNECTIONS


_pools: dict[tuple[config.DbSettings, str | None], _ConnectionPool] = {}
_pools_lock = threading.Lock()


def _pool(s: config.DbSettings, options: str | None, maxconn: int) -> _ConnectionPool:
    with _pools_lock:
        key = (s, options)
        if key not in _pools:
            _pools[key] = _ConnectionPool(s, options, maxconn)
        return _pools[key]


def _borrow(pool: _ConnectionPool, *, readonly: bool, autocommit: bool) -> Any:
    """使える接続を1本借りる。切れていた接続（DBの再起動後など）は捨てて、次を試す。"""
    for remaining in range(_KEPT_CONNECTIONS, -1, -1):
        conn = pool.getconn()
        try:
            # 確認の問い合わせで、呼び出し元のトランザクションを始めない。
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            conn.set_session(readonly=readonly, autocommit=autocommit)
            return conn
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            pool.putconn(conn, close=True)
            if not remaining:
                raise
        except BaseException:
            pool.putconn(conn, close=True)
            raise
    raise AssertionError("unreachable")


@contextmanager
def imedic_cursor() -> Iterator[Any]:
    """i-MEDIC DBのカーソル。接続単位で読み取り専用を強制する。

    同じ with の中で複数のSQLを実行すれば、1本の接続で済む。
    """
    s = config.imedic_db()
    pool = _pool(s, _IMEDIC_OPTIONS, _IMEDIC_MAX_CONNECTIONS)
    try:
        conn = _borrow(pool, readonly=True, autocommit=True)
    except (psycopg2.OperationalError, UnicodeDecodeError) as e:
        _raise_readable(e, s, "i-MEDIC")
    broken = False
    try:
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
    s = config.app_db()
    pool = _pool(s, _APP_OPTIONS, _APP_MAX_CONNECTIONS)
    try:
        conn = _borrow(pool, readonly=False, autocommit=False)
    except (psycopg2.OperationalError, UnicodeDecodeError) as e:
        _raise_readable(e, s, "独自データ用DB")
    try:
        with conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
    finally:
        pool.putconn(conn, close=bool(conn.closed))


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
    if name in ("patient_prescriptions.sql", "facesheet_complete.sql"):
        # 表とフェイスシートの用量・用法を、同じ定義から作る。
        prescriptions = (config.SQL_DIR / "prescriptions.cte.sql").read_text(encoding="utf-8")
        text = f"{prescriptions}\n{text}"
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
    from app.batch_log import BatchLogger, default_log_path

    schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    with ExitStack() as stack:
        batch_log: BatchLogger | None = None
        with app_cursor() as cur:
            report = initialize_schema(cur, schema)
            if report.has_activity:
                batch_log = stack.enter_context(
                    BatchLogger("退所時指導書の値の変換", default_log_path()),
                )
                for line in report.log_lines("予定"):
                    batch_log.record(line)
        if batch_log is not None:
            try:
                for line in report.log_lines("確定"):
                    batch_log.record(line)
            except OSError as exc:
                raise RuntimeError(
                    "値の変換は確定しましたが、記録ファイルへの確定結果の追記に失敗しました。",
                ) from exc
