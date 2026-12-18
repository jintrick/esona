"""本番のアプリ用DBを、選んだ日のバックアップに戻す。restore.bat から実行する。"""
from __future__ import annotations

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


def main() -> int:
    with BatchLogger("バックアップからの復元", default_log_path(), app_root=HERE) as log:
        def ask(label: str) -> str:
            log.say(label)
            answer = input("入力: ").strip()
            log.record(f"入力: {answer}")
            return answer

        try:
            folder = backup.destination(HERE)
            if folder is None or not folder.is_dir():
                log.say("バックアップの保存先が開けません。先にメニューの「バックアップの保存先を選ぶ」を実行してください。")
                return 1
            settings = config.app_db()
            found = backup.backups(folder, settings.name)
            if not found:
                log.say(f"バックアップがありません: {folder}")
                return 1
            days = sorted(found, reverse=True)
            listing = "\n".join(f"  {n}: {day}" for n, day in enumerate(days, 1))
            answer = ""
            while not (answer.isdigit() and 1 <= int(answer) <= len(days)):
                answer = ask(f"どの日に戻しますか。番号を入れてください。\n{listing}\n  何も入れずに Enter で、何も変えずに終わります")
                if not answer:
                    log.say("何も変更していません。")
                    return 0
            day = days[int(answer) - 1]
            if ask(f"本番のデータを {day} の状態に戻します。それより後に書いた帳票は見えなくなります。\n続ける場合は 1 を入れてください。何も入れずに Enter で、何も変えずに終わります") != "1":
                log.say("何も変更していません。")
                return 0
            previous = backup.restore(found[day], settings, dt.datetime.now())
            log.say(f"{day} の状態に戻しました。戻す前のデータは {previous} に残っています。")
            return 0
        except backup.BackupError as error:
            log.say(str(error))
            return 1
        except Exception as error:  # noqa: BLE001
            log.record_failure(error)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
