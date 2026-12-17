"""本番の施設DBのバックアップの保存先を決め、その場で1回取って確かめる。backup_setup.bat から実行する。"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
HERE = _SCRIPT_DIR if (_SCRIPT_DIR / "app").is_dir() else _SCRIPT_DIR.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

os.environ["ESONA_ENV_FILE"] = str(HERE / ".env.production")

from app import backup, config  # noqa: E402
from app.batch_log import BatchLogger, default_log_path  # noqa: E402


def _choose_folder() -> Path | None:
    import tkinter
    from tkinter import filedialog

    window = tkinter.Tk()
    window.withdraw()
    chosen = filedialog.askdirectory(title="バックアップを保存する NAS のフォルダを選んでください")
    window.destroy()
    return Path(chosen) if chosen else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, help="保存先。省略時はフォルダ選択画面を開く")
    args = parser.parse_args()
    with BatchLogger("バックアップの設定", default_log_path(), app_root=HERE) as log:
        try:
            if not (HERE / ".env.production").is_file():
                log.say("本番の設定がまだありません。先に production_start を1回実行してください。")
                return 1
            folder = args.path or _choose_folder()
            if folder is None:
                log.say("フォルダが選ばれませんでした。何も変更していません。")
                return 1
            previous = backup.destination(HERE)
            backup.set_destination(HERE, folder)
            log.say(f"保存先: {folder}")
            log.say("1回バックアップして、書き込めるか確かめます。")
            try:
                saved = backup.take(HERE, config.app_db(), dt.date.today())
            except backup.BackupError as error:
                if previous is None:
                    (HERE / backup.SETTINGS_FILE).unlink()
                else:
                    backup.set_destination(HERE, previous)
                log.say(f"{error}\n保存先は変更していません。")
                return 1
            log.say(f"保存できました: {saved}")
            log.say("完了です。以後は、本番の esona が起動している日に自動で保存します。")
            return 0
        except Exception as error:  # noqa: BLE001
            log.record_failure(error)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
