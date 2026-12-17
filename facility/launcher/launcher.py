"""施設のバッチを選んで起動するメニュー。esona.bat から実行する。

この機械からだけ開けるページを出し、ページのボタンで、決まったバッチを新しいターミナルで起動する。
標準ライブラリだけを使う。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import shutil
import subprocess
import sys
import webbrowser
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


def move_former_batches(layout: Layout, now: dt.datetime) -> None:
    if layout.top == layout.batches:
        return
    present = [layout.top / name for name in FORMER_TOP_BATCHES if (layout.top / name).is_file()]
    if not present:
        return
    archive = layout.settings / "old_layout" / f"batches-{now:%Y%m%d-%H%M%S}"
    archive.mkdir(parents=True, exist_ok=True)
    for path in present:
        shutil.move(str(path), str(archive / path.name))


def _imedic_label(env_path: Path) -> str | None:
    try:
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() == "IMEDIC_DB_HOST":
            host = value.strip().strip("'\"")
            if not host:
                return None
            return "現行" if host in ("127.0.0.1", "localhost") else f"移行先（{host}）"
    return None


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
        ["cmd.exe", "/c", str(layout.batches / f"{name}.bat")],
        env=environment, creationflags=subprocess.CREATE_NEW_CONSOLE,
    )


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
                run(layout, name)
                self._send(200, "application/json", b"{}")

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def main() -> int:
    layout = Layout(HERE)
    move_former_batches(layout, dt.datetime.now())
    token = secrets.token_urlsafe(24)
    server = make_server(layout, token, open_terminal)
    url = f"http://127.0.0.1:{server.server_port}/#{token}"
    print("esona のメニューをブラウザで開きます。", flush=True)
    print("このターミナルを閉じると、メニューが終わります（起動した esona は止まりません）。", flush=True)
    if "--no-browser" in sys.argv:
        print(url, flush=True)
    elif not webbrowser.open(url):
        print(f"ブラウザが開かないときは、次の URL を開いてください: {url}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
