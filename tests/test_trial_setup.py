from __future__ import annotations

import builtins
import io
import os
import zipfile

import psycopg2
import pytest

from app import db
from facility import trial_setup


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
        "TRIAL_APP_BIND_HOST": "127.0.0.1",
        "TRIAL_APP_URL": "http://example.invalid:9123/",
        "APP_PORT": "9123",
    }
    started = {}
    messages = []

    class FakeProc:
        stdout = io.StringIO(
            "INFO:     Application startup complete.\n"
            "INFO:     Uvicorn running on http://127.0.0.1:9123 (Press CTRL+C to quit)\n"
        )
        stderr = io.StringIO("")

        def wait(self):
            return 0

    def popen(command, *, cwd, env, **_kwargs):
        started.update(command=command, cwd=cwd, env=env)
        return FakeProc()

    monkeypatch.setattr(trial_setup, "prepare_and_check", lambda **_kwargs: settings)
    monkeypatch.setattr(trial_setup, "LOG", tmp_path / "esona.log")
    monkeypatch.setattr(trial_setup.subprocess, "Popen", popen)
    monkeypatch.setattr(trial_setup, "say", messages.append)

    with pytest.raises(SystemExit) as result:
        trial_setup.start()

    assert result.value.code == 0
    assert started["command"][-4:] == ["--host", "127.0.0.1", "--port", "9123"]
    assert started["cwd"] == trial_setup.HERE
    assert any(settings["TRIAL_APP_URL"] in message for message in messages)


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


def test_missing_env_notice_names_restore_file_and_path_before_input(monkeypatch, tmp_path, capsys):
    app_home = tmp_path / "esona"
    system_dir = app_home / "system"
    system_dir.mkdir(parents=True)
    env_path = system_dir / ".env"
    log_path = app_home / "esona.log"

    monkeypatch.setattr(trial_setup, "HERE", system_dir)
    monkeypatch.setattr(trial_setup, "LOG_DIR", app_home)
    monkeypatch.setattr(trial_setup, "ENV", env_path)
    monkeypatch.setattr(trial_setup.sys, "version_info", (3, 12, 0))
    monkeypatch.setattr(trial_setup, "prepare_python_packages", lambda: None)
    monkeypatch.setattr(trial_setup, "prepare_access_runtime", lambda: None)
    monkeypatch.setattr(trial_setup, "_ensure_import_paths", lambda: None)
    monkeypatch.setattr(trial_setup.ask, "n", 0, raising=False)
    for key in list(os.environ):
        if key.startswith("ESONA_ANSWER_"):
            monkeypatch.delenv(key, raising=False)

    observed = {}

    def stop_at_input(prompt):
        observed["prompt"] = prompt
        observed["screen"] = capsys.readouterr().out
        observed["log"] = log_path.read_text(encoding="utf-8")
        raise EOFError()

    monkeypatch.setattr(builtins, "input", stop_at_input)
    result = trial_setup.run_cli(["--start"], log_path=log_path)

    assert result == 1
    for text in (observed["screen"], observed["log"]):
        assert ".env" in text and str(env_path.parent) in text


def test_migrate_legacy_layout_preserves_env_and_logs_and_keeps_unknown_files(monkeypatch, tmp_path, capsys):
    app_home = tmp_path / "esona"
    system_dir = app_home / "system"
    system_dir.mkdir(parents=True)
    (app_home / "app").mkdir()
    (app_home / "app" / "old.py").write_text("old", encoding="utf-8")
    (app_home / "tests").mkdir()
    (app_home / "trial_setup.bat").write_text("old bat", encoding="utf-8")
    (app_home / "admission_import.bat").write_text("retired batch", encoding="utf-8")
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

    screen = capsys.readouterr().out
    assert "trial_setup.bat" in screen

    assert (system_dir / ".env").read_text(encoding="utf-8") == "APP_DB_PASSWORD=keep-secret\nAPP_PORT=8001\n"
    assert not (app_home / "app").exists()
    assert not (app_home / "tests").exists()
    assert not (app_home / "trial_setup.bat").exists()
    assert not (app_home / "app_start.bat").exists()
    assert not (app_home / "admission_import.bat").exists()
    assert not (app_home / ".env").exists()
    assert not (app_home / "setup.log").exists()
    assert (app_home / "README.md").is_file()
    assert (app_home / "trial_start.bat").is_file()
    assert (app_home / "担当者メモ.txt").read_text(encoding="utf-8") == "消さないファイル"
    assert (app_home / "custom.mdb").is_file()
    archive_roots = list((system_dir / "old_layout").iterdir())
    assert len(archive_roots) == 1
    archived = archive_roots[0]
    assert (archived / "app" / "old.py").read_text(encoding="utf-8") == "old"
    assert (archived / "tests").is_dir()
    assert (archived / "trial_setup.bat").read_text(encoding="utf-8") == "old bat"
    assert (archived / "app_start.bat").read_text(encoding="utf-8") == "dev bat"
    assert (archived / "admission_import.bat").read_text(encoding="utf-8") == "retired batch"
    assert (archived / ".env").read_text(encoding="utf-8") == "APP_DB_PASSWORD=keep-secret\nAPP_PORT=8001\n"
    assert (archived / "setup.log").read_text(encoding="utf-8") == "前のログ記録\n"
    log_text = log_path.read_text(encoding="utf-8")
    assert "前のログ記録" in log_text


def test_trial_setup_failure_logs_stage_settings_and_traceback_without_password(monkeypatch, tmp_path, capsys):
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
    assert "SetupError" in log_text
    assert "10.0.0.99" in log_text
    assert "8001" in log_text
    assert "TopSecretTrialPw" not in log_text
    screen = capsys.readouterr().out
    assert "10.0.0.99" not in screen
    assert "5432" not in screen


def test_connect_failure_chains_original_exception_into_failure_log(monkeypatch, tmp_path):
    lib = tmp_path / "lib"
    (lib / "fastapi").mkdir(parents=True)
    (lib / "psycopg2").mkdir(parents=True)
    (lib / "pyodbc.cp312-win_amd64.pyd").write_bytes(b"pyd")
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join([
            "IMEDIC_DB_HOST=10.255.255.99",
            "IMEDIC_DB_PORT=5432",
            "IMEDIC_DB_NAME=imedic_dev",
            "IMEDIC_DB_USER=postgres",
            "IMEDIC_DB_PASSWORD=SecretImedicConnPw",
            "APP_DB_HOST=127.0.0.1",
            "APP_DB_PORT=5432",
            "APP_DB_NAME=resona_app_trial",
            "APP_DB_USER=postgres",
            "APP_DB_PASSWORD=SecretAppConnPw",
            "APP_PORT=8001",
            "TRIAL_APP_BIND_HOST=0.0.0.0",
        ]) + "\n",
        encoding="utf-8",
    )

    def fail_connect(**_kwargs):
        raise psycopg2.OperationalError('could not connect to server: Connection refused')

    monkeypatch.setattr(trial_setup, "HERE", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG_DIR", tmp_path)
    monkeypatch.setattr(trial_setup, "LIB", lib)
    monkeypatch.setattr(trial_setup, "ENV", env_path)
    monkeypatch.setattr(trial_setup, "_verify_access_runtime", lambda _exe: True)
    monkeypatch.setattr(trial_setup, "_try_existing_app_db", lambda _v: True)
    monkeypatch.setattr(psycopg2, "connect", fail_connect)
    monkeypatch.setattr(trial_setup.sys, "path", list(trial_setup.sys.path))

    log_path = tmp_path / "esona.log"
    code = trial_setup.run_cli(["--start"], log_path=log_path)

    assert code == 1
    log_text = log_path.read_text(encoding="utf-8")
    assert "UnboundLocalError" not in log_text
    assert "SetupError" in log_text
    assert "psycopg2.OperationalError" in log_text
    assert "10.255.255.99" in log_text
    assert "SecretImedicConnPw" not in log_text
    assert "SecretAppConnPw" not in log_text


def test_start_uvicorn_startup_failure_logs_output_exit_code_stage_and_redacts_secrets(
    monkeypatch, tmp_path, capsys,
):
    settings = {
        "TRIAL_APP_BIND_HOST": "0.0.0.0",
        "APP_PORT": "8001",
        "APP_DB_PASSWORD": "SecretStartupPw",
    }
    (tmp_path / ".env").write_text("APP_DB_PASSWORD=SecretStartupPw\nAPP_PORT=8001\n", encoding="utf-8")
    secret_name = "秘匿患者" + "氏名"
    secret_pw = "SecretStartup" + "Pw"
    startup_stderr = "\n".join([
        "INFO:     Application startup complete.",
        "Traceback (most recent call last):",
        "  File \"app/main.py\", line 1, in <module>",
        "ModuleNotFoundError: No module named 'missing_dep'",
        f"DETAIL: Key (name)=({secret_name}) pw={secret_pw}",
    ]) + "\n"

    class FakeFailedProc:
        stdout = io.StringIO("")
        stderr = io.StringIO(startup_stderr)

        def wait(self):
            return 3

    real_popen = trial_setup.subprocess.Popen

    def fake_popen(command, *args, **kwargs):
        if "-m" in command and "uvicorn" in command:
            return FakeFailedProc()
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(trial_setup, "HERE", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG_DIR", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG", tmp_path / "esona.log")
    monkeypatch.setattr(trial_setup, "prepare_and_check", lambda **_kwargs: settings)
    monkeypatch.setattr(trial_setup.subprocess, "Popen", fake_popen)

    log_path = tmp_path / "esona.log"
    code = trial_setup.run_cli(["--start"], log_path=log_path)

    assert code == 1
    log_text = log_path.read_text(encoding="utf-8")
    assert "ModuleNotFoundError: No module named 'missing_dep'" in log_text
    assert "8001" in log_text
    assert secret_pw not in log_text
    assert secret_name not in log_text
    screen = capsys.readouterr().out
    assert "ModuleNotFoundError" not in screen
    assert "uvicorn" not in screen.lower()


def test_start_uvicorn_logs_info_without_showing_it_or_patient_urls(monkeypatch, tmp_path, capsys):
    settings = {
        "TRIAL_APP_BIND_HOST": "0.0.0.0",
        "TRIAL_APP_URL": "http://facility-host:8001/",
        "APP_PORT": "8001",
    }
    normal_stream = "\n".join([
        "INFO:     Started server process [1234]",
        "INFO:     Application startup complete.",
        "INFO:     Uvicorn running on http://0.0.0.0:8001 (Press CTRL+C to quit)",
        'INFO:     127.0.0.1:50000 - "GET /residents/患者999?name=花子 HTTP/1.1" 200 OK',
    ]) + "\n"

    class FakeOkProc:
        stdout = io.StringIO(normal_stream)
        stderr = io.StringIO("")

        def wait(self):
            return 0

    real_popen = trial_setup.subprocess.Popen

    def fake_popen(command, *args, **kwargs):
        if "-m" in command and "uvicorn" in command:
            return FakeOkProc()
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(trial_setup, "HERE", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG_DIR", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG", tmp_path / "esona.log")
    monkeypatch.setattr(trial_setup, "prepare_and_check", lambda **_kwargs: settings)
    monkeypatch.setattr(trial_setup.subprocess, "Popen", fake_popen)

    log_path = tmp_path / "esona.log"
    with pytest.raises(SystemExit) as exit_info:
        trial_setup.run_cli(["--start"], log_path=log_path)

    assert exit_info.value.code == 0
    screen = capsys.readouterr().out
    log_text = log_path.read_text(encoding="utf-8")
    assert "http://facility-host:8001/" in screen
    assert screen.rstrip().endswith("この窓は閉じないでください。")
    assert "INFO:" not in screen
    assert "患者999" not in screen
    assert "花子" not in screen
    assert "INFO:     Application startup complete." in log_text
    assert 'GET [URLを省略] HTTP/1.1" 200 OK' in log_text
    assert "患者999" not in log_text
    assert "花子" not in log_text


def test_start_uvicorn_runtime_crash_after_startup_logs_stderr_without_secrets_or_access_logs(
    monkeypatch, tmp_path, capsys,
):
    settings = {
        "TRIAL_APP_BIND_HOST": "0.0.0.0",
        "APP_PORT": "8001",
        "APP_DB_PASSWORD": "SecretRuntimePw",
    }
    (tmp_path / ".env").write_text("APP_DB_PASSWORD=SecretRuntimePw\nAPP_PORT=8001\n", encoding="utf-8")
    secret_name = "秘匿利用者" + "花子"
    secret_pw = "SecretRuntime" + "Pw"
    stdout_stream = "\n".join([
        "INFO:     Application startup complete.",
        "INFO:     Uvicorn running on http://0.0.0.0:8001 (Press CTRL+C to quit)",
        'INFO:     127.0.0.1:50001 - "GET /residents/利用者888 HTTP/1.1" 200 OK',
    ]) + "\n"
    stderr_stream = "\n".join([
        "INFO:     Started server process [2222]",
        "ERROR:    Exception in ASGI application",
        "Traceback (most recent call last):",
        '  File "app/main.py", line 10, in endpoint',
        "RuntimeError: unexpected server failure",
        f"DETAIL: Key (name)=({secret_name}) pw={secret_pw}",
    ]) + "\n"

    class FakeCrashedProc:
        stdout = io.StringIO(stdout_stream)
        stderr = io.StringIO(stderr_stream)

        def wait(self):
            return 1

    real_popen = trial_setup.subprocess.Popen

    def fake_popen(command, *args, **kwargs):
        if "-m" in command and "uvicorn" in command:
            return FakeCrashedProc()
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(trial_setup, "HERE", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG_DIR", tmp_path)
    monkeypatch.setattr(trial_setup, "LOG", tmp_path / "esona.log")
    monkeypatch.setattr(trial_setup, "prepare_and_check", lambda **_kwargs: settings)
    monkeypatch.setattr(trial_setup.subprocess, "Popen", fake_popen)

    log_path = tmp_path / "esona.log"
    code = trial_setup.run_cli(["--start"], log_path=log_path)

    assert code == 1
    screen = capsys.readouterr().out
    log_text = log_path.read_text(encoding="utf-8")
    assert "ERROR:" not in screen
    assert "RuntimeError: unexpected server failure" not in screen
    assert "ERROR:    Exception in ASGI application" in log_text
    assert "RuntimeError: unexpected server failure" in log_text
    assert 'GET [URLを省略] HTTP/1.1" 200 OK' in log_text
    assert "利用者888" not in log_text
    assert secret_pw not in log_text
    assert secret_name not in log_text


_CONNECTION_KEYS = (
    "IMEDIC_DB_HOST", "IMEDIC_DB_PORT", "IMEDIC_DB_NAME", "IMEDIC_DB_USER", "IMEDIC_DB_PASSWORD",
    "APP_DB_HOST", "APP_DB_PORT", "APP_DB_NAME", "APP_DB_USER", "APP_DB_PASSWORD",
    "APP_PORT", "TRIAL_APP_BIND_HOST",
    "DAILY_LOG_FLOORS", "FACILITY_NAME", "FACILITY_TEL", "FACILITY_FAX",
    "SPECIFIED_DISEASE_DOCTOR_NAME", "ACCESS_DATABASE_NAME",
)


def _prepare_with_facility_settings(monkeypatch, tmp_path, facility_text, env_lines):
    """施設の準備処理（prepare_and_check）を、DB と部品の準備だけ差し替えて通す。.env の場所を返す。"""
    from dotenv import dotenv_values

    for key in _CONNECTION_KEYS:
        monkeypatch.setenv(key, "")
    lib = tmp_path / "lib"
    (lib / "fastapi").mkdir(parents=True)
    (lib / "psycopg2").mkdir(parents=True)
    (lib / "pyodbc.cp312-win_amd64.pyd").write_bytes(b"pyd")
    env_path = tmp_path / ".env"
    if env_lines is not None:
        env_path.write_text("\n".join([
            "IMEDIC_DB_HOST=imedic.example.invalid", "IMEDIC_DB_PORT=5432", "IMEDIC_DB_NAME=imedic_dev",
            "IMEDIC_DB_USER=postgres", "IMEDIC_DB_PASSWORD=secret-imedic",
            "APP_DB_HOST=127.0.0.1", "APP_DB_PORT=5432", "APP_DB_NAME=resona_app_trial",
            "APP_DB_USER=postgres", "APP_DB_PASSWORD=secret-app",
            "APP_PORT=8001", "TRIAL_APP_BIND_HOST=0.0.0.0", *env_lines,
        ]) + "\n", encoding="utf-8")
    facility = tmp_path / "facility.env"
    facility.write_text(facility_text, encoding="utf-8")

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
    monkeypatch.setattr(trial_setup, "FACILITY_SETTINGS", facility)
    monkeypatch.setattr(trial_setup, "ACCESS_RUNTIME", tmp_path / "runtime" / "access32")
    monkeypatch.setattr(trial_setup, "_verify_access_runtime", lambda _exe: True)
    monkeypatch.setattr(trial_setup, "run_with_heartbeat", lambda *_args: pytest.fail("must skip pip install"))
    monkeypatch.setattr(trial_setup, "find_postgresql", lambda: pytest.fail("must skip registry scan"))
    monkeypatch.setattr(trial_setup, "_try_existing_app_db", lambda _v: True)
    monkeypatch.setattr(trial_setup, "connect_until_ok", lambda *_args, **_kwargs: FakeConnection())
    monkeypatch.setattr(trial_setup, "port_in_use", lambda *_args: False)
    monkeypatch.setattr(trial_setup, "say", lambda *_args: None)
    monkeypatch.setattr(trial_setup, "ask", lambda _label, secret=False, default="": default or "未入力")
    monkeypatch.setattr(db, "init_app_db", lambda: None)
    monkeypatch.setattr(trial_setup.sys, "path", list(trial_setup.sys.path))

    trial_setup.prepare_and_check(run_migrations=False)
    return env_path, dotenv_values


@pytest.mark.parametrize("env_lines", [None, ["FACILITY_NAME=既存"]])
def test_prepare_fills_missing_facility_settings_and_the_app_reads_them(monkeypatch, tmp_path, env_lines):
    from app import config

    facility_text = '\ufeffDAILY_LOG_FLOORS=\'{"A": ["w1"]}\'\nFACILITY_NAME=新\nAPP_PORT=9999\n'
    env_path, dotenv_values = _prepare_with_facility_settings(monkeypatch, tmp_path, facility_text, env_lines)

    assert config.daily_log_floors() == {"A": ("w1",)}
    assert config.facility_name() == ("既存" if env_lines else "新")
    saved = dotenv_values(env_path, encoding="utf-8-sig")
    assert saved["DAILY_LOG_FLOORS"] == '{"A": ["w1"]}'
    assert saved["APP_PORT"] == "8001"


def test_quoted_floors_already_in_env_reach_the_app_unquoted(monkeypatch, tmp_path):
    from app import config

    facility_text = 'DAILY_LOG_FLOORS=\'{"A": ["w1"]}\'\n'
    _prepare_with_facility_settings(
        monkeypatch, tmp_path, facility_text, ['DAILY_LOG_FLOORS=\'{"B": ["w2"]}\''],
    )

    assert config.daily_log_floors() == {"B": ("w2",)}
