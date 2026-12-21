"""施設の esona をバンドルで更新する。update.bat から実行する。"""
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
    BUNDLE_TOP_FILES,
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
INSTALL_MARKER_NAME = ".esona-install-in-progress"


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


class AlreadyInstalled(UpdateStopped):
    """インストール先に既に esona が導入されているため、インストールを止めた。"""


def _validate_source(source_top: Path, source_system: Path) -> None:
    missing: list[str] = []
    for name in BUNDLE_TOP_FILES:
        if not (source_top / name).is_file():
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


def _validate_target(source_top: Path, target_top: Path) -> None:
    if not target_top.is_dir():
        raise UpdateStopped(
            f"インストール先フォルダが見つかりません: {target_top}",
            action_hint="初回インストールの場合は README.md の「インストール」手順を行ってください。",
        )
    if source_top.resolve() == target_top.resolve():
        raise UpdateStopped(
            "更新元とインストール先のフォルダが同じです。",
            action_hint="インストール先ではなく、新しいバンドルの update.bat を実行してください。",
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

    for name, src_file in ((ENTRY_BATCH, source_system / ENTRY_BATCH), ("README.md", source_top / "README.md")):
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


def _apply_staged_files(
    target_top: Path,
    target_system: Path,
    staging_top: Path,
) -> None:
    staging_system = staging_top / "system"
    target_system.mkdir(parents=True, exist_ok=True)

    for dir_name in SYSTEM_MANAGED_DIRS:
        _replace_dir(staging_system / dir_name, target_system / dir_name)

    _replace_dir(staging_system / "lib", target_system / "lib")
    _replace_dir(staging_system / "runtime" / "access32", target_system / "runtime" / "access32")

    for name in INSTALL_TOP_FILES:
        os.replace(staging_top / name, target_top / name)

    for file_name in SYSTEM_MANAGED_FILES:
        os.replace(staging_system / file_name, target_system / file_name)


def _apply_staged_update(
    target_top: Path,
    target_system: Path,
    staging_top: Path,
    *,
    logger: BatchLogger,
) -> None:
    _apply_staged_files(target_top, target_system, staging_top)
    _archive_unknown_entries(target_top, target_system, logger)


def run_update(
    *,
    source_top: Path = SOURCE_TOP,
    source_system: Path = HERE,
    target_override: Path | None = None,
    assume_yes: bool = False,
) -> int:
    try:
        _validate_source(source_top, source_system)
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
    print(f"  インストール先    : {target_top}")
    print(f"  現在のバージョン  : {target_ver_label}")
    print(f"  新しいバージョン  : {source_ver_label}")
    if source_dt is not None and target_dt is not None and source_dt < target_dt:
        print("[警告] 新しいバージョンの方が、現在のバージョンより古い日時です。")

    if not assume_yes:
        try:
            answer = input("更新を実行しますか？ [y/N]: ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("更新を中止しました。何も変更していません。")
            return 0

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

    with BatchLogger("esona の更新", log_path, app_root=target_system) as logger:
        logger.record(f"更新元: {source_top}")
        logger.record(f"インストール先: {target_top}")
        logger.record(f"更新前バージョン: {target_ver_label}")
        logger.record(f"更新後バージョン: {source_ver_label}")
        try:
            logger.set_stage("更新ファイルの準備", display_stage="新しいファイルを準備しています")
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

            logger.set_stage("ファイルの入れ替え", display_stage="プログラムを入れ替えています")
            _apply_staged_update(
                target_top,
                target_system,
                staging_top,
                logger=logger,
            )
            if staging_top.exists():
                shutil.rmtree(staging_top, ignore_errors=True)
            logger.finish_stage("プログラムを入れ替えました")

            logger.record(f"結果: 成功（{target_ver_label} -> {source_ver_label}）")
            logger.say("更新しました。esona.bat から起動してください。")
            return 0
        except KeyboardInterrupt:
            logger.record("結果: 中断（KeyboardInterrupt）")
            logger.say("更新を中断しました。update.bat をもう一度実行してください。")
            return 130
        except Exception as error:  # noqa: BLE001
            logger.record(f"結果: 失敗（{type(error).__name__}）")
            logger.record_failure(error)
            logger.say("更新を完了できませんでした。update.bat をもう一度実行してください。")
            return 1


def _validate_install_target(source_top: Path, target_top: Path) -> None:
    if source_top.resolve() == target_top.resolve():
        raise UpdateStopped(
            "インストール元とインストール先のフォルダが同じです。",
            action_hint="FACILITY_INSTALL_DIR に別のフォルダを設定してバンドルを再作成してください。",
        )
    if target_top.exists() and not target_top.is_dir():
        raise UpdateStopped(
            f"インストール先に同名のファイルが存在するためインストールできません: {target_top}",
            action_hint="FACILITY_INSTALL_DIR の設定を確認してください。",
        )
    if target_top.is_dir():
        if (target_top / INSTALL_MARKER_NAME).is_file():
            return
        target_system = target_top / "system"
        if (target_system / "version.txt").is_file() or (target_top / ENTRY_BATCH).is_file():
            raise AlreadyInstalled(
                "すでに esona がインストールされています。",
                action_hint="更新は update.bat を開いてください。",
            )
        if any(target_top.iterdir()):
            raise UpdateStopped(
                f"インストール先フォルダが空ではありません: {target_top}",
                action_hint="空のフォルダを指定するか、不要なファイルを移動してからもう一度実行してください。",
            )


def run_install(
    *,
    source_top: Path = SOURCE_TOP,
    source_system: Path = HERE,
    target_override: Path | None = None,
    assume_yes: bool = False,
) -> int:
    try:
        _validate_source(source_top, source_system)
        target_top = _resolve_target_dir(source_system, target_override)
        _validate_install_target(source_top, target_top)
    except AlreadyInstalled as stopped:
        target_top = _resolve_target_dir(source_system, target_override)
        target_system = target_top / "system"
        log_path = target_top / "esona.log"
        with BatchLogger("esona のインストール", log_path, app_root=target_system if target_system.is_dir() else source_system) as logger:
            logger.record(f"インストール元: {source_top}")
            logger.record(f"インストール先: {target_top}")
            logger.record(f"結果: 停止（{stopped}）")
            logger.say(f"[停止] {stopped}")
            logger.say(f"次にすること: {stopped.action_hint}")
        return 1
    except UpdateStopped as stopped:
        print(f"[停止] {stopped}")
        print(f"次にすること: {stopped.action_hint}")
        return 1

    source_ver_label, _, _ = _parse_version_info(source_system)
    print("esona をインストールします。")
    print(f"  インストール先: {target_top}")
    print(f"  バージョン    : {source_ver_label}")

    if not assume_yes:
        try:
            answer = input("インストールを実行しますか？ [y/N]: ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("インストールを中止しました。何も変更していません。")
            return 0

    target_top.mkdir(parents=True, exist_ok=True)
    marker_path = target_top / INSTALL_MARKER_NAME
    marker_path.write_text("installing\n", encoding="utf-8")
    target_system = target_top / "system"
    staging_top = target_top / STAGING_DIR_NAME
    log_path = target_top / "esona.log"

    with BatchLogger("esona のインストール", log_path, app_root=source_system) as logger:
        logger.record(f"インストール元: {source_top}")
        logger.record(f"インストール先: {target_top}")
        logger.record(f"バージョン: {source_ver_label}")
        try:
            logger.set_stage("インストールファイルの準備", display_stage="ファイルを準備しています")
            _prepare_staging(
                source_top,
                source_system,
                staging_top,
                logger=logger,
            )
            logger.finish_stage("ファイルを準備しました")

            logger.set_stage("ファイルの配置", display_stage="プログラムを配置しています")
            _apply_staged_files(target_top, target_system, staging_top)
            if staging_top.exists():
                shutil.rmtree(staging_top, ignore_errors=True)
            marker_path.unlink(missing_ok=True)
            logger.finish_stage("プログラムを配置しました")

            logger.record(f"結果: 成功（{source_ver_label}）")
            logger.say(f"インストールしました。{target_top / ENTRY_BATCH} を開いて「trial を起動」を実行してください。")
            return 0
        except KeyboardInterrupt:
            shutil.rmtree(staging_top, ignore_errors=True)
            logger.record("結果: 中断（KeyboardInterrupt）")
            logger.say("インストールを中断しました。install.bat をもう一度実行してください。")
            return 130
        except Exception as error:  # noqa: BLE001
            shutil.rmtree(staging_top, ignore_errors=True)
            logger.record(f"結果: 失敗（{type(error).__name__}）")
            logger.record_failure(error)
            logger.say("インストールを完了できませんでした。install.bat をもう一度実行してください。")
            return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="施設の esona をバンドルで更新・インストールします")
    parser.add_argument("--install", action="store_true", help="新規インストールを実行する")
    parser.add_argument("--target", type=Path, help="インストール先フォルダ（省略時は facility.env の FACILITY_INSTALL_DIR）")
    parser.add_argument("--yes", action="store_true", help="確認を省略して実行する")
    args = parser.parse_args(argv)
    if args.install:
        return run_install(target_override=args.target, assume_yes=args.yes)
    return run_update(target_override=args.target, assume_yes=args.yes)


if __name__ == "__main__":
    raise SystemExit(main())
