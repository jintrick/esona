"""施設の esona をバンドルで更新またはインストールする。update.bat / install.bat から実行する。"""
from __future__ import annotations

import argparse
import datetime as dt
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
    ENTRY_BATCH,
    INSTALL_TOP_FILES,
    SYSTEM_MANAGED_DIRS,
    SYSTEM_MANAGED_FILES,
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


def _validate_source(source_top: Path, source_system: Path) -> None:
    missing: list[str] = []
    for name in INSTALL_TOP_FILES:
        if name == ENTRY_BATCH:
            if not (source_system / name).is_file():
                missing.append(f"system/{name}")
        elif not (source_top / name).is_file():
            missing.append(name)
    for dir_name in SYSTEM_MANAGED_DIRS:
        if not (source_system / dir_name).is_dir():
            missing.append(f"system/{dir_name}")
    for file_name in SYSTEM_MANAGED_FILES:
        if not (source_system / file_name).is_file():
            missing.append(f"system/{file_name}")
    if missing:
        raise UpdateStopped(
            f"バンドルに必要なファイルまたはフォルダがありません: {', '.join(missing)}",
            action_hint="バンドルを再作成してください。",
        )


def _resolve_target_dir(source_system: Path, target_override: Path | None) -> Path:
    if target_override is not None:
        return target_override
    settings = _load_dotenv_values(source_system / "facility.env", source_system / "wheels")
    raw = settings.get(FACILITY_INSTALL_DIR_KEY, "").strip()
    if not raw:
        raise UpdateStopped(
            f"facility.env に {FACILITY_INSTALL_DIR_KEY} が設定されていません。",
            action_hint="FACILITY_INSTALL_DIR を設定してバンドルを再作成してください。",
        )
    return Path(raw)


def _validate_target(source_top: Path, target_top: Path, *, allow_install: bool = False) -> bool:
    if source_top.resolve() == target_top.resolve():
        raise UpdateStopped(
            "更新元とインストール先のフォルダが同じです。",
            action_hint="インストール先ではなく、新しいバンドルの update.bat を実行してください。",
        )
    if target_top.exists() and not target_top.is_dir():
        raise UpdateStopped(
            f"インストール先がフォルダではありません: {target_top}",
            action_hint="FACILITY_INSTALL_DIR の設定を確認してください。",
        )
    is_missing_or_empty = not target_top.exists() or not any(target_top.iterdir())
    if is_missing_or_empty:
        if allow_install:
            return True
        if not target_top.exists():
            raise UpdateStopped(
                f"インストール先フォルダが見つかりません: {target_top}",
                action_hint="初回インストールの場合は README.md の「インストール」手順を行ってください。",
            )
    target_system = target_top / "system"
    if not (target_system / "version.txt").is_file() and not (target_top / "esona.bat").is_file():
        raise UpdateStopped(
            f"インストール先フォルダは esona のバンドル構成ではありません: {target_top}",
            action_hint="FACILITY_INSTALL_DIR の設定を確認してください。",
        )
    if _is_target_esona_running(target_top, target_system):
        raise UpdateStopped(
            "esona が起動中です。",
            action_hint="esona のターミナルをすべて閉じてから、もう一度実行してください。",
        )
    return False


def _prepare_staging(
    source_top: Path,
    source_system: Path,
    staging_top: Path,
    *,
    logger: BatchLogger,
) -> None:
    if staging_top.exists():
        shutil.rmtree(staging_top)
    staging_system = staging_top / "system"
    staging_system.mkdir(parents=True, exist_ok=True)

    for name in INSTALL_TOP_FILES:
        src_file = source_system / name if name == ENTRY_BATCH else source_top / name
        shutil.copy2(src_file, staging_top / name)

    for dir_name in SYSTEM_MANAGED_DIRS:
        shutil.copytree(source_system / dir_name, staging_system / dir_name)

    for file_name in SYSTEM_MANAGED_FILES:
        shutil.copy2(source_system / file_name, staging_system / file_name)

    prev_logger = trial_setup._logger
    trial_setup._logger = logger
    try:
        logger.set_stage("Python パッケージのインストール", display_stage="Python パッケージをインストールしています")
        trial_setup.prepare_python_packages(
            lib_dir=staging_system / "lib",
            wheels_dir=staging_system / "wheels",
            requirements_file=staging_system / "requirements.txt",
            force=True,
        )
        logger.finish_stage("Python パッケージをインストールしました")

        logger.set_stage("Access 読み取り用の 32 ビット版 Python の準備", display_stage="Access 読み取り用の 32 ビット版 Python を準備しています")
        trial_setup.prepare_access_runtime(
            runtime_root=staging_system / "runtime" / "access32",
            wheels_dir=staging_system / "wheels",
        )
        logger.finish_stage("Access 読み取り用の 32 ビット版 Python を準備しました")
    finally:
        trial_setup._logger = prev_logger


def _replace_dir(src_dir: Path, dest_dir: Path) -> None:
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src_dir, dest_dir)


def _archive_unknown_entries(target_top: Path, target_system: Path, logger: BatchLogger) -> None:
    legacy_top_names = (
        set(launcher.FORMER_TOP_BATCHES)
        | set(trial_setup.LEGACY_DIRS)
        | set(trial_setup.LEGACY_FILES)
    )
    allowed_top = set(INSTALL_TOP_FILES) | TOP_KEEP_NAMES | legacy_top_names | {STAGING_DIR_NAME}
    allowed_system = set(SYSTEM_MANAGED_DIRS) | set(SYSTEM_MANAGED_FILES) | SYSTEM_KEEP_NAMES

    unknown_top = [p for p in sorted(target_top.iterdir()) if p.name not in allowed_top]
    unknown_system = [p for p in sorted(target_system.iterdir()) if p.name not in allowed_system]
    if not unknown_top and not unknown_system:
        return

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    archive_dir = target_system / "old_layout" / f"update-{stamp}"
    index = 1
    while archive_dir.exists():
        index += 1
        archive_dir = target_system / "old_layout" / f"update-{stamp}_{index}"
    archive_dir.mkdir(parents=True, exist_ok=True)

    for item in unknown_top:
        dest = archive_dir / item.name
        shutil.move(str(item), str(dest))
        logger.record(f"構成外の項目を退避しました: {item} -> {dest}")
    for item in unknown_system:
        dest = archive_dir / "system" / item.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(item), str(dest))
        logger.record(f"構成外の項目を退避しました: {item} -> {dest}")


def _apply_staged_update(
    target_top: Path,
    target_system: Path,
    staging_top: Path,
    *,
    logger: BatchLogger,
) -> None:
    staging_system = staging_top / "system"

    for dir_name in SYSTEM_MANAGED_DIRS:
        _replace_dir(staging_system / dir_name, target_system / dir_name)

    _replace_dir(staging_system / "lib", target_system / "lib")
    _replace_dir(staging_system / "runtime" / "access32", target_system / "runtime" / "access32")

    for name in INSTALL_TOP_FILES:
        os.replace(staging_top / name, target_top / name)

    for file_name in SYSTEM_MANAGED_FILES:
        os.replace(staging_system / file_name, target_system / file_name)

    _archive_unknown_entries(target_top, target_system, logger)


def run_update(
    *,
    source_top: Path = SOURCE_TOP,
    source_system: Path = HERE,
    target_override: Path | None = None,
    assume_yes: bool = False,
    allow_install: bool = False,
) -> int:
    try:
        _validate_source(source_top, source_system)
        target_top = _resolve_target_dir(source_system, target_override)
        is_install = _validate_target(source_top, target_top, allow_install=allow_install)
    except UpdateStopped as stopped:
        print(f"[停止] {stopped}")
        print(f"次にすること: {stopped.action_hint}")
        return 1

    action_label = "インストール" if is_install else "更新"
    target_system = target_top / "system"
    source_ver_label, source_dt, _ = _parse_version_info(source_system)
    if is_install:
        target_ver_label, target_dt = "(未導入)", None
    else:
        target_ver_label, target_dt, _ = _parse_version_info(target_system)

    print(f"esona を{action_label}します。")
    print(f"  インストール先    : {target_top}")
    if not is_install:
        print(f"  現在のバージョン  : {target_ver_label}")
    print(f"  新しいバージョン  : {source_ver_label}")
    if not is_install and source_dt is not None and target_dt is not None and source_dt < target_dt:
        print("[警告] 新しいバージョンの方が、現在のバージョンより古い日時です。")

    if not assume_yes:
        try:
            answer = input(f"{action_label}を実行しますか？ [y/N]: ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print(f"{action_label}を中止しました。何も変更していません。")
            return 0

    if is_install:
        target_top.mkdir(parents=True, exist_ok=True)

    lock_targets = [
        *(target_top / name for name in INSTALL_TOP_FILES),
        *(target_system / name for name in SYSTEM_MANAGED_DIRS),
        *(target_system / name for name in SYSTEM_MANAGED_FILES),
        target_system / "lib",
        target_system / "runtime" / "access32",
    ]

    try:
        _check_replace_locks(lock_targets)
    except UpdateStopped as stopped:
        print(f"[停止] {stopped}")
        print(f"次にすること: {stopped.action_hint}")
        return 1

    staging_top = target_top / STAGING_DIR_NAME
    log_path = target_top / "esona.log"

    with BatchLogger(f"esona の{action_label}", log_path, app_root=target_system) as logger:
        logger.record(f"配布元: {source_top}")
        logger.record(f"インストール先: {target_top}")
        if not is_install:
            logger.record(f"更新前バージョン: {target_ver_label}")
        logger.record(f"バージョン: {source_ver_label}")
        try:
            logger.set_stage(f"{action_label}ファイルの準備", display_stage="新しいファイルを準備しています")
            _prepare_staging(
                source_top,
                source_system,
                staging_top,
                logger=logger,
            )
            logger.finish_stage("新しいファイルを準備しました")

            if _is_target_esona_running(target_top, target_system):
                shutil.rmtree(staging_top, ignore_errors=True)
                logger.record("結果: 停止（入れ替え直前に esona の起動を検出）")
                logger.say("[停止] esona が起動中です。")
                logger.say("次にすること: esona のターミナルをすべて閉じてから、もう一度実行してください。")
                return 1

            logger.set_stage("ファイルの入れ替え", display_stage="プログラムを配置しています")
            _apply_staged_update(
                target_top,
                target_system,
                staging_top,
                logger=logger,
            )
            if staging_top.exists():
                shutil.rmtree(staging_top, ignore_errors=True)
            logger.finish_stage("プログラムを配置しました")

            result_detail = source_ver_label if is_install else f"{target_ver_label} -> {source_ver_label}"
            logger.record(f"結果: 成功（{result_detail}）")
            logger.say(f"{action_label}しました。インストール先フォルダの esona.bat から起動してください。")
            return 0
        except KeyboardInterrupt:
            logger.record("結果: 中断（KeyboardInterrupt）")
            if is_install:
                logger.say("インストールを中断しました。インストール先の中身を手で消してから、install.bat をもう一度開いてください。")
            else:
                logger.say("更新を中断しました。update.bat をもう一度実行してください。")
            return 130
        except Exception as error:  # noqa: BLE001
            logger.record(f"結果: 失敗（{type(error).__name__}）")
            logger.record_failure(error)
            if is_install:
                logger.say("インストールを完了できませんでした。インストール先の中身を手で消してから、install.bat をもう一度開いてください。")
            else:
                logger.say("更新を完了できませんでした。update.bat をもう一度実行してください。")
            return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="施設の esona をバンドルで更新またはインストールします")
    parser.add_argument("--target", type=Path, help="インストール先フォルダ（省略時は facility.env の FACILITY_INSTALL_DIR）")
    parser.add_argument("--yes", action="store_true", help="確認を省略して実行する")
    parser.add_argument("--install", action="store_true", help="インストール先が無い、または空のとき初回インストールとして実行する")
    args = parser.parse_args(argv)
    return run_update(target_override=args.target, assume_yes=args.yes, allow_install=args.install)


if __name__ == "__main__":
    raise SystemExit(main())
