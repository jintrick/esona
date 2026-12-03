"""本番試用の準備と起動。trial_start.bat から実行する。インターネットには出ない。

必要なときだけ部品と32ビット Access ランタイムを用意し、両DBへの接続確認・表の更新を行ってから
アプリを起動する。2回目以降は済んでいる準備を飛ばしてすぐ起動する。
"""
from __future__ import annotations

import datetime as dt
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

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from app.batch_log import BatchLogger, default_log_dir, default_log_path, mask_secrets  # noqa: E402

LIB = HERE / "lib"
WHEELS = HERE / "wheels"
ENV = HERE / ".env"
LOG_DIR = default_log_dir(HERE)
LOG = default_log_path(HERE)
APP_DB_NAME = "resona_app_trial"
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
)

_logger: BatchLogger | None = None


class SetupError(RuntimeError):
    """準備・確認・起動のいずれかの段階で停止した。"""


def say(msg: str = "") -> None:
    if _logger is not None:
        _logger.say(msg)
    else:
        print(msg, flush=True)


def set_stage(stage: str, *, heartbeat: bool = True) -> None:
    if _logger is not None:
        _logger.set_stage(stage, heartbeat=heartbeat)


def fail(msg: str) -> None:
    raise SetupError(msg)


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
        hint = f"（Enter だけなら {default}）" if default and not secret else ""
        try:
            value = input(f"      {label}{hint}: ")
        except EOFError as error:
            raise SetupError(f"「{label}」の入力を受け取れませんでした。") from error
    value = value.strip() or default
    if _logger is not None:
        _logger.record(f"      {label}: {'****' if secret else value}")
    return value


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
        ENV.replace(ENV.with_name(".env.bak"))
        say("      前の .env は .env.bak に残しました。")
    lines = ["# trial_setup.py が作った設定。"]
    lines.extend(f"{key}={value}" for key, value in v.items())
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    say(f"      {ENV} に保存しました。次からは聞きません。")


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

    set_stage("旧配置の引き継ぎと退避")
    say("旧配置のファイルを新しい配置へ引き継ぎ、退避します。")

    legacy_env = app_home / ".env"
    if legacy_env.is_file() and not ENV.exists():
        shutil.copy2(legacy_env, ENV)
        say("      前の .env を新しい設定場所へ引き継ぎました。")

    legacy_bak = app_home / ".env.bak"
    new_bak = ENV.with_name(".env.bak")
    if legacy_bak.is_file() and not new_bak.exists():
        shutil.copy2(legacy_bak, new_bak)

    for legacy_log_name in ("setup.log", "import.log"):
        legacy_log = app_home / legacy_log_name
        if legacy_log.is_file() and _logger is not None:
            _logger.record(f"--- 旧 {legacy_log_name} からの引き継ぎ ---")
            for line in legacy_log.read_text(encoding="utf-8", errors="replace").splitlines():
                _logger.record(line)
            _logger.record(f"--- 旧 {legacy_log_name} ここまで ---")
            say(f"      前の {legacy_log_name} を記録ファイルへ引き継ぎました。")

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
            _logger.record(f"      退避（旧フォルダ）: {name} -> {destination}")
    for name in present_files:
        target = app_home / name
        destination = archive_dir / name
        shutil.move(str(target), str(destination))
        if _logger is not None:
            _logger.record(f"      退避（旧ファイル）: {name} -> {destination}")
    say(f"      旧配置のファイルを {archive_dir} へ退避しました。")


def ensure_trial_settings(v: dict[str, str]) -> None:
    """プログラムで決められる既定値を補い、人間にしか決められない i-MEDIC 接続先だけを揃える。"""
    if not v.get("APP_PORT"):
        v["APP_PORT"] = DEFAULT_APP_PORT
    try:
        int(v["APP_PORT"])
    except ValueError:
        fail("アプリの待受ポート番号（APP_PORT）は数字で指定してください。")
    if not v.get("TRIAL_APP_BIND_HOST"):
        v["TRIAL_APP_BIND_HOST"] = DEFAULT_BIND_HOST
    if not v.get("IMEDIC_DB_PORT"):
        v["IMEDIC_DB_PORT"] = DEFAULT_IMEDIC_PORT
    if not v.get("IMEDIC_DB_HOST"):
        v["IMEDIC_DB_HOST"] = ask("i-MEDIC データベースのホスト名またはIPアドレス")
    if not v.get("IMEDIC_DB_HOST"):
        fail("i-MEDIC データベースの接続先が必要です。")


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
        say()
        for line in problem.message.splitlines():
            say(f"      [つながりません] {line}")
        if problem.kind == PASSWORD:
            v[f"{prefix}_PASSWORD"] = ask(f"{what}（ユーザー名 {user}）の正しいパスワード", secret=True)
        elif problem.kind == USER:
            v[f"{prefix}_USER"] = ask(f"{what} の正しいユーザー名")
            v[f"{prefix}_PASSWORD"] = ask(f"{what}（ユーザー名 {v[f'{prefix}_USER']}）のパスワード", secret=True)
        elif problem.kind == DATABASE and dbname is None:
            v[f"{prefix}_NAME"] = ask(f"{what} の正しいデータベース名")
        else:
            raise SetupError(f"{what} に接続できませんでした。\n{problem.message}") from caught_error
        say("      もう一度つないでみます。（やめるときは、この窓を閉じます）")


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
                say(f"      …作業中です（経過 {time.monotonic() - t0:.0f} 秒）")
                last[0] = time.monotonic()

    threading.Thread(target=watch, daemon=True).start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip() and not line.startswith(("Processing", "Looking in")):
                say("      " + line.rstrip())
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
        fail("PostgreSQL のサービスを探すには Windows が必要です。")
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
        fail("この機械に PostgreSQL のサービスが見つかりません。")
    for name, image in found:
        say(f"      見つけたサービス: {name}  {image}")
    version_marker = f"\\postgresql\\{PG_MAJOR}\\".casefold()
    matching_services = [
        (name, image) for name, image in found
        if version_marker in image.replace("/", "\\").casefold()
    ]
    if len(matching_services) != 1:
        fail(f"PostgreSQL {PG_MAJOR} のサービスを1つに特定できません（{len(matching_services)} 個）。何も変更していません。")
    name, image = matching_services[0]
    say(f"      使うサービス: {name}")
    m = re.search(r'-D\s+"([^"]+)"', image) or re.search(r"-D\s+(\S+)", image)
    if not m:
        fail("サービスの設定からデータの場所を読み取れず、ポートを確かめられません。何も変更していません。")
    conf = Path(m.group(1)) / "postgresql.conf"
    try:
        text = conf.read_text(encoding="utf-8", errors="replace")
    except OSError:
        fail(f"設定ファイル {conf} を読めず、ポートを確かめられません。何も変更していません。")
    pm = re.search(r"^\s*port\s*=\s*(\d+)", text, re.M)
    if pm:
        port = int(pm.group(1))
        say(f"      設定ファイル {conf} にポート {port} と書かれています。")
    else:
        port = 5432
        say(f"      設定ファイル {conf} にポートの指定が無いので、PostgreSQL の既定値 {port} です。")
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
        fail("wheels に32ビット Python と pyodbc がありません。持ち込んだ一式を確認してください。")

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
            raise ValueError("pyodbc の32ビット部品が不完全です。")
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
        raise SetupError(f"32ビット Python の準備に失敗しました。配布一式の wheels を確認してください。\n{error}") from error


def prepare_access_runtime(runtime_root: Path | None = None, wheels_dir: Path | None = None) -> None:
    """Install and verify the offline 32-bit Access reader under this application."""
    runtime = ACCESS_RUNTIME if runtime_root is None else runtime_root
    wheels = WHEELS if wheels_dir is None else wheels_dir
    runtime_stage = ACCESS_RUNTIME_STAGE if runtime_root is None else runtime.with_name(f"{runtime.name}-staging")
    runtime_backup = ACCESS_RUNTIME_BACKUP if runtime_root is None else runtime.with_name(f"{runtime.name}-previous")
    python_archive = ACCESS_PYTHON_ARCHIVE if wheels_dir is None else wheels / ACCESS_PYTHON_ARCHIVE.name
    pyodbc_wheel = ACCESS_PYODBC_WHEEL if wheels_dir is None else wheels / ACCESS_PYODBC_WHEEL.name

    if _verify_access_runtime(runtime / "python.exe"):
        say("      Access読み取り用の32ビット Python は準備済みです。")
        return

    say("      Access読み取り用の32ビット Python を用意しています。")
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
        fail("配置した32ビット Python を起動できませんでした。")
    if runtime_backup.exists():
        shutil.rmtree(runtime_backup)
    say("      完了")


def prepare_python_packages() -> None:
    """必要なときだけ wheels から Python 部品を lib へ導入する。"""
    if ((LIB / "fastapi").exists() and (LIB / "psycopg2").exists()
            and any(LIB.glob("pyodbc*.pyd"))):
        say("      アプリ用の部品は準備済みです。")
        return

    say("      アプリ用の部品を用意しています（インターネットは使いません。30秒〜1分）。")
    pip_wheels = sorted(WHEELS.glob("pip-*.whl"))
    if not pip_wheels:
        fail("wheels フォルダに pip が見つかりません。持ち込んだフォルダを丸ごと複写し直してください。")
    code = run_with_heartbeat(
        [sys.executable, str(pip_wheels[-1] / "pip"), "install", "--no-index", "--find-links", str(WHEELS),
         "--target", str(LIB), "--no-warn-script-location", "--progress-bar", "off",
         "-r", str(HERE / "requirements.txt")],
        INSTALL_TIMEOUT_SEC,
    )
    if code != 0:
        fail("部品を入れられませんでした。")


def ensure_app_database(v: dict[str, str]) -> None:
    """独自データ用 DB の作成と接続確認を行う。すでに接続できるなら検索と作成を飛ばす。"""
    if _try_existing_app_db(v):
        say("      独自データ用DB: 接続できました（作成済み）。")
        return

    if not v.get("APP_DB_HOST"):
        v["APP_DB_HOST"] = "127.0.0.1"
    if not v.get("APP_DB_PORT"):
        _service, app_port = find_postgresql()
        v["APP_DB_PORT"] = str(app_port)
    if not v.get("APP_DB_NAME"):
        v["APP_DB_NAME"] = APP_DB_NAME
    if not v.get("APP_DB_USER"):
        v["APP_DB_USER"] = ask("PostgreSQL のユーザー名", default="postgres")

    from psycopg2 import sql

    conn = connect_until_ok(v, "APP_DB", "この機械の PostgreSQL", dbname="postgres")
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            version = cur.fetchone()[0].split(",")[0]
            say(f"      接続できました: {version}")
            if not version.startswith(f"PostgreSQL {PG_MAJOR}."):
                fail(f"つながった先が PostgreSQL {PG_MAJOR} ではありません（{version}）。何も変更していません。")
            db_name = v["APP_DB_NAME"]
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            if cur.fetchone():
                say(f"      {db_name} はすでにあるので、そのまま使います。")
            else:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
                say(f"      {db_name} を作りました。")
    finally:
        conn.close()
    connect_until_ok(v, "APP_DB", f"独自データ用DB（{v['APP_DB_NAME']}）").close()
    say("      独自データ用DB: 接続できました。")


def _apply_env_to_process(v: dict[str, str]) -> None:
    for key, value in v.items():
        os.environ[key] = value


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


def prepare_and_check(*, run_migrations: bool = True) -> dict[str, str]:
    """部品準備・設定確認・両DB接続・DB表更新・ポート確認をまとめて行う。"""
    say(f"確認と準備を始めます。場所: {HERE}")
    say(f"使う Python: {sys.executable}（{sys.version.split()[0]}）")
    if sys.version_info[:2] != (3, 12):
        fail("Python 3.12 で実行してください（trial_start.bat から実行します）。")

    migrate_legacy_layout()

    set_stage("部品とAccess読み取り環境の準備")
    prepare_python_packages()
    prepare_access_runtime()
    _ensure_import_paths()

    set_stage("設定の確認")
    v = read_env()
    before = dict(v)
    if v:
        say("      保存済みの .env を使います。足りない項目や通らない項目だけを聞きます。")
    ensure_trial_settings(v)

    set_stage("独自データ用DBの準備と接続確認")
    ensure_app_database(v)

    set_stage("i-MEDICへの接続確認")
    if not (v.get("IMEDIC_DB_NAME") and v.get("IMEDIC_DB_USER") and "IMEDIC_DB_PASSWORD" in v):
        say("      A5M2 で本番に接続するときの設定を入力してください。")
    if not v.get("IMEDIC_DB_NAME"):
        v["IMEDIC_DB_NAME"] = ask("i-MEDIC のデータベース名")
    conn = connect_until_ok(v, "IMEDIC_DB", "i-MEDIC", options=IMEDIC_OPTIONS)
    conn.set_session(readonly=True, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            say(f"      i-MEDIC: つながりました（{cur.fetchone()[0].split(',')[0]}）。")
    finally:
        conn.close()

    set_stage("設定ファイル .env の保存")
    if v != before or not ENV.exists():
        write_env(v)

    _apply_env_to_process(v)

    if run_migrations:
        set_stage("独自データ用DBの表の更新")
        from app import db

        db.init_app_db()
        say("      独自データ用DBの表を最新の状態にしました。")

    set_stage("待受ポートの確認")
    app_port = int(v["APP_PORT"])
    bind_host = v["TRIAL_APP_BIND_HOST"]
    if port_in_use(bind_host, app_port):
        fail(
            f"ポート {app_port} はすでに使われています。アプリがほかの黒い窓で起動したままかもしれません。\n"
            "その窓を閉じてから、もう一度 trial_start.bat を実行してください。"
        )
    return v


def check() -> None:
    """既存の呼び出し互換用: DB接続とポートの空きを確認する（部品がある前提）。"""
    if not (LIB / "fastapi").exists():
        fail("部品が入っていません。trial_start.bat を実行してください。")
    if not ENV.exists():
        fail(".env がありません。trial_start.bat を実行してください。")
    _ensure_import_paths()
    say("起動する前に、データベースにつながるか確かめます。")
    v = read_env()
    before = dict(v)
    ensure_trial_settings(v)
    connect_until_ok(v, "APP_DB", "この機械の PostgreSQL（試用データ用）").close()
    say("      試用データ用DB: つながりました。")
    connect_until_ok(v, "IMEDIC_DB", "i-MEDIC", options=IMEDIC_OPTIONS).close()
    say("      i-MEDIC: つながりました。")
    if v != before:
        write_env(v)
    app_port = int(v["APP_PORT"])
    if port_in_use(v["TRIAL_APP_BIND_HOST"], app_port):
        fail(
            f"ポート {app_port} はすでに使われています。アプリがほかの黒い窓で起動したままかもしれません。\n"
            "その窓を閉じてから、もう一度 trial_start.bat を実行してください。"
        )


def main() -> None:
    prepare_and_check(run_migrations=True)
    say()
    say("準備できました。trial_start.bat を実行すると、アプリが起動します。")


def _sanitize_stream_line(line: str, secrets: list[str]) -> str:
    cleaned = re.sub(r"DETAIL:\s*.*", "DETAIL: [保護のため省略]", line)
    cleaned = re.sub(
        r"(psycopg2\.errors\.[A-Za-z0-9_]+|RowRejected):\s*.*",
        r"\1: [保護のため省略]",
        cleaned,
    )
    return mask_secrets(cleaned, secrets)


def _sanitize_startup_output(lines: deque[str], secrets: list[str] | None = None) -> list[str]:
    active_secrets = secrets if secrets is not None else (_logger._secrets() if _logger is not None else [])
    return [_sanitize_stream_line(line, active_secrets) for line in lines]


def _run_uvicorn(command: list[str], *, cwd: Path, env: dict[str, str]) -> int:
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
    started = threading.Event()
    secrets = _logger._secrets() if _logger is not None else []

    def read_stdout() -> None:
        if proc.stdout is None:
            return
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            print(line, flush=True)
            if not started.is_set():
                startup_lines.append(line)
                if "Application startup complete." in line or "Uvicorn running on" in line:
                    started.set()

    def read_stderr() -> None:
        if proc.stderr is None:
            return
        for raw_line in proc.stderr:
            line = raw_line.rstrip("\r\n")
            print(line, file=sys.stderr, flush=True)
            safe_line = _sanitize_stream_line(line, secrets)
            stderr_lines.append(safe_line)
            if _logger is not None:
                _logger.record(f"[uvicorn stderr] {safe_line}")
            if not started.is_set() and (
                "Application startup complete." in line or "Uvicorn running on" in line
            ):
                started.set()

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
        combined = list(stderr_lines) if stderr_lines else _sanitize_startup_output(startup_lines, secrets)
        excerpt = "\n".join(combined)
        detail = f"\nエラー出力:\n{excerpt}" if excerpt else ""
        prefix = "アプリを起動できませんでした" if not started.is_set() else "アプリが異常終了しました"
        raise SetupError(f"{prefix}（終了コード: {code}）。{detail}")
    return 0


def start(*, run_setup: bool = True) -> None:
    settings = prepare_and_check(run_migrations=True) if run_setup else (check() or read_env())
    app_port = settings["APP_PORT"]
    bind_host = settings["TRIAL_APP_BIND_HOST"]
    url = _display_url(settings)
    set_stage("アプリの起動", heartbeat=False)
    say(f"アプリを起動します。職員端末から {url} を開いてください。")
    say(f"記録ファイル: {LOG}")
    python_path = os.pathsep.join(
        path for path in (str(LIB), str(HERE), os.environ.get("PYTHONPATH", "")) if path
    )
    environment = {**os.environ, "PYTHONPATH": python_path, "PYTHONUTF8": "1"}
    command = [
        sys.executable, "-m", "uvicorn", "app.main:app",
        "--host", bind_host, "--port", app_port,
    ]
    raise SystemExit(_run_uvicorn(command, cwd=HERE, env=environment))


def run_cli(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    global _logger
    args = sys.argv[1:] if argv is None else argv
    resolved_log = LOG if log_path is None else log_path
    label = "アプリの起動準備・起動 (trial_start)" if "--start" in args or "--check" not in args else "接続確認"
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
            say("中断しました。")
            return 1
        except SetupError as error:
            logger.record_failure(error)
            return 1
        except (RuntimeError, OSError) as error:
            logger.record_failure(error)
            return 1
        except Exception as error:  # noqa: BLE001
            logger.record_failure(
                error,
                display_message=f"予期しないエラーが発生しました（{type(error).__name__}）。",
            )
            return 1
        finally:
            _logger = None


if __name__ == "__main__":
    raise SystemExit(run_cli())
