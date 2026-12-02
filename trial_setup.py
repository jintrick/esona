"""本番試用の準備。trial_setup.bat から実行する。インターネットには出ない。

変更するもの:
  - このフォルダの lib（アプリが使う部品。無いときだけ入れる）
  - このフォルダの .env（前の .env があればその値を使い、通らないものだけ聞く。変わったときだけ書き直す）
  - setup.log（この画面の記録。パスワードは残さない）
  - この機械の PostgreSQL に、試用データ用DB resona_app_trial を作る（無いときだけ）
変更しないもの: Windows の設定、Python 本体、ほかのフォルダ、ほかのDB、i-MEDIC（読み取り専用で接続を確かめるだけ）。
新しい実行ファイル（.exe）を作って起動することはしない。

trial_start.bat からは --check を付けて呼ばれる。このときは .env の接続情報で両方のDBにつながるかだけを確かめる。
つながらなければ理由（パスワードが違う、など）を日本語で示し、違っている項目だけを聞き直して .env を書き直す。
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIB = HERE / "lib"
WHEELS = HERE / "wheels"
ENV = HERE / ".env"
LOG = HERE / "setup.log"
STEPS = 6
APP_DB_NAME = "resona_app_trial"
PG_MAJOR = os.environ.get("ESONA_PG_MAJOR", "17")  # 開発機での試験用（開発機は 13）
IMEDIC_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=30000"
DEFAULT_IMEDIC_PORT = "5432"
HEARTBEAT_SEC = 10
INSTALL_TIMEOUT_SEC = 10 * 60
ACCESS_RUNTIME = HERE / "runtime" / "access32"
ACCESS_RUNTIME_STAGE = HERE / "runtime" / "access32-staging"
ACCESS_RUNTIME_BACKUP = HERE / "runtime" / "access32-previous"
ACCESS_PYTHON_ARCHIVE = WHEELS / "python-3.12.10-embed-win32.zip"
ACCESS_PYODBC_WHEEL = WHEELS / "pyodbc-5.5.0-cp312-cp312-win32.whl"
CHECK_MODE = "--check" in sys.argv or "--start" in sys.argv
_log = None


def start_logging() -> None:
    global _log
    _log = open(LOG, "a" if CHECK_MODE else "w", encoding="utf-8")
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")


def say(msg: str = "") -> None:
    line = f"{dt.datetime.now():%H:%M:%S} {msg}" if msg else ""
    print(line, flush=True)
    if _log is not None:
        _log.write(line + "\n")
        _log.flush()


def fail(msg: str) -> None:
    say()
    for line in msg.splitlines():
        say(f"[エラー] {line}")
    say("ここで止めました。この画面の最後の数行を開発担当に伝えてください。")
    sys.exit(1)


def step(n: int, msg: str) -> None:
    say()
    say(f"[{n}/{STEPS}] {msg}")


def ask(label: str, secret: bool = False, default: str = "") -> str:
    """画面で質問する。打った文字は画面に見える（打ち間違いに気づけるように）。setup.log には秘密を残さない。

    開発機での試験用に、環境変数 ESONA_ANSWER_<番号> があればそれを使う。
    """
    ask.n = getattr(ask, "n", 0) + 1
    preset = os.environ.get(f"ESONA_ANSWER_{ask.n}")
    if preset is not None:
        value = preset
        print(f"      {label}: {'****' if secret else value}（試験用の指定）", flush=True)
    else:
        hint = f"（Enter だけなら {default}）" if default and not secret else ""
        value = input(f"      {label}{hint}: ")
    value = value.strip() or default
    if _log is not None:
        _log.write(f"      {label}: {'****' if secret else value}\n")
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


def ensure_trial_settings(v: dict[str, str]) -> None:
    """試用機ごとの接続先と起動先を、保存済み設定か利用者入力からそろえる。"""
    if not v.get("IMEDIC_DB_HOST"):
        v["IMEDIC_DB_HOST"] = ask("i-MEDIC データベースのホスト名またはIPアドレス")
    if not v.get("IMEDIC_DB_HOST"):
        fail("i-MEDIC データベースの接続先が必要です。")
    if not v.get("IMEDIC_DB_PORT"):
        v["IMEDIC_DB_PORT"] = DEFAULT_IMEDIC_PORT
    if not v.get("APP_PORT"):
        v["APP_PORT"] = ask("アプリの待受ポート番号")
    if not v.get("APP_PORT"):
        fail("アプリの待受ポート番号が必要です。")
    try:
        int(v["APP_PORT"])
    except ValueError:
        fail("アプリの待受ポート番号は数字で入力してください。")
    if not v.get("TRIAL_APP_BIND_HOST"):
        v["TRIAL_APP_BIND_HOST"] = ask("アプリの待受ホスト名またはIPアドレス")
    if not v.get("TRIAL_APP_BIND_HOST"):
        fail("アプリの待受先が必要です。")
    if not v.get("TRIAL_APP_URL"):
        v["TRIAL_APP_URL"] = ask("職員端末から開くアプリのURL")
    if not v.get("TRIAL_APP_URL"):
        fail("職員端末から開くアプリのURLが必要です。")


def connect_until_ok(v: dict[str, str], prefix: str, what: str, *,
                     dbname: str | None = None, options: str | None = None):
    """v（.env の値）の接続情報でつなぐ。断られたら理由を示し、違っている項目だけを聞き直す。

    つながるまで繰り返す（やめるときは窓を閉じる）。聞き直した値は v に書き戻す。
    届かない・許可されていないなど、入力し直しても直らない理由のときは止める。
    dbname を渡すと、v のデータベース名の代わりにそれにつなぐ（DBを作る前に postgres へつなぐため）。
    """
    import psycopg2
    from app.db.connect_error import DATABASE, PASSWORD, USER, explain

    if not v.get(f"{prefix}_USER"):
        v[f"{prefix}_USER"] = ask(f"{what} のユーザー名")
    if not v.get(f"{prefix}_PASSWORD"):
        v[f"{prefix}_PASSWORD"] = ask(f"{what}（ユーザー名 {v[f'{prefix}_USER']}）のパスワード", secret=True)
    while True:
        host, port, user = v[f"{prefix}_HOST"], int(v[f"{prefix}_PORT"]), v[f"{prefix}_USER"]
        name = dbname or v[f"{prefix}_NAME"]
        try:
            return psycopg2.connect(host=host, port=port, user=user, password=v[f"{prefix}_PASSWORD"],
                                    dbname=name, connect_timeout=10, options=options)
        except (psycopg2.OperationalError, UnicodeDecodeError) as e:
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
            fail("入力し直しても直らない理由なので、止めます。")
        say("      もう一度つないでみます。（やめるときは、この窓を閉じます）")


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


def _extract_access_runtime() -> None:
    if not ACCESS_PYTHON_ARCHIVE.is_file() or not ACCESS_PYODBC_WHEEL.is_file():
        fail("wheels に32ビット Python と pyodbc がありません。持ち込んだ一式を確認してください。")

    if ACCESS_RUNTIME_STAGE.exists():
        shutil.rmtree(ACCESS_RUNTIME_STAGE)
    ACCESS_RUNTIME_STAGE.mkdir(parents=True)
    try:
        with zipfile.ZipFile(ACCESS_PYTHON_ARCHIVE) as archive:
            for member in archive.infolist():
                _archive_target(ACCESS_RUNTIME_STAGE, member.filename)
            archive.extractall(ACCESS_RUNTIME_STAGE)

        site_packages = ACCESS_RUNTIME_STAGE / "Lib" / "site-packages"
        site_packages.mkdir(parents=True)
        with zipfile.ZipFile(ACCESS_PYODBC_WHEEL) as wheel:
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
        pth = ACCESS_RUNTIME_STAGE / "python312._pth"
        if not pth.is_file():
            raise ValueError("32ビット Python の検索パス設定が見つかりません。")
        pth.write_text(
            "python312.zip\n.\nLib\\site-packages\n..\\..\nimport site\n",
            encoding="ascii",
        )
        if not _verify_access_runtime(ACCESS_RUNTIME_STAGE / "python.exe"):
            raise ValueError("32ビット Python または pyodbc を起動できません。")
    except (OSError, zipfile.BadZipFile, ValueError) as error:
        if ACCESS_RUNTIME_STAGE.exists():
            shutil.rmtree(ACCESS_RUNTIME_STAGE)
        fail(f"32ビット Python の準備に失敗しました。配布一式の wheels を確認してください。\n{error}")


def prepare_access_runtime() -> None:
    """Install and verify the offline 32-bit Access reader under this application."""
    if _verify_access_runtime(ACCESS_RUNTIME / "python.exe"):
        say("      Access読み取り用の32ビット Python は準備済みです。")
        return

    say("      Access読み取り用の32ビット Python を用意しています。")
    _extract_access_runtime()
    if ACCESS_RUNTIME_BACKUP.exists():
        shutil.rmtree(ACCESS_RUNTIME_BACKUP)
    if ACCESS_RUNTIME.exists():
        ACCESS_RUNTIME.replace(ACCESS_RUNTIME_BACKUP)
    try:
        ACCESS_RUNTIME_STAGE.replace(ACCESS_RUNTIME)
    except OSError:
        if ACCESS_RUNTIME_BACKUP.exists() and not ACCESS_RUNTIME.exists():
            ACCESS_RUNTIME_BACKUP.replace(ACCESS_RUNTIME)
        raise

    if not _verify_access_runtime(ACCESS_RUNTIME / "python.exe"):
        shutil.rmtree(ACCESS_RUNTIME)
        if ACCESS_RUNTIME_BACKUP.exists():
            ACCESS_RUNTIME_BACKUP.replace(ACCESS_RUNTIME)
        fail("配置した32ビット Python を起動できませんでした。")
    if ACCESS_RUNTIME_BACKUP.exists():
        shutil.rmtree(ACCESS_RUNTIME_BACKUP)
    say("      完了")


def check() -> None:
    """trial_start.bat から、アプリを起動する前に呼ばれる。"""
    if not (LIB / "fastapi").exists():
        fail("部品が入っていません。先に trial_setup.bat を実行してください。")
    if not ENV.exists():
        fail(".env がありません。先に trial_setup.bat を実行してください。")
    sys.path.insert(0, str(LIB))
    sys.path.insert(0, str(HERE))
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
        fail(f"ポート {app_port} はすでに使われています。アプリがほかの黒い窓で起動したままかもしれません。\n"
             "その窓を閉じてから、もう一度 trial_start.bat を実行してください。")


def main() -> None:
    say(f"準備を始めます。場所: {HERE}")
    say(f"使う Python: {sys.executable}（{sys.version.split()[0]}）")
    if sys.version_info[:2] != (3, 12):
        fail("Python 3.12 で実行してください（trial_setup.bat から実行します）。")

    step(1, "アプリと Access 読み取り用の部品を準備します（インターネットは使いません。30秒〜1分）")
    if ((LIB / "fastapi").exists() and (LIB / "psycopg2").exists()
            and any(LIB.glob("pyodbc*.pyd"))):
        say("      すでに入っているので、そのまま使います。")
    else:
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
    prepare_access_runtime()
    sys.path.insert(0, str(LIB))
    sys.path.insert(0, str(HERE))
    from psycopg2 import sql  # noqa: E402
    say("      完了")

    v = read_env()
    before = dict(v)
    ensure_trial_settings(v)
    if v:
        say()
        say("      前に作った .env があります。そこにある接続情報を使い、通らないものだけ聞きます。")

    step(2, "この機械の PostgreSQL を探します（設定を読むだけです）")
    service, app_port = find_postgresql()
    say("      完了")

    step(3, f"試用データ用DB {APP_DB_NAME} を用意します")
    v.setdefault("APP_DB_HOST", "127.0.0.1")
    v["APP_DB_PORT"] = str(app_port)
    v["APP_DB_NAME"] = APP_DB_NAME
    if not v.get("APP_DB_USER"):
        v["APP_DB_USER"] = ask("PostgreSQL のユーザー名", default="postgres")
    conn = connect_until_ok(v, "APP_DB", f"この機械の PostgreSQL（{service}）", dbname="postgres")
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT version()")
        version = cur.fetchone()[0].split(",")[0]
        say(f"      接続できました: {version}")
        if not version.startswith(f"PostgreSQL {PG_MAJOR}."):
            conn.close()
            fail(f"つながった先が PostgreSQL {PG_MAJOR} ではありません（{version}）。何も変更していません。")
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (APP_DB_NAME,))
        if cur.fetchone():
            say(f"      {APP_DB_NAME} はすでにあるので、そのまま使います。")
        else:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(APP_DB_NAME)))
            say(f"      {APP_DB_NAME} を作りました。")
    conn.close()
    say("      完了")

    step(4, f"i-MEDIC（{v['IMEDIC_DB_HOST']}）への接続を確かめます（読み取り専用。何も書き込みません）")
    if not (v.get("IMEDIC_DB_NAME") and v.get("IMEDIC_DB_USER") and v.get("IMEDIC_DB_PASSWORD")):
        say("      A5M2 で本番に接続するときの設定を入力してください。")
    if not v.get("IMEDIC_DB_NAME"):
        v["IMEDIC_DB_NAME"] = ask("i-MEDIC のデータベース名")
    conn = connect_until_ok(v, "IMEDIC_DB", "i-MEDIC", options=IMEDIC_OPTIONS)
    conn.set_session(readonly=True, autocommit=True)
    with conn.cursor() as cur:
        cur.execute("SELECT version()")
        say(f"      接続できました: {cur.fetchone()[0].split(',')[0]}")
    conn.close()
    say("      完了")

    step(5, "設定ファイル .env を保存します")
    if v == before:
        say("      前の .env のままで通ったので、書き換えません。")
    else:
        write_env(v)
    say("      完了")

    app_port = int(v["APP_PORT"])
    step(6, f"アプリが使うポート {app_port} が空いているか確かめます")
    if port_in_use(v["TRIAL_APP_BIND_HOST"], app_port):
        fail(f"ポート {app_port} はほかのソフトが使っています。アプリが起動したままなら、その黒い窓を閉じてください。")
    say("      空いています。")
    say("      完了")

    say()
    say("準備できました。trial_start.bat を実行すると、アプリが起動します。")


def start() -> None:
    check()
    settings = read_env()
    app_port = settings["APP_PORT"]
    say(f"アプリを起動します。職員端末から {settings['TRIAL_APP_URL']} を開いてください。")
    python_path = os.pathsep.join(
        path for path in (str(LIB), str(HERE), os.environ.get("PYTHONPATH", "")) if path
    )
    environment = {**os.environ, "PYTHONPATH": python_path, "PYTHONUTF8": "1"}
    command = [
        sys.executable, "-m", "uvicorn", "app.main:app",
        "--host", settings["TRIAL_APP_BIND_HOST"], "--port", app_port,
    ]
    raise SystemExit(subprocess.call(command, cwd=HERE, env=environment))


if __name__ == "__main__":
    start_logging()
    try:
        if "--check" in sys.argv:
            check()
        elif "--start" in sys.argv:
            start()
        else:
            main()
    except KeyboardInterrupt:
        say()
        say("中断しました。")
        sys.exit(1)
