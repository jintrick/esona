"""esona が読む i-MEDIC データベースを、現行と移行先の間で切り替える。

接続先ごとの設定は imedic_targets.json に保存し、2回目からは聞かない。読み取り専用で接続できることを
確かめてから設定ファイルを書き換える。imedic_switch.bat から実行する。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Callable

import psycopg2
from dotenv import dotenv_values

_SCRIPT_DIR = Path(__file__).resolve().parent
HERE = _SCRIPT_DIR if (_SCRIPT_DIR / "app").is_dir() else _SCRIPT_DIR.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from app.batch_log import BatchLogger, default_log_path  # noqa: E402
from app.db.connect_error import PASSWORD, USER, explain  # noqa: E402

FIELDS = ("HOST", "PORT", "NAME", "USER", "PASSWORD")
TARGETS = {"current": "現行", "destination": "移行先"}
LOCAL_HOSTS = ("127.0.0.1", "localhost")
TARGETS_FILE = "imedic_targets.json"


class Stop(RuntimeError):
    """切り替えずに止める理由。文はそのまま画面に出す。"""


def _imedic_values(env_path: Path) -> dict[str, str]:
    values = dotenv_values(env_path, encoding="utf-8-sig", interpolate=False)
    return {field: values.get(f"IMEDIC_DB_{field}") or "" for field in FIELDS}


def load_targets(root: Path, ask: Callable[[str], str]) -> dict[str, dict[str, str]]:
    """保存済みの接続先。初回は、設定ファイルにある値から組み立てる。"""
    path = root / TARGETS_FILE
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    targets: dict[str, dict[str, str]] = {}
    for env_path in (root / ".env.production", root / ".env"):
        if not env_path.is_file():
            continue
        values = _imedic_values(env_path)
        if values["HOST"]:
            targets.setdefault("current" if values["HOST"] in LOCAL_HOSTS else "destination", values)
    if not targets:
        raise Stop("i-MEDIC の接続設定がありません。先にメニューの「trial を起動」で設定を済ませてください。")
    known = next(iter(targets.values()))
    if "current" not in targets:
        # 現行の i-MEDIC は、esona と同じ機械で動いている。
        targets["current"] = {**known, "HOST": "127.0.0.1", "PORT": "5432"}
    if "destination" not in targets:
        host = ask("移行先の i-MEDIC のIPアドレスを入れてください")
        if not host:
            raise Stop("移行先のIPアドレスが入力されなかったので、何も変更していません。")
        targets["destination"] = {**known, "HOST": host, "PORT": "5432"}
    return targets


def save_targets(root: Path, targets: dict[str, dict[str, str]]) -> None:
    staged = root / f"{TARGETS_FILE}.new"
    staged.write_text(json.dumps(targets, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(staged, root / TARGETS_FILE)


def verify(target: dict[str, str], say: Callable[[str], None], ask: Callable[[str], str]) -> None:
    """読み取り専用でつなぎ、i-MEDIC のテーブルを読めることを確かめる。ユーザー名・パスワードは聞き直す。"""
    while True:
        try:
            conn = psycopg2.connect(
                host=target["HOST"], port=int(target["PORT"]), dbname=target["NAME"],
                user=target["USER"], password=target["PASSWORD"], connect_timeout=10,
                options="-c default_transaction_read_only=on -c statement_timeout=30000",
            )
            break
        except (psycopg2.OperationalError, UnicodeDecodeError) as error:
            problem = explain(error, what="i-MEDIC", host=target["HOST"], port=int(target["PORT"]),
                              user=target["USER"], dbname=target["NAME"])
            if problem.kind not in (PASSWORD, USER):
                raise Stop(f"接続できないので、切り替えませんでした。\n{problem.message}") from error
            say("ユーザー名かパスワードが違います。")
            user = ask("ユーザー名（やめる場合は、何も入れずに Enter）")
            if not user:
                raise Stop("切り替えませんでした。") from error
            target["USER"] = user
            target["PASSWORD"] = ask(f"ユーザー名 {user} のパスワード")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM tbl_ptinf LIMIT 1")
    except psycopg2.Error as error:
        raise Stop(f"接続はできましたが、i-MEDIC のデータを読めないので、切り替えませんでした。（{error.pgcode}）") from error
    finally:
        conn.close()


def write_env(env_path: Path, target: dict[str, str]) -> None:
    text = env_path.read_text(encoding="utf-8-sig")
    for field in FIELDS:
        line = f"IMEDIC_DB_{field}={target[field]}"
        text, count = re.subn(
            rf"(?m)^[ \t]*IMEDIC_DB_{field}[ \t]*=.*$", lambda _match, line=line: line, text,
        )
        if not count:
            text = text.rstrip("\n") + f"\n{line}\n"
    staged = env_path.with_name(f"{env_path.name}.new")
    staged.write_text(text, encoding="utf-8")
    os.replace(staged, env_path)


def _choose(question: str, options: dict[str, str], ask: Callable[[str], str]) -> str:
    keys = list(options)
    listing = "\n".join(f"  {n}: {options[key]}" for n, key in enumerate(keys, 1))
    while True:
        answer = ask(f"{question}\n{listing}\n  何も入れずに Enter で、何も変えずに終わります")
        if not answer:
            raise Stop("何も変更していません。")
        if answer.isdigit() and 1 <= int(answer) <= len(keys):
            return keys[int(answer) - 1]


def switch(root: Path, say: Callable[[str], None], ask: Callable[[str], str]) -> None:
    env_path = root / ".env"
    production = root / ".env.production"
    if production.is_file():
        env_path = _choose("どちらの esona の接続先を変えますか。",
                           {str(production): "本番", str(env_path): "trial"}, ask)
        env_path = Path(env_path)
    targets = load_targets(root, ask)
    now = _imedic_values(env_path)
    say(f"いまの接続先: {now['HOST']}:{now['PORT']} の {now['NAME']}")
    key = _choose("接続先をどちらにしますか。", {
        key: f"{label}（{targets[key]['HOST']}:{targets[key]['PORT']} の {targets[key]['NAME']}）"
        for key, label in TARGETS.items()
    }, ask)
    target = targets[key]
    verify(target, say, ask)
    say("読み取り専用で接続できることを確かめました。")
    save_targets(root, targets)
    write_env(env_path, target)
    say(f"接続先を{TARGETS[key]}にしました。esona を起動し直すと反映されます。")


def main() -> int:
    with BatchLogger("i-MEDIC 接続先の切り替え", default_log_path(), app_root=HERE) as log:
        def ask(label: str) -> str:
            # 答えにはパスワードが含まれるので、ログファイルには質問だけを残す。
            log.say(label)
            return input("入力: ").strip()

        try:
            switch(HERE, log.say, ask)
            return 0
        except Stop as reason:
            log.say(str(reason))
            return 1
        except KeyboardInterrupt:
            log.say("中断しました。")
            return 1
        except Exception as error:  # noqa: BLE001
            log.record_failure(error)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
