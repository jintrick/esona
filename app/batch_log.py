"""Shared logging and failure diagnostics for facility batch scripts."""
from __future__ import annotations

import argparse
import datetime as dt
import errno
import faulthandler
import os
import platform
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, TextIO

APP_ROOT = Path(__file__).resolve().parent.parent
LOG_FILENAME = "esona.log"
DEFAULT_LOG_PATH = APP_ROOT / LOG_FILENAME

_SAFE_EXCEPTION_TYPES = (
    RuntimeError,
    OSError,
    ImportError,
    SyntaxError,
    argparse.ArgumentError,
)
_SAFE_EXCEPTION_NAMES = frozenset({"ConnectError", "AccessReadError"})
_PYODBC_SQLSTATE = re.compile(r"^[0-9A-Za-z]{5}$")
_SENSITIVE_ENV_KEYS = ("APP_DB_PASSWORD", "IMEDIC_DB_PASSWORD")


def default_log_dir(app_root: Path | None = None) -> Path:
    """Resolve the directory where batch logs are written."""
    configured = os.environ.get("ESONA_LOG_DIR", "").strip()
    if configured:
        return Path(configured)
    root = app_root or APP_ROOT
    if root.name == "system":
        return root.parent
    return root


def default_log_path(app_root: Path | None = None) -> Path:
    """Return the default log file path inside the application directory."""
    return default_log_dir(app_root) / LOG_FILENAME


def _env_path(root: Path) -> Path:
    configured = os.environ.get("ESONA_ENV_FILE", "").strip()
    return Path(configured) if configured else root / ".env"


def _read_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _collect_secrets(env_path: Path | None = None) -> list[str]:
    secrets: set[str] = set()
    for key, value in os.environ.items():
        if key.upper().endswith("PASSWORD") and len(value) >= 3:
            secrets.add(value)
    if env_path is not None:
        for key, value in _read_env_file(env_path).items():
            if key.upper().endswith("PASSWORD") and len(value) >= 3:
                secrets.add(value)
    return sorted(secrets, key=len, reverse=True)


def mask_secrets(text: str, secrets: list[str] | None = None) -> str:
    """Replace known password values with **** so secrets never leak to logs."""
    result = text
    for secret in secrets or _collect_secrets():
        result = result.replace(secret, "****")
    return result


def app_version(app_root: Path | None = None) -> str:
    """Read bundled version info or current Git revision when available."""
    root = app_root or APP_ROOT
    version_file = root / "version.txt"
    if version_file.is_file():
        text = version_file.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            return " / ".join(line.strip() for line in text.splitlines() if line.strip())
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=2,
            check=False,
        )
        revision = completed.stdout.strip()
        if completed.returncode == 0 and revision:
            return f"git:{revision}"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "unknown"


def _is_safe_exception(exc: BaseException) -> bool:
    exc_type = type(exc)
    if exc_type.__name__ in _SAFE_EXCEPTION_NAMES:
        return True
    return isinstance(exc, _SAFE_EXCEPTION_TYPES)


def _access_read_diagnostic(exc: BaseException) -> dict[str, Any] | None:
    value = getattr(exc, "diagnostic", None)
    return value if isinstance(value, dict) else None


def _safe_diagnostic_label(value: Any, fallback: str) -> str:
    if not isinstance(value, str) or not value:
        return fallback
    return re.sub(r"[\x00-\x1f\x7f]", " ", value)[:200]


def safe_exception_summary(exc: BaseException, secrets: list[str] | None = None) -> str:
    """Return a user- and log-safe message without row payloads or passwords."""
    exc_type = type(exc)
    module = exc_type.__module__
    if exc_type.__name__ == "AccessReadError":
        diagnostic = _access_read_diagnostic(exc)
        if diagnostic is not None:
            parts = []
            error_type = diagnostic.get("error_type")
            is_error_type = isinstance(error_type, str) and re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_.]{0,119}", error_type,
            )
            if is_error_type:
                parts.append(f"元エラー種別={error_type}")
            sqlstate = diagnostic.get("sqlstate")
            if isinstance(sqlstate, str) and _PYODBC_SQLSTATE.fullmatch(sqlstate):
                parts.append(f"SQLSTATE={sqlstate}")
            native_error = diagnostic.get("native_error")
            if isinstance(native_error, int) and not isinstance(native_error, bool):
                parts.append(f"ODBC番号={native_error}")
            table = diagnostic.get("table")
            if isinstance(table, str) and table:
                parts.append(f"表={_safe_diagnostic_label(table, '(不明)')}")
            columns = diagnostic.get("columns")
            if isinstance(columns, list):
                safe_columns = [
                    _safe_diagnostic_label(column, "")
                    for column in columns
                    if isinstance(column, str) and column
                ]
                if safe_columns:
                    parts.append(f"列={', '.join(safe_columns)}")
            if parts:
                return "Access読み取りエラー（" + "、".join(parts) + "）"
        return "Accessの読み取り中にエラーが発生しました。"
    if _is_safe_exception(exc):
        if isinstance(exc, OSError):
            detail = exc.strerror or str(exc)
            return mask_secrets(detail, secrets)
        return mask_secrets(str(exc), secrets)
    if module.startswith("psycopg2"):
        pgcode = getattr(exc, "pgcode", None)
        if pgcode:
            return f"PostgreSQLエラー（SQLSTATE={pgcode}、詳細値は保護のため省略）"
        return f"PostgreSQLエラー（{exc_type.__name__}、詳細値は保護のため省略）"
    if module.startswith("pyodbc") or exc_type.__name__ == "Error":
        first_arg = exc.args[0] if getattr(exc, "args", ()) else None
        if isinstance(first_arg, str) and _PYODBC_SQLSTATE.fullmatch(first_arg.strip()):
            return f"ODBCエラー（SQLSTATE={first_arg.strip()}、詳細値は保護のため省略）"
        return f"ODBCエラー（{exc_type.__name__}、詳細値は保護のため省略）"
    return f"{exc_type.__name__}（詳細値は保護のため省略）"


def _sanitize_traceback_exception(
    tb_exc: traceback.TracebackException,
    secrets: list[str],
    exc: BaseException | None,
) -> None:
    if exc is not None:
        tb_exc._str = safe_exception_summary(exc, secrets)  # type: ignore[attr-defined]
        cause = exc.__cause__
        context = exc.__context__
    else:
        tb_exc._str = mask_secrets(str(tb_exc), secrets)  # type: ignore[attr-defined]
        cause = None
        context = None
    if tb_exc.__cause__ is not None:
        _sanitize_traceback_exception(tb_exc.__cause__, secrets, cause)
    if tb_exc.__context__ is not None:
        _sanitize_traceback_exception(tb_exc.__context__, secrets, context)


def format_safe_traceback(exc: BaseException, secrets: list[str] | None = None) -> str:
    """Format an exception traceback while stripping passwords and row data."""
    secret_list = secrets if secrets is not None else _collect_secrets()
    tb_exc = traceback.TracebackException.from_exception(exc)
    _sanitize_traceback_exception(tb_exc, secret_list, exc)
    lines = list(tb_exc.format())
    return mask_secrets("".join(lines).rstrip(), secret_list)


def collect_safe_settings(
    app_root: Path | None = None,
    *,
    access_file: Path | None = None,
    extra: dict[str, Any] | None = None,
) -> list[tuple[str, str]]:
    """Collect runtime settings and environment metadata excluding secrets."""
    root = app_root or APP_ROOT
    env_path = _env_path(root)
    env_values = _read_env_file(env_path)

    def get_val(key: str) -> str:
        if key in os.environ and os.environ[key] != "":
            return os.environ[key]
        return env_values.get(key, "")

    def pw_status(key: str) -> str:
        return "設定済み" if get_val(key) else "未設定"

    access_runtime = root / "runtime" / "access32" / "python.exe"
    lib_dir = root / "lib"
    items: list[tuple[str, str]] = [
        ("版", app_version(root)),
        ("Python", f"{sys.executable} ({platform.python_version()} / {platform.architecture()[0]})"),
        ("アプリ本体フォルダ", str(root)),
        (".env", f"{env_path} ({'あり' if env_path.is_file() else 'なし'})"),
        ("libフォルダ", f"{lib_dir} ({'あり' if lib_dir.is_dir() else 'なし'})"),
        ("32ビットAccessランタイム", f"{access_runtime} ({'あり' if access_runtime.is_file() else 'なし'})"),
        ("IMEDIC_DB", f"{get_val('IMEDIC_DB_HOST') or '(未設定)'}:{get_val('IMEDIC_DB_PORT') or '(未設定)'}/{get_val('IMEDIC_DB_NAME') or '(未設定)'} user={get_val('IMEDIC_DB_USER') or '(未設定)'} password={pw_status('IMEDIC_DB_PASSWORD')}"),
        ("APP_DB", f"{get_val('APP_DB_HOST') or '(未設定)'}:{get_val('APP_DB_PORT') or '(未設定)'}/{get_val('APP_DB_NAME') or '(未設定)'} user={get_val('APP_DB_USER') or '(未設定)'} password={pw_status('APP_DB_PASSWORD')}"),
        ("APP_PORT", get_val("APP_PORT") or "(未設定)"),
        ("TRIAL_APP_BIND_HOST", get_val("TRIAL_APP_BIND_HOST") or "(未設定)"),
        ("ACCESS_DATABASE_NAME", get_val("ACCESS_DATABASE_NAME") or "(未設定)"),
    ]
    if access_file is not None:
        items.append(("対象Accessファイル", f"{access_file} ({'あり' if access_file.is_file() else 'なし'})"))
    if extra:
        for key, value in extra.items():
            if any(token in key.upper() for token in ("PASSWORD", "SECRET")):
                items.append((key, "設定済み" if value else "未設定"))
            else:
                items.append((key, str(value)))
    return items


# 長い段階の途中で、経過を画面と記録に出す間隔（秒）。
HEARTBEAT_SECONDS = 10
# 段階がこの秒数を超えて続いたら、プログラムが今いるコードの位置を記録に書き出す。
# Python 全体が固まって経過表示すら止まったときも、faulthandler は別の仕組みで書き出せる。
# 書き出すのはファイル名・行番号・関数名だけで、データの中身は出ない。
HANG_DUMP_SECONDS = 30


class BatchLogger:
    """Append-only UTF-8 logger that mirrors user output and captures failure diagnostics."""

    def __init__(
        self,
        batch_label: str,
        path: Path | None = None,
        *,
        app_root: Path | None = None,
        now_fn: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.batch_label = batch_label
        self.path = path
        self.app_root = app_root or APP_ROOT
        self._now_fn = now_fn or dt.datetime.now
        self._file: TextIO | None = None
        self._lock = threading.Lock()
        self.stage = "開始"
        self.stage_display = "開始"
        self._custom_stage_display = False
        self._stage_started: float | None = None
        self._stage_heartbeat = False
        self._progress: tuple[int, int, str] | None = None
        self._stop_heartbeat = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self.access_file: Path | None = None
        self.extra_context: dict[str, Any] = {}

    def __enter__(self) -> BatchLogger:
        if (
            not sys.stdout.isatty()
            and hasattr(sys.stdout, "reconfigure")
            and (getattr(sys.stdout, "encoding", "") or "").lower() != "utf-8"
        ):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            needs_separator = self.path.exists() and self.path.stat().st_size > 0
            self._file = self.path.open("a", encoding="utf-8")
            if needs_separator:
                self._file.write("\n")
            stamp = self._now_fn().strftime("%Y-%m-%d %H:%M:%S")
            self._file.write(f"=== {stamp} {self.batch_label} ===\n")
            self._file.flush()
        self._heartbeat_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self._heartbeat_thread.start()
        return self

    def _heartbeat_loop(self) -> None:
        while not self._stop_heartbeat.wait(HEARTBEAT_SECONDS):
            started = self._stage_started
            if started is None or not self._stage_heartbeat:
                continue
            elapsed = int(time.monotonic() - started)
            progress = self._progress
            done = f" {progress[0]:,}/{progress[1]:,}{progress[2]}" if progress else ""
            if self._custom_stage_display:
                self.say(f"      {self.stage_display}。経過 {elapsed} 秒{done}")
            else:
                self.say(f"      {self.stage}の途中です…{done} {elapsed}秒")

    def _arm_hang_dump(self, enabled: bool) -> None:
        faulthandler.cancel_dump_traceback_later()
        if not enabled or self._file is None:
            return
        try:
            faulthandler.dump_traceback_later(
                HANG_DUMP_SECONDS, repeat=True, file=self._file,
            )
        except (OSError, ValueError, AttributeError):
            # 記録先が通常のファイルでなければ書き出しを諦め、本来の処理は続ける。
            pass

    def __exit__(self, *_exc_info: Any) -> None:
        faulthandler.cancel_dump_traceback_later()
        self._stop_heartbeat.set()
        if self._heartbeat_thread is not None:
            self._heartbeat_thread.join(timeout=HEARTBEAT_SECONDS)
        with self._lock:
            if self._file is not None:
                self._file.close()
                self._file = None

    def _secrets(self) -> list[str]:
        return _collect_secrets(_env_path(self.app_root))

    def set_stage(
        self,
        stage: str,
        *,
        heartbeat: bool = True,
        display_stage: str | None = None,
    ) -> None:
        """Show the stage with the time, and keep showing progress while it lasts.

        heartbeat=False は、アプリの待ち受けのように終わらないのが正常な段階に使う。
        """
        self.stage = stage
        self.stage_display = display_stage or stage
        self._custom_stage_display = display_stage is not None
        self._progress = None
        self._stage_heartbeat = heartbeat
        self._stage_started = time.monotonic()
        stamp = self._now_fn().strftime('%H:%M:%S')
        self.say(f"[{stamp}] {self.stage_display}")
        if self.stage_display != stage:
            self.record(f"段階の詳細: {stage}")
        self._arm_hang_dump(heartbeat)

    def finish_stage(self, result: str) -> None:
        """Mark a completed stage in the console and log with its elapsed time."""
        started = self._stage_started
        elapsed = int(time.monotonic() - started) if started is not None else 0
        stamp = self._now_fn().strftime('%H:%M:%S')
        faulthandler.cancel_dump_traceback_later()
        self._stage_started = None
        self._stage_heartbeat = False
        self.say(f"[{stamp}] {result}（経過 {elapsed} 秒）")

    def set_stage_heartbeat(self, enabled: bool) -> None:
        """Pause or resume progress messages while the current stage is active."""
        self._stage_heartbeat = enabled

    def set_progress(self, done: int, total: int, unit: str = "件") -> None:
        """Remember how far the current stage has gone; the heartbeat shows it."""
        self._progress = (done, total, unit)

    def set_access_file(self, path: Path | None) -> None:
        self.access_file = path

    def set_context(self, **items: Any) -> None:
        self.extra_context.update(items)

    def record(self, line: str = "") -> None:
        """Write a line only to the log file."""
        with self._lock:
            if self._file is None:
                return
            safe_line = mask_secrets(line, self._secrets())
            self._file.write(safe_line + "\n")
            self._file.flush()

    def say(self, line: str = "") -> None:
        """Print to console without timestamps and mirror to the log file."""
        print(line, flush=True)
        self.record(line)

    def record_failure(self, error: BaseException, *, display_message: str | None = None) -> None:
        """Write failure stage, error type/message, settings, and sanitized traceback."""
        secrets = self._secrets()
        summary = display_message if display_message is not None else safe_exception_summary(error, secrets)
        summary = mask_secrets(summary, secrets)
        self.say(f"[エラー] {summary}")
        diagnostic = _access_read_diagnostic(error)
        stage = _safe_diagnostic_label(
            diagnostic.get("stage") if diagnostic else None, self.stage,
        )
        error_type = _safe_diagnostic_label(
            diagnostic.get("error_type") if diagnostic else None, type(error).__name__,
        )
        self.record(f"失敗段階: {stage}")
        self.record(f"エラー種別: {error_type}")
        self.record(f"エラー詳細: {safe_exception_summary(error, secrets)}")
        self.record("設定と環境:")
        for key, value in collect_safe_settings(
            self.app_root, access_file=self.access_file, extra=self.extra_context,
        ):
            self.record(f"  {key}: {mask_secrets(value, secrets)}")
        self.record("スタックトレース:")
        for trace_line in format_safe_traceback(error, secrets).splitlines():
            self.record(f"  {trace_line}")


def run_batch(
    *,
    description: str,
    batch_label: str,
    argv: list[str] | None,
    choose_file_fn: Callable[[], Path | None],
    run_fn: Callable[[Path, BatchLogger], int],
    log_path: Path | None = None,
    app_root: Path | None = None,
) -> int:
    """Shared CLI entry point for Access import/migration batches."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--path", type=Path, help="Accessファイル。省略時はファイル選択画面を開く")
    args = parser.parse_args(argv)
    resolved_log = default_log_path(app_root) if log_path is None else log_path
    with BatchLogger(batch_label, resolved_log, app_root=app_root) as log:
        try:
            log.set_stage("Accessファイルの選択")
            path = args.path or choose_file_fn()
            if path is None:
                log.say("キャンセルしました。データベースは変更していません。")
                return 0
            log.set_access_file(path)
            if not path.is_file():
                log.set_stage("Accessファイルの確認")
                try:
                    raise FileNotFoundError(
                        errno.ENOENT,
                        "選択したAccessファイルが見つかりません。",
                        str(path),
                    )
                except FileNotFoundError as error:
                    log.record_failure(
                        error,
                        display_message="選択したAccessファイルが見つかりません。",
                    )
                return 2
            return run_fn(path, log)
        except (RuntimeError, OSError) as error:
            log.record_failure(error)
            return 1
        except Exception as error:  # noqa: BLE001
            log.record_failure(
                error,
                display_message=f"予期しないエラーが発生しました（{type(error).__name__}）。",
            )
            return 1
