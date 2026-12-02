from __future__ import annotations

import zipfile

import pytest

import trial_setup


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


def test_trial_start_uses_saved_listener_settings(monkeypatch):
    settings = {
        "TRIAL_APP_BIND_HOST": "127.0.0.1",
        "TRIAL_APP_URL": "http://example.invalid:9123/",
        "APP_PORT": "9123",
    }
    started = {}
    messages = []

    def call(command, *, cwd, env):
        started.update(command=command, cwd=cwd, env=env)
        return 0

    monkeypatch.setattr(trial_setup, "check", lambda: None)
    monkeypatch.setattr(trial_setup, "read_env", lambda: settings)
    monkeypatch.setattr(trial_setup.subprocess, "call", call)
    monkeypatch.setattr(trial_setup, "say", messages.append)

    with pytest.raises(SystemExit) as result:
        trial_setup.start()

    assert result.value.code == 0
    assert started["command"][-4:] == ["--host", "127.0.0.1", "--port", "9123"]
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

    with pytest.raises(SystemExit):
        trial_setup.prepare_access_runtime()

    assert not trial_setup.ACCESS_RUNTIME.exists()
    assert not trial_setup.ACCESS_RUNTIME_STAGE.exists()
