"""施設の esona を持ち込んだ一式で更新する。esona を更新する.bat から実行する。"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import shutil
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
HERE = (
    _SCRIPT_DIR.parent
    if not (_SCRIPT_DIR / "app").is_dir() and (_SCRIPT_DIR.parent / "app").is_dir()
    else _SCRIPT_DIR
)
SOURCE_TOP = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from app.batch_log import BatchLogger, app_version  # noqa: E402
from app.bundle_manifest import (  # noqa: E402
    SYSTEM_MANAGED_DIRS,
    SYSTEM_MANAGED_FILES,
    TOP_MANAGED_FILES,
)
from app.facility_settings import FACILITY_INSTALL_DIR_KEY  # noqa: E402

try:
    import trial_setup  # noqa: E402
    from launcher import launcher  # noqa: E402
except ImportError:  # リポジトリ直下からテスト等で読み込む場合
    from facility import trial_setup  # noqa: E402
    from facility.launcher import launcher  # noqa: E402

TOP_KEEP_NAMES = frozenset({"esona.log", "system"})
SYSTEM_KEEP_NAMES = frozenset({
    ".env",
    ".env.production",
    ".env.bak",
    ".env.production.bak",
    "backup.json",
    "lib",
    "runtime",
    "old_layout",
})

STAGING_DIR_NAME = ".esona-update-staging"
BACKUP_DIR_NAME = ".esona-update-backup"
ACCESS_SOURCE_FILES = (
    trial_setup.ACCESS_PYTHON_ARCHIVE.name,
    trial_setup.ACCESS_PYODBC_WHEEL.name,
)


class UpdateStopped(RuntimeError):
    """変更を加える前の検証で更新を止めた。"""

    def __init__(self, message: str, *, action_hint: str) -> None:
        super().__init__(message)
        self.action_hint = action_hint


def _ensure_dotenv_importable(wheels_dir: Path) -> None:
    """lib 未構築環境でも python-dotenv を使えるよう、wheels の wheel を sys.path へ補う。"""
    try:
        import dotenv  # noqa: F401
        return
    except ImportError:
        pass
    for wheel in sorted(wheels_dir.glob("python_dotenv-*.whl"), reverse=True):
        wheel_str = str(wheel)
        if wheel_str not in sys.path:
            sys.path.insert(0, wheel_str)
    import dotenv  # noqa: F401


def _load_dotenv_values(path: Path, wheels_dir: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    _ensure_dotenv_importable(wheels_dir)
    from dotenv import dotenv_values

    raw = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    return {k: v for k, v in raw.items() if k is not None and v is not None}


def _parse_version_info(system_dir: Path) -> tuple[str, dt.datetime | None, str]:
    """(表示用文字列, built_at の日時, gitリビジョン) を返す。"""
    version_file = system_dir / "version.txt"
    if not version_file.is_file():
        return ("(不明)", None, "unknown")
    git_rev = "unknown"
    built_at_text = ""
    for line in version_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("git:"):
            git_rev = line.removeprefix("git:").strip() or "unknown"
        elif line.startswith("built_at:"):
            built_at_text = line.removeprefix("built_at:").strip()
    built_dt: dt.datetime | None = None
    if built_at_text:
        try:
            built_dt = dt.datetime.strptime(built_at_text, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            built_dt = None
    label = app_version(system_dir)
    return (label, built_dt, git_rev)


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _wheels_signature(wheels_dir: Path) -> list[tuple[str, str]] | None:
    if not wheels_dir.is_dir():
        return None
    entries: list[tuple[str, str]] = []
    for item in sorted(wheels_dir.rglob("*")):
        if item.is_file():
            rel = item.relative_to(wheels_dir).as_posix()
            digest = _sha256_file(item)
            if digest is not None:
                entries.append((rel, digest))
    return entries


def _needs_lib_rebuild(source_system: Path, target_system: Path) -> bool:
    if not (target_system / "lib").is_dir():
        return True
    if _sha256_file(source_system / "requirements.txt") != _sha256_file(target_system / "requirements.txt"):
        return True
    return _wheels_signature(source_system / "wheels") != _wheels_signature(target_system / "wheels")


def _needs_access_runtime_rebuild(source_system: Path, target_system: Path) -> bool:
    if not (target_system / "runtime" / "access32").exists():
        return False
    for name in ACCESS_SOURCE_FILES:
        if _sha256_file(source_system / "wheels" / name) != _sha256_file(target_system / "wheels" / name):
            return True
    return False


def _is_target_esona_running(target_top: Path, target_system: Path) -> bool:
    if (target_system / "launcher").is_dir():
        layout = launcher.Layout(target_system / "launcher")
        if launcher.esona_is_running(layout):
            return True
    # 旧配置（一式直下に .env がある状態）も esona_is_running と同じ仕組みで検査する。
    if (target_top / ".env").is_file() or (target_top / ".env.production").is_file():
        legacy_layout = launcher.Layout(target_system / "launcher")
        legacy_layout.settings = target_top
        if launcher.esona_is_running(legacy_layout):
            return True
    return False


def _check_replace_locks(paths: list[Path]) -> None:
    """置き換え対象を同一親フォルダ内で一時リネームし、他プロセスによるロックを事前検出する。"""
    for path in paths:
        if not path.exists():
            continue
        probe = path.with_name(f".esona-lockcheck-{os.getpid()}-{path.name}")
        if probe.exists():
            probe = path.with_name(f".esona-lockcheck-{os.getpid()}-{dt.datetime.now():%H%M%S%f}-{path.name}")
        try:
            os.replace(path, probe)
            os.replace(probe, path)
        except OSError as error:
            if probe.exists() and not path.exists():
                try:
                    os.replace(probe, path)
                except OSError:
                    pass
            raise UpdateStopped(
                f"更新対象が使用中のため置き換えできません: {path} ({error})",
                action_hint="Accessのマイグレーションや復元など、他のバッチやプログラムを閉じてからもう一度実行してください。",
            ) from error


def _resolve_target_dir(source_system: Path, target_override: Path | None) -> Path:
    if target_override is not None:
        return target_override
    settings = _load_dotenv_values(source_system / "facility.env", source_system / "wheels")
    raw = settings.get(FACILITY_INSTALL_DIR_KEY, "").strip()
    if not raw:
        raise UpdateStopped(
            f"facility.env に {FACILITY_INSTALL_DIR_KEY} が設定されていません。",
            action_hint="開発担当者に連絡し、更新先の設定を含めて一式を作り直してもらってください。",
        )
    return Path(raw)


def _validate_target(source_top: Path, target_top: Path) -> None:
    if not target_top.is_dir():
        raise UpdateStopped(
            f"更新先のフォルダが見つかりません: {target_top}",
            action_hint="初回導入の場合は README.md の「導入」手順を行ってください。",
        )
    if source_top.resolve() == target_top.resolve():
        raise UpdateStopped(
            "更新元と更新先のフォルダが同じです。",
            action_hint="更新先のフォルダの中にあるバッチではなく、新しく持ち込んだ一式のバッチを実行してください。",
        )
    target_system = target_top / "system"
    if not (target_system / "version.txt").is_file() and not (target_top / "esona.bat").is_file():
        raise UpdateStopped(
            f"更新先のフォルダは esona の一式ではありません: {target_top}",
            action_hint="設定されたコピー先フォルダを確認してください。",
        )
    if _is_target_esona_running(target_top, target_system):
        raise UpdateStopped(
            "esona が起動中です。",
            action_hint="esona のターミナルをすべて閉じてから、もう一度実行してください。",
        )
    for work_dir_name in (STAGING_DIR_NAME, BACKUP_DIR_NAME):
        work_dir = target_top / work_dir_name
        if work_dir.exists():
            raise UpdateStopped(
                f"更新用の作業フォルダが残っています: {work_dir}",
                action_hint="別の更新が実行中でないか確認し、前回の更新が途中で止まっている場合は状態を確認してからやり直してください。",
            )


def _prepare_staging(
    source_top: Path,
    source_system: Path,
    staging_top: Path,
    *,
    rebuild_lib: bool,
    rebuild_access: bool,
    logger: BatchLogger,
) -> None:
    staging_top.mkdir(parents=False, exist_ok=False)
    staging_system = staging_top / "system"
    staging_system.mkdir(parents=False, exist_ok=False)

    for name in TOP_MANAGED_FILES:
        src = source_top / name
        if src.is_file():
            shutil.copy2(src, staging_top / name)

    for dir_name in SYSTEM_MANAGED_DIRS:
        src_dir = source_system / dir_name
        if src_dir.is_dir():
            shutil.copytree(src_dir, staging_system / dir_name)

    for file_name in SYSTEM_MANAGED_FILES:
        src_file = source_system / file_name
        if src_file.is_file():
            shutil.copy2(src_file, staging_system / file_name)

    prev_logger = trial_setup._logger
    trial_setup._logger = logger
    try:
        if rebuild_lib:
            logger.set_stage("新しい部品の準備", display_stage="新しいアプリ部品を準備しています")
            trial_setup.prepare_python_packages(
                lib_dir=staging_system / "lib",
                wheels_dir=staging_system / "wheels",
                requirements_file=staging_system / "requirements.txt",
                force=True,
            )
            logger.finish_stage("新しいアプリ部品を準備しました")

        if rebuild_access:
            logger.set_stage("Access読み取り環境の準備", display_stage="Access読み取り環境を準備しています")
            trial_setup.prepare_access_runtime(
                runtime_root=staging_system / "runtime" / "access32",
                wheels_dir=staging_system / "wheels",
            )
            logger.finish_stage("Access読み取り環境を準備しました")
    finally:
        trial_setup._logger = prev_logger


def _collect_unknown_entries(target_top: Path, target_system: Path) -> tuple[list[Path], list[Path]]:
    legacy_top_names = (
        set(launcher.FORMER_TOP_BATCHES)
        | set(trial_setup.LEGACY_DIRS)
        | set(trial_setup.LEGACY_FILES)
    )
    allowed_top = set(TOP_MANAGED_FILES) | TOP_KEEP_NAMES | legacy_top_names | {STAGING_DIR_NAME, BACKUP_DIR_NAME}
    allowed_system = set(SYSTEM_MANAGED_DIRS) | set(SYSTEM_MANAGED_FILES) | SYSTEM_KEEP_NAMES

    unknown_top = [p for p in sorted(target_top.iterdir()) if p.name not in allowed_top]
    unknown_system = [
        p for p in sorted(target_system.iterdir())
        if p.name not in allowed_system and not p.name.endswith(".bak")
    ]
    return unknown_top, unknown_system


def _swap_with_rollback(
    target_top: Path,
    target_system: Path,
    staging_top: Path,
    backup_top: Path,
    *,
    rebuild_lib: bool,
    rebuild_access: bool,
    logger: BatchLogger,
) -> None:
    backup_top.mkdir(parents=False, exist_ok=False)
    backup_system = backup_top / "system"
    backup_system.mkdir(parents=False, exist_ok=False)
    staging_system = staging_top / "system"

    moved_pairs: list[tuple[Path, Path]] = []
    placed_paths: list[Path] = []
    created_archive_dir: Path | None = None

    def move_and_record(orig: Path, dest: Path) -> None:
        if orig.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(orig), str(dest))
            moved_pairs.append((orig, dest))

    def place_from_staging(staged: Path, dest: Path) -> None:
        if staged.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staged), str(dest))
            placed_paths.append(dest)

    try:
        for name in TOP_MANAGED_FILES:
            move_and_record(target_top / name, backup_top / name)
        for dir_name in SYSTEM_MANAGED_DIRS:
            move_and_record(target_system / dir_name, backup_system / dir_name)
        for file_name in SYSTEM_MANAGED_FILES:
            move_and_record(target_system / file_name, backup_system / file_name)
        if rebuild_lib:
            move_and_record(target_system / "lib", backup_system / "lib")
        if rebuild_access:
            move_and_record(target_system / "runtime" / "access32", backup_system / "runtime" / "access32")

        for name in TOP_MANAGED_FILES:
            place_from_staging(staging_top / name, target_top / name)
        for dir_name in SYSTEM_MANAGED_DIRS:
            place_from_staging(staging_system / dir_name, target_system / dir_name)
        for file_name in SYSTEM_MANAGED_FILES:
            place_from_staging(staging_system / file_name, target_system / file_name)
        if rebuild_lib:
            place_from_staging(staging_system / "lib", target_system / "lib")
        if rebuild_access:
            place_from_staging(staging_system / "runtime" / "access32", target_system / "runtime" / "access32")

        unknown_top, unknown_system = _collect_unknown_entries(target_top, target_system)
        if unknown_top or unknown_system:
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            archive_dir = target_system / "old_layout" / f"update-{stamp}"
            index = 1
            while archive_dir.exists():
                index += 1
                archive_dir = target_system / "old_layout" / f"update-{stamp}_{index}"
            archive_dir.mkdir(parents=True, exist_ok=False)
            created_archive_dir = archive_dir

            for item in unknown_top:
                dest = archive_dir / item.name
                move_and_record(item, dest)
                logger.record(f"構成外の項目を退避しました: {item} -> {dest}")
            for item in unknown_system:
                dest = archive_dir / "system" / item.name
                move_and_record(item, dest)
                logger.record(f"構成外の項目を退避しました: {item} -> {dest}")
    except BaseException:
        logger.record("入れ替え中にエラーまたは中断が発生したため、更新前の状態へ戻します。")
        for placed in reversed(placed_paths):
            if placed.is_dir():
                shutil.rmtree(placed, ignore_errors=True)
            elif placed.exists():
                placed.unlink(missing_ok=True)
        for orig, dest in reversed(moved_pairs):
            if dest.exists() and not orig.exists():
                try:
                    orig.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dest), str(orig))
                except OSError as rollback_err:
                    logger.record(f"ロールバック中に一部を戻せませんでした: {orig} ({rollback_err})")
        if created_archive_dir is not None and created_archive_dir.exists():
            shutil.rmtree(created_archive_dir, ignore_errors=True)
        raise


def run_update(
    *,
    source_top: Path = SOURCE_TOP,
    source_system: Path = HERE,
    target_override: Path | None = None,
    assume_yes: bool = False,
) -> int:
    try:
        target_top = _resolve_target_dir(source_system, target_override)
        _validate_target(source_top, target_top)
    except UpdateStopped as stopped:
        print(f"[停止] {stopped}")
        print(f"次にすること: {stopped.action_hint}")
        return 1

    target_system = target_top / "system"
    target_ver_label, target_dt, _ = _parse_version_info(target_system)
    source_ver_label, source_dt, _ = _parse_version_info(source_system)

    print("esona を更新します。")
    print(f"  更新先フォルダ: {target_top}")
    print(f"  入っている版  : {target_ver_label}")
    print(f"  持ち込んだ版  : {source_ver_label}")
    if source_dt is not None and target_dt is not None and source_dt < target_dt:
        print("[警告] 持ち込んだ版の方が、現在入っている版より古い日時です。")

    if not assume_yes:
        try:
            answer = input("更新を実行しますか？ [y/N]: ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("更新を中止しました。何も変更していません。")
            return 0

    rebuild_lib = _needs_lib_rebuild(source_system, target_system)
    rebuild_access = _needs_access_runtime_rebuild(source_system, target_system)

    lock_targets = [
        *(target_top / name for name in TOP_MANAGED_FILES),
        *(target_system / name for name in SYSTEM_MANAGED_DIRS),
        *(target_system / name for name in SYSTEM_MANAGED_FILES),
    ]
    if rebuild_lib:
        lock_targets.append(target_system / "lib")
    if rebuild_access:
        lock_targets.append(target_system / "runtime" / "access32")

    try:
        _check_replace_locks(lock_targets)
    except UpdateStopped as stopped:
        print(f"[停止] {stopped}")
        print(f"次にすること: {stopped.action_hint}")
        return 1

    staging_top = target_top / STAGING_DIR_NAME
    backup_top = target_top / BACKUP_DIR_NAME
    log_path = target_top / "esona.log"
    created_staging = False
    created_backup = False

    with BatchLogger("esona の更新", log_path, app_root=target_system) as logger:
        logger.record(f"更新元: {source_top}")
        logger.record(f"更新先: {target_top}")
        logger.record(f"更新前の版: {target_ver_label}")
        logger.record(f"更新後の版: {source_ver_label}")
        try:
            logger.set_stage("更新ファイルの準備", display_stage="新しいファイルを準備しています")
            created_staging = not staging_top.exists()
            _prepare_staging(
                source_top,
                source_system,
                staging_top,
                rebuild_lib=rebuild_lib,
                rebuild_access=rebuild_access,
                logger=logger,
            )
            logger.finish_stage("新しいファイルを準備しました")

            logger.set_stage("ファイルの入れ替え", display_stage="プログラムを入れ替えています")
            created_backup = not backup_top.exists()
            _swap_with_rollback(
                target_top,
                target_system,
                staging_top,
                backup_top,
                rebuild_lib=rebuild_lib,
                rebuild_access=rebuild_access,
                logger=logger,
            )
            if backup_top.exists():
                shutil.rmtree(backup_top, ignore_errors=True)
            if staging_top.exists():
                shutil.rmtree(staging_top, ignore_errors=True)
            logger.finish_stage("プログラムを入れ替えました")

            logger.record(f"結果: 成功（{target_ver_label} -> {source_ver_label}）")
            logger.say("更新しました。esona.bat から起動してください。")
            return 0
        except KeyboardInterrupt:
            if created_staging and staging_top.exists():
                shutil.rmtree(staging_top, ignore_errors=True)
            if created_backup and backup_top.exists() and not any(backup_top.iterdir()):
                shutil.rmtree(backup_top, ignore_errors=True)
            logger.record("結果: 中断（KeyboardInterrupt）")
            logger.say("更新を中断しました。更新前の状態に戻しています。")
            return 130
        except FileExistsError as error:
            logger.record(f"結果: 停止（作業フォルダが既に存在します: {error}）")
            logger.say(f"[停止] 作業フォルダが既に存在するため中断しました: {error}")
            return 1
        except Exception as error:  # noqa: BLE001
            if created_staging and staging_top.exists():
                shutil.rmtree(staging_top, ignore_errors=True)
            if created_backup and backup_top.exists() and not any(backup_top.iterdir()):
                shutil.rmtree(backup_top, ignore_errors=True)
            logger.record(f"結果: 失敗（{type(error).__name__}）")
            logger.record_failure(error)
            return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="施設の esona を持ち込んだ一式で更新します")
    parser.add_argument("--target", type=Path, help="更新先フォルダ（省略時は facility.env の FACILITY_INSTALL_DIR）")
    parser.add_argument("--yes", action="store_true", help="確認を省略して更新を実行する")
    args = parser.parse_args(argv)
    return run_update(target_override=args.target, assume_yes=args.yes)


if __name__ == "__main__":
    raise SystemExit(main())
