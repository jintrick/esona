"""origin/dev から worktree とブランチを作り、テストとリントを実行できる状態にする。"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


def git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        sys.exit(f"git {' '.join(args)} が失敗しました:\n{result.stderr.strip()}")
    return result.stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("branch", help="新しく作るブランチの名前")
    parser.add_argument("--base", default="origin/dev", help="元にするコミット（既定: origin/dev）")
    args = parser.parse_args()

    # worktree の中から実行しても、元のフォルダを基準にする。
    workspace = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).parent
    env_file = workspace / ".env"
    python = workspace / ".venv" / "Scripts" / "python.exe"
    npm = shutil.which("npm")
    missing = [str(path) for path in (env_file, python) if not path.is_file()]
    if npm is None:
        missing.append("npm")
    if missing:
        sys.exit(f"必要なものがありません: {', '.join(missing)}")

    parent = workspace / ".claude" / "worktrees"
    worktree = parent / args.branch.replace("/", "-")
    if worktree.exists():
        sys.exit(f"既にあります: {worktree}")

    git("fetch", "origin", cwd=workspace)
    parent.mkdir(parents=True, exist_ok=True)
    # 元のフォルダの git status に、worktree を未追跡のファイルとして出さない。
    (parent / ".gitignore").write_text("*\n", encoding="utf-8")
    git("worktree", "add", "--no-track", "-b", args.branch, str(worktree), args.base, cwd=workspace)

    shutil.copy2(env_file, worktree / ".env")
    if subprocess.run([npm, "ci", "--prefer-offline", "--no-audit", "--no-fund"], cwd=worktree).returncode:
        sys.exit(f"npm ci が失敗しました。worktree は残しています: {worktree}")

    print(f"worktree: {worktree}")
    print(f"python:   {python}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
