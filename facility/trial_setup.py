"""本番試用の準備と起動。trial_start.bat から実行する。インターネットには出ない。

必要なときだけ Python パッケージと Access 読み取り用の 32 ビット版 Python を用意し、両DBへの接続確認・スキーマ更新を行ってから
アプリを起動する。2回目以降は済んでいる準備を飛ばしてすぐ起動する。
"""
from __future__ import annotations

import datetime as dt
import importlib
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
HERE = (
    _SCRIPT_DIR.parent
    if not (_SCRIPT_DIR / "app").is_dir() and (_SCRIPT_DIR.parent / "app").is_dir()
    else _SCRIPT_DIR
)
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from app.batch_log import BatchLogger, default_log_dir, default_log_path, mask_secrets  # noqa: E402
from app.facility_settings import FACILITY_SETTING_KEYS  # noqa: E402

LIB = HERE / "lib"
WHEELS = HERE / "wheels"
ENV = HERE / ".env"
PRODUCTION_ENV = HERE / ".env.production"
PRODUCTION = False
PRODUCTION_APP_DB_NAME = "esona_app"
# 本番の設定ができた後、開発用のアプリが使うポート（本番が DEFAULT_APP_PORT を使う）
TRIAL_APP_PORT_BESIDE_PRODUCTION = "8002"
LOG_DIR = default_log_dir(HERE)
LOG = default_log_path(HERE)
APP_DB_NAME = "esona_app_trial"
PG_MAJOR = os.environ.get("ESONA_PG_MAJOR", "17")  # 開発機での試験用（開発機は 13）
IMEDIC_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=30000"
DEFAULT_IMEDIC_PORT = "5432"
DEFAULT_APP_PORT = "8001"
DEFAULT_BIND_HOST = "0.0.0.0"
HEARTBEAT_SEC = 10
INSTALL_TIMEOUT_SEC = 10 * 60
ACCESS_RUNTIME = HERE / "runtime" / "access32"
ACCESS_RUNTIME_STAGE = HERE / "runtime" / "access32-staging"
ACCESS_RUNTIME_BACKUP = HERE / "runtime" / "access32-previous"
ACCESS_PYTHON_ARCHIVE = WHEELS / "python-3.12.10-embed-win32.zip"
ACCESS_PYODBC_WHEEL = WHEELS / "pyodbc-5.5.0-cp312-cp312-win32.whl"

# 旧配置（一式直下に本体・開発ファイルが置かれていた版）から片付ける決め打ち対象
FACILITY_SETTINGS = HERE / "facility.env"

LEGACY_DIRS = (
    "app", "sql", "lib", "runtime", "wheels",
    "tests", "tools", "scripts", "docs",
    ".claude", ".gh-maestro", "__pycache__", ".pytest_cache", ".ruff_cache",
)
LEGACY_FILES = (
    "trial_setup.bat", "trial_setup.py",
    ".env", ".env.bak", "setup.log", "import.log",
    ".env.example", ".gitignore", "requirements.txt", "requirements-dev.txt",
    "AGENTS.md", "REVIEW.md", "ruff.toml", "eslint.config.js",
    "package.json", "package-lock.json", "vitest.config.js",
    "app_start.bat", "postgre_start.bat", "postgre_stop.bat", "access_anonymize.bat",
    "admission_import.bat",
    "handoff2fable5.5.md",
)

_logger: BatchLogger | None = None


class SetupError(RuntimeError):
    """準備・確認・起動のいずれかの段階で停止した。"""

    def __init__(self, message: str, *, display_message: str | None = None) -> None:
        super().__init__(message)
        self.display_message = display_message


def say(msg: str = "") -> None:
    if _logger is not None:
        _logger.say(msg)
    else:
        print(msg, flush=True)


def set_stage(
    stage: str,
    *,
    heartbeat: bool = True,
    display_stage: str | None = None,
) -> None:
    if _logger is not None:
        _logger.set_stage(stage, heartbeat=heartbeat, display_stage=display_stage)


def finish_stage(result: str) -> None:
    if _logger is not None:
        _logger.finish_stage(result)


def fail(msg: str, *, display_message: str | None = None) -> None:
    raise SetupError(msg, display_message=display_message or _failure_for_stage())


def _failure_for_stage() -> str:
    return (
        "処理を完了できませんでした。esona.log を確認してください。"
    )


def step(n: int, total: int, msg: str) -> None:
    say()
    say(f"[{n}/{total}] {msg}")


def ask(label: str, secret: bool = False, default: str = "") -> str:
    """画面で質問する。打った文字は画面に見える（打ち間違いに気づけるように）。ログには秘密を残さない。

    開発機での試験用に、環境変数 ESONA_ANSWER_<番号> があればそれを使う。
    """
    ask.n = getattr(ask, "n", 0) + 1
    preset = os.environ.get(f"ESONA_ANSWER_{ask.n}")
    if preset is not None:
        value = preset
        print(f"      {label}: {'****' if secret else value}（試験用の指定）", flush=True)
    else:
        hint = "（既定値を使う場合は Enter）" if default and not secret else ""
        if _logger is not None:
            _logger.set_stage_heartbeat(False)
        say(f"      次の入力をお願いします: {label}")
        try:
            value = input(f"      入力{hint}: ")
        except EOFError as error:
            raise SetupError(f"「{label}」の入力を受け取れませんでした。") from error
        finally:
            if _logger is not None:
                _logger.set_stage_heartbeat(True)
    value = value.strip() or default
    if _logger is not None:
        _logger.record(f"      {label}: {'****' if secret else value}")
    return value


def use_production() -> None:
    """これ以降、本番の設定ファイルと本番の施設DBを使う。"""
    global ENV, PRODUCTION, APP_DB_NAME
    ENV = PRODUCTION_ENV
    PRODUCTION = True
    APP_DB_NAME = PRODUCTION_APP_DB_NAME


def initial_production_settings(trial: dict[str, str]) -> dict[str, str]:
    """本番の初回の設定。開発用の設定から引き継げる値を引き継ぐ。

    i-MEDIC は、esona と同じ機械で動いている現行のデータベースから始める。
    """
    inherited = (
        "APP_DB_HOST", "APP_DB_PORT", "APP_DB_USER", "APP_DB_PASSWORD",
        "IMEDIC_DB_NAME", "IMEDIC_DB_USER", "IMEDIC_DB_PASSWORD", "TRIAL_APP_BIND_HOST",
    )
    values = {key: trial[key] for key in inherited if key in trial}
    values.update({
        "APP_DB_NAME": PRODUCTION_APP_DB_NAME,
        "APP_PORT": DEFAULT_APP_PORT,
        "IMEDIC_DB_HOST": "127.0.0.1",
        "IMEDIC_DB_PORT": DEFAULT_IMEDIC_PORT,
    })
    return values


def read_env() -> dict[str, str]:
    """前に作った .env を読む。無ければ空。"""
    values: dict[str, str] = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, val = line.split("=", 1)
                values[k.strip()] = val.strip()
    return values


def write_env(v: dict[str, str]) -> None:
    if ENV.exists():
        backup = ENV.with_name(f"{ENV.name}.bak")
        ENV.replace(backup)
        say("      前の設定をバックアップしました。")
        if _logger is not None:
            _logger.record(f"以前の設定をバックアップしました: {backup}")
    lines = ["# trial_setup.py が作った設定。"]
    lines.extend(f"{key}={value}" for key, value in v.items())
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    say("      設定を保存しました。次回から同じ項目は聞きません。")


def _unique_archive_dir(base_dir: Path, stamp: str) -> Path:
    candidate = base_dir / stamp
    index = 1
    while candidate.exists():
        index += 1
        candidate = base_dir / f"{stamp}_{index}"
    return candidate


def migrate_legacy_layout() -> None:
    """一式を旧配置の上へ上書きした場合、.env と旧記録を引き継いで決め打ちの旧項目を退避する。"""
    app_home = LOG_DIR.resolve()
    here_resolved = HERE.resolve()
    if here_resolved.name != "system" or app_home != here_resolved.parent:
        return

    present_dirs = [name for name in LEGACY_DIRS if (app_home / name).is_dir()]
    present_files = [name for name in LEGACY_FILES if (app_home / name).is_file()]
    if not present_dirs and not present_files:
        return

    set_stage(
        "旧配置の引き継ぎと退避",
        display_stage="以前の設定とファイルを整理しています",
    )

    legacy_env = app_home / ".env"
    if legacy_env.is_file() and not ENV.exists() and not PRODUCTION:
        shutil.copy2(legacy_env, ENV)
        say("      保存済みの設定を引き継ぎました。")
        if _logger is not None:
            _logger.record(f"以前の設定を引き継ぎました: {legacy_env} -> {ENV}")

    legacy_bak = app_home / ".env.bak"
    new_bak = ENV.with_name(".env.bak")
    if legacy_bak.is_file() and not new_bak.exists():
        shutil.copy2(legacy_bak, new_bak)

    migrated_logs = []
    for legacy_log_name in ("setup.log", "import.log"):
        legacy_log = app_home / legacy_log_name
        if legacy_log.is_file() and _logger is not None:
            _logger.record(f"--- 旧 {legacy_log_name} からの引き継ぎ ---")
            for line in legacy_log.read_text(encoding="utf-8", errors="replace").splitlines():
                _logger.record(line)
            _logger.record(f"--- 旧 {legacy_log_name} ここまで ---")
            migrated_logs.append(legacy_log)
            _logger.record(f"以前のログを引き継ぎました: {legacy_log}")
    if migrated_logs:
        say(f"      以前のログを引き継ぎました（{len(migrated_logs)} 件）。")

    archive_dir = _unique_archive_dir(
        here_resolved / "old_layout",
        dt.datetime.now().strftime("%Y%m%d-%H%M%S"),
    )
    archive_dir.mkdir(parents=True, exist_ok=True)
    for name in present_dirs:
        target = app_home / name
        destination = archive_dir / name
        shutil.move(str(target), str(destination))
        if _logger is not None:
            _logger.record(f"旧フォルダを退避しました: {target} -> {destination}")
    for name in present_files:
        target = app_home / name
        destination = archive_dir / name
        shutil.move(str(target), str(destination))
        if _logger is not None:
            _logger.record(f"旧ファイルを退避しました: {target} -> {destination}")
    retired_batches = [
        name for name in ("trial_setup.bat", "admission_import.bat", "app_start.bat")
        if name in present_files
    ]
    if retired_batches:
        say(f"      旧バージョンのバッチを退避しました（{'、'.join(retired_batches)}）。")
    say(f"      旧構成のファイルを退避しました（フォルダ {len(present_dirs)} 個、ファイル {len(present_files)} 個）。")
    if _logger is not None:
        _logger.record(f"以前のファイルの退避先: {archive_dir}")
    finish_stage("以前の設定とファイルを整理しました")


def ensure_trial_settings(v: dict[str, str]) -> None:
    """プログラムで決められる既定値を補い、人間にしか決められない i-MEDIC 接続先だけを揃える。"""
    if not v.get("APP_PORT"):
        v["APP_PORT"] = DEFAULT_APP_PORT
    if not PRODUCTION and PRODUCTION_ENV.exists() and v["APP_PORT"] == DEFAULT_APP_PORT:
        v["APP_PORT"] = TRIAL_APP_PORT_BESIDE_PRODUCTION
        v.pop("TRIAL_APP_URL", None)
    try:
        int(v["APP_PORT"])
    except ValueError:
        fail(
            f"APP_PORT must be a number: {v['APP_PORT']}",
            display_message="APP_PORT の設定が不正です。esona.log を確認してください。",
        )
    if not v.get("TRIAL_APP_BIND_HOST"):
        v["TRIAL_APP_BIND_HOST"] = DEFAULT_BIND_HOST
    if not v.get("IMEDIC_DB_PORT"):
        v["IMEDIC_DB_PORT"] = DEFAULT_IMEDIC_PORT
    if not v.get("IMEDIC_DB_HOST"):
        v["IMEDIC_DB_HOST"] = ask("i-MEDIC データベースのホスト名またはIPアドレス")
    if not v.get("IMEDIC_DB_HOST"):
        fail(
            "The i-MEDIC database host is required.",
            display_message="i-MEDICの接続先を入力してください。",
        )


def connect_until_ok(
    v: dict[str, str],
    prefix: str,
    what: str,
    *,
    dbname: str | None = None,
    options: str | None = None,
):
    """v（.env の値）の接続情報でつなぐ。断られたら理由を示し、違っている項目だけを聞き直す。"""
    import psycopg2
    from app.db.connect_error import DATABASE, PASSWORD, USER, explain

    if not v.get(f"{prefix}_USER"):
        v[f"{prefix}_USER"] = ask(f"{what} のユーザー名")
    if f"{prefix}_PASSWORD" not in v:
        v[f"{prefix}_PASSWORD"] = ask(f"{what}（ユーザー名 {v[f'{prefix}_USER']}）のパスワード", secret=True)
    while True:
        host, port, user = v[f"{prefix}_HOST"], int(v[f"{prefix}_PORT"]), v[f"{prefix}_USER"]
        name = dbname or v[f"{prefix}_NAME"]
        try:
            return psycopg2.connect(
                host=host, port=port, user=user, password=v[f"{prefix}_PASSWORD"],
                dbname=name, connect_timeout=10, options=options,
            )
        except (psycopg2.OperationalError, UnicodeDecodeError) as e:
            caught_error = e
            problem = explain(e, what=what, host=host, port=port, user=user, dbname=name)
        if _logger is not None:
            _logger.record(f"{what}への接続に失敗しました: {problem.message}")
        if problem.kind == PASSWORD:
            say("      パスワードを確認できませんでした。もう一度入力してください。")
            v[f"{prefix}_PASSWORD"] = ask(f"{what}（ユーザー名 {user}）の正しいパスワード", secret=True)
        elif problem.kind == USER:
            say("      ユーザー名を確認できませんでした。正しい内容を入力してください。")
            v[f"{prefix}_USER"] = ask(f"{what} の正しいユーザー名")
            v[f"{prefix}_PASSWORD"] = ask(f"{what}（ユーザー名 {v[f'{prefix}_USER']}）のパスワード", secret=True)
        elif problem.kind == DATABASE and dbname is None:
            say("      データベース名を確認できませんでした。正しい内容を入力してください。")
            v[f"{prefix}_NAME"] = ask(f"{what} の正しいデータベース名")
        else:
            raise SetupError(
                f"{what} に接続できませんでした。\n{problem.message}",
                display_message=(
                    "データベースに接続できませんでした。入力した接続先と施設内の接続状態を確認してください。"
                    "詳細は esona.log を確認してください。"
                ),
            ) from caught_error
        say("      もう一度接続を確認します。")


def _try_existing_app_db(v: dict[str, str]) -> bool:
    """既存の .env の APP_DB 設定でそのまま接続できれば True を返す。"""
    required = ("APP_DB_HOST", "APP_DB_PORT", "APP_DB_NAME", "APP_DB_USER")
    if not all(v.get(k) for k in required) or "APP_DB_PASSWORD" not in v:
        return False
    import psycopg2

    try:
        conn = psycopg2.connect(
            host=v["APP_DB_HOST"],
            port=int(v["APP_DB_PORT"]),
            user=v["APP_DB_USER"],
            password=v["APP_DB_PASSWORD"],
            dbname=v["APP_DB_NAME"],
            connect_timeout=10,
        )
        conn.close()
        return True
    except (psycopg2.OperationalError, UnicodeDecodeError, ValueError):
        return False


def run_with_heartbeat(cmd: list[str], timeout: int) -> int:
    t0 = time.monotonic()
    last = [t0]
    proc = subprocess.Popen(
        cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        env={**os.environ, "PYTHONUTF8": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
    )
    stop = threading.Event()

    def watch() -> None:
        while not stop.wait(1):
            if time.monotonic() - t0 > timeout:
                proc.kill()
                return
            if time.monotonic() - last[0] >= HEARTBEAT_SEC:
                if _logger is not None:
                    _logger.record(f"Python パッケージをインストール中です（経過 {time.monotonic() - t0:.0f} 秒）")
                last[0] = time.monotonic()

    threading.Thread(target=watch, daemon=True).start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip() and _logger is not None:
                _logger.record(f"[pip install] {line.rstrip()}")
            last[0] = time.monotonic()
        code = proc.wait()
    finally:
        stop.set()
    return -1 if time.monotonic() - t0 > timeout else code


def find_postgresql() -> tuple[str, int]:
    """Windows のサービス設定から PostgreSQL を探し、(サービス名, ポート) を返す。読むだけ。"""
    try:
        import winreg
    except ImportError:
        fail(
            "PostgreSQL service discovery is available only on Windows.",
            display_message="このサーバーで PostgreSQL サービスを確認できませんでした。",
        )
    if os.environ.get("ESONA_PG_PORT"):  # 開発機での試験用（開発機の PostgreSQL はサービスではない）
        return "（試験用の指定）", int(os.environ["ESONA_PG_PORT"])
    found = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services") as root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            if not name.lower().startswith("postgresql"):
                continue
            try:
                with winreg.OpenKey(root, name) as k:
                    image = winreg.QueryValueEx(k, "ImagePath")[0]
            except OSError:
                continue
            found.append((name, image))
    if not found:
        fail(
            "No PostgreSQL service was found on this machine.",
            display_message="PostgreSQL サービスが見つかりません。",
        )
    for name, image in found:
        if _logger is not None:
            _logger.record(f"見つけたデータベースサービス: {name} {image}")
    version_marker = f"\\postgresql\\{PG_MAJOR}\\".casefold()
    matching_services = [
        (name, image) for name, image in found
        if version_marker in image.replace("/", "\\").casefold()
    ]
    if len(matching_services) != 1:
        fail(
            f"Expected one PostgreSQL {PG_MAJOR} service, found {len(matching_services)}.",
            display_message="PostgreSQL サービスの特定に失敗しました。esona.log を確認してください。",
        )
    name, image = matching_services[0]
    if _logger is not None:
        _logger.record(f"使用するデータベースサービス: {name}")
    m = re.search(r'-D\s+"([^"]+)"', image) or re.search(r"-D\s+(\S+)", image)
    if not m:
        fail(
            "Could not read the PostgreSQL data directory from its service configuration.",
            display_message="PostgreSQL のデータディレクトリを確認できませんでした。",
        )
    conf = Path(m.group(1)) / "postgresql.conf"
    try:
        text = conf.read_text(encoding="utf-8", errors="replace")
    except OSError:
        fail(
            f"Could not read PostgreSQL configuration: {conf}",
            display_message="postgresql.conf を読み取れませんでした。",
        )
    pm = re.search(r"^\s*port\s*=\s*(\d+)", text, re.M)
    if pm:
        port = int(pm.group(1))
        if _logger is not None:
            _logger.record(f"データベース設定のポート: {conf} -> {port}")
    else:
        port = 5432
        if _logger is not None:
            _logger.record(f"データベース設定の既定ポート: {conf} -> {port}")
    return name, port


def port_in_use(host: str, port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind((host, port))
        except OSError:
            return True
    return False


def _archive_target(root: Path, member_name: str) -> Path:
    target = (root / member_name).resolve()
    resolved_root = root.resolve()
    if target != resolved_root and resolved_root not in target.parents:
        raise ValueError("アーカイブに展開先の外を指す項目があります。")
    return target


def _verify_access_runtime(python_exe: Path) -> bool:
    if not python_exe.is_file():
        return False
    try:
        result = subprocess.run(
            [str(python_exe), "-c", "import struct, pyodbc; print(struct.calcsize('P') * 8)"],
            cwd=HERE,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == "32"


def access_runtime_ready(runtime_root: Path | None = None) -> bool:
    """Return whether the existing local runtime is a working 32-bit Python with pyodbc."""
    runtime = ACCESS_RUNTIME if runtime_root is None else runtime_root
    return _verify_access_runtime(runtime / "python.exe")


def _extract_access_runtime(
    runtime_stage: Path = ACCESS_RUNTIME_STAGE,
    python_archive: Path = ACCESS_PYTHON_ARCHIVE,
    pyodbc_wheel: Path = ACCESS_PYODBC_WHEEL,
) -> None:
    if not python_archive.is_file() or not pyodbc_wheel.is_file():
        fail(
            f"Required Access reader files are missing: {python_archive}, {pyodbc_wheel}",
            display_message="Access 読み取り用の 32 ビット版 Python のファイルが見つかりません。バンドルを確認してください。",
        )

    if runtime_stage.exists():
        shutil.rmtree(runtime_stage)
    runtime_stage.mkdir(parents=True)
    try:
        with zipfile.ZipFile(python_archive) as archive:
            for member in archive.infolist():
                _archive_target(runtime_stage, member.filename)
            archive.extractall(runtime_stage)

        site_packages = runtime_stage / "Lib" / "site-packages"
        site_packages.mkdir(parents=True)
        with zipfile.ZipFile(pyodbc_wheel) as wheel:
            for member in wheel.infolist():
                name = member.filename
                platlib_prefix = "pyodbc-5.5.0.data/platlib/"
                if name.startswith(platlib_prefix):
                    relative_name = name.removeprefix(platlib_prefix)
                elif name.startswith("pyodbc-5.5.0.data/"):
                    continue
                else:
                    relative_name = name
                target = _archive_target(site_packages, relative_name)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with wheel.open(member) as source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)

        extension = list(site_packages.glob("pyodbc*.pyd"))
        if not extension or not list(site_packages.glob("msvcp140-*.dll")):
            raise ValueError("pyodbc の 32 ビットパッケージが不完全です。")
        pth = runtime_stage / "python312._pth"
        if not pth.is_file():
            raise ValueError("32ビット Python の検索パス設定が見つかりません。")
        pth.write_text(
            "python312.zip\n.\nLib\\site-packages\n..\\..\nimport site\n",
            encoding="ascii",
        )
        if not _verify_access_runtime(runtime_stage / "python.exe"):
            raise ValueError("32ビット Python または pyodbc を起動できません。")
    except (OSError, zipfile.BadZipFile, ValueError) as error:
        if runtime_stage.exists():
            shutil.rmtree(runtime_stage)
        raise SetupError(
            f"Could not prepare the Access reader runtime: {error}",
            display_message="Access 読み取り用の 32 ビット版 Python の展開に失敗しました。バンドルを確認してください。",
        ) from error


def prepare_access_runtime(runtime_root: Path | None = None, wheels_dir: Path | None = None) -> None:
    """Install and verify the offline 32-bit Access reader under this application."""
    runtime = ACCESS_RUNTIME if runtime_root is None else runtime_root
    wheels = WHEELS if wheels_dir is None else wheels_dir
    runtime_stage = ACCESS_RUNTIME_STAGE if runtime_root is None else runtime.with_name(f"{runtime.name}-staging")
    runtime_backup = ACCESS_RUNTIME_BACKUP if runtime_root is None else runtime.with_name(f"{runtime.name}-previous")
    python_archive = ACCESS_PYTHON_ARCHIVE if wheels_dir is None else wheels / ACCESS_PYTHON_ARCHIVE.name
    pyodbc_wheel = ACCESS_PYODBC_WHEEL if wheels_dir is None else wheels / ACCESS_PYODBC_WHEEL.name

    if _verify_access_runtime(runtime / "python.exe"):
        say("      Access 読み取り用の 32 ビット版 Python はインストール済みです。")
        return

    say("      Access 読み取り用の 32 ビット版 Python を展開しています。")
    _extract_access_runtime(runtime_stage, python_archive, pyodbc_wheel)
    if runtime_backup.exists():
        shutil.rmtree(runtime_backup)
    if runtime.exists():
        runtime.replace(runtime_backup)
    try:
        runtime_stage.replace(runtime)
    except OSError:
        if runtime_backup.exists() and not runtime.exists():
            runtime_backup.replace(runtime)
        raise

    if not _verify_access_runtime(runtime / "python.exe"):
        shutil.rmtree(runtime)
        if runtime_backup.exists():
            runtime_backup.replace(runtime)
        fail(
            f"Could not start the Access reader runtime: {runtime / 'python.exe'}",
            display_message="Access 読み取り用の 32 ビット版 Python の検証に失敗しました。esona.log を確認してください。",
        )
    if runtime_backup.exists():
        shutil.rmtree(runtime_backup)
    say("      Access 読み取り用の 32 ビット版 Python の準備が完了しました。")


def prepare_python_packages(
    *,
    lib_dir: Path | None = None,
    wheels_dir: Path | None = None,
    requirements_file: Path | None = None,
    force: bool = False,
) -> None:
    """必要なときだけ wheels から Python パッケージを lib へインストールする。"""
    target_lib = LIB if lib_dir is None else lib_dir
    source_wheels = WHEELS if wheels_dir is None else wheels_dir
    req_file = (HERE / "requirements.txt") if requirements_file is None else requirements_file

    if not force and ((target_lib / "fastapi").exists() and (target_lib / "psycopg2").exists()
            and any(target_lib.glob("pyodbc*.pyd"))):
        say("      Python パッケージはインストール済みです。")
        return

    say("      Python パッケージをインストールしています。時間がかかることがあります。")
    pip_wheels = sorted(source_wheels.glob("pip-*.whl"))
    if not pip_wheels:
        fail(
            f"Offline package installer is missing from {source_wheels}",
            display_message="wheels フォルダに pip の wheel が見つかりません。バンドルを確認してください。",
        )
    code = run_with_heartbeat(
        [sys.executable, str(pip_wheels[-1] / "pip"), "install", "--no-index", "--find-links", str(source_wheels),
         "--target", str(target_lib), "--no-warn-script-location", "--progress-bar", "off",
         "-r", str(req_file)],
        INSTALL_TIMEOUT_SEC,
    )
    if code != 0:
        fail(
            f"Dependency installation failed with exit code {code}.",
            display_message="Python パッケージのインストールに失敗しました。esona.log を確認してください。",
        )


def ensure_app_database(v: dict[str, str]) -> None:
    """独自データ用 DB の作成と接続確認を行う。すでに接続できるなら検索と作成を飛ばす。"""
    if _try_existing_app_db(v):
        say("      アプリ用DBへの接続を確認しました。")
        return

    if not v.get("APP_DB_HOST"):
        v["APP_DB_HOST"] = "127.0.0.1"
    if not v.get("APP_DB_PORT"):
        _service, app_port = find_postgresql()
        v["APP_DB_PORT"] = str(app_port)
    if not v.get("APP_DB_NAME"):
        v["APP_DB_NAME"] = APP_DB_NAME
    if not v.get("APP_DB_USER"):
        v["APP_DB_USER"] = ask("アプリ用DBのユーザー名", default="postgres")

    from psycopg2 import sql

    conn = connect_until_ok(v, "APP_DB", "アプリ用DB", dbname="postgres")
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            version = cur.fetchone()[0].split(",")[0]
            if _logger is not None:
                _logger.record(f"アプリ用DBの接続先: {version}")
            if not version.startswith(f"PostgreSQL {PG_MAJOR}."):
                fail(
                    f"Connected database version does not match PostgreSQL {PG_MAJOR}: {version}",
                    display_message="アプリ用DBのバージョンが合いません。esona.log を確認してください。変更は行っていません。",
                )
            db_name = v["APP_DB_NAME"]
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            if cur.fetchone():
                say("      既存のアプリ用DBを使用します。")
            else:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
                say("      アプリ用DBを作成しました。")
    finally:
        conn.close()
    connect_until_ok(v, "APP_DB", "アプリ用DB").close()
    say("      アプリ用DBへの接続を確認しました。")


def missing_facility_settings() -> dict[str, str]:
    """facility.env（一式に同梱された施設固有の設定）から、.env に無い対象キーの値を返す。読むだけ。"""
    from dotenv import dotenv_values

    if not FACILITY_SETTINGS.is_file():
        return {}
    source = dotenv_values(FACILITY_SETTINGS, encoding="utf-8-sig", interpolate=False)
    current = dotenv_values(ENV, encoding="utf-8-sig") if ENV.is_file() else {}
    return {
        key: value
        for key in FACILITY_SETTING_KEYS
        if (value := source.get(key)) and not current.get(key)
    }


def save_facility_settings(values: dict[str, str]) -> None:
    """missing_facility_settings で見つけた値を .env へ書く。引用符の付け方は dotenv に任せる。"""
    from dotenv import set_key

    for key, value in values.items():
        # 単一引用符で書く（dotenv は単一引用符の中を展開しない）。値は facility.env の文字どおりになる。
        set_key(ENV, key, value, quote_mode="always", encoding="utf-8")
        if _logger is not None:
            _logger.record(f"施設固有の設定を .env に補いました: {key}")


def _apply_env_to_process(v: dict[str, str]) -> None:
    from dotenv import dotenv_values

    for key, value in v.items():
        os.environ[key] = value
    if ENV.is_file():
        saved = dotenv_values(ENV, encoding="utf-8-sig")
        for key in FACILITY_SETTING_KEYS:
            if saved.get(key) is not None:
                os.environ[key] = saved[key]


def _display_url(settings: dict[str, str]) -> str:
    if settings.get("TRIAL_APP_URL"):
        return settings["TRIAL_APP_URL"]
    port = settings["APP_PORT"]
    bind_host = settings.get("TRIAL_APP_BIND_HOST", DEFAULT_BIND_HOST)
    if bind_host not in ("0.0.0.0", "::", ""):
        return f"http://{bind_host}:{port}/"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((settings.get("IMEDIC_DB_HOST", "10.0.0.1"), 5432))
            local_ip = sock.getsockname()[0]
            if local_ip and not local_ip.startswith("127."):
                return f"http://{local_ip}:{port}/"
    except OSError:
        pass
    return f"http://<このサーバーのIP>:{port}/"


def _ensure_import_paths() -> None:
    for path in (str(HERE), str(LIB)):
        if path not in sys.path:
            sys.path.insert(0, path)
    importlib.invalidate_caches()


def prepare_and_check(*, run_migrations: bool = True) -> dict[str, str]:
    """パッケージ準備・設定確認・両DB接続・DBスキーマ更新・ポート確認をまとめて行う。"""
    say("アプリの起動準備を始めます。")
    if _logger is not None:
        _logger.record(f"起動する場所: {HERE}")
        _logger.record(f"使用する Python: {sys.executable}（{sys.version.split()[0]}）")
    set_stage("Python 3.12 の確認", display_stage="Python 3.12 を確認しています")
    if sys.version_info[:2] != (3, 12):
        fail(
            f"Python 3.12 is required, current version is {sys.version.split()[0]}.",
            display_message="Python 3.12 が見つかりません。",
        )
    finish_stage("Python 3.12 を確認しました")

    migrate_legacy_layout()

    set_stage("Python パッケージの確認", display_stage="Python パッケージを確認・インストールしています")
    prepare_python_packages()
    finish_stage("Python パッケージを確認しました")

    set_stage("Access 読み取り用の 32 ビット版 Python の確認", display_stage="Access 読み取り用の 32 ビット版 Python を確認・準備しています")
    prepare_access_runtime()
    finish_stage("Access 読み取り用の 32 ビット版 Python を確認しました")
    _ensure_import_paths()

    set_stage("設定の確認", display_stage="保存済みの設定を確認しています")
    v = read_env()
    before = dict(v)
    if PRODUCTION and not ENV.exists():
        trial_env = HERE / ".env"
        if not trial_env.is_file():
            fail(
                f"Trial settings are required to create production settings: {trial_env}",
                display_message="先にメニューの「trial を起動」で設定を済ませてください。",
            )
        from dotenv import dotenv_values

        v = initial_production_settings(
            {k: x for k, x in dotenv_values(trial_env, encoding="utf-8-sig", interpolate=False).items() if x is not None}
        )
        say("      本番の設定を、trial の設定をもとに作成します。")
    elif not ENV.exists():
        say("      保存済みの .env が見つかりません。初回設定の入力をお願いします。")
        say(
            f"      以前の .env が残っている場合は、{ENV.parent} に戻すと入力は不要です。"
            "このターミナルを閉じてもう一度起動してください。新しく設定する場合は、続けて表示される項目を入力してください。"
        )
        if _logger is not None:
            _logger.record(f"設定ファイルが見つかりません: {ENV}")
    elif v:
        say("      保存済みの設定を使います。不足している項目だけ入力してください。")
    ensure_trial_settings(v)
    finish_stage("保存済みの設定を確認しました")

    set_stage("アプリ用DBの準備と接続確認", display_stage="アプリ用DBを準備・確認しています")
    ensure_app_database(v)
    finish_stage("アプリ用DBを準備・確認しました")

    set_stage("i-MEDICへの接続確認", display_stage="i-MEDICへの接続を確認しています")
    if not (v.get("IMEDIC_DB_NAME") and v.get("IMEDIC_DB_USER") and "IMEDIC_DB_PASSWORD" in v):
        say("      i-MEDICに接続するときの情報を入力してください。")
    if not v.get("IMEDIC_DB_NAME"):
        v["IMEDIC_DB_NAME"] = ask("i-MEDIC のデータベース名")
    conn = connect_until_ok(v, "IMEDIC_DB", "i-MEDIC", options=IMEDIC_OPTIONS)
    conn.set_session(readonly=True, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            if _logger is not None:
                _logger.record(f"i-MEDICの接続先: {cur.fetchone()[0].split(',')[0]}")
    finally:
        conn.close()
    say("      i-MEDICへの接続を確認しました。")
    finish_stage("i-MEDICへの接続を確認しました")

    set_stage("設定ファイルの保存", display_stage="設定を保存しています")
    if v != before or not ENV.exists():
        write_env(v)
    save_facility_settings(missing_facility_settings())

    _apply_env_to_process(v)
    finish_stage("設定を保存しました")

    if run_migrations:
        set_stage("アプリ用DBのスキーマ更新", display_stage="アプリ用DBのスキーマを更新しています")
        from app import db

        db.init_app_db()
        say("      アプリ用DBのスキーマを更新しました。")
        finish_stage("アプリ用DBのスキーマを更新しました")

    set_stage("待受ポートの確認", display_stage="待受ポートを確認しています")
    app_port = int(v["APP_PORT"])
    bind_host = v["TRIAL_APP_BIND_HOST"]
    if port_in_use(bind_host, app_port):
        fail(
            f"Port {app_port} is already in use.",
            display_message="アプリはすでに起動しているか、別のプロセスがポートを使用しています。"
            "先に起動したターミナルを確認してください。",
        )
    finish_stage("待受ポートを確認しました")
    return v


def check() -> None:
    """既存の呼び出し互換用: DB接続とポートの空きを確認する（パッケージがある前提）。"""
    if not (LIB / "fastapi").exists():
        fail(
            f"Application dependencies were not found in {LIB}.",
            display_message="アプリの準備ができていません。メニューの「trial を起動」を実行してください。",
        )
    if not ENV.exists():
        fail(
            f"Settings file is missing: {ENV}",
            display_message="保存済みの設定がありません。メニューの「trial を起動」を実行してください。",
        )
    _ensure_import_paths()
    set_stage("データベース接続の確認", display_stage="起動前にデータベースへの接続を確認しています")
    v = read_env()
    before = dict(v)
    ensure_trial_settings(v)
    connect_until_ok(v, "APP_DB", "アプリ用DB").close()
    say("      アプリ用DBへの接続を確認しました。")
    connect_until_ok(v, "IMEDIC_DB", "i-MEDIC", options=IMEDIC_OPTIONS).close()
    say("      i-MEDICへの接続を確認しました。")
    if v != before:
        write_env(v)
    save_facility_settings(missing_facility_settings())
    app_port = int(v["APP_PORT"])
    if port_in_use(v["TRIAL_APP_BIND_HOST"], app_port):
        fail(
            f"Port {app_port} is already in use.",
            display_message="アプリはすでに起動しているか、別のプロセスがポートを使用しています。"
            "先に起動したターミナルを確認してください。",
        )
    finish_stage("起動前の確認が終わりました")


def main() -> None:
    prepare_and_check(run_migrations=True)
    say()
    say("起動準備ができました。アプリを起動するときは、メニューの「trial を起動」を押してください。")


def _sanitize_stream_line(line: str, secrets: list[str]) -> str:
    cleaned = re.sub(r"DETAIL:\s*.*", "DETAIL: [保護のため省略]", line)
    cleaned = re.sub(
        r"(psycopg2\.errors\.[A-Za-z0-9_]+|RowRejected):\s*.*",
        r"\1: [保護のため省略]",
        cleaned,
    )
    access_request = re.compile(r'("(?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS)\s+)[^\s]+(\s+HTTP/[^\"]+")')
    cleaned = access_request.sub(r'\1[URLを省略]\2', cleaned)
    return mask_secrets(cleaned, secrets)


def _sanitize_startup_output(lines: deque[str], secrets: list[str] | None = None) -> list[str]:
    active_secrets = secrets if secrets is not None else (_logger._secrets() if _logger is not None else [])
    return [_sanitize_stream_line(line, active_secrets) for line in lines]


def _run_uvicorn(command: list[str], *, cwd: Path, env: dict[str, str], url: str) -> int:
    proc = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    startup_lines: deque[str] = deque(maxlen=80)
    stderr_lines: deque[str] = deque(maxlen=120)
    error_lines: deque[str] = deque(maxlen=120)
    ready = threading.Event()
    ready_lock = threading.Lock()
    error_reported = threading.Event()
    error_lock = threading.Lock()
    secrets = _logger._secrets() if _logger is not None else []

    def mark_ready() -> None:
        with ready_lock:
            if ready.is_set():
                return
            finish_stage("アプリを起動できました")
            say("アプリを利用できます。")
            say(f"職員端末で次のURLを開いてください: {url}")
            say("このターミナルは閉じないでください。")
            ready.set()

    def capture_line(line: str) -> None:
        safe_line = _sanitize_stream_line(line, secrets)
        if _logger is not None:
            _logger.record(f"[アプリ] {safe_line}")
        if line.lstrip().startswith("ERROR:"):
            error_lines.append(safe_line)
            with error_lock:
                if not error_reported.is_set():
                    say("[エラー] アプリでエラーが発生しました。詳細は esona.log を確認してください。")
                    error_reported.set()
        if not ready.is_set():
            startup_lines.append(safe_line)
        if "Uvicorn running on" in line:
            mark_ready()

    def read_stdout() -> None:
        if proc.stdout is None:
            return
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            capture_line(line)

    def read_stderr() -> None:
        if proc.stderr is None:
            return
        for raw_line in proc.stderr:
            line = raw_line.rstrip("\r\n")
            safe_line = _sanitize_stream_line(line, secrets)
            stderr_lines.append(safe_line)
            capture_line(line)

    threads = [
        threading.Thread(target=read_stdout, daemon=True),
        threading.Thread(target=read_stderr, daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        for thread in threads:
            thread.join()
        code = proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise
    if code != 0:
        combined = list(stderr_lines) or list(error_lines) or list(startup_lines)
        excerpt = "\n".join(combined)
        detail = f"\nエラー出力:\n{excerpt}" if excerpt else ""
        prefix = "The application failed to start" if not ready.is_set() else "The application stopped unexpectedly"
        display_message = (
            "アプリを起動できませんでした。もう一度起動してください。解決しない場合は、esona.log を確認してください。"
            if not ready.is_set()
            else "アプリが停止しました。もう一度起動してください。解決しない場合は、esona.log を確認してください。"
        )
        raise SetupError(f"{prefix} (exit code {code}).{detail}", display_message=display_message)
    if not ready.is_set():
        raise SetupError(
            "The application exited before it started accepting requests.",
            display_message="uvicorn がリクエスト受付前に終了しました。esona.log を確認してください。",
        )
    return 0


def start(*, run_setup: bool = True) -> None:
    settings = prepare_and_check(run_migrations=True) if run_setup else (check() or read_env())
    app_port = settings["APP_PORT"]
    bind_host = settings["TRIAL_APP_BIND_HOST"]
    url = _display_url(settings)
    set_stage("アプリの起動", display_stage="アプリを起動しています")
    if _logger is not None:
        _logger.record(f"職員端末向けURL: {url}")
        _logger.record(f"ログファイル: {LOG}")
    python_path = os.pathsep.join(
        path for path in (str(LIB), str(HERE), os.environ.get("PYTHONPATH", "")) if path
    )
    environment = {
        **os.environ, "PYTHONPATH": python_path, "PYTHONUTF8": "1",
        "ESONA_ENV_FILE": str(ENV), "ESONA_ENVIRONMENT": "production" if PRODUCTION else "trial",
    }
    command = [
        sys.executable, "-m", "uvicorn", "app.main:app",
        "--host", bind_host, "--port", app_port,
    ]
    raise SystemExit(_run_uvicorn(command, cwd=HERE, env=environment, url=url))


def run_cli(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    global _logger
    args = sys.argv[1:] if argv is None else argv
    resolved_log = LOG if log_path is None else log_path
    if "--production" in args:
        use_production()
    os.environ["ESONA_ENV_FILE"] = str(ENV)
    batch = "production_start・本番" if PRODUCTION else "trial_start・trial"
    label = f"アプリの起動準備・起動 ({batch})" if "--start" in args or "--check" not in args else "接続確認"
    with BatchLogger(label, resolved_log, app_root=HERE) as logger:
        _logger = logger
        try:
            if "--check" in args:
                check()
            elif "--start" in args:
                start()
            else:
                main()
            return 0
        except KeyboardInterrupt:
            say()
            say("起動準備を中断しました。必要な入力を確認し、もう一度起動してください。")
            return 1
        except SetupError as error:
            logger.record_failure(error, display_message=error.display_message or _failure_for_stage())
            return 1
        except (RuntimeError, OSError) as error:
            logger.record_failure(error, display_message=_failure_for_stage())
            return 1
        except Exception as error:  # noqa: BLE001
            logger.record_failure(
                error,
                display_message=_failure_for_stage(),
            )
            return 1
        finally:
            _logger = None


if __name__ == "__main__":
    raise SystemExit(run_cli())
