"""PR の画面確認用に、worktree のアプリを裏で起動する・止める。

    .venv\\Scripts\\python scripts\\preview_app.py start <worktree>
    .venv\\Scripts\\python scripts\\preview_app.py stop <start が表示した URL>
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

HOST = "127.0.0.1"
# 8000（開発用）、8001・8002（施設の本番・試用版）を避ける。施設のポートを使うと、
# 更新バッチのテストが「esona が起動中」と判定して失敗する。
PORTS = range(8010, 8100)
START_TIMEOUT_SECONDS = 30


def _free_port() -> int:
    for port in PORTS:
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind((HOST, port))
            except OSError:
                continue
            return port
    raise SystemExit(f"[エラー] 空いているポートがありません: {PORTS.start}〜{PORTS.stop - 1}")


def _env_file(worktree: Path) -> Path:
    """worktree の .env。無ければ、元のフォルダの .env。"""
    own = worktree / ".env"
    if own.is_file():
        return own
    common = subprocess.run(
        ["git", "-C", str(worktree), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout.strip()
    shared = Path(common).parent / ".env"
    if not shared.is_file():
        raise SystemExit(f"[エラー] .env が見つかりません: {own} / {shared}")
    return shared


def _responds(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False, capture_output=True)


def start(worktree: Path) -> int:
    worktree = worktree.resolve()
    if not (worktree / "app" / "main.py").is_file():
        raise SystemExit(f"[エラー] esona の worktree ではありません: {worktree}")
    environment = {**os.environ, "ESONA_ENV_FILE": str(_env_file(worktree))}
    port = _free_port()
    url = f"http://{HOST}:{port}/"
    log_path = Path(tempfile.gettempdir()) / f"esona-preview-{port}.log"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "app.main:app", "--host", HOST, "--port", str(port),
                "--reload", "--reload-dir", "app", "--reload-dir", "sql",
            ],
            cwd=worktree, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline and process.poll() is None:
        if _responds(url):
            print(f"URL: {url}")
            print(f"ログ: {log_path}")
            return 0
        time.sleep(0.5)
    _kill_tree(process.pid)
    print(f"[エラー] アプリが応答しませんでした。ログ: {log_path}", file=sys.stderr)
    return 1


def _preview_pids(port: int) -> list[int]:
    """このスクリプトがそのポートで起動したプロセス。ほかのプロセスは含めない。"""
    command = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
        f"Where-Object {{ $_.CommandLine -match 'uvicorn app\\.main:app --host .+ --port {port} ' }} | "
        "ForEach-Object { $_.ProcessId }"
    )
    output = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command], check=True, capture_output=True, text=True,
    ).stdout
    return [int(line) for line in output.split()]


def stop(url: str) -> int:
    port = urlsplit(url).port
    if port not in PORTS:
        raise SystemExit(f"[エラー] start が表示した URL を指定してください: {url}")
    if not (Path(tempfile.gettempdir()) / f"esona-preview-{port}.log").is_file():
        raise SystemExit(f"[エラー] このスクリプトで起動したアプリではありません: {url}")
    for pid in _preview_pids(port):
        _kill_tree(pid)
    if _preview_pids(port):
        print(f"[エラー] 止められませんでした: {url}", file=sys.stderr)
        return 1
    print(f"止めました: {url}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PR の画面確認用に、worktree のアプリを起動・停止する")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start", help="起動して URL を表示する").add_argument("worktree", type=Path)
    commands.add_parser("stop", help="start で起動したアプリを止める").add_argument("url")
    arguments = parser.parse_args()
    return start(arguments.worktree) if arguments.command == "start" else stop(arguments.url)


if __name__ == "__main__":
    raise SystemExit(main())
