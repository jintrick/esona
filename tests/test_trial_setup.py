from __future__ import annotations

import builtins
import os
import zipfile

import pytest

import trial_setup
from app import db


def test_trial_env_rewrite_preserves_facility_settings(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    monkeypatch.setattr(trial_setup, "ENV", env_path)
    monkeypatch.setattr(trial_setup, "say", lambda *_: None)
    settings = {
        "IMEDIC_DB_HOST": "db.example.invalid",
        "IMEDIC_DB_PORT": "5432",
        "APP_DB_HOST": "127.0.0.1",
        "APP_DB_PORT": "5432",
        "APP_DB_PASSWORD": "fictional-before",
        "FACILITY_NAME": "架空施設",
        "ACCESS_DATABASE_NAME": "sample-access.mdb",
        "SPECIFIED_DISEASE_DOCTOR_NAME": "架空医師",
        "TRIAL_APP_BIND_HOST": "127.0.0.1",
        "TRIAL_APP_URL": "http://example.invalid:9123/",
        "APP_PORT": "9123",
    }

    trial_setup.write_env(settings)
    updated = settings | {"APP_DB_PASSWORD": "fictional-after"}
    trial_setup.write_env(updated)

    assert trial_setup.read_env() == updated


def test_trial_check_uses_saved_db_and_listener_settings(monkeypatch, tmp_path):
    library = tmp_path / "lib"
    (library / "fastapi").mkdir(parents=True)
    env_path = tmp_path / ".env"
    env_path.touch()
    settings = {
        "IMEDIC_DB_HOST": "db.example.invalid",
        "IMEDIC_DB_PORT": "5432",
        "IMEDIC_DB_NAME": "imedic_dev",
        "APP_DB_HOST": "127.0.0.1",
        "APP_DB_PORT": "5432",
        "APP_DB_NAME": "resona_app_trial",
        "TRIAL_APP_BIND_HOST": "127.0.0.1",
        "TRIAL_APP_URL": "http://example.invalid:9123/",
        "APP_PORT": "9123",
    }
    connection_settings = {}
    probed_address = []

    class Connection:
        def close(self):
            pass

    def connect(values, prefix, _what, **_kwargs):
        connection_settings[prefix] = values.copy()
        return Connection()

    monkeypatch.setattr(trial_setup, "LIB", library)
    monkeypatch.setattr(trial_setup, "ENV", env_path)
    monkeypatch.setattr(trial_setup, "read_env", lambda: settings.copy())
    monkeypatch.setattr(trial_setup, "connect_until_ok", connect)
    monkeypatch.setattr(trial_setup, "write_env", lambda _values: None)
    monkeypatch.setattr(trial_setup, "port_in_use", lambda host, port: probed_address.append((host, port)) or False)
    monkeypatch.setattr(trial_setup, "say", lambda *_: None)
    monkeypatch.setattr(trial_setup.sys, "path", list(trial_setup.sys.path))

    trial_setup.check()

    assert connection_settings["IMEDIC_DB"]["IMEDIC_DB_HOST"] == "db.example.invalid"
    assert probed_address == [("127.0.0.1", 9123)]


def test_trial_start_uses_saved_listener_settings(monkeypatch, tmp_path):
    settings = {
        "TRIAL_APP_BIND_HOST": "0.0.0.0",
        "TRIAL_APP_URL": "http://example.invalid:8001/",
        "APP_PORT": "8001",
    }
    started = {}
    messages = []

    def call(command, *, cwd, env):
        started.update(command=command, cwd=cwd, env=env)
        return 0

    monkeypatch.setattr(trial_setup, "prepare_and_check", lambda **_kwargs: settings)
    monkeypatch.setattr(trial_setup, "LOG", tmp_path / "esona.log")
    monkeypatch.setattr(trial_setup.subprocess, "call", call)
    monkeypatch.setattr(trial_setup, "say", messages.append)

    with pytest.raises(SystemExit) as result:
        trial_setup.start()

    assert result.value.code == 0
    assert started["command"][-4:] == ["--host", "0.0.0.0", "--port", "8001"]
    assert started["cwd"] == trial_setup.HERE
    assert settings["TRIAL_APP_URL"] in messages[0]


def _access_runtime_fixture(tmp_path, monkeypatch):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    python_archive = wheels / "python-3.12.10-embed-win32.zip"
    with zipfile.ZipFile(python_archive, "w") as archive:
        archive.writestr("python.exe", b"test executable")
        archive.writestr("python312._pth", "python312.zip\n.\n#import site\n")
        archive.writestr("python312.zip", b"test standard library")

    pyodbc_wheel = wheels / "pyodbc-5.5.0-cp312-cp312-win32.whl"
    with zipfile.ZipFile(pyodbc_wheel, "w") as archive:
        archive.writestr("pyodbc.cp312-win32.pyd", b"test extension")
        archive.writestr("pyodbc-5.5.0.data/platlib/msvcp140-test.dll", b"test dependency")

    runtime_root = tmp_path / "runtime"
    monkeypatch.setattr(trial_setup, "HERE", tmp_path)
    monkeypatch.setattr(trial_setup, "WHEELS", wheels)
    monkeypatch.setattr(trial_setup, "ACCESS_PYTHON_ARCHIVE", python_archive)
    monkeypatch.setattr(trial_setup, "ACCESS_PYODBC_WHEEL", pyodbc_wheel)
    monkeypatch.setattr(trial_setup, "ACCESS_RUNTIME", runtime_root / "access32")
    monkeypatch.setattr(trial_setup, "ACCESS_RUNTIME_STAGE", runtime_root / "access32-staging")
    monkeypatch.setattr(trial_setup, "ACCESS_RUNTIME_BACKUP", runtime_root / "access32-previous")
    monkeypatch.setattr(trial_setup, "say", lambda *_args: None)


def test_access_runtime_setup_installs_offline_parts_and_reuses_them(monkeypatch, tmp_path):
    _access_runtime_fixture(tmp_path, monkeypatch)
    verified = []

    def verify(python_exe):
        verified.append(python_exe)
        return python_exe.is_file()

    monkeypatch.setattr(trial_setup, "_verify_access_runtime", verify)

    trial_setup.prepare_access_runtime()
    installed_runtime = trial_setup.ACCESS_RUNTIME

    assert (installed_runtime / "python.exe").is_file()
    assert (installed_runtime / "Lib" / "site-packages" / "pyodbc.cp312-win32.pyd").is_file()
    assert (installed_runtime / "Lib" / "site-packages" / "msvcp140-test.dll").is_file()
    assert (installed_runtime / "python312._pth").read_text(encoding="ascii").splitlines() == [
        "python312.zip", ".", "Lib\\site-packages", "..\\..", "import site",
    ]
    first_verification_count = len(verified)

    trial_setup.prepare_access_runtime()

    assert len(verified) == first_verification_count + 1
    assert not trial_setup.ACCESS_RUNTIME_STAGE.exists()


def test_access_runtime_setup_cleans_incomplete_extraction_for_retry(monkeypatch, tmp_path):
    _access_runtime_fixture(tmp_path, monkeypatch)
    trial_setup.ACCESS_PYTHON_ARCHIVE.write_bytes(b"not a zip archive")
    monkeypatch.setattr(trial_setup, "_verify_access_runtime", lambda _python_exe: False)

    with pytest.raises(trial_setup.SetupError):
        trial_setup.prepare_access_runtime()

    assert not trial_setup.ACCESS_RUNTIME.exists()
    assert not trial_setup.ACCESS_RUNTIME_STAGE.exists()


def test_ensure_trial_settings_uses_defaults_without_asking_port_host_or_url(monkeypatch):
    asked = []
    monkeypatch.setattr(
        trial_setup, "ask",
        lambda label, **_kwargs: asked.append(label) or "imedic.example.invalid",
    )

    fresh = {}
    trial_setup.ensure_trial_settings(fresh)
    assert fresh == {
        "APP_PORT": "8001",
        "TRIAL_APP_BIND_HOST": "0.0.0.0",
        "IMEDIC_DB_PORT": "5432",
        "IMEDIC_DB_HOST": "imedic.example.invalid",
    }
    assert asked == ["i-MEDIC データベースのホスト名またはIPアドレス"]

    existing = {
        "APP_PORT": "9123",
        "TRIAL_APP_BIND_HOST": "127.0.0.1",
        "TRIAL_APP_URL": "http://example.invalid:9123/",
        "IMEDIC_DB_PORT": "5433",
        "IMEDIC_DB_HOST": "saved.example.invalid",
    }
    asked.clear()
    trial_setup.ensure_trial_settings(existing)
    assert existing["APP_PORT"] == "9123"
    assert existing["TRIAL_APP_BIND_HOST"] == "127.0.0.1"
    assert existing["TRIAL_APP_URL"] == "http://example.invalid:9123/"
    assert asked == []


def test_prepare_and_check_skips_completed_setup_and_updates_app_db_schema(monkeypatch, tmp_path):
    for key in (
        "IMEDIC_DB_HOST", "IMEDIC_DB_PORT", "IMEDIC_DB_NAME", "IMEDIC_DB_USER", "IMEDIC_DB_PASSWORD",
        "APP_DB_HOST", "APP_DB_PORT", "APP_DB_NAME", "APP_DB_USER", "APP_DB_PASSWORD",
        "APP_PORT", "TRIAL_APP_BIND_HOST",
    ):
        if key in os.environ:
            monkeypatch.setenv(key, os.environ[key])
        else:
            monkeypatch.delenv(key, raising=False)

    lib = tmp_path / "lib"
    (lib / "fastapi").mkdir(parents=True)
    (lib / "psycopg2").mkdir(parents=True)
    (lib / "pyodbc.cp312-win_amd64.pyd").write_bytes(b"pyd")
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join([
            "IMEDIC_DB_HOST=imedic.example.invalid",
            "IMEDIC_DB_PORT=5432",
            "IMEDIC_DB_NAME=imedic_dev",
            "IMEDIC_DB_USER=postgres",
            "IMEDIC_DB_PASSWORD=secret-imedic",
            "APP_DB_HOST=127.0.0.1",
            "APP_DB_PORT=5432",
            "APP_DB_NAME=resona_app_trial",
            "APP_DB_USER=postgres",
            "APP_DB_PASSWORD=secret-app",
            "APP_PORT=8001",
            "TRIAL_APP_BIND_HOST=0.0.0.0",
        ]) + "\n",
        encoding="utf-8",
    )
    events = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def execute(self, _query):
            pass

        def fetchone(self):
            return ("PostgreSQL 17.0, compiled",)

    class FakeConnection:
        def set_session(self, **_kwargs):
            pass

        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    monkeypatch.setattr(trial_setup, "HERE", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG_DIR", tmp_path)
    monkeypatch.setattr(trial_setup, "LIB", lib)
    monkeypatch.setattr(trial_setup, "ENV", env_path)
    monkeypatch.setattr(trial_setup, "ACCESS_RUNTIME", tmp_path / "runtime" / "access32")
    monkeypatch.setattr(trial_setup, "_verify_access_runtime", lambda _exe: True)
    monkeypatch.setattr(trial_setup, "run_with_heartbeat", lambda *_args: pytest.fail("must skip pip install"))
    monkeypatch.setattr(trial_setup, "find_postgresql", lambda: pytest.fail("must skip registry scan"))
    monkeypatch.setattr(trial_setup, "_try_existing_app_db", lambda _v: True)
    monkeypatch.setattr(trial_setup, "connect_until_ok", lambda *_args, **_kwargs: FakeConnection())
    monkeypatch.setattr(trial_setup, "port_in_use", lambda *_args: False)
    monkeypatch.setattr(trial_setup, "say", lambda *_args: None)
    monkeypatch.setattr(builtins, "input", lambda *_args: pytest.fail("must not prompt"))
    monkeypatch.setattr(db, "init_app_db", lambda: events.append("init_app_db"))
    monkeypatch.setattr(trial_setup.sys, "path", list(trial_setup.sys.path))

    result = trial_setup.prepare_and_check(run_migrations=True)

    assert result["APP_PORT"] == "8001"
    assert events == ["init_app_db"]


def test_migrate_legacy_layout_preserves_env_and_logs_and_keeps_unknown_files(monkeypatch, tmp_path):
    app_home = tmp_path / "esona"
    system_dir = app_home / "system"
    system_dir.mkdir(parents=True)
    (app_home / "app").mkdir()
    (app_home / "app" / "old.py").write_text("old", encoding="utf-8")
    (app_home / "tests").mkdir()
    (app_home / "trial_setup.bat").write_text("old bat", encoding="utf-8")
    (app_home / "app_start.bat").write_text("dev bat", encoding="utf-8")
    (app_home / ".env").write_text("APP_DB_PASSWORD=keep-secret\nAPP_PORT=8001\n", encoding="utf-8")
    (app_home / "setup.log").write_text("前のログ記録\n", encoding="utf-8")
    (app_home / "README.md").write_text("new readme", encoding="utf-8")
    (app_home / "trial_start.bat").write_text("new bat", encoding="utf-8")
    (app_home / "担当者メモ.txt").write_text("消さないファイル", encoding="utf-8")
    (app_home / "custom.mdb").write_bytes(b"keep")

    monkeypatch.setattr(trial_setup, "HERE", system_dir)
    monkeypatch.setattr(trial_setup, "ENV", system_dir / ".env")
    monkeypatch.setattr(trial_setup, "LOG_DIR", app_home)

    log_path = app_home / "esona.log"
    with trial_setup.BatchLogger("起動", log_path, app_root=system_dir) as logger:
        monkeypatch.setattr(trial_setup, "_logger", logger)
        trial_setup.migrate_legacy_layout()

    assert (system_dir / ".env").read_text(encoding="utf-8") == "APP_DB_PASSWORD=keep-secret\nAPP_PORT=8001\n"
    assert not (app_home / "app").exists()
    assert not (app_home / "tests").exists()
    assert not (app_home / "trial_setup.bat").exists()
    assert not (app_home / "app_start.bat").exists()
    assert not (app_home / ".env").exists()
    assert not (app_home / "setup.log").exists()
    assert (app_home / "README.md").is_file()
    assert (app_home / "trial_start.bat").is_file()
    assert (app_home / "担当者メモ.txt").read_text(encoding="utf-8") == "消さないファイル"
    assert (app_home / "custom.mdb").is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "前のログ記録" in log_text


def test_trial_setup_failure_logs_stage_settings_and_traceback_without_password(monkeypatch, tmp_path):
    monkeypatch.setattr(trial_setup, "HERE", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG_DIR", tmp_path)
    (tmp_path / ".env").write_text("APP_DB_PASSWORD=TopSecretTrialPw\nAPP_PORT=8001\n", encoding="utf-8")

    def boom(**_kwargs):
        trial_setup.set_stage("i-MEDICへの接続確認")
        trial_setup.fail("i-MEDIC（10.0.0.99 のポート 5432）に届きません。")

    monkeypatch.setattr(trial_setup, "prepare_and_check", boom)
    log_path = tmp_path / "esona.log"

    code = trial_setup.run_cli(["--start"], log_path=log_path)

    assert code == 1
    log_text = log_path.read_text(encoding="utf-8")
    assert "失敗段階: i-MEDICへの接続確認" in log_text
    assert "エラー種別: SetupError" in log_text
    assert "i-MEDIC（10.0.0.99 のポート 5432）に届きません。" in log_text
    assert "スタックトレース:" in log_text
    assert "APP_PORT: 8001" in log_text
    assert "TopSecretTrialPw" not in log_text
