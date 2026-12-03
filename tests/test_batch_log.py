"""Tests for shared batch logging, failure diagnostics, and secret/PII redaction."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from app import batch_log


def test_batch_logger_appends_timestamped_runs_and_mirrors_output(tmp_path, capsys):
    log_path = tmp_path / "esona.log"
    stamps = iter([
        dt.datetime(2026, 12, 2, 9, 10, 0),
        dt.datetime(2026, 12, 2, 10, 20, 30),
    ])

    with batch_log.BatchLogger("入所記録の移行", log_path, app_root=tmp_path, now_fn=lambda: next(stamps)) as log:
        log.say("移行候補: 3件")

    with batch_log.BatchLogger("受診予定の取り込み", log_path, app_root=tmp_path, now_fn=lambda: next(stamps)) as log:
        log.say("新規取込候補: 2件")

    content = log_path.read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "移行候補: 3件" in out
    assert "新規取込候補: 2件" in out
    assert "=== 2026-12-02 09:10:00 入所記録の移行 ===" in content
    assert "移行候補: 3件" in content
    assert "=== 2026-12-02 10:20:30 受診予定の取り込み ===" in content
    assert "新規取込候補: 2件" in content


def test_finish_stage_cancels_hang_diagnostic_timer(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(batch_log.faulthandler, "cancel_dump_traceback_later", lambda: calls.append("cancel"))
    monkeypatch.setattr(
        batch_log.faulthandler,
        "dump_traceback_later",
        lambda *_args, **_kwargs: calls.append("dump"),
    )

    with batch_log.BatchLogger("起動", tmp_path / "esona.log", app_root=tmp_path) as log:
        log.set_stage("アプリの起動", heartbeat=True)
        log.finish_stage("アプリを起動できました")
        assert calls == ["cancel", "dump", "cancel"]

    assert calls == ["cancel", "dump", "cancel", "cancel"]


def test_failure_log_captures_stage_settings_traceback_without_secrets_or_row_values(tmp_path, monkeypatch):
    monkeypatch.setenv("IMEDIC_DB_HOST", "imedic.example.invalid")
    monkeypatch.setenv("IMEDIC_DB_PORT", "5432")
    monkeypatch.setenv("IMEDIC_DB_NAME", "imedic_dev")
    monkeypatch.setenv("IMEDIC_DB_USER", "reader_user")
    monkeypatch.setenv("IMEDIC_DB_PASSWORD", "SecretImedicPw99")
    monkeypatch.setenv("APP_DB_HOST", "127.0.0.1")
    monkeypatch.setenv("APP_DB_PORT", "5433")
    monkeypatch.setenv("APP_DB_NAME", "resona_app_trial")
    monkeypatch.setenv("APP_DB_USER", "app_user")
    monkeypatch.setenv("APP_DB_PASSWORD", "SecretAppPw88")
    (tmp_path / "version.txt").write_text("git:abc1234\nbuilt_at:2026-12-02 12:00:00\n", encoding="utf-8")

    class FakePsycopg2Error(Exception):
        __module__ = "psycopg2.errors"
        pgcode = "23505"

    log_path = tmp_path / "esona.log"
    mdb_path = tmp_path / "sample.mdb"

    with batch_log.BatchLogger("受診予定の取り込み", log_path, app_root=tmp_path) as log:
        log.set_access_file(mdb_path)
        log.set_stage("独自データ用DBへの保存")
        try:
            try:
                raise FakePsycopg2Error(
                    'DETAIL: Key (field_values)=({"resident_name": "架空秘匿氏名"}) violates unique; pw=SecretAppPw88',
                )
            except FakePsycopg2Error as cause:
                raise RuntimeError("独自データ用DBへの保存に失敗しました。pw=SecretImedicPw99") from cause
        except RuntimeError as error:
            log.record_failure(error)

    content = log_path.read_text(encoding="utf-8")
    assert "失敗段階: 独自データ用DBへの保存" in content
    assert "エラー種別: RuntimeError" in content
    assert "版: git:abc1234 / built_at:2026-12-02 12:00:00" in content
    assert "imedic.example.invalid:5432/imedic_dev user=reader_user password=設定済み" in content
    assert "127.0.0.1:5433/resona_app_trial user=app_user password=設定済み" in content
    assert f"対象Accessファイル: {mdb_path} (なし)" in content
    assert "スタックトレース:" in content
    assert "SQLSTATE=23505" in content
    assert "SecretImedicPw99" not in content
    assert "SecretAppPw88" not in content
    assert "架空秘匿氏名" not in content


def test_default_log_dir_prefers_esona_log_dir_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ESONA_LOG_DIR", str(tmp_path))

    assert batch_log.default_log_path() == tmp_path / "esona.log"
