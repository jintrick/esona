"""本番の施設DBのバックアップと復元。

本番として起動したアプリが、その日のバックアップが保存先にまだ無ければ pg_dump で取る。
保存先の設定と復元は facility/backup_setup.py・facility/restore.py から行う。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Callable

import psycopg2
from psycopg2 import sql

from app import batch_log, config

SETTINGS_FILE = "backup.json"
STATUS_FILE = "backup_status.json"
KEEP_DAYS = 30
KEEP_MONTHS = 12
CHECK_INTERVAL_SECONDS = 600
WARN_AFTER_DAYS = 2


class BackupError(RuntimeError):
    """文はそのまま画面に出す。"""


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, value: dict) -> None:
    staged = path.with_name(f"{path.name}.new")
    staged.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(staged, path)


def destination(root: Path) -> Path | None:
    value = _read_json(root / SETTINGS_FILE).get("destination")
    return Path(value) if value else None


def set_destination(root: Path, folder: Path) -> None:
    _write_json(root / SETTINGS_FILE, {"destination": str(folder)})


def _file_pattern(db_name: str) -> re.Pattern:
    return re.compile(rf"{re.escape(db_name)}_(\d{{4}}-\d{{2}}-\d{{2}})\.dump")


def backups(folder: Path, db_name: str) -> dict[dt.date, Path]:
    found = {}
    for path in folder.iterdir():
        match = _file_pattern(db_name).fullmatch(path.name)
        if match:
            found[dt.date.fromisoformat(match.group(1))] = path
    return found


def dates_to_delete(dates: set[dt.date], today: dt.date) -> set[dt.date]:
    """直近 KEEP_DAYS 日の分と、直近 KEEP_MONTHS か月の各月の最後の1つを残す。"""
    keep = {day for day in dates if (today - day).days < KEEP_DAYS}
    last_of_month: dict[tuple[int, int], dt.date] = {}
    for day in sorted(dates):
        last_of_month[(day.year, day.month)] = day
    for month in sorted(last_of_month)[-KEEP_MONTHS:]:
        keep.add(last_of_month[month])
    return dates - keep


def postgres_bin(port: int) -> Path:
    """施設DBのポートで動いている PostgreSQL の bin フォルダ。Windows のサービス設定から読む。"""
    preset = os.environ.get("ESONA_PG_BIN")  # 開発機での試験用（開発機の PostgreSQL はサービスではない）
    if preset:
        return Path(preset)
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services") as root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    image = str(winreg.QueryValueEx(key, "ImagePath")[0])
            except OSError:
                continue
            exe = re.match(r'\s*"?(.+?\\bin)\\(?:pg_ctl|postgres)(?:\.exe)?', image, re.I)
            data = re.search(r'-D\s+"([^"]+)"', image) or re.search(r"-D\s+(\S+)", image)
            if not exe or not data:
                continue
            try:
                conf = (Path(data.group(1)) / "postgresql.conf").read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            ports = re.findall(r"^\s*port\s*=\s*'?(\d+)", conf, re.M)
            if (int(ports[-1]) if ports else 5432) == port:
                return Path(exe.group(1))
    raise BackupError(f"ポート {port} の PostgreSQL のプログラムの場所が分かりません。")


def _run(program: str, settings: config.DbSettings, *args: str) -> None:
    command = [str(postgres_bin(settings.port) / f"{program}.exe"), *args]
    completed = subprocess.run(
        command, capture_output=True, timeout=1800,
        env={**os.environ, "PGPASSWORD": settings.password},
    )
    if completed.returncode != 0:
        raise BackupError(f"{program} が失敗しました（終了コード {completed.returncode}）。")


def _connection_args(settings: config.DbSettings) -> list[str]:
    return ["-h", settings.host, "-p", str(settings.port), "-U", settings.user, "--no-password"]


def take(root: Path, settings: config.DbSettings, today: dt.date) -> Path:
    """バックアップを1つ取って保存先に置き、古いものを消す。"""
    folder = destination(root)
    if folder is None:
        raise BackupError("バックアップの保存先が設定されていません。")
    if not folder.is_dir():
        raise BackupError(f"バックアップの保存先が開けません: {folder}")
    name = f"{settings.name}_{today.isoformat()}.dump"
    with tempfile.TemporaryDirectory(dir=root, prefix="backup-work-") as work:
        local = Path(work) / name
        _run("pg_dump", settings, *_connection_args(settings), "-Fc", "-f", str(local), settings.name)
        _run("pg_restore", settings, "--list", str(local))
        partial = folder / f"{name}.part"
        try:
            shutil.copyfile(local, partial)
            if partial.stat().st_size != local.stat().st_size:
                raise BackupError("保存先へのコピーが途中で切れました。")
            os.replace(partial, folder / name)
        except OSError as error:
            raise BackupError(f"保存先に書き込めません: {folder}（{error.strerror}）") from error
        finally:
            partial.unlink(missing_ok=True)
    existing = backups(folder, settings.name)
    for day in dates_to_delete(set(existing), today):
        existing[day].unlink()
    _write_json(root / STATUS_FILE, {"last_success": today.isoformat()})
    return folder / name


def run_if_due(root: Path, settings: config.DbSettings, today: dt.date,
               record: Callable[[str], None]) -> None:
    folder = destination(root)
    if folder is None:
        return
    try:
        if folder.is_dir() and today in backups(folder, settings.name):
            return
        path = take(root, settings, today)
    except Exception as error:  # noqa: BLE001  失敗してもアプリは動かし続け、画面に出す
        message = str(error) if isinstance(error, BackupError) else type(error).__name__
        status = _read_json(root / STATUS_FILE)
        _write_json(root / STATUS_FILE, {**status, "error": message})
        record(f"バックアップに失敗しました: {message}")
    else:
        record(f"バックアップを保存しました: {path}")


def warning(root: Path, today: dt.date) -> str:
    """画面に出す警告。問題が無ければ空。"""
    if destination(root) is None:
        return "バックアップが設定されていません。"
    status = _read_json(root / STATUS_FILE)
    if status.get("error"):
        return f"バックアップに失敗しています。{status['error']}"
    last = status.get("last_success")
    if last and (today - dt.date.fromisoformat(last)).days >= WARN_AFTER_DAYS:
        return f"バックアップが {last} から取れていません。"
    return ""


def screen_warning() -> str:
    if os.environ.get("ESONA_ENVIRONMENT") != "production":
        return ""
    return warning(config.ROOT, dt.date.today())


def start_in_background() -> Callable[[], None]:
    """本番のときだけ、バックアップを見張るスレッドを始める。止める関数を返す。"""
    stopped = threading.Event()
    if os.environ.get("ESONA_ENVIRONMENT") != "production":
        return stopped.set

    def record(line: str) -> None:
        with batch_log.BatchLogger("バックアップ", batch_log.default_log_path()) as log:
            log.record(line)

    def loop() -> None:
        while True:
            run_if_due(config.ROOT, config.app_db(), dt.date.today(), record)
            if stopped.wait(CHECK_INTERVAL_SECONDS):
                return

    threading.Thread(target=loop, daemon=True, name="esona-backup").start()
    return stopped.set


def restore(dump: Path, settings: config.DbSettings, now: dt.datetime) -> str:
    """dump を別名のデータベースに復元してから、施設DBと名前を入れ替える。元のDBの新しい名前を返す。"""
    stamp = now.strftime("%Y%m%d_%H%M%S")
    staging = f"{settings.name}_restore_{stamp}"
    previous = f"{settings.name}_before_{stamp}"
    admin = psycopg2.connect(host=settings.host, port=settings.port, user=settings.user,
                             password=settings.password, dbname="postgres", connect_timeout=10)
    admin.autocommit = True

    def rename(cur, source: str, target: str) -> None:
        cur.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
            sql.Identifier(source), sql.Identifier(target)))

    try:
        with admin.cursor() as cur:
            cur.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = %s", (settings.name,))
            if cur.fetchone()[0]:
                raise BackupError("施設DBが使用中です。esona の黒い窓を閉じてから、もう一度実行してください。何も変更していません。")
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(staging)))
            try:
                _run("pg_restore", settings, *_connection_args(settings),
                     "--no-owner", "--exit-on-error", "-d", staging, str(dump))
                rename(cur, settings.name, previous)
            except BaseException:
                cur.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(staging)))
                raise
            try:
                rename(cur, staging, settings.name)
            except BaseException:
                rename(cur, previous, settings.name)
                raise
    finally:
        admin.close()
    return previous
