"""Build the offline distribution bundle for facility servers."""
from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import parse_daily_log_floors
from app.facility_settings import FACILITY_INSTALL_DIR_KEY, FACILITY_SETTING_KEYS
from app.repo_paths import shared_repository_root

SYSTEM_DIR_NAME = "system"
BATCH_DIR_NAME = "batch"
LAUNCHER_DIR_NAME = "launcher"
ENTRY_BATCH = "esona.bat"
UPDATE_BATCH = "esona を更新する.bat"
FACILITY_DIR_NAME = "facility"
FACILITY_BATCHES = ("production_start.bat", "trial_start.bat", "access_import.bat", "access_probe.bat", "imedic_check.bat", "imedic_switch.bat", "rename_app_db.bat", "backup_setup.bat", "restore.bat")
FACILITY_SYSTEM_FILES = ("trial_setup.py", "imedic_check.py", "imedic_switch.py", "rename_app_db.py", "backup_setup.py", "restore.py", "update.py")
SYSTEM_FILES = ("requirements.txt", ".env.example")
SYSTEM_DIRS = ("app", "sql")
README_SOURCE = REPO_ROOT / FACILITY_DIR_NAME / "bundle_readme.md"
SITE_DIR_NAME = "site"
FACILITY_SETTINGS_NAME = "facility.env"
FACILITY_SETTINGS_ENV = "ESONA_FACILITY_SETTINGS"


def _ignore_dev_artifacts(directory: str, names: list[str]) -> set[str]:
    current = Path(directory)
    ignored = {name for name in names if name == "__pycache__" or name.endswith((".pyc", ".pyo"))}
    if current.name == "app" and current.parent == REPO_ROOT and "data" in names:
        ignored.add("data")
    return ignored


def _resolve_wheels_dir(wheels_dir: Path | None, *, repo_root: Path = REPO_ROOT) -> Path:
    if wheels_dir is not None:
        return wheels_dir
    env_dir = os.environ.get("ESONA_WHEELS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    local_wheels = repo_root / "wheels"
    if local_wheels.is_dir():
        return local_wheels
    shared_root = shared_repository_root(repo_root)
    if shared_root is not None:
        shared_wheels = shared_root / "wheels"
        if shared_wheels.is_dir():
            return shared_wheels
    raise FileNotFoundError(
        "wheels フォルダが見つかりません。--wheels または環境変数 ESONA_WHEELS_DIR で指定してください。"
    )


def _git_revision(repo_root: Path) -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return completed.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "unknown"


class FacilitySettingsError(ValueError):
    """施設固有の設定ファイルに不備があるため、一式を作らずに止めた。"""


def _find_facility_settings(settings_file: Path | None, *, repo_root: Path) -> Path:
    """施設固有の設定ファイルの場所。引数か環境変数で指定されたら、それだけを見る。"""
    if settings_file is not None:
        return settings_file
    configured = os.environ.get(FACILITY_SETTINGS_ENV, "").strip()
    if configured:
        return Path(configured)
    candidates = [repo_root / SITE_DIR_NAME / FACILITY_SETTINGS_NAME]
    shared_root = shared_repository_root(repo_root)
    if shared_root is not None:
        candidates.append(shared_root / SITE_DIR_NAME / FACILITY_SETTINGS_NAME)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FacilitySettingsError(
        f"施設固有の設定ファイルが見つかりません: {candidates[0]}"
    )


def _facility_settings_problems(path: Path) -> list[str]:
    """設定ファイルの不備を、キー名と理由で列挙する。不備が無ければ空。読むだけ。"""
    if not path.is_file():
        return [f"ファイルがありません: {path}"]
    try:
        from dotenv import dotenv_values

        # 展開しない。施設で読む値（trial_setup が単一引用符で書く値）と、ここで検証する値を同じにする。
        values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return [f"読み取れません: {path}（{type(error).__name__}）"]
    problems: list[str] = []
    for key in (*FACILITY_SETTING_KEYS, FACILITY_INSTALL_DIR_KEY):
        value = values.get(key)
        if value is None or not value.strip():
            problems.append(f"{key} が無い、または空です。")
        elif "\n" in value or "\r" in value:
            problems.append(f"{key} の値に改行があります。")
        elif "'" in value:
            problems.append(f"{key} の値に単一引用符（'）は使えません。")
    floors_text = values.get("DAILY_LOG_FLOORS") or ""
    if floors_text.strip():
        try:
            floors = parse_daily_log_floors(floors_text)
        except RuntimeError as error:
            problems.append(str(error))
        else:
            if not floors:
                problems.append("DAILY_LOG_FLOORS にフロアが1つもありません。")
    return problems


def build_bundle(
    output_dir: Path,
    *,
    wheels_dir: Path | None = None,
    repo_root: Path = REPO_ROOT,
    clean: bool = False,
    settings_file: Path | None = None,
) -> Path:
    """Create the facility bundle with only the menu batch and README at top level."""
    settings_src = _find_facility_settings(settings_file, repo_root=repo_root)
    problems = _facility_settings_problems(settings_src)
    if problems:
        detail = "\n".join(f"  ・{problem}" for problem in problems)
        raise FacilitySettingsError(
            f"施設固有の設定ファイルに不備があるため、一式を作りませんでした（{settings_src}）:\n{detail}"
        )
    resolved_wheels = _resolve_wheels_dir(wheels_dir, repo_root=repo_root)
    if not resolved_wheels.is_dir():
        raise FileNotFoundError(f"wheels フォルダが見つかりません: {resolved_wheels}")

    facility_dir = repo_root / FACILITY_DIR_NAME
    readme_src = facility_dir / "bundle_readme.md"
    if not readme_src.is_file():
        raise FileNotFoundError(f"配布用 README が見つかりません: {readme_src}")

    if clean and output_dir.exists():
        shutil.rmtree(output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)
    retired_batch = output_dir / "admission_import.bat"
    if retired_batch.exists():
        retired_batch.unlink()
    system_dir = output_dir / SYSTEM_DIR_NAME
    system_dir.mkdir(parents=True, exist_ok=True)

    batch_dir = system_dir / BATCH_DIR_NAME
    batch_dir.mkdir(exist_ok=True)
    for batch_name, destination in [(ENTRY_BATCH, output_dir), (UPDATE_BATCH, output_dir), *((name, batch_dir) for name in FACILITY_BATCHES)]:
        src = facility_dir / batch_name
        if not src.is_file():
            raise FileNotFoundError(f"施設用バッチが見つかりません: {src}")
        shutil.copy2(src, destination / batch_name)

    launcher_dest = system_dir / LAUNCHER_DIR_NAME
    if launcher_dest.exists():
        shutil.rmtree(launcher_dest)
    shutil.copytree(facility_dir / LAUNCHER_DIR_NAME, launcher_dest, ignore=_ignore_dev_artifacts)

    shutil.copy2(readme_src, output_dir / "README.md")

    for dir_name in SYSTEM_DIRS:
        src_dir = repo_root / dir_name
        if not src_dir.is_dir():
            raise FileNotFoundError(f"必要なフォルダが見つかりません: {src_dir}")
        dest_dir = system_dir / dir_name
        if dest_dir.exists():
            shutil.rmtree(dest_dir)
        shutil.copytree(src_dir, dest_dir, ignore=_ignore_dev_artifacts)

    for file_name in FACILITY_SYSTEM_FILES:
        src_file = facility_dir / file_name
        if not src_file.is_file():
            raise FileNotFoundError(f"必要なファイルが見つかりません: {src_file}")
        shutil.copy2(src_file, system_dir / file_name)

    for file_name in SYSTEM_FILES:
        src_file = repo_root / file_name
        if not src_file.is_file():
            raise FileNotFoundError(f"必要なファイルが見つかりません: {src_file}")
        shutil.copy2(src_file, system_dir / file_name)

    shutil.copy2(settings_src, system_dir / FACILITY_SETTINGS_NAME)

    dest_wheels = system_dir / "wheels"
    if resolved_wheels.resolve() != dest_wheels.resolve():
        if dest_wheels.exists():
            shutil.rmtree(dest_wheels)
        shutil.copytree(resolved_wheels, dest_wheels)

    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    revision = _git_revision(repo_root)
    (system_dir / "version.txt").write_text(
        f"git:{revision}\nbuilt_at:{stamp}\n",
        encoding="utf-8",
    )
    return output_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="施設へ持ち込む一式を作成します")
    parser.add_argument("--output", type=Path, required=True, help="一式を出力するフォルダ")
    parser.add_argument("--wheels", type=Path, help="取り込む wheels フォルダ（省略時は ESONA_WHEELS_DIR または wheels/）")
    parser.add_argument("--clean", action="store_true", help="出力先をいったん空にしてから作成する")
    args = parser.parse_args(argv)
    try:
        built = build_bundle(args.output, wheels_dir=args.wheels, clean=args.clean)
    except (FileNotFoundError, OSError, FacilitySettingsError) as error:
        print(f"[エラー] {error}", file=sys.stderr)
        return 1
    print(f"持ち込む一式を作成しました: {built}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
