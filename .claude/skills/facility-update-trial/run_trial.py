"""施設の esona の更新を、実物のバンドルで通し試験する。使い方は SKILL.md。

終了コード: 0 = すべて期待どおり、1 = 期待と異なる項目がある、または試験を実行できない、2 = バンドルの出力先が無い
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import dotenv_values

REPO = Path(__file__).resolve().parents[3]
STAGING = ".esona-update-staging"
KEEP = (".env", ".env.production", ".env.bak", ".env.production.bak", "backup.json", "old_layout/x/keep.txt")
ORIGINAL_LOG = "試験前からある行\n"
SCENARIO_TIMEOUT_SEC = 400
# 親プロセスの設定が、試験対象のバッチの動作を変えないようにする
DROPPED_ENV = ("ESONA_", "IMEDIC_", "APP_", "FACILITY_", "TRIAL_", "PYTHON", "DAILY_", "ACCESS_",
               "SPECIFIED_", "DEV_CLIENT", "OPERATOR_")
ENV = {k: v for k, v in os.environ.items() if not k.upper().startswith(DROPPED_ENV)}

_print_lock = threading.Lock()
_start_lock = threading.Lock()  # 4場面が同じ開発用DBのスキーマを更新するため、起動は1つずつ行う
_results: list[tuple[str, str, bool, str]] = []
_processes: list[subprocess.Popen] = []


class TrialError(RuntimeError):
    """試験を実行できない。"""


def check(scene: str, item: str, ok: bool, detail: object = "") -> None:
    with _print_lock:
        _results.append((scene, item, ok, str(detail)))
        if not ok:
            print(f"NG {scene}: {item} {detail}", flush=True)


def tree(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*") if path.is_file() and "__pycache__" not in path.parts
    }


def version(system: Path) -> str:
    path = system / "version.txt"
    return path.read_text(encoding="utf-8").splitlines()[0] if path.is_file() else "(無し)"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def git_status() -> str:
    return subprocess.run(["git", "status", "--porcelain"], cwd=REPO, capture_output=True, check=True).stdout.decode()


def spawn(command: list[str], output: Path, answers: bytes = b"") -> subprocess.Popen:
    with output.open("wb") as stream:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=stream, stderr=stream,
                                   env=ENV, cwd=output.parent)
    _processes.append(process)
    process.stdin.write(answers)
    process.stdin.close()
    return process


def kill_tree(process: subprocess.Popen) -> None:
    if process.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False)
        process.wait(30)


class Scene:
    def __init__(self, name: str, work: Path, dev_env: str):
        self.name, self.work, self.port = name, work, free_port()
        self.target = work / name
        self.system = self.target / "system"
        self.staging = self.target / STAGING / "system"
        shutil.copytree(work / "installed", self.target)
        (self.system / "old_layout" / "x").mkdir(parents=True)
        (self.system / ".env").write_text(
            f"{dev_env.rstrip()}\nAPP_PORT={self.port}\nTRIAL_APP_BIND_HOST=127.0.0.1\n", encoding="utf-8")
        (self.system / ".env.production").write_text(f"APP_PORT={free_port()}\n", encoding="utf-8")
        for name_ in KEEP[2:]:
            (self.system / name_).write_text("{}" if name_.endswith(".json") else "試験用", encoding="utf-8")
        (self.target / "esona.log").write_text(ORIGINAL_LOG, encoding="utf-8")
        self.kept = self.kept_hashes()

    def check(self, item: str, ok: bool, detail: object = "") -> None:
        check(self.name, item, ok, detail)

    def kept_hashes(self) -> dict[str, str | None]:
        return {n: hashlib.sha256((self.system / n).read_bytes()).hexdigest() if (self.system / n).is_file() else None
                for n in KEEP}

    def log(self) -> str:
        return (self.target / "esona.log").read_text(encoding="utf-8", errors="replace")

    def update(self, label: str) -> subprocess.Popen:
        return spawn(["cmd", "/c", str(self.work / "new" / "update.bat"), "--target", str(self.target)],
                     self.work / f"{self.name}-{label}.txt", b"y\r\n\r\n")

    def start(self) -> subprocess.Popen:
        with _start_lock:
            process = spawn(["cmd", "/c", str(self.system / "batch" / "trial_start.bat")],
                            self.work / f"{self.name}-start.txt")
            status: object = "応答なし"
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=10) as response:
                        status = response.status
                    break
                except urllib.error.HTTPError as error:
                    status = error.code
                    break
                except OSError:
                    time.sleep(0.5)
            self.check("起動すると画面が 200 を返す", status == 200, status)
            return process

    def update_and_verify(self, source: dict[str, str]) -> None:
        code = self.update("update").wait(SCENARIO_TIMEOUT_SEC)
        self.check("更新の終了コードが 0", code == 0, code)
        self.check("新しいバージョンになる", version(self.system) == version(self.work / "new" / "system"),
                   version(self.system))
        self.check(f"{STAGING} が残らない", not (self.target / STAGING).exists())
        after = self.kept_hashes()
        self.check("残すファイルのハッシュが一致", after == self.kept, [n for n in KEEP if after[n] != self.kept[n]])
        log = self.log()
        self.check("esona.log の元の行が残り、追記される", log.startswith(ORIGINAL_LOG) and len(log) > len(ORIGINAL_LOG))
        installed = tree(self.target)
        differs = [n for n, h in source.items()
                   if n.startswith("system/") and n != "system/esona.bat" and installed.get(n) != h]
        self.check("プログラムがバンドルと一致", not differs, differs[:5])
        moved = [Path(line.split("退避しました: ")[1].split(" -> ")[0]).relative_to(self.target).as_posix()
                 for line in log.splitlines() if "構成外の項目を退避しました: " in line]
        self.check("old_layout へ __pycache__ 以外が移らない", all(Path(m).name == "__pycache__" for m in moved), moved)
        kill_tree(self.start())


def normal(scene: Scene, source: dict[str, str]) -> None:
    scene.update_and_verify(source)


def running(scene: Scene, source: dict[str, str]) -> None:
    server = scene.start()
    try:
        before = tree(scene.target)
        code = scene.update("update").wait(SCENARIO_TIMEOUT_SEC)
        after = tree(scene.target)
        output = (scene.work / f"{scene.name}-update.txt").read_text(encoding="utf-8", errors="replace")
        scene.check("更新が終了コード 1 で止まる", code == 1, code)
        scene.check("止まった理由が起動中", "esona が起動中です" in output)
        changed = [n for n in before.keys() | after.keys()
                   if n != "esona.log" and before.get(n) != after.get(n)]  # esona.log には起動中のアプリも追記する
        scene.check("ファイルが変わらない", not changed, changed[:5])
    finally:
        kill_tree(server)


def _wait(process: subprocess.Popen, condition, interval: float) -> None:
    deadline = time.monotonic() + SCENARIO_TIMEOUT_SEC
    while process.poll() is None and time.monotonic() < deadline and not condition():
        time.sleep(interval)


def killed_in_install(scene: Scene, source: dict[str, str]) -> None:
    process = scene.update("killed")
    _wait(process, lambda: (scene.staging / "version.txt").exists(), 0.05)
    time.sleep(3)  # pip がインストールを始めるのを待つ
    alive = process.poll() is None
    kill_tree(process)
    scene.check("Python パッケージのインストール中に強制終了できた",
                alive and "Python パッケージをインストールしました" not in scene.log())
    scene.update_and_verify(source)


def killed_in_replace(scene: Scene, source: dict[str, str]) -> None:
    process = scene.update("killed")
    _wait(process, lambda: (scene.staging / "lib" / "fastapi").exists(), 0.05)
    _wait(process, lambda: not (scene.staging / "app").exists(), 0.002)
    kill_tree(process)
    scene.check("入れ替え中に強制終了できた",
                (scene.staging / "version.txt").exists() and not (scene.staging / "app").exists())
    scene.update_and_verify(source)


def output_parent(settings: Path) -> Path:
    raw = (dotenv_values(settings, encoding="utf-8-sig", interpolate=False).get("BUNDLE_OUTPUT_PARENT") or "").strip()
    parent = Path(raw) if raw else REPO.parent / "esona_bundle"
    if raw and not parent.is_dir():
        print(f"[停止] バンドルの出力先がありません: {parent}")
        raise SystemExit(2)
    return parent


def make_facility_bundle(parent: Path) -> tuple[Path, Path]:
    """施設へ持っていくバンドルを作り、(1つ前のバンドル, 作ったバンドル) を返す。"""
    if git_status():
        raise TrialError("コミットしていない変更があります。")
    before = sorted(p for p in parent.glob("esona_*") if (p / "system" / "version.txt").is_file())
    code = subprocess.run(["cmd", "/c", str(REPO / "scripts" / "make_bundle.bat"), "--no-open"],
                          stdin=subprocess.DEVNULL, check=False).returncode
    made = [p for p in parent.glob("esona_*") if p not in before]
    if code or len(made) != 1:
        raise TrialError("バンドルを作成できませんでした。")
    new = made[0]
    older = [p for p in before if version(p / "system") != version(new / "system")]
    if not older:
        raise TrialError("更新前に使うバンドルがありません。--old で指定してください。")
    return older[-1], new


def build_from(repo: Path, output: Path, settings: Path) -> Path:
    subprocess.run([sys.executable, str(repo / "scripts" / "build_bundle.py"), "--output", str(output),
                    "--wheels", str(REPO / "wheels"), "--settings-file", str(settings), "--clean"], check=True)
    return output


def build_for_pr(worktree: Path, work: Path, settings: Path) -> tuple[Path, Path]:
    base = work / "dev-worktree"
    subprocess.run(["git", "worktree", "add", "--detach", str(base), "origin/dev"], cwd=REPO, check=True)
    try:
        return build_from(base, work / "built-old", settings), build_from(worktree, work / "built-new", settings)
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(base)], cwd=REPO, check=True)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--new", type=Path, help="作成済みのバンドルを試験する（--old も指定する）")
    group.add_argument("--pr", type=Path, help="PR の worktree からバンドルを作り、origin/dev からの更新を試験する")
    parser.add_argument("--old", type=Path, help="更新前に使うバンドル（省略時は、1つ前に作られたバンドル）")
    args = parser.parse_args()
    if args.new and not args.old:
        parser.error("--new には --old も指定してください")

    settings = REPO / "site" / "facility.env"
    dev_env = (REPO / ".env").read_text(encoding="utf-8-sig")
    names = dotenv_values(REPO / ".env", encoding="utf-8-sig", interpolate=False)
    if (names.get("IMEDIC_DB_NAME"), names.get("APP_DB_NAME")) != ("imedic_dev", "esona_app_dev"):
        raise TrialError(".env の接続先が imedic_dev と esona_app_dev ではありません。")
    facility_dir = Path((dotenv_values(settings, encoding="utf-8-sig", interpolate=False)
                         .get("FACILITY_INSTALL_DIR") or "").strip() or "Z:/未設定")
    facility_existed = facility_dir.exists()
    parent = None if args.new or args.pr else output_parent(settings)

    work = Path(tempfile.mkdtemp(prefix="esona-trial-"))
    status_before = git_status()
    if args.new:
        old, new = args.old, args.new
    elif args.pr:
        old, new = build_for_pr(args.pr.resolve(), work, settings)
    else:
        old, new = make_facility_bundle(parent)
    old = args.old or old
    print(f"更新前: {old}（{version(old / 'system')}）\n更新後: {new}（{version(new / 'system')}）\n作業フォルダ: {work}",
          flush=True)

    source = tree(new)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda pair: shutil.copytree(*pair), [(old, work / "old"), (new, work / "new")]))
    check("準備", "バンドルを正しく複写できた", tree(work / "new") == source)
    code = spawn(["cmd", "/c", str(work / "old" / "install.bat"), "--target", str(work / "installed")],
                 work / "install.txt", b"y\r\n\r\n").wait(SCENARIO_TIMEOUT_SEC)
    if code or not (work / "installed" / "system" / "version.txt").is_file():
        raise TrialError(f"更新前のバージョンをインストールできませんでした: {work / 'install.txt'}")

    def run(item) -> None:
        name, function = item
        try:
            function(Scene(name, work, dev_env), source)
        except Exception as error:  # noqa: BLE001  1場面の失敗で、ほかの場面の結果を失わない
            check(name, "最後まで実行できた", False, f"{type(error).__name__}: {error}")

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run, [("通常の更新", normal), ("起動中の更新", running),
                            ("インストール中の強制終了", killed_in_install), ("入れ替え中の強制終了", killed_in_replace)]))

    check("外側", "リポジトリの git status が変わらない", git_status() == status_before)
    check("外側", "施設のインストール先が作られていない", facility_dir.exists() == facility_existed)
    check("外側", "元のバンドルが変わらない", tree(new) == source)

    failed = [r for r in _results if not r[2]]
    print("\n| 場面 | 期待どおり | 期待と異なる項目 |\n|---|---|---|")
    for scene in dict.fromkeys(r[0] for r in _results):
        rows = [r for r in _results if r[0] == scene]
        ng = "、".join(f"{item}（{detail}）" if detail else item for _, item, ok, detail in rows if not ok)
        print(f"| {scene} | {sum(r[2] for r in rows)}/{len(rows)} | {ng or 'なし'} |")
    print(f"\n判定: {'すべて期待どおり' if not failed else f'{len(failed)} 件が期待と異なる'}\nバンドル: {new}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (TrialError, OSError, subprocess.SubprocessError) as error:
        print(f"[停止] {error}")
        raise SystemExit(1) from error
    finally:
        for running_process in _processes:
            kill_tree(running_process)
