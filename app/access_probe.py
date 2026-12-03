"""施設で Access の読み取りが止まる箇所を突き止める調査用バッチ。

移行はせず、独自データ用DBにも書かない。表を1つずつ 32 ビット Python で読み、
経過を画面と esona.log に出し続ける。上限を過ぎた表は打ち切り、そのとき
プログラムのどの行で止まっていたか（コードの位置だけ）を記録に残す。表の中身は残さない。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from app import access_migration, access_reader, batch_log

TABLE_LIMIT_SECONDS = 60
PROGRESS_INTERVAL_SECONDS = 10
# 子プロセスが自分で止まった箇所を書き出してから終わるまでの猶予。
DUMP_BEFORE_SECONDS = 5

CHILD_CODE = (
    "import faulthandler, sys\n"
    f"faulthandler.dump_traceback_later({TABLE_LIMIT_SECONDS - DUMP_BEFORE_SECONDS}, exit=True)\n"
    "from app import access_reader\n"
    "sys.exit(access_reader.main())\n"
)
DRIVER_CODE = (
    "import json, pyodbc\n"
    "print(json.dumps([d for d in pyodbc.drivers() if 'Access' in d]))\n"
)
CODE_LOCATION = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+) in (?P<func>[\w<>]+)\s*$')


def _code_locations(stderr: str) -> list[str]:
    """Keep only 'file:line in function' from a faulthandler dump."""
    locations = []
    for line in stderr.splitlines():
        match = CODE_LOCATION.match(line)
        if match:
            name = Path(match["file"]).name
            locations.append(f"{name}:{match['line']} in {match['func']}")
    return locations


def _log_drivers(log: batch_log.BatchLogger) -> None:
    try:
        completed = subprocess.run(
            [str(access_reader.ACCESS_PYTHON), "-X", "utf8", "-c", DRIVER_CODE],
            capture_output=True, timeout=30, cwd=access_reader.HERE, check=False,
        )
        drivers = json.loads(completed.stdout.decode("utf-8"))
    except Exception as error:  # noqa: BLE001 - the probe must keep going
        log.say(f"      Access ドライバーの一覧を取れませんでした（{type(error).__name__}）。")
        return
    log.say(f"      入っている Access ドライバー: {', '.join(drivers) or 'なし'}")
    chosen = next((name for name in access_reader.ACCESS_DRIVERS if name in drivers), None)
    log.say(f"      使う Access ドライバー: {chosen or 'なし'}")


def _probe_table(
    path: Path, spec: dict[str, Any], index: int, total: int, log: batch_log.BatchLogger,
) -> bool:
    label = f"表{index}/{total}「{spec['table']}」"
    log.say(f"{label}を読みます。")
    request = json.dumps(
        {"path": str(path.resolve()), "tables": [spec]}, ensure_ascii=False,
    ).encode("utf-8")
    started = time.monotonic()
    process = subprocess.Popen(
        [str(access_reader.ACCESS_PYTHON), "-X", "utf8", "-c", CHILD_CODE],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=access_reader.HERE,
    )
    stdout = stderr = b""
    timed_out = False
    try:
        process.stdin.write(request)
        process.stdin.close()
    except OSError:
        pass
    while True:
        try:
            stdout, stderr = process.communicate(timeout=PROGRESS_INTERVAL_SECONDS)
            break
        except subprocess.TimeoutExpired:
            elapsed = int(time.monotonic() - started)
            if elapsed >= TABLE_LIMIT_SECONDS + DUMP_BEFORE_SECONDS:
                timed_out = True
                process.kill()
                stdout, stderr = process.communicate()
                break
            log.say(f"      {label}を読んでいます… {elapsed}秒")
    elapsed = time.monotonic() - started
    locations = _code_locations(stderr.decode("utf-8", errors="replace"))
    if timed_out or (not stdout and locations):
        log.say(f"      {label}: {int(elapsed)}秒で打ち切りました。")
        _say_locations(log, locations)
        return False
    try:
        response = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        log.say(
            f"      {label}: 結果を受け取れませんでした（終了コード {process.returncode}、"
            f"{elapsed:.1f}秒）。"
        )
        _say_locations(log, locations)
        return False
    error = response.get("error") if isinstance(response, dict) else None
    if isinstance(error, dict):
        diagnostic = access_reader._validated_diagnostic(error.get("diagnostic")) or {}
        details = ", ".join(
            f"{key}={value}" for key, value in diagnostic.items() if value not in (None, [])
        )
        log.say(f"      {label}: 失敗しました（{elapsed:.1f}秒）。{details}")
        return False
    tables = response.get("tables") if isinstance(response, dict) else None
    count = len(tables[0]) if isinstance(tables, list) and tables else "?"
    log.say(f"      {label}: {count}件を {elapsed:.1f}秒で読めました。")
    for item in response.get("replacements") or []:
        log.say(
            f"      読み解けない文字: 列「{item.get('column')}」 {item.get('count')}件"
        )
    return True


def _say_locations(log: batch_log.BatchLogger, locations: list[str]) -> None:
    if not locations:
        log.say("      止まっていた箇所は記録できませんでした。")
        return
    log.say("      止まっていた箇所（新しい順）:")
    for location in locations[:15]:
        log.say(f"        {location}")


def run(path: Path, log: batch_log.BatchLogger) -> int:
    log.set_stage("Access読み取りの調査")
    _log_drivers(log)
    specs = access_migration._read_specs(
        access_migration._forms_with_mappings(tuple(access_migration.FORM_DEFINITIONS.values()))
    )
    results = [
        _probe_table(path, spec, index, len(specs), log)
        for index, spec in enumerate(specs, start=1)
    ]
    log.say("調査が終わりました。" if all(results) else "調査が終わりました。読めなかった表があります。")
    log.say("esona.log を開発者に渡してください。")
    return 0 if all(results) else 1


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    def run_with_runtime(path: Path, log: batch_log.BatchLogger) -> int:
        log.set_stage("Access読み取り用Python環境の確認")
        access_migration._prepare_access_runtime(log)
        return run(path, log)

    return batch_log.run_batch(
        description="Accessの表を1つずつ読み、止まる箇所を調べます（移行はしません）",
        batch_label="Access読み取りの調査",
        argv=argv,
        choose_file_fn=access_migration._choose_access_file,
        run_fn=run_with_runtime,
        log_path=log_path,
        app_root=access_reader.HERE,
    )


if __name__ == "__main__":
    sys.exit(main())
