"""現行の i-MEDIC DB を特定し、esona が読めるか、移行先と番号が一致するかを調べる。

すべて読み取り専用。画面とログファイルに出すのは、接続先・DB名・テーブル名・列名・件数だけで、
利用者のデータは出さない。施設のサーバーで imedic_check.bat から実行する。
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import psycopg2
import psycopg2.errors
from dotenv import dotenv_values

_SCRIPT_DIR = Path(__file__).resolve().parent
HERE = _SCRIPT_DIR if (_SCRIPT_DIR / "app").is_dir() else _SCRIPT_DIR.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from app import config  # noqa: E402
from app.batch_log import BatchLogger, default_log_path  # noqa: E402
from app.db import load_sql  # noqa: E402
from app.db.connect_error import DATABASE, PASSWORD, USER, explain  # noqa: E402

READ_ONLY_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=120000"
# i-MEDIC DB であることの判定に使うテーブル（利用者、利用者ID、入所・SS の履歴）
IMEDIC_TABLES = ("tbl_ptinf", "tbl_ptcnv", "ktbl_riyorireki")
# アプリが i-MEDIC に実行しない SQL（開発用、調査用、他のファイルに差し込む断片）
NOT_EXECUTED = {"setup_public_views.sql", "schema_inspection.sql", "admission_records.cte.sql",
                "prescriptions.cte.sql"}

PATIENTS_SQL = """
    SELECT ptid, pt_num FROM tbl_ptcnv WHERE NULLIF(BTRIM(pt_num), '') IS NOT NULL
"""
ADMISSIONS_SQL = """
    SELECT c.pt_num, r.date_s, r.time_s::text, r.syurui_cd::text, r.rireki_id::text
    FROM ktbl_riyorireki r
    JOIN (SELECT DISTINCT ptid, pt_num FROM tbl_ptcnv
          WHERE NULLIF(BTRIM(pt_num), '') IS NOT NULL) c ON c.ptid = r.ptid
    WHERE r.syurui_cd IN ('52', '22', '25') AND r.del_flg IN (0, 1)
"""


@dataclass(frozen=True)
class Target:
    host: str
    port: int
    user: str
    password: str
    name: str


@dataclass(frozen=True)
class Comparison:
    same: int
    different: int
    only_current: int
    only_destination: int


def normalize_pt_num(value: Any) -> str:
    text = str(value).strip()
    return text.lstrip("0") or "0" if text.isdigit() else text


def patient_numbers(rows: Iterable[tuple]) -> dict[Any, frozenset]:
    """利用者ID → その利用者の ptid。"""
    found: dict[Any, set] = defaultdict(set)
    for ptid, pt_num in rows:
        found[normalize_pt_num(pt_num)].add(str(ptid))
    return {key: frozenset(value) for key, value in found.items()}


def admission_numbers(rows: Iterable[tuple]) -> dict[Any, frozenset]:
    """(利用者ID, 入所日, 入所時刻, 種類) → その入所の rireki_id。"""
    found: dict[Any, set] = defaultdict(set)
    for pt_num, date_s, time_s, kind, rireki_id in rows:
        found[(normalize_pt_num(pt_num), date_s, time_s, kind)].add(rireki_id)
    return {key: frozenset(value) for key, value in found.items()}


def compare(current: dict[Any, frozenset], destination: dict[Any, frozenset]) -> Comparison:
    common = current.keys() & destination.keys()
    same = sum(current[key] == destination[key] for key in common)
    return Comparison(
        same=same, different=len(common) - same,
        only_current=len(current.keys() - common),
        only_destination=len(destination.keys() - common),
    )


def connect(target: Target):
    conn = psycopg2.connect(
        host=target.host, port=target.port, user=target.user, password=target.password,
        dbname=target.name, connect_timeout=10, options=READ_ONLY_OPTIONS,
    )
    conn.set_session(readonly=True, autocommit=True)
    return conn


def is_imedic(target: Target) -> bool:
    conn = connect(target)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT bool_and(to_regclass(t) IS NOT NULL) FROM unnest(%s::text[]) t",
                (list(IMEDIC_TABLES),),
            )
            return bool(cur.fetchone()[0])
    finally:
        conn.close()


def imedic_databases(target: Target) -> tuple[list[str], list[str]]:
    """target の PostgreSQL にある (調べたデータベース名, そのうち i-MEDIC のもの)。"""
    conn = connect(target)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate ORDER BY datname"
            )
            names = [row[0] for row in cur.fetchall()]
    finally:
        conn.close()
    # 開発機での試験用。開発機には接続してはならないデータベースがあるので、調べる名前を限る。
    allowed = os.environ.get("ESONA_PG_DATABASES")
    if allowed:
        names = [name for name in names if name in allowed.split(",")]
    matched = []
    for name in names:
        try:
            if is_imedic(Target(target.host, target.port, target.user, target.password, name)):
                matched.append(name)
        except (psycopg2.Error, UnicodeDecodeError):
            continue
    return names, matched


def _parameter_type(name: str) -> str:
    """PREPARE に渡す型。日付と真偽値は SQL の文脈から推論できないことがあるので指定する。"""
    if "strict" in name:
        base = "boolean"
    elif "date" in name:
        base = "date"
    else:
        return "unknown"
    return f"{base}[]" if name.endswith("s") else base


def check_queries(conn: Any) -> tuple[int, list[tuple[str, str]]]:
    """アプリの取り込み用 SQL を PREPARE する（実行はしない）。(読める本数, 読めない SQL と理由)。"""
    ok = 0
    problems: list[tuple[str, str]] = []
    for path in sorted(config.SQL_DIR.glob("*.sql")):
        if path.name in NOT_EXECUTED:
            continue
        numbers: dict[str, int] = {}

        def placeholder(match: re.Match) -> str:
            if match.group(0) == "%%":
                return "%"
            return f"${numbers.setdefault(match.group(1), len(numbers) + 1)}"

        statement = re.sub(r"%%|%\((\w+)\)s", placeholder, load_sql(path.name))
        with conn.cursor() as cur:
            try:
                types = ", ".join(_parameter_type(name) for name in numbers)
                signature = f" ({types})" if types else ""
                cur.execute(f"PREPARE esona_check{signature} AS {statement}")
            except psycopg2.Error as error:
                problems.append((path.name, f"{error.pgcode} {error.diag.message_primary}"))
            else:
                cur.execute("DEALLOCATE esona_check")
                ok += 1
    return ok, problems


def read_numbers(conn: Any) -> tuple[dict, dict]:
    with conn.cursor() as cur:
        cur.execute(PATIENTS_SQL)
        patients = patient_numbers(cur.fetchall())
        cur.execute(ADMISSIONS_SQL)
        admissions = admission_numbers(cur.fetchall())
    return patients, admissions


def service_ports() -> list[int]:
    """このサーバーの PostgreSQL のポート。Windows のサービス設定から読む。"""
    preset = os.environ.get("ESONA_PG_PORTS")  # 開発機での試験用（開発機の PostgreSQL はサービスではない）
    if preset:
        return [int(port) for port in preset.split(",")]
    import winreg

    ports = set()
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services") as root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    image = str(winreg.QueryValueEx(key, "ImagePath")[0])
            except OSError:
                continue
            if "pg_ctl" not in image.lower() and "postgres" not in image.lower():
                continue
            match = re.search(r'-D\s+"([^"]+)"', image) or re.search(r"-D\s+(\S+)", image)
            if not match:
                continue
            port = 5432
            try:
                conf = (Path(match.group(1)) / "postgresql.conf").read_text(
                    encoding="utf-8", errors="replace")
            except OSError:
                continue
            for found in re.finditer(r"^\s*port\s*=\s*'?(\d+)", conf, re.M):
                port = int(found.group(1))
            ports.add(port)
    return sorted(ports)


class Asker:
    def __init__(self, log: BatchLogger, read: Callable[[str], str] = input) -> None:
        self.log = log
        self.read = read

    def __call__(self, label: str) -> str:
        # 答えにはパスワードが含まれるので、ログファイルには質問だけを残す。
        self.log.set_stage_heartbeat(False)
        self.log.say(f"      {label}")
        try:
            return self.read("      入力: ").strip()
        finally:
            self.log.set_stage_heartbeat(True)


def find_on_port(port: int, log: BatchLogger, ask: Asker) -> list[Target]:
    log.say()
    log.say(f"ポート {port} の PostgreSQL を調べます。")
    user = password = ""
    while True:
        if not user:
            user = ask("ユーザー名（この PostgreSQL を調べない場合は、何も入れずに Enter）")
            if not user:
                log.say(f"      ポート {port} は調べませんでした。")
                return []
            password = ask(f"ユーザー名 {user} のパスワード")
        probe = Target("127.0.0.1", port, user, password, "postgres")
        try:
            names, matched = imedic_databases(probe)
        except (psycopg2.OperationalError, UnicodeDecodeError) as error:
            problem = explain(error, what="PostgreSQL", host=probe.host, port=port,
                              user=user, dbname="postgres")
            if problem.kind in (PASSWORD, USER):
                log.say("      ユーザー名かパスワードが違います。もう一度入力してください。")
                user = ""
                continue
            reason = "データベース postgres がありません。" if problem.kind == DATABASE else "接続できませんでした。"
            log.say(f"      {reason}（{type(error).__name__}）")
            return []
        log.say(f"      データベース: {'、'.join(names) or 'なし'}")
        log.say(f"      このうち i-MEDIC: {'、'.join(matched) or 'なし'}")
        return [Target("127.0.0.1", port, user, password, name) for name in matched]


def choose(candidates: list[Target], ask: Asker) -> Target:
    if len(candidates) == 1:
        return candidates[0]
    listing = "\n".join(f"        {n}: ポート {c.port} の {c.name}" for n, c in enumerate(candidates, 1))
    while True:
        answer = ask(f"i-MEDIC のデータベースが複数あります。いま業務で使っているものの番号を入れてください。\n{listing}")
        if answer.isdigit() and 1 <= int(answer) <= len(candidates):
            return candidates[int(answer) - 1]


def report(log: BatchLogger, label: str, unit: str, result: Comparison) -> None:
    log.say(f"      {label}")
    log.say(f"        {unit}が一致:         {result.same:,} 件")
    log.say(f"        {unit}が違う:         {result.different:,} 件")
    log.say(f"        現行にだけある:     {result.only_current:,} 件")
    log.say(f"        移行先にだけある:   {result.only_destination:,} 件")


def destination_settings(env: dict, targets_file: Path) -> dict[str, str] | None:
    """移行先の接続設定。.env の読み先は現行に切り替わっていることがあるので、この機械を指す設定は使わない。"""
    candidates = []
    if targets_file.is_file():
        candidates.append(json.loads(targets_file.read_text(encoding="utf-8")).get("destination") or {})
    candidates.append({key: env.get(f"IMEDIC_DB_{key}") for key in ("HOST", "PORT", "NAME", "USER", "PASSWORD")})
    for settings in candidates:
        if settings.get("HOST") and settings["HOST"] not in ("127.0.0.1", "localhost"):
            return settings
    return None


def run(log: BatchLogger, ask: Asker) -> int:
    env = dotenv_values(HERE / ".env", encoding="utf-8-sig", interpolate=False)

    log.set_stage("現行の i-MEDIC データベースを探しています", heartbeat=False)
    skip = set()
    if env.get("APP_DB_HOST") in ("127.0.0.1", "localhost") and env.get("APP_DB_PORT"):
        skip.add(int(env["APP_DB_PORT"]))
    skip -= {int(p) for p in os.environ.get("ESONA_PG_PORTS", "").split(",") if p}
    ports = service_ports()
    log.say(f"      このサーバーの PostgreSQL ポート: {', '.join(map(str, ports)) or 'なし'}")
    candidates: list[Target] = []
    for port in ports:
        if port in skip:
            log.say(f"      ポート {port} は esona のアプリ用DBなのでスキップします。")
        else:
            candidates += find_on_port(port, log, ask)
    if not candidates:
        log.say()
        log.say("[結果] i-MEDIC のデータベースは見つかりませんでした。")
        return 1
    current = choose(candidates, ask)
    log.say()
    log.say(f"[結果] 現行の i-MEDIC: ポート {current.port}、データベース名 {current.name}、ユーザー名 {current.user}")

    log.say()
    log.set_stage("esona が必要なデータを読めるか調べています")
    conn = connect(current)
    try:
        ok, problems = check_queries(conn)
        numbers = read_numbers(conn)
    finally:
        conn.close()
    if problems:
        log.say(f"[結果] PREPARE 成功 {ok} 本、失敗 {len(problems)} 本")
        for name, reason in problems:
            log.say(f"        {name}: {reason}")
    else:
        log.say(f"[結果] SQL {ok} 本すべて PREPARE 成功しました。")

    log.say()
    log.set_stage("移行先の i-MEDIC と番号を比べています")
    keys = ("IMEDIC_DB_HOST", "IMEDIC_DB_PORT", "IMEDIC_DB_NAME", "IMEDIC_DB_USER")
    if not all(env.get(key) for key in keys):
        log.say("[結果] 移行先の接続設定が .env に無いため、比べていません。")
        return 1
    settings = destination_settings(env, HERE / "imedic_targets.json")
    if settings is None:
        log.say("[結果] 移行先の i-MEDIC がどこか分からないため、比べていません。")
        return 1
    destination = Target(settings["HOST"], int(settings["PORT"]), settings["USER"],
                         settings.get("PASSWORD") or "", settings["NAME"])
    log.say(f"      移行先: {destination.host}:{destination.port}、データベース名 {destination.name}")
    try:
        conn = connect(destination)
    except (psycopg2.OperationalError, UnicodeDecodeError) as error:
        problem = explain(error, what="移行先の i-MEDIC", host=destination.host, port=destination.port,
                          user=destination.user, dbname=destination.name)
        log.say(f"[結果] 移行先に接続できないため、比べていません。\n      {problem.message}")
        return 1
    try:
        other = read_numbers(conn)
    finally:
        conn.close()
    patients = compare(numbers[0], other[0])
    admissions = compare(numbers[1], other[1])
    report(log, "利用者（利用者ID が同じ人の ptid）", "ptid ", patients)
    report(log, "入所・SS（利用者ID・日時・種類が同じものの rireki_id）", "rireki_id ", admissions)
    log.say()
    if not patients.same + patients.different or not admissions.same + admissions.different:
        log.say("[結果] 両方にある利用者か入所が 1 件も無いため、番号が一致するか判断できません。")
    elif patients.different or admissions.different:
        log.say("[結果] 番号が違うものがあります。接続先を切り替える前に、対応が必要です。")
    else:
        log.say("[結果] 両方にある利用者と入所は、番号がすべて一致しました。")
    return 1 if problems else 0


def main() -> int:
    with BatchLogger("i-MEDIC DB の照合", default_log_path(), app_root=HERE) as log:
        try:
            return run(log, Asker(log))
        except KeyboardInterrupt:
            log.say("中断しました。何も変更していません。")
            return 1
        except Exception as error:  # noqa: BLE001
            log.record_failure(error)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
