"""施設のバッチを選んで起動するメニュー。esona.bat から実行する。

この機械からだけ開けるページを出し、ページのボタンで、決まったバッチを新しいターミナルで起動する。
施設バンドル同梱の Python パッケージを使う。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
BATCHES = (
    "trial_start", "production_start", "imedic_switch", "access_import",
    "backup_setup", "restore", "imedic_check", "access_probe",
)
# 一式の一番上に置いていたころのバッチ。上書きコピーでは消えないので、起動時によける。
FORMER_TOP_BATCHES = (*(f"{name}.bat" for name in BATCHES), "rename_app_db.bat")
FILES = {
    "/": ("templates/index.html", "text/html; charset=utf-8"),
    "/static/css/launcher.css": ("static/css/launcher.css", "text/css; charset=utf-8"),
    "/static/js/launcher.js": ("static/js/launcher.js", "text/javascript; charset=utf-8"),
}


class Layout:
    def __init__(self, launcher_dir: Path):
        parent = launcher_dir.parent
        if parent.name == "system":  # 持ち込んだ一式
            self.top = parent.parent
            self.batches = parent / "batch"
            self.settings = parent
        else:  # リポジトリの facility/launcher
            self.top = parent
            self.batches = parent
            self.settings = parent.parent


def _env_values(env_path: Path) -> dict[str, str]:
    try:
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    pairs = (line.partition("=") for line in lines if "=" in line)
    return {key.strip(): value.strip().strip("'\"") for key, _, value in pairs}


def esona_is_running(layout: Layout) -> bool:
    for name in (".env", ".env.production"):
        values = _env_values(layout.settings / name)
        if not values:
            continue
        host = values.get("TRIAL_APP_BIND_HOST") or "127.0.0.1"
        try:
            port = int(values.get("APP_PORT") or 8001)
            with socket.create_connection(("127.0.0.1" if host == "0.0.0.0" else host, port), timeout=1):
                return True
        except (OSError, ValueError):
            continue
    return False


def move_former_batches(layout: Layout, now: dt.datetime) -> None:
    # 実行中のバッチを動かすと、cmd が続きを読めなくなる。esona が動いている間は、次の機会に回す。
    if layout.top == layout.batches or esona_is_running(layout):
        return
    present = [layout.top / name for name in FORMER_TOP_BATCHES if (layout.top / name).is_file()]
    if not present:
        return
    archive = layout.settings / "old_layout" / f"batches-{now:%Y%m%d-%H%M%S}"
    archive.mkdir(parents=True, exist_ok=True)
    for path in present:
        shutil.move(str(path), str(archive / path.name))


def _imedic_label(env_path: Path) -> str | None:
    host = _env_values(env_path).get("IMEDIC_DB_HOST")
    if not host:
        return None
    return "現行" if host in ("127.0.0.1", "localhost") else f"移行先（{host}）"


def status(layout: Layout) -> dict[str, str]:
    try:
        backup = json.loads((layout.settings / "backup.json").read_text(encoding="utf-8"))["destination"]
    except (OSError, ValueError, KeyError):
        backup = "未設定"
    return {
        "imedic-trial": _imedic_label(layout.settings / ".env") or "未設定",
        "imedic-production": _imedic_label(layout.settings / ".env.production") or "未設定",
        "backup": backup,
    }


def open_terminal(layout: Layout, name: str) -> None:
    environment = {**os.environ, "ESONA_LOG_DIR": f"{layout.top}{os.sep}"}
    subprocess.Popen(
        # フォルダ名の & や括弧を cmd に解釈させないよう、パスは cwd で渡す。
        ["cmd.exe", "/c", f".\\{name}.bat"], cwd=layout.batches,
        env=environment, creationflags=subprocess.CREATE_NEW_CONSOLE,
    )


def find_chrome() -> Path | None:
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            path = Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if path.is_file():
                return path
    return None


def record(layout: Layout, text: str) -> None:
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(layout.top / "esona.log", "a", encoding="utf-8") as log:
        log.write(f"\n=== {stamp} esona のメニュー ===\n{text}\n")


def _facility_install_dir(layout: Layout) -> Path | None:
    settings_file = layout.settings / "facility.env"
    if not settings_file.is_file():
        return None
    for wheel in sorted((layout.settings / "wheels").glob("python_dotenv-*.whl"), reverse=True):
        wheel_str = str(wheel)
        if wheel_str not in sys.path:
            sys.path.insert(0, wheel_str)
    from dotenv import dotenv_values

    raw = dotenv_values(settings_file, encoding="utf-8-sig", interpolate=False).get("FACILITY_INSTALL_DIR")
    return Path(raw.strip()) if raw and raw.strip() else None


def _wrong_folder_message(layout: Layout) -> str | None:
    install_dir = _facility_install_dir(layout)
    if install_dir is None or not (install_dir / "system" / "version.txt").is_file():
        return None
    if os.path.normcase(str(layout.top.resolve())) == os.path.normcase(str(install_dir.resolve())):
        return None
    return f"ここは更新用のフォルダです。{install_dir / 'esona.bat'} を開いてください。"


def make_server(layout: Layout, token: str, run: Callable[[Layout, str], None]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            pass

        def _send(self, code: int, content_type: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _local(self) -> bool:
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def _allowed(self) -> bool:
            return secrets.compare_digest(self.headers.get("X-Token", "").encode(), token.encode())

        def do_GET(self) -> None:
            if not self._local():
                self.send_error(HTTPStatus.FORBIDDEN)
            elif self.path == "/status":
                if not self._allowed():
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                body = json.dumps(status(layout)).encode()
                self._send(200, "application/json", body)
            elif self.path.split("?")[0] in FILES:
                name, content_type = FILES[self.path.split("?")[0]]
                self._send(200, content_type, (HERE / name).read_bytes())
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            name = self.path.removeprefix("/run/")
            if not (self._local() and self._allowed()):
                self.send_error(HTTPStatus.FORBIDDEN)
            elif name not in BATCHES:
                self.send_error(HTTPStatus.NOT_FOUND)
            else:
                try:
                    run(layout, name)
                except Exception:  # noqa: BLE001
                    record(layout, traceback.format_exc())
                    self._send(500, "application/json", b"{}")
                else:
                    self._send(200, "application/json", b"{}")

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def main() -> int:
    layout = Layout(HERE)
    message = _wrong_folder_message(layout)
    if message is not None:
        print(message, flush=True)
        record(layout, message)
        return 1
    browser = find_chrome()
    if browser is None:
        message = "Google Chrome が見つかりません。Chrome をインストールしてから、もう一度 esona.bat を実行してください。"
        print(message, flush=True)
        record(layout, message)
        return 1
    move_former_batches(layout, dt.datetime.now())
    token = secrets.token_urlsafe(24)
    server = make_server(layout, token, open_terminal)
    subprocess.Popen([str(browser), f"http://127.0.0.1:{server.server_port}/#{token}"])
    print("esona のメニューを Chrome で開きました。", flush=True)
    print("このターミナルを閉じると、メニューが終わります（起動した esona は止まりません）。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        record(Layout(HERE), traceback.format_exc())
        raise
